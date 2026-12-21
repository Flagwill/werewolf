"""OpenAI Chat and Anthropic Messages transports; credentials are read at runtime, never exported."""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path


DEFAULT_MODEL = "minimax-code-global/MiniMax-M3.1-Flash"


class ModelError(RuntimeError):
    pass


@dataclass
class ProviderConfig:
    base_url: str
    model: str
    api_key: str = field(repr=False)
    timeout: float = 300
    max_tokens: int = 32768
    reasoning_effort: str | None = None
    protocol: str = "chat"
    stream: bool = False
    micu_claude: bool = False

    def generation(self) -> dict:
        parameters = {"temperature": 0.9, "max_tokens": self.max_tokens}
        if self.reasoning_effort:
            return {"max_tokens": self.max_tokens, "reasoning_effort": self.reasoning_effort}
        if "minimax-m3" in self.model.lower():
            parameters["reasoning_effort"] = "max"
        return parameters

    @classmethod
    def magpie(cls, source: str, model: str, **options) -> "ProviderConfig":
        path = Path(os.environ.get("WEREWOLF_MAGPIE_CONFIG", Path.home() / ".config/magpie/providers.json"))
        try:
            providers = json.loads(path.read_text(encoding="utf-8"))["providers"]
            matches = [p for p in providers if str(p.get("id", "")).casefold() == source.casefold()]
            if not matches:
                matches = [p for p in providers if str(p.get("name", "")).casefold() == source.casefold()]
            provider, = matches
            protocol = options.get("protocol", "chat")
            # The Micu catalog also advertises Messages for Claude on this same /v1 origin.
            if (protocol == "anthropic" and not provider.get(protocol) and provider.get("id") in ("micu-claude", "micu-gemini")
                    and model == "claude-opus-5-5" and provider["chat"].rstrip("/").endswith("/v1")):
                base_url = provider["chat"]
            else:
                base_url = provider[protocol]
            key = provider["key"]
            if not base_url.startswith(("https://", "http://")) or not isinstance(key, str) or not key.strip():
                raise ValueError
            config = cls(base_url.rstrip("/"), model, key, **options)
            config.micu_claude = (protocol == "anthropic" and provider.get("id") == "micu-claude"
                                  and config.base_url == "https://www.micuapi.ai/v1")
            if (provider.get("id") == "micu-gemini" and model == "gemini-helium"
                    and protocol == "chat" and config.base_url == "https://www.micuapi.ai/v1"
                    and config.reasoning_effort == "high"):
                config.protocol = "gemini-cli"
            return config
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            raise ModelError("无法唯一匹配 Magpie 供应商或读取其聊天配置，请检查本机配置。") from None

    @classmethod
    def load(cls, source: str = "myai") -> "ProviderConfig":
        if source != "openai":
            return cls.magpie(source, os.environ.get("WEREWOLF_MODEL", DEFAULT_MODEL))
        base_url = os.environ.get("WEREWOLF_BASE_URL", "http://localhost:11434/v1").rstrip("/")
        return cls(base_url, os.environ.get("WEREWOLF_MODEL", "qwen3:8b"), os.environ.get("WEREWOLF_API_KEY", "ollama"))


def parse_object(content: str) -> dict:
    """Accept JSON or a single Markdown JSON fence, never execute model text."""
    content = re.sub(r"<think\b[^>]*>.*?</think\s*>", "", content, flags=re.S | re.I).strip()
    fences = re.findall(r"```(?:json)?\s*(.*?)\s*```", content, flags=re.S | re.I)
    if len(fences) == 1:
        content = fences[0]
    try:
        value = json.loads(content)
    except (ValueError, TypeError):
        raise ModelError("模型未返回合法 JSON，可重试当前行动。") from None
    if not isinstance(value, dict):
        raise ModelError("模型 JSON 必须是对象。")
    return value


def token_usage(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    usage = {}
    for name, alias in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens"),
                        ("total_tokens", "total_tokens")):
        value = raw.get(name, raw.get(alias))
        if isinstance(value, str) and value.isdecimal() and len(value) < 20:
            value = int(value)
        if type(value) is int and value >= 0:
            usage[name] = value
    if "input_tokens" in raw and "prompt_tokens" in usage and "prompt_tokens" not in raw:
        for field_name in ("cache_creation_input_tokens", "cache_read_input_tokens"):
            count = raw.get(field_name)
            if type(count) is int and count >= 0:
                usage["prompt_tokens"] += count
    if "prompt_tokens" in usage and "completion_tokens" in usage:
        usage.setdefault("total_tokens", usage["prompt_tokens"] + usage["completion_tokens"])
    details = raw.get("prompt_tokens_details")
    if isinstance(details, dict) and type(details.get("cached_tokens")) is int:
        usage["cached_tokens"] = details["cached_tokens"]
    return usage


def http_error_message(exc: urllib.error.HTTPError) -> str:
    # Match fixed categories only. Never forward gateway text, headers or request IDs.
    try:
        with exc:
            body = exc.read(8192).lower()
    except (OSError, http.client.HTTPException):
        body = b""
    try:
        parsed = json.loads(body)
        body = json.dumps(parsed, ensure_ascii=False).lower().encode()
    except (ValueError, RecursionError):
        pass
    reason = "请检查配额/配置后重试"
    if exc.code == 403 and b"error code: 1010" in body:
        reason = "网关拒绝客户端请求特征（1010），请检查客户端请求头"
    elif exc.code == 403 and b"client" in body and b"cli" in body:
        reason = "上游限制客户端访问，请核对供应商的令牌分组与客户端权限"
    elif b"invalid_api_key" in body or exc.code == 401:
        reason = "鉴权失败，请核对本机供应商凭据"
    elif b"model_not_found" in body or b"invalid_model" in body:
        reason = "指定模型不存在或当前供应商无权访问"
    elif b"insufficient_quota" in body:
        reason = "供应商可用额度不足"
    elif b"x-opencode-session" in body or b"session id" in body:
        reason = "请核对 OpenCode 会话标识"
    elif b"privacy" in body or b"region" in body:
        reason = "请核对供应商工作区的隐私和区域设置"
    elif exc.code in (500, 502, 503, 504):
        reason = "上游服务暂时不可用"
        if any(word in body for word in (b"overload", b"capacity", b"busy", "过载".encode(), "繁忙".encode())):
            reason = "上游服务繁忙"
        elif any(word in body for word in (b"no available", b"no channel", b"no provider", "无可用".encode())):
            reason = "网关当前没有可用的模型通道"
        elif b"timeout" in body or b"timed out" in body:
            reason = "网关等待模型响应超时"
        else:
            categories = {
                "请求无效": ("invalid_request", "invalid parameter", "参数"),
                "不兼容字段": ("unexpected", "unsupported parameter", "not allowed", "extra inputs"),
                "模型映射": ("model mapping", "model_not_found", "模型映射"),
                "思考配置": ("thinking", "budget_tokens", "output_config"),
                "流式配置": ("stream",),
                "reasoning_effort": ("reasoning_effort",),
                "max_tokens": ("max_tokens",),
                "messages": ("messages",),
                "系统消息": ("system",),
                "不支持的模型或协议": ("not supported", "unsupported", "不支持"),
                "限流": ("rate limit", "rate_limit", "429", "限流"),
                "鉴权": ("unauthorized", "forbidden", "invalid key", "401", "403", "无权限"),
                "额度": ("quota", "balance", "credit", "余额", "额度"),
                "线路": ("channel", "route", "渠道", "通道", "分组", "线路"),
                "上游": ("upstream", "上游"),
                "内部错误": ("internal", "内部错误"),
            }
            labels = [name for name, markers in categories.items() if any(w.encode() in body for w in markers)]
            if labels:
                reason += "（错误类别提示：" + "、".join(labels) + "）"
    elif exc.code in (400, 422):
        for field_name in ("reasoning_effort", "output_config", "max_tokens", "messages"):
            if field_name.encode() in body:
                reason = f"请核查请求参数 {field_name}"
                break
    return f"模型服务返回 HTTP {exc.code}，{reason}。"


def connection_error(exc, timeout):
    cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(cause, TimeoutError):
        return ModelError(f"模型服务在 {timeout:g} 秒内未返回（超时），状态未推进，可重试。")
    for kind, message in (
        (socket.gaierror, "域名解析失败"),
        (ssl.SSLCertVerificationError, "TLS 证书校验失败"),
        (ssl.SSLError, "TLS 连接异常"),
        (http.client.RemoteDisconnected, "服务端在响应前关闭连接"),
        (http.client.IncompleteRead, "响应传输不完整"),
        (ConnectionResetError, "对端重置连接"),
        (ConnectionRefusedError, "连接被拒绝"),
    ):
        if isinstance(cause, kind):
            return ModelError(f"模型服务连接失败，{message}，状态未推进。")
    return ModelError("模型服务连接失败，请检查网络后重试。")


def read_stream(response, anthropic=False):
    """Collect only visible Chat/Messages text. Incomplete streams cannot commit a decision."""
    chunks = []
    result = {}
    finish = None
    for line in response:
        line = line.strip()
        if not line or line.startswith((b":", b"event:")):
            continue
        if not line.startswith(b"data:"):
            # A compatible gateway can return one ordinary JSON response.
            if not chunks and line.startswith(b"{"):
                return json.loads(line + response.read())
            raise ModelError("模型流格式错误，已暂停。")
        payload = line[5:].strip()
        if payload == b"[DONE]":
            break
        part = json.loads(payload)
        if part.get("error"):
            raise ModelError("模型流返回服务错误，已暂停。")
        if anthropic:
            event = part.get("type")
            if event == "message_start":
                message = part["message"]
                result["model"] = message.get("model")
                result["usage"] = message.get("usage") or {}
            elif event == "content_block_start" and part["content_block"]["type"] == "text":
                chunks.append(part["content_block"].get("text", ""))
            elif event == "content_block_delta" and part["delta"]["type"] == "text_delta":
                chunks.append(part["delta"]["text"])
            elif event == "message_delta":
                finish = part["delta"].get("stop_reason") or finish
                result.setdefault("usage", {}).update(part.get("usage") or {})
            elif event == "message_stop":
                break
            continue
        for key in ("usage", "model"):
            if part.get(key):
                result[key] = part[key]
        for choice in part.get("choices") or []:
            if choice.get("index", 0) != 0:
                continue
            text = (choice.get("delta") or {}).get("content")
            if isinstance(text, str):
                chunks.append(text)
            finish = choice.get("finish_reason") or finish
    if not finish:
        raise ModelError("模型流未返回结束标记，已暂停。")
    if anthropic:
        result.update(content="".join(chunks), stop_reason=finish)
    else:
        result["choices"] = [{"message": {"content": "".join(chunks)}, "finish_reason": finish}]
    return result


class ChatProvider:
    def __init__(self, config: ProviderConfig):
        self.config = config
        self.requests = 0
        self.tokens = 0
        self.elapsed = 0.0
        self.last_call = None
        self.opencode_session = None

    def complete(self, system: str, observation: dict, *, timeout: float | None = None) -> dict:
        options = self.config.generation()
        effective_timeout = self.config.timeout if timeout is None else timeout
        body = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(observation, ensure_ascii=False, separators=(",", ":"))},
            ],
            **options,
            "stream": False,
        }
        anthropic = self.config.protocol == "anthropic"
        url = self.config.base_url
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   "User-Agent": "AI-Werewolf/2.3 (Python; OpenAI-compatible client)"}
        if self.opencode_session:
            headers["x-opencode-session"] = self.opencode_session
        if anthropic:
            url += "/messages" if url.endswith("/v1") else "/v1/messages"
            headers["anthropic-version"] = "2023-06-01"
            if self.config.micu_claude:
                # Micu's documented external Messages header profile: docs.micuapi.ai/external-ua
                headers["User-Agent"] = "claude-cli/2.0.76 (external, cli)"
                auth = ("Authorization", "Bearer " + self.config.api_key)
            else:
                auth = ("x-api-key", self.config.api_key)
            body["system"] = body["messages"].pop(0)["content"]
            if "reasoning_effort" in body:
                body["output_config"] = {"effort": body.pop("reasoning_effort")}
        else:
            url += "/chat/completions"
            auth = ("Authorization", "Bearer " + self.config.api_key)
        if self.config.stream:
            body["stream"] = True
            if not anthropic:
                body["stream_options"] = {"include_usage": True}
            headers["Accept"] = "text/event-stream"
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        request.add_unredirected_header(*auth)
        start = time.monotonic()
        self.requests += 1
        self.last_call = {"parameters": options, "requested_model": self.config.model, "timeout_seconds": effective_timeout,
                          "served_model": None, "usage": {}}
        try:
            if body["stream"]:
                self.last_call["stream"] = True
            if self.config.protocol == "gemini-cli":
                from .gemini_cli import complete
                data = complete(self.config, system, body["messages"][-1]["content"], effective_timeout, self.last_call)
            else:
                with urllib.request.urlopen(request, timeout=effective_timeout) as response:
                    data = read_stream(response, anthropic) if body["stream"] else json.load(response)
            usage = token_usage(data.get("usage"))
            self.tokens += usage.get("total_tokens", 0)
            self.last_call["usage"] = usage
            model = data.get("model")
            if isinstance(model, str) and re.fullmatch(r"[\w./:@ +_-]{1,160}", model) and self.config.api_key not in model:
                self.last_call["served_model"] = model
            if data.get("error"):
                raise ModelError("模型服务拒绝请求，请检查模型权限与参数。")
            if anthropic:
                finish, content = data.get("stop_reason"), data.get("content")
            else:
                choice = data["choices"][0]
                finish = choice.get("finish_reason")
                content = (choice.get("message") or {}).get("content", choice.get("text"))
            if finish in ("length", "max_tokens", "stop", "end_turn", "content_filter", "tool_calls", "refusal"):
                self.last_call["finish_reason"] = finish
            if finish in ("length", "max_tokens"):
                raise ModelError("模型耗尽输出预算，状态未推进。")
            if finish in ("content_filter", "refusal"):
                raise ModelError("模型拒绝回答，状态未推进。")
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content if isinstance(part, dict)
                                  and part.get("type", "text") in ("text", "output_text"))
            if isinstance(content, dict):
                content = json.dumps(content, ensure_ascii=False)
            if not isinstance(content, str) or not content.strip():
                raise ModelError("模型返回内容为空，请检查模型和请求参数。")
            result = parse_object(content)
            serialized = json.dumps(result, ensure_ascii=False)
            serialized.encode("utf-8")  # Reject unpaired surrogates before the atomic save.
            if self.config.api_key and self.config.api_key in serialized:
                raise ModelError("回复含鉴权信息，已拒绝保存。")
            return result
        except urllib.error.HTTPError as exc:
            raise ModelError(http_error_message(exc)) from None
        except (OSError, http.client.HTTPException) as exc:
            raise connection_error(exc, effective_timeout) from None
        except (KeyError, IndexError, ValueError, TypeError, AttributeError, RecursionError):
            raise ModelError("模型服务返回格式异常，请重试当前行动。") from None
        finally:
            if self.last_call.get("request_sent") is False:
                self.requests -= 1
            duration = time.monotonic() - start
            self.elapsed += duration
            self.last_call["seconds"] = round(duration, 2)

    def stats(self) -> dict:
        return {"requests": self.requests, "tokens": self.tokens, "seconds": round(self.elapsed, 2)}
