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

    def test_upstream_error_body_never_exposed(self):
        provider = ChatProvider(ProviderConfig("https://test.invalid", "m", "test-secret"))
        error = urllib.error.HTTPError("https://test.invalid", 429, "upstream-secret", {}, io.BytesIO(b'account-token'))
        with patch('urllib.request.urlopen', side_effect=error):
            with self.assertRaises(ModelError) as caught:
                provider.complete("system", {})
        self.assertIn("429", str(caught.exception))
        self.assertNotIn("secret", str(caught.exception))
        self.assertEqual(provider.requests, 1)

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
