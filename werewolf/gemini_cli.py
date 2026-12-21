"""One headless Gemini CLI turn via a single-request loopback gateway.

The CLI has an isolated home, no API credentials and no tools. Only its selected
game request can reach the configured Micu endpoint. The workspace is an empty temporary directory.
"""

import json
import os
import secrets
import shutil
import subprocess
import tempfile
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .provider import ModelError


def read_response(response):
    text, counts = [], {}
    model = finish = None
    for line in response:
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            break
        chunk = json.loads(data)
        if chunk.get("error"):
            raise ModelError("Gemini 流返回服务错误。")
        counts.update(chunk.get("usageMetadata") or {})
        model = chunk.get("modelVersion") or model
        for candidate in chunk.get("candidates", []):
            if candidate.get("index", 0) != 0:
                continue
            finish = candidate.get("finishReason") or finish
            for part in candidate.get("content", {}).get("parts", []):
                if not part.get("thought") and "text" in part:
                    text.append(part["text"])
    usage = {"prompt_tokens": counts.get("promptTokenCount"), "total_tokens": counts.get("totalTokenCount")}
    if type(usage["total_tokens"]) is int and type(usage["prompt_tokens"]) is int:
        usage["completion_tokens"] = usage["total_tokens"] - usage["prompt_tokens"]
    elif type(counts.get("candidatesTokenCount")) is int:
        usage["completion_tokens"] = counts["candidatesTokenCount"] + counts.get("thoughtsTokenCount", 0)
    reason = {"STOP": "stop", "MAX_TOKENS": "length"}.get(finish, "refusal")
    return {"model": model, "usage": usage,
            "choices": [{"message": {"content": "".join(text)}, "finish_reason": reason}]}


def validate_payload(body, system, prompt, config):
    settings = body["generationConfig"]
    contents = body["contents"]
    if (settings.get("maxOutputTokens") != config.max_tokens
            or settings.get("thinkingConfig", {}).get("thinkingLevel") != "HIGH"
            or any(tool.get("functionDeclarations") for tool in body.get("tools", []))
            or body["systemInstruction"]["parts"] != [{"text": system.strip()}]
            or len(contents) != 1 or contents[0]["role"] != "user"
            or contents[0]["parts"][-1]["text"].strip() != prompt):
        raise ModelError("Gemini CLI 输入或生成参数与本次行动不一致，未发送。")
    parts = contents[0]["parts"]
    if len(parts) == 2:
        context = parts[0].get("text", "")
        if (not context.startswith("<session_context>") or not context.endswith("</session_context>")
                or "Directory Structure" in context or len(context) > 600):
            raise ModelError("Gemini CLI 带有额外目录信息，未发送。")
    elif len(parts) != 1:
        raise ModelError("Gemini CLI 带有额外消息，未发送。")
    return body


def complete(config, system, prompt, timeout, metadata):
    metadata.update(stream=True, request_sent=False)
    local = Path(__file__).resolve().parents[1] / "artifacts/tools/gemini-cli/node_modules/.bin/gemini"
    executable = shutil.which(os.environ.get("WEREWOLF_GEMINI_CLI", str(local)))
    if not executable:
        raise ModelError("找不到 Gemini CLI，请安装或设置 WEREWOLF_GEMINI_CLI。未发送请求。")
    executable = str(Path(executable).absolute())
    if config.base_url != "https://www.micuapi.ai/v1" or config.model != "gemini-helium":
        raise ModelError("Gemini CLI 路由与已配置模型不匹配。")
    path = f"/v1beta/models/{config.model}:streamGenerateContent?alt=sse"
    nonce = secrets.token_hex(24)
    result = None
    error = None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            nonlocal result, error
            try:
                if self.path != path or self.headers.get("x-goog-api-key") != nonce:
                    raise ModelError("Gemini CLI 请求模型或会话不符。")
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= 2_000_000:
                    raise ModelError("Gemini CLI 请求体长度异常。")
                body = validate_payload(json.loads(self.rfile.read(size)), system, prompt, config)
                identity = "x-gemini-api-privileged-user-id"
                if self.headers.get(identity) != (root / ".gemini/installation_id").read_text().strip():
                    raise ModelError("Gemini CLI 标识不来自隔离目录，未发送。")
                headers = {k: self.headers[k] for k in ("User-Agent", "x-goog-api-client", "Content-Type", identity)}
                req = urllib.request.Request(config.base_url.removesuffix("/v1") + path,
                                             json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(),
                                             headers=headers)
                req.add_unredirected_header("x-goog-api-key", config.api_key)
                metadata["request_sent"] = True
                with urllib.request.urlopen(req, timeout=timeout) as response:
                    result = read_response(response)
            except Exception as exc:
                error = exc
            # Never relay upstream errors or hidden content to CLI transcripts.
            self.send_response(204 if result else 400)
            self.end_headers()

    with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Handler) as server:
        root = Path(tmp)
        (root / ".gemini").mkdir()
        (root / "system.md").write_text(system, encoding="utf-8")
        settings = {
            "security": {"auth": {"selectedType": "gemini-api-key"}},
            "general": {"enableAutoUpdate": False, "enableAutoUpdateNotification": False},
            "context": {"includeDirectoryTree": False},
            "telemetry": {"enabled": False}, "tools": {"core": ["none"]}, "model": {"maxSessionTurns": 1},
            "modelConfigs": {"overrides": [{"match": {"model": config.model}, "modelConfig": {
                "generateContentConfig": {"maxOutputTokens": config.max_tokens, "thinkingConfig": {"thinkingLevel": "HIGH", "includeThoughts": False}}
            }}]},
        }
        (root / ".gemini/settings.json").write_text(json.dumps(settings))
        env = {"PATH": os.environ["PATH"], "HOME": tmp, "TMPDIR": tmp, "CI": "true",
               "GEMINI_CLI_TRUST_WORKSPACE": "true", "GEMINI_SYSTEM_MD": str(root / "system.md"),
               "GEMINI_API_KEY": nonce, "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{server.server_port}"}
        server.timeout = .25
        with tempfile.TemporaryFile(dir=tmp) as stdin:
            stdin.write(prompt.encode())
            stdin.seek(0)
            with subprocess.Popen([executable, "-m", config.model, "-p", " ", "-o", "json"], cwd=tmp, env=env,
                                  stdin=stdin, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as cli:
                try:
                    deadline = time.monotonic() + 30
                    while cli.poll() is None and time.monotonic() < deadline and result is None and error is None:
                        server.handle_request()
                finally:
                    if cli.poll() is None:
                        cli.kill()
    if error:
        raise error
    if result is None:
        raise ModelError("Gemini CLI 未能生成匹配的本地请求。")
    return result
