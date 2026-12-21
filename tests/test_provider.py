import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from werewolf.agents import validate_decision
from werewolf.provider import ChatProvider, ModelError, ProviderConfig, parse_object


class ProviderTests(unittest.TestCase):
    def test_json_fence_and_think_wrapper(self):
        self.assertEqual(parse_object('<think>private</think>```json\n{"target":3}\n```'), {"target":3})
        for invalid in ('[]', 'text', '{broken', '{"x":NaN} trailing'):
            with self.assertRaises(ModelError):
                parse_object(invalid)

    def test_transport_json_usage_and_no_credential_in_repr(self):
        config = ProviderConfig("https://test.invalid/v1", "MiniMax-M3.1-Flash", "test-secret")
        provider = ChatProvider(config)
        response = {"choices":[{"message":{"content":'{"target":3}'}}], "usage":{"total_tokens":45}}
        with patch('urllib.request.urlopen', return_value=io.BytesIO(json.dumps(response).encode())) as mock:
            self.assertEqual(provider.complete("system", {"action":"vote"}), {"target":3})
        body = json.loads(mock.call_args.args[0].data)
        self.assertEqual(body["reasoning_effort"], "max")
        self.assertEqual(body["max_tokens"], 32768)
        self.assertEqual(mock.call_args.kwargs['timeout'], 300)
        self.assertEqual(body["messages"][1]["role"], "user")
        self.assertEqual(provider.stats()["tokens"], 45)
        self.assertNotIn("test-secret", repr(config))
        self.assertEqual(provider.last_call['parameters']['reasoning_effort'], 'max')
        self.assertEqual(provider.last_call['usage']['total_tokens'], 45)

    def test_explicit_client_identity_and_safe_gateway_diagnostics(self):
        for protocol in ("chat", "anthropic"):
            provider = ChatProvider(ProviderConfig("https://test.invalid/v1", "m", "test-secret", protocol=protocol))
            error = urllib.error.HTTPError("https://test.invalid", 403, "", {}, io.BytesIO(b"error code: 1010 test-secret"))
            with patch("urllib.request.urlopen", side_effect=error) as send:
                with self.assertRaisesRegex(ModelError, "403.*1010") as caught:
                    provider.complete("system", {"action": "vote"})
            send.assert_called_once()
            request = send.call_args.args[0]
            self.assertEqual(request.get_header("Accept"), "application/json")
            self.assertTrue(request.get_header("User-agent").startswith("AI-Werewolf/"))
            self.assertNotIn("test-secret", str(caught.exception))

    def test_upstream_error_body_never_exposed(self):
        provider = ChatProvider(ProviderConfig("https://test.invalid", "m", "test-secret"))
        error = urllib.error.HTTPError("https://test.invalid", 429, "upstream-secret", {}, io.BytesIO(b'account-token'))
        with patch('urllib.request.urlopen', side_effect=error):
            with self.assertRaises(ModelError) as caught:
                provider.complete("system", {})
        self.assertIn("429", str(caught.exception))
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(provider.requests, 1)

    def test_gemini_filters_cli_context_and_thoughts(self):
        from werewolf.gemini_cli import read_response, validate_payload
        config = ProviderConfig("https://test.invalid/v1", "gemini-helium", "test-secret",
                                protocol="gemini-cli", reasoning_effort="high", max_tokens=8192)
        body = {"contents": [{"role": "user", "parts": [{"text": "local directory"}, {"text": "game"}]}],
                "systemInstruction": {"parts": [{"text": "rules"}]},
                "generationConfig": {"maxOutputTokens": 8192, "thinkingConfig": {"thinkingLevel": "HIGH"}}}
        with self.assertRaises(ModelError):
            validate_payload(body, "rules", "game", config)
        body["contents"][0]["parts"].pop(0)
        body["generationConfig"]["thinkingConfig"]["includeThoughts"] = False
        payload = validate_payload(body, "rules", "game", config)
        self.assertNotIn("local directory", str(payload))
        self.assertFalse(payload["generationConfig"]["thinkingConfig"]["includeThoughts"])
        with self.assertRaises(ModelError):
            validate_payload(body, "rules", "other", config)
        body["generationConfig"]["thinkingConfig"]["thinkingLevel"] = "LOW"
        with self.assertRaises(ModelError):
            validate_payload(body, "rules", "game", config)
        data = {"candidates": [{"content": {"parts": [{"thought": True, "text": "hidden"}, {"text": "game"}]},
                                "finishReason": "STOP"}],
                "modelVersion": config.model, "usageMetadata": {"promptTokenCount": 4, "totalTokenCount": 9}}
        response = read_response(io.BytesIO(("data: " + json.dumps(data)).encode()))
        self.assertEqual(response["usage"]["completion_tokens"], 5)
        self.assertNotIn("hidden", str(response))

    def test_micu_external_messages_headers(self):
        config = ProviderConfig("https://test.invalid/v1", "claude-opus-5-5", "test-secret",
                                reasoning_effort="high", max_tokens=8192, protocol="anthropic", micu_claude=True)
        provider = ChatProvider(config)
        with patch("urllib.request.urlopen", side_effect=TimeoutError) as send:
            with self.assertRaises(ModelError):
                provider.complete("system", {})
        request = send.call_args.args[0]
        self.assertTrue(request.get_header("User-agent").startswith("claude-cli/"))
        self.assertIn("Authorization", request.unredirected_hdrs)
        self.assertEqual(json.loads(request.data)["output_config"]["effort"], "high")
        self.assertTrue(request.full_url.endswith("/v1/messages"))

    def test_messages_stream_collects_text_and_combines_usage(self):
        config = ProviderConfig("https://test.invalid/v1", "claude-opus-5-5", "test-secret",
                                reasoning_effort="high", max_tokens=8192, stream=True, protocol="anthropic")
        provider = ChatProvider(config)
        events = [
            {"type": "message_start", "message": {"model": config.model, "usage": {"input_tokens": 40}}},
            {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "hidden"}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": '{"target":1}'}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 10}},
            {"type": "message_stop"},
        ]
        data = "".join("event: " + e["type"] + "\ndata: " + json.dumps(e) + "\n\n" for e in events)
        with patch("urllib.request.urlopen", return_value=io.BytesIO(data.encode())) as send:
            self.assertEqual(provider.complete("system", {}), {"target": 1})
        body = json.loads(send.call_args.args[0].data)
        self.assertTrue(body["stream"])
        self.assertNotIn("stream_options", body)
        self.assertEqual(provider.last_call["usage"]["total_tokens"], 50)
        self.assertEqual(provider.last_call["served_model"], config.model)
        self.assertNotIn("hidden", str(provider.last_call))

    def test_chat_stream_ignores_thinking_counts_usage_and_rejects_partial_json(self):
        provider = ChatProvider(ProviderConfig("https://test.invalid", "m", "test-secret",
                                               reasoning_effort="high", max_tokens=8192, stream=True))
        parts = [
            {"model": "m", "choices": [{"delta": {"reasoning_content": "hidden"}}]},
            {"choices": [{"delta": {"content": '{"target":'}}]},
            {"choices": [{"delta": {"content": "3}"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            {"usage": {"prompt_tokens": 30, "completion_tokens": 20}, "choices": []},
        ]
        def stream(n):
            return io.BytesIO(("".join("data: " + json.dumps(p) + "\n\n" for p in parts[:n])
                               + "data: [DONE]\n").encode())

        with patch("urllib.request.urlopen", side_effect=[stream(5), stream(3)]) as send:
            self.assertEqual(provider.complete("system", {}), {"target": 3})
            body = json.loads(send.call_args.args[0].data)
            self.assertTrue(body["stream"] and body["stream_options"]["include_usage"])
            self.assertEqual(body["reasoning_effort"], "high")
            self.assertEqual(provider.last_call["usage"]["total_tokens"], 50)
            self.assertNotIn("hidden", str(provider.last_call))
            with self.assertRaisesRegex(ModelError, "结束标记"):
                provider.complete("system", {})
        self.assertEqual(send.call_count, 2)

    def test_unavailable_channel_never_logs_upstream_details(self):
        provider = ChatProvider(ProviderConfig("https://test.invalid", "m", "test-secret"))
        err = urllib.error.HTTPError("https://test.invalid", 503, "", {}, io.BytesIO(b"no available channel test-secret"))
        with patch("urllib.request.urlopen", side_effect=err) as send:
            with self.assertRaisesRegex(ModelError, "503.*通道") as caught:
                provider.complete("system", {})
        send.assert_called_once()
        self.assertNotIn("test-secret", str(caught.exception))

    def test_connection_reset_and_utf8_body(self):
        provider = ChatProvider(ProviderConfig("https://test.invalid", "m", "test-secret"))
        err = urllib.error.URLError(ConnectionResetError("test-secret"))
        with patch("urllib.request.urlopen", side_effect=err) as send:
            with self.assertRaisesRegex(ModelError, "重置连接") as caught:
                provider.complete("游戏", {"action": "vote"})
        send.assert_called_once()
        self.assertIn("游戏".encode(), send.call_args.args[0].data)
        self.assertNotIn("test-secret", str(caught.exception))

    def test_timeout_reports_effective_seconds_and_preserves_max_parameters(self):
        provider = ChatProvider(ProviderConfig("https://test.invalid/v1", "MiniMax-M3.1-Flash", "test-secret"))
        with patch('urllib.request.urlopen', side_effect=TimeoutError()):
            with self.assertRaises(ModelError) as caught:
                provider.complete("system", {"action":"coach"}, timeout=1800)
        self.assertIn("1800", str(caught.exception))
        self.assertIn("超时", str(caught.exception))
        self.assertEqual(provider.last_call['timeout_seconds'], 1800)
        self.assertEqual(provider.last_call['parameters']['reasoning_effort'], 'max')
        response = {"choices":[{"message":{"content":'{"ok":true}'}}], "usage":{"total_tokens":5}}
        with patch('urllib.request.urlopen', return_value=io.BytesIO(json.dumps(response).encode())) as mock:
            self.assertEqual(provider.complete("system", {}, timeout=1800), {"ok":True})
        self.assertEqual(mock.call_args.kwargs['timeout'], 1800)
        body = json.loads(mock.call_args.args[0].data)
        self.assertEqual(body['reasoning_effort'], 'max')
        self.assertEqual(body['max_tokens'], 32768)
        self.assertEqual(body['temperature'], 0.9)

    def test_empty_and_malformed_response_rejected(self):
        provider = ChatProvider(ProviderConfig("https://test.invalid", "m", "test-secret"))
        for value in ({}, {"choices":[]}, {"choices":[{"message":{"content":None}}]}, {"choices":[{"message":{"content":""}}]}):
            with self.subTest(value=value), patch('urllib.request.urlopen', return_value=io.BytesIO(json.dumps(value).encode())):
                with self.assertRaises(ModelError):
                    provider.complete("system", {})

    def test_validation_rejects_blank_speech_and_filters_beliefs(self):
        obs = {"action":"speak", "alive":[1,2,3], "self":{"id":1}}
        with self.assertRaises(ModelError):
            validate_decision({"speech":""}, obs)
        value = validate_decision({"speech":"证据不足", "suspicions":{"1":100,"2":50,"3":200,"4":80}},obs)
        self.assertEqual(value["suspicions"], {"2":50})

    def test_non_speech_action_accepts_null_speech(self):
        obs = {"action":"vote", "alive":[1,2,3], "self":{"id":1}, "legal_targets":[2,3]}
        value = validate_decision({"speech":None,"target":2}, obs)
        self.assertEqual(value["speech"], "")
        self.assertEqual(value["target"], 2)


if __name__ == "__main__":
    unittest.main()
