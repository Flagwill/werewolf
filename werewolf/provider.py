"""OpenAI-compatible transport; credentials are read at runtime, never exported."""

from __future__ import annotations

import json
import os
import re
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

    def generation(self) -> dict:
        parameters = {"temperature": 0.9, "max_tokens": self.max_tokens}
        if "minimax-m3" in self.model.lower():
            parameters["reasoning_effort"] = "max"
        return parameters

    @classmethod
    def load(cls, source: str = "myai") -> "ProviderConfig":
        if source == "myai":
            path = Path(os.environ.get("WEREWOLF_MAGPIE_CONFIG", str(Path.home() / ".config/magpie/providers.json")))
            try:
                providers = json.loads(path.read_text(encoding="utf-8"))["providers"]
                provider = next(p for p in providers if p.get("id", "").lower() == "myai" or p.get("name", "").lower() == "myai")
                base_url, key = provider["chat"], provider["key"]
            except (OSError, ValueError, KeyError, StopIteration, TypeError):
                raise ModelError("无法读取 Magpie Myai 配置；请在本机配置供应商，或选择离线演示。") from None
            return cls(base_url.rstrip("/"), os.environ.get("WEREWOLF_MODEL", DEFAULT_MODEL), key)
        base_url = os.environ.get("WEREWOLF_BASE_URL", "http://localhost:11434/v1").rstrip("/")
        return cls(base_url, os.environ.get("WEREWOLF_MODEL", "qwen3:8b"), os.environ.get("WEREWOLF_API_KEY", "ollama"))


def parse_object(content: str) -> dict:
    """Accept JSON or a single Markdown JSON fence, never execute model text."""
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*", "", content)
        content = re.sub(r"\s*```$", "", content)
    try:
        value = json.loads(content)
    except (ValueError, TypeError):
        raise ModelError("模型未返回合法 JSON，可重试当前行动。") from None
    if not isinstance(value, dict):
        raise ModelError("模型 JSON 必须是对象。")
    return value


class ChatProvider:
    def __init__(self, config: ProviderConfig):
        self.config = config
        self.requests = 0
        self.tokens = 0
        self.elapsed = 0.0
        self.last_call = None

    def complete(self, system: str, observation: dict, *, timeout: float | None = None) -> dict:
        options = self.config.generation()
        effective_timeout = self.config.timeout if timeout is None else timeout
        body = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(observation, ensure_ascii=False)},
            ],
            **options,
            "stream": False,
        }
        request = urllib.request.Request(
            self.config.base_url + "/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.config.api_key},
            method="POST",
        )
        start = time.monotonic()
        self.requests += 1
        self.last_call = {"parameters": options, "requested_model": self.config.model, "timeout_seconds": effective_timeout}
        try:
            with urllib.request.urlopen(request, timeout=effective_timeout) as response:
                data = json.load(response)
            self.tokens += int(data.get("usage", {}).get("total_tokens", 0))
            self.last_call.update(served_model=data.get("model"), usage=data.get("usage", {}), finish_reason=data["choices"][0].get("finish_reason"))
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                if self.last_call["finish_reason"] == "length":
                    raise ModelError("模型耗尽输出预算，未完成回答；强度仍为 MAX，状态未推进，可重试。")
                raise ModelError("模型返回内容为空，请重试当前行动。")
            return parse_object(content)
        except urllib.error.HTTPError as exc:
            # Do not log upstream bodies: they may contain gateway/account details.
            raise ModelError(f"模型服务返回 HTTP {exc.code}，请检查配额/配置后重试。") from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise ModelError(f"模型服务在 {effective_timeout:g} 秒内未返回（超时），状态未推进，可重试。") from None
            raise ModelError("模型服务连接失败，请检查网络后重试。") from None
        except TimeoutError:
            raise ModelError(f"模型服务在 {effective_timeout:g} 秒内未返回（超时），状态未推进，可重试。") from None
        except OSError:
            raise ModelError("模型服务连接失败，请检查网络后重试。") from None
        except (KeyError, IndexError, ValueError, TypeError):
            raise ModelError("模型服务返回格式异常，请重试当前行动。") from None
        finally:
            duration = time.monotonic() - start
            self.elapsed += duration
            self.last_call["seconds"] = round(duration, 2)

    def stats(self) -> dict:
        return {"requests": self.requests, "tokens": self.tokens, "seconds": round(self.elapsed, 2)}
