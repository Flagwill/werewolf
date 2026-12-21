import io
import json
import os
import signal
import sys
import tempfile
import time
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.arena_report import export
from werewolf.__main__ import main
from werewolf.agents import DemoAgent
from werewolf.arena import ArenaAgent, read_lineup
from werewolf.engine import Game
from werewolf.provider import ModelError
from werewolf.server import Application, restore_game
from werewolf.storage import ArchiveStore, ROOT, arena_step, replay, start_arena


class ArenaTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.path = self.root / "first.json"
        self.lineup = read_lineup()
        self.calls = []
        self.responses = {}
        providers = [{"id": r["provider"], "key": "mock-credential",
                      "chat": f'https://{r["provider"]}.invalid/v1',
                      "anthropic": f'https://{r["provider"]}.invalid/v1'} for r in self.lineup]
        providers.append({"id": "micu-gemini", "key": "mock-credential", "chat": "https://www.micuapi.ai/v1"})
        config = self.root / "local.conf"
        config.write_text(json.dumps({"providers": providers}))
        self.enterContext(patch.dict(os.environ, WEREWOLF_MAGPIE_CONFIG=str(config)))
        self.enterContext(patch("urllib.request.urlopen", side_effect=self.respond))

    def respond(self, request, timeout):
        body = json.loads(request.data)
        obs = json.loads(body["messages"][-1]["content"])
        self.calls.append((request.full_url, body, obs))
        override = self.responses.get(len(self.calls))
        if isinstance(override, BaseException):
            raise override
        if callable(override):
            override = override()
        decision = DemoAgent().decide(obs | {"seed": 42})
        if obs["action"] == "vote" and not obs["runoff"] and obs["day"] == 1:
            decision["target"] = {2: 3, 3: 2, 4: 2, 5: 3, 6: 4}[obs["self"]["id"]]
        content = override if override is not None else '<think>hidden</think>\n```JSON\n' + json.dumps(decision) + '\n```'
        if "system" in body:
            value = {"content": [{"type": "thinking", "thinking": "hidden"}, {"type": "text", "text": content}],
                     "usage": {"input_tokens": 6, "cache_read_input_tokens": 4, "output_tokens": 5}}
        else:
            value = {"choices": [{"message": {"content": content, "reasoning_content": "hidden"}}],
                     "usage": {"prompt_tokens": 10, "completion_tokens": 5, "ignored": "mock-credential"}}
        value["model"] = body["model"] + "-served"
        return io.BytesIO(json.dumps(value).encode())

    def cli(self, *args):
        with patch.object(sys, "argv", ["werewolf", "play", *map(str, args)]), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            main()

    def read(self):
        return json.loads(self.path.read_text())

    def test_routing_protocol_and_blindness(self):
        agent = ArenaAgent(self.lineup)
        game = Game(agent)
        for row in self.lineup:
            actor = row["seat"]
            obs = game.observation(actor)
            obs["action"] = "speak"
            agent.decide(obs)
            url, body, sent = self.calls[-1]
            self.assertNotIn("seed", sent)
            self.assertEqual(body["model"], row["model"])
            self.assertEqual(body["max_tokens"], 8192)
            self.assertIn(row["provider"] + ".invalid", url)
            for other in self.lineup:
                self.assertNotIn(other["label"], json.dumps(body["messages"]))
            if actor in (2, 4):
                self.assertTrue(url.endswith("/v1/messages"))
                self.assertEqual(body["output_config"], {"effort": "high"})
                self.assertNotIn("reasoning_effort", body)
            else:
                self.assertEqual(body["reasoning_effort"], "high")
                self.assertTrue(url.endswith("/v1/chat/completions"))
            self.assertEqual(agent.call_metadata()["usage"]["total_tokens"], 15)
        with self.assertRaises(ValueError):
            ArenaAgent(self.lineup[:-1])
        with self.assertRaises(ValueError):
            ArenaAgent([self.lineup[0] | {"key": "invalid"}, *self.lineup[1:]])

    def test_vote_format_and_safe_diagnostics_never_guess_a_vote(self):
        game = Game(ArenaAgent(self.lineup))
        obs = game.observation(2) | {"action": "vote", "phase": "vote", "legal_targets": [1, 3, 4, 5]}
        for index, (result, error) in enumerate([({}, "缺少"), ({"target": "3"}, "整数"),
                                                  ({"target": 2}, "合法候选")], 1):
            self.responses[index] = json.dumps(result)
            with self.assertRaisesRegex(ModelError, error):
                game.agent.decide(obs)
            self.assertEqual(len(self.calls), index)
            self.assertIn("2号的秘密投票", self.calls[-1][1]["system"])
            self.assertIn("[1, 3, 4, 5]", self.calls[-1][1]["system"])
        self.responses[4] = '{"target":3}'
        self.assertEqual(game.agent.decide(obs)["target"], 3)

    def test_report_keeps_independently_reported_total(self):
        game = Game(ArenaAgent(self.lineup))
        start_arena(game, self.path)
        arena_step(game, self.path)
        saved = self.read()
        step = saved["snapshot"]["audits"][0]
        step["generation"]["usage"]["total_tokens"] = 27
        self.path.write_text(json.dumps(saved))
        _, brief, data = export(self.path, self.root)
        report = json.loads(data.read_text())
        self.assertEqual(report["totals"]["total_tokens"], 27)
        self.assertEqual(report["usage_differences"], [{"seat": step["actor"], "calls": 1, "difference": 12}])
        self.assertIn("+12 tokens", brief.read_text())

    def test_opencode_session_stable_across_resume_and_isolated(self):
        game = Game(ArenaAgent(self.lineup))
        def header(g, seat):
            obs = g.observation(seat)
            obs["action"] = "speak"
            g.agent.decide(obs)
            req = urllib.request.urlopen.call_args.args[0]
            session = req.get_header("X-opencode-session")
            if session:
                self.assertNotIn(session.encode(), req.data)
            return session

        session = header(game, 6)
        self.assertTrue(session)
        self.assertIsNone(header(game, 1))
        self.assertEqual(header(restore_game(game.export("god")), 6), session)
        self.assertNotEqual(header(Game(ArenaAgent(self.lineup)), 6), session)

    def test_cli_failure_resume_never_reissues_committed_requests_and_report(self):
        self.responses[7] = "invalid"
        with self.assertRaises(SystemExit):
            self.cli("--lineup", ROOT / "lineup.json", "--output", self.path)
        partial = self.read()
        self.assertEqual(partial["decisions"], 6)
        self.assertEqual(partial["stats"]["requests"], 7)
        self.assertEqual(partial["stats"]["tokens"], 105)
        self.assertEqual(partial["next_actor"], self.calls[6][2]["self"]["id"])
        self.assertNotIn("seats", replay(partial).view()["stats"])
        self.assertNotIn("checkpoint", replay(partial).view())
        text, brief, summary = export(self.path, self.root)
        self.assertIn("下一步", text.read_text())
        self.assertIn("步骤 7 中断", text.read_text())
        self.assertEqual(len(self.calls), 7)
        self.assertEqual(self.read(), partial)
        self.cli("--resume", self.path)
        final = self.read()
        self.assertEqual(self.calls[6], self.calls[7])
        self.assertTrue(final["winner"])
        self.assertEqual(final["id"], partial["id"])
        committed = final["snapshot"]["audits"]
        self.assertEqual(committed[:6], partial["snapshot"]["audits"])
        self.assertEqual([a["observation"] for a in committed], [c[2] for c in self.calls[:6] + self.calls[7:]])
        self.assertEqual(len(self.calls), len(committed) + 1)
        self.assertEqual(final["stats"]["requests"], len(self.calls))
        self.assertEqual(final["stats"]["tokens"], 15 * len(self.calls))
        self.assertEqual(replay(final).state, final["snapshot"])
        self.assertEqual(replay(final, 6).view("god")["stats"]["requests"], 6)
        for audit in committed:
            obs = audit["observation"]
            history = {e["id"]: e for e in obs["history"]}
            for stance in obs["interaction"]["public_stances"]:
                self.assertNotIn("speech", stance)
                self.assertEqual(history[stance["event_id"]]["actor"], stance["actor"])
            row = self.lineup[audit["actor"] - 1]
            gen = audit["generation"]
            self.assertEqual(gen["served_model"], row["model"] + "-served")
            self.assertEqual(gen["label"], row["label"])
            self.assertEqual(gen["parameters"]["reasoning_effort"], "high")
        with patch("werewolf.provider.ProviderConfig.magpie", side_effect=AssertionError):
            export(self.path, self.root)
        md, report = text.read_text(), json.loads(summary.read_text())
        self.assertIn("PK 辩护", md)
        self.assertIn("秘密投票（复投）", md)
        self.assertEqual(len(report["players"]), 6)
        self.assertEqual(len(report["highlights"]), 3)
        self.assertEqual(report["totals"]["requests"], len(self.calls))
        self.assertEqual([line.split()[1] for line in md.splitlines() if line.startswith("### #")],
                         [f'#{e["id"]}' for e in final["snapshot"]["events"]])
        for event in final["snapshot"]["events"]:
            self.assertIn(event["text"], md)
        for item in report["highlights"]:
            self.assertIn(item["os"], brief.read_text())
            self.assertIn(item["speech"], brief.read_text())
        for file in (text, summary, brief, self.path):
            self.assertNotIn("mock-credential", file.read_text())
            self.assertNotIn("hidden", file.read_text())
        self.assertEqual(len(self.calls), len(committed) + 1)

    def test_inflight_crash_and_ctrl_c(self):
        self.responses[2] = SystemExit(9)
        with self.assertRaises(SystemExit):
            self.cli("--provider", "arena", "--output", self.path)
        self.assertEqual(self.read()["stats"]["unconfirmed"], 1)
        self.responses[3] = lambda: signal.raise_signal(signal.SIGINT)
        self.cli("--resume", self.path)
        self.assertEqual(self.calls[1], self.calls[2])
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.read()["decisions"], 2)
        self.assertIn("Ctrl+C", self.read()["checkpoint"]["pause_reason"])
        self.assertEqual(restore_game(self.read()).agent.stats()["requests"], 3)
        self.assertEqual(self.read()["stats"]["requests"], 3)

    def test_errors_do_not_advance_and_keep_usage(self):
        game = Game(ArenaAgent(self.lineup))
        start_arena(game, self.path)
        with self.assertRaises(ValueError):
            start_arena(game, self.path)
        failures = [TimeoutError(), urllib.error.HTTPError("invalid", 403, "hidden", {}, None),
                    "", '{"target":99}', KeyboardInterrupt()]
        for index, error in enumerate(failures, 1):
            self.responses[index] = error
            with self.assertRaises(ModelError):
                arena_step(game, self.path)
            saved = self.read()
            self.assertEqual(len(self.calls), index)
            self.assertEqual(saved["decisions"], 0)
            self.assertEqual(saved["next_actor"], game.action()[0])
            self.assertEqual(saved["stats"]["requests"], index)
            self.assertNotIn("hidden", self.path.read_text())
            game = restore_game(saved)
        self.assertEqual(saved["stats"]["total_tokens"], 30)
        self.assertEqual(saved["stats"]["incomplete_usage"], 3)

    def test_web_restart_continues_cli_file_and_rejects_stale_writer(self):
        self.responses[2] = TimeoutError()
        with self.assertRaises(SystemExit):
            self.cli("--provider", "arena", "--output", self.path)
        stale = restore_game(self.read())
        store = ArchiveStore(self.root, self.root / "empty")
        for i in (3, 4):
            session = Application(store).resume(self.read()["id"])
            if i == 3:
                self.assertIn("超时", session.error)
                self.responses[3] = "broken"
            session.command("run" if i == 3 else "step")
            for _ in range(300):
                if not session.busy:
                    break
                time.sleep(.01)
            self.assertFalse(session.busy)
            self.assertEqual(len(self.calls), i)
            self.assertEqual(self.read()["stats"]["requests"], i)
        self.assertEqual(self.read()["decisions"], 2)
        self.assertEqual(self.calls[1], self.calls[2])
        self.assertEqual(self.calls[2], self.calls[3])
        with self.assertRaises(ModelError):
            arena_step(stale, self.path)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(len(store.files()), 1)

    def test_explicit_provider_change_preserves_failed_binding_and_history(self):
        self.responses[2] = urllib.error.HTTPError("test", 503, "", {}, None)
        with self.assertRaises(SystemExit):
            self.cli("--provider", "arena", "--output", self.path)
        old = self.read()
        actor = old["next_actor"]
        self.responses[4] = TimeoutError()
        with self.assertRaises(SystemExit):
            self.cli("--resume", self.path, "--change-provider", f"{actor}=micu-claude")
        new = self.read()
        self.assertEqual(old["snapshot"]["audits"], new["snapshot"]["audits"][:1])
        self.assertEqual(old["snapshot"]["interruptions"], new["snapshot"]["interruptions"][:1])
        self.assertEqual(self.calls[1][2], self.calls[2][2])
        self.assertEqual(self.calls[1][1]["model"], self.calls[2][1]["model"])
        self.assertIn("micu-claude.invalid", self.calls[2][0])
        self.assertEqual(new["snapshot"]["initial_lineup"], old["lineup"])
        self.assertEqual(replay(new, 1).state["lineup"], old["lineup"])
        self.assertEqual(restore_game(new).state, new["snapshot"])
        self.assertEqual(new["stats"]["requests"], 4)
        self.assertIn("手动变更线路", export(self.path, self.root)[0].read_text())

    def test_protocol_change_only_after_failure_keeps_model_and_history(self):
        self.responses[1] = self.responses[2] = '{"target":6}'
        legacy = self.root / "initial.conf"
        self.lineup[3].pop("protocol")
        legacy.write_text(json.dumps(self.lineup))
        self.responses[7] = TimeoutError()
        self.responses[8] = TimeoutError()
        self.responses[10] = TimeoutError()
        with self.assertRaises(SystemExit):
            self.cli("--lineup", legacy, "--seed", "3203387305", "--output", self.path)
        with self.assertRaises(SystemExit):
            self.cli("--resume", self.path, "--change-provider", "4=micu-gemini")
        prior = self.read()
        with self.assertRaises(SystemExit):
            self.cli("--resume", self.path, "--change-protocol", "anthropic")
        current = self.read()
        self.assertEqual(len(self.calls), 10)
        self.assertTrue(self.calls[8][0].endswith("/v1/messages"))
        self.assertEqual(self.calls[8][1]["output_config"]["effort"], "high")
        self.assertEqual(self.calls[8][1]["model"], self.calls[6][1]["model"])
        self.assertEqual(self.calls[8][2], self.calls[6][2])
        self.assertEqual(current["snapshot"]["audits"][:6], prior["snapshot"]["audits"])
        self.assertEqual(restore_game(current).state, current["snapshot"])
        self.assertEqual(len(current["snapshot"]["provider_changes"]), 2)

    def test_failed_legacy_gemini_transport_switches_to_google_without_repeating_steps(self):
        legacy = self.root / "legacy.json"
        self.lineup[4]["provider"] = "micu-gemini"
        legacy.write_text(json.dumps(self.lineup))
        self.responses[1] = self.responses[2] = '{"target":6}'
        with patch("werewolf.gemini_cli.complete", side_effect=ModelError("HTTP 403")) as old_cli:
            with self.assertRaises(SystemExit):
                self.cli("--lineup", legacy, "--seed", 3203387305, "--output", self.path)
            old = self.read()
            self.assertEqual(old["decisions"], 7)
            self.responses[8] = lambda: signal.raise_signal(signal.SIGINT)
            self.cli("--resume", self.path, "--change-provider", "5=google")
            old_cli.assert_called_once()
        saved = self.read()
        self.assertEqual(saved["snapshot"]["audits"][:7], old["snapshot"]["audits"])
        self.assertEqual(saved["snapshot"]["interruptions"], old["snapshot"]["interruptions"])
        self.assertEqual(saved["stats"]["seats"]["5"]["requests"], 2)
        self.assertEqual(len(self.calls), 8)
        url, body, obs = self.calls[-1]
        self.assertEqual(url, "https://google.invalid/v1/chat/completions")
        self.assertEqual((body["model"], body["reasoning_effort"], body["max_tokens"]), ("gemini-helium", "high", 8192))
        self.assertEqual(obs["self"]["id"], 5)
        self.assertEqual(restore_game(saved).state, saved["snapshot"])
        self.assertEqual(replay(saved, 7).state["lineup"], old["lineup"])
        self.assertIn("gemini-cli → chat", export(self.path, self.root)[0].read_text())

    def test_web_manual_pause_during_request_and_cli_resume(self):
        store = ArchiveStore(self.root, self.root / "empty")
        session = Application(store).create({"provider": "arena"})
        self.responses[1] = lambda: session.command("pause")
        session.command("run")
        for _ in range(300):
            if not session.busy:
                break
            time.sleep(.01)
        self.assertFalse(session.busy)
        self.assertEqual(len(self.calls), 1)
        self.path = session.path
        self.assertIn("网页", self.read()["checkpoint"]["pause_reason"])
        self.responses[2] = TimeoutError()
        with self.assertRaises(SystemExit):
            self.cli("--resume", self.path)
        self.assertNotEqual(self.calls[0], self.calls[1])
        self.assertEqual(self.read()["decisions"], 1)
        self.assertIsNone(self.read()["checkpoint"]["pause_reason"])

    def test_samples_replay_with_original_lineup_or_without_for_legacy(self):
        for path in (ROOT / "examples").glob("*.json"):
            archive = json.loads(path.read_text())
            self.assertEqual(replay(archive).state, archive["snapshot"])
            start = replay(archive, 0).view()
            if archive["provider"] == "arena":
                self.assertEqual(start["lineup"], archive["snapshot"].get("initial_lineup", archive["lineup"]))
                self.assertEqual(replay(archive).view("god")["stats"], archive["stats"])
            else:
                self.assertNotIn("lineup", start)
        self.assertFalse(self.calls)
