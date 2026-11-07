import copy
import json
import random
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from werewolf.agents import DemoAgent, system_prompt
from werewolf.engine import Game
from werewolf.learning import (Experiment, MemoryAgent, ROLES, apply_learning, balanced_seeds,
                               digest, game_metrics, learning_packet, memory_context, new_profiles)
from werewolf.provider import ModelError
from werewolf.review import Reviewer
from werewolf.storage import replay, ArchiveStore
from werewolf.server import Application, handler_for


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / "experiment"

    def tearDown(self):
        self.temp.cleanup()

    def test_balanced_random_roles_and_disjoint_schedules(self):
        seeds = balanced_seeds(7, 12)
        self.assertEqual(seeds, balanced_seeds(7, 12))
        self.assertEqual(len(set(seeds)), 12)
        self.assertFalse(set(seeds) & set(balanced_seeds(8, 6, seeds)))
        for block in (seeds[:6], seeds[6:]):
            games = [Game(DemoAgent(), s) for s in block]
            for actor in range(1, 7):
                roles = [g.player(actor)["role"] for g in games]
                self.assertEqual(sorted(roles), sorted(ROLES))

    def test_memory_is_personal_role_scoped_and_public_exports_are_filtered(self):
        profiles = new_profiles(7)
        for p in profiles:
            p["method"] = "hybrid"
            p["episodes"] = [{"role": role, "marker": f'ONLY-{p["actor"]}-{role}'} for role in set(ROLES)]
        game = Game(MemoryAgent(DemoAgent(), profiles), 42)
        actor, _ = game.action()
        obs = game.observation(actor)
        context = obs["private"]["long_term_memory"]
        self.assertEqual(context["actor"], actor)
        self.assertEqual(len(context["episodes"]), 1)
        self.assertEqual(context["episodes"][0]["role"], game.player(actor)["role"])
        self.assertIn("旧局", system_prompt(obs))
        obs["private"]["long_term_memory"]["episodes"].clear()
        self.assertEqual(len(game.observation(actor)["private"]["long_term_memory"]["episodes"]), 1)
        game.step()
        self.assertNotIn("ONLY-", json.dumps(game.export("public")))
        self.assertIn("ONLY-", json.dumps(game.export("god")))

    def test_full_pipeline_freezes_evaluation_and_preserves_replay(self):
        experiment = Experiment.create(self.directory, train=6, evaluate=6, seed=9)
        result = experiment.run(progress=lambda *a, **kw: None)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["completed"], {"before": 6, "train": 6, "after": 6})
        self.assertEqual(len(result["pairs"]), 6)
        self.assertTrue(all(p["learned_games"] == 6 for p in result["players"]))
        self.assertEqual(sorted(p["rules"] for p in result["players"]), [0, 0, 6, 6, 6, 6])
        frozen = json.loads((self.directory / "frozen.json").read_text())
        self.assertEqual(experiment.profiles(), frozen)
        for stage in ("before", "after"):
            for p in result["players"]:
                self.assertEqual({k: v["n"] for k, v in p[stage]["roles"].items()}, {"wolf": 2, "seer": 1, "villager": 3})
        before = json.loads((self.directory / "games/before-001.json").read_text())
        after = json.loads((self.directory / "games/after-001.json").read_text())
        self.assertEqual(before["seed"], after["seed"])
        self.assertTrue(all(a["observation"]["private"]["long_term_memory"]["trained_games"] == 0 for a in before["snapshot"]["audits"]))
        self.assertTrue(all(a["observation"]["private"]["long_term_memory"]["trained_games"] == 6 for a in after["snapshot"]["audits"]))
        self.assertEqual(replay(after).state, after["snapshot"])
        with patch("werewolf.server.make_agent", side_effect=AssertionError("completed run called API")):
            self.assertEqual(Experiment(self.directory).run()["status"], "completed")

    def test_failure_resume_never_regenerates_completed_reflections(self):
        experiment = Experiment.create(self.directory, train=1, evaluate=1)
        original = Reviewer.complete
        calls = []
        def fail_second(reviewer, packet, coach=False):
            calls.append(packet["self"]["id"])
            if len(calls) == 2:
                raise ModelError("temporary failure")
            return original(reviewer, packet, coach)
        with patch.object(Reviewer, "complete", fail_second):
            with self.assertRaises(ModelError):
                experiment.run(progress=lambda *a, **kw: None)
            checkpoint = Experiment(self.directory)
            self.assertEqual(checkpoint.data["status"], "error")
            result = checkpoint.run(progress=lambda *a, **kw: None)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(calls.count(calls[0]), 1)
        self.assertEqual(calls.count(calls[1]), 2)
        self.assertTrue(all(p["learned_games"] == 1 for p in result["players"]))

    def test_game_failure_retains_action_and_original_context(self):
        experiment = Experiment.create(self.directory, train=1, evaluate=1)
        original = DemoAgent.decide
        calls = []
        def fail_second(agent, obs):
            calls.append(obs)
            if len(calls) == 2:
                raise ModelError("action failure")
            return original(agent, obs)
        with patch.object(DemoAgent, "decide", fail_second):
            with self.assertRaises(ModelError):
                experiment.run(progress=lambda *a, **kw: None)
        saved = json.loads((self.directory / "games/before-001.json").read_text())
        self.assertEqual(saved["decisions"], 1)
        original_id = saved["id"]
        result = Experiment(self.directory).run(progress=lambda *a, **kw: None)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["games"][0]["game_id"], original_id)

    def test_learning_has_only_own_actions_and_legal_events_and_is_idempotent(self):
        game = Game(DemoAgent(), 42)
        with self.assertRaises(ValueError):
            learning_packet(game.export("god"), 1)
        while not game.state["winner"]:
            game.step()
        archive = game.export("god")
        for p in new_profiles(7):
            actor = p["actor"]
            packet = learning_packet(archive, actor)
            self.assertNotIn("players", packet)
            self.assertTrue(all(d["actor"] == actor for d in packet["decisions"]))
            forbidden = {e["id"] for e in game.state["events"] if e["audience"] is not None and actor not in e["audience"]}
            self.assertFalse(forbidden & {e["id"] for e in packet["events"]})
            answer = Reviewer("demo").complete(packet)
            updated = apply_learning(p, archive, answer)
            self.assertEqual(apply_learning(updated, archive, answer), updated)
            self.assertEqual(p["learned_games"], [])
            if p["method"] != "episodic":
                answer["key_moment"]["event_ids"] = [99999]
                with self.assertRaises(ModelError):
                    apply_learning(p, archive, answer)

    def test_pause_and_same_experiment_model_change_rejected(self):
        experiment = Experiment.create(self.directory, train=1, evaluate=1)
        pause = threading.Event()
        pause.set()
        self.assertEqual(experiment.run(pause)["status"], "paused")
        experiment.data["model"] = "different-model"
        experiment.save()
        with self.assertRaisesRegex(ValueError, "模型已变化"):
            experiment.run(progress=lambda *a, **kw: None)

    def test_parallel_evaluation_failure_preserves_peer_and_resumes(self):
        experiment = Experiment.create(self.directory, train=1, evaluate=2, eval_workers=2)
        bad_seed = experiment.data["plan"][0]["seed"]
        original = DemoAgent.decide
        failed = False
        def fail_once(agent, obs):
            nonlocal failed
            if obs["seed"] == bad_seed and not failed:
                failed = True
                raise ModelError("one game failed")
            return original(agent, obs)
        with patch.object(DemoAgent, "decide", fail_once):
            with self.assertRaises(ModelError):
                experiment.run(progress=lambda *a, **kw: None)
        self.assertEqual(Experiment(self.directory).data["status"], "error")
        result = Experiment(self.directory).run(progress=lambda *a, **kw: None)
        self.assertEqual(result["completed"], {"before": 2, "train": 1, "after": 2})

    def test_run_lock_prevents_duplicate_work(self):
        import fcntl
        experiment = Experiment.create(self.directory, train=1, evaluate=1)
        with (self.directory / ".run.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch("werewolf.server.make_agent", side_effect=AssertionError("duplicate model creation")):
                with self.assertRaisesRegex(ValueError, "已有运行进程"):
                    experiment.run()

    def test_mutated_context_blocks_resume_instead_of_using_new_memory(self):
        experiment = Experiment.create(self.directory, train=1, evaluate=1)
        with patch.object(DemoAgent, "decide", side_effect=ModelError("pause here")):
            with self.assertRaises(ModelError):
                experiment.run(progress=lambda *a, **kw: None)
        path = self.directory / "contexts/before-001.json"
        value = json.loads(path.read_text())
        value[0]["personality"] = "changed"
        path.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, "记忆快照不匹配"):
            Experiment(self.directory).run(progress=lambda *a, **kw: None)

    def test_metric_counts_good_votes_and_role_outcome(self):
        game = Game(DemoAgent(), 42)
        while not game.state["winner"]:
            game.step()
        rows = game_metrics(game.export("god"))
        for p, row in zip(game.state["players"], rows):
            if p["role"] == "wolf":
                self.assertEqual(row["good_votes"], 0)
                self.assertEqual(row["brier_count"], 0)
            self.assertLessEqual(row["correct_votes"], row["good_votes"])

    def test_real_adapter_preserves_max_and_failure_usage(self):
        from werewolf.agents import LLMAgent
        from werewolf.provider import ProviderConfig
        class FakeProvider:
            config = ProviderConfig("https://invalid.test", "MiniMax-M3.1-Flash", "fake")
            last_call = {"parameters": config.generation()}
            def complete(self, system, obs):
                self_test.assertIn("long_term_memory", obs["private"])
                self_test.assertEqual(obs["private"]["long_term_memory"]["actor"], obs["self"]["id"])
                return DemoAgent().decide(obs)
            def stats(self):
                return {"requests": 1, "tokens": 123, "seconds": 1}
        self_test = self
        agent = MemoryAgent(LLMAgent(FakeProvider()), new_profiles(7))
        game = Game(agent, 42)
        game.step()
        self.assertEqual(game.state["audits"][0]["generation"]["parameters"]["reasoning_effort"], "max")
        self.assertEqual(agent.stats()["tokens"], 123)

    def test_http_experiment_create_cache_export_and_replay(self):
        store = ArchiveStore(Path(self.temp.name), Path(self.temp.name) / "empty")
        app = Application(store)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(app))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        def request(path, data=None):
            req = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=10) as response:
                return json.load(response)
        try:
            created = request("/api/experiments", {"provider": "demo", "train": 1, "evaluate": 1})
            worker = app.experiments.jobs[created["id"]][0]
            worker.join(10)
            summary = request(f'/api/experiments/{created["id"]}')
            self.assertEqual(summary["status"], "completed")
            self.assertEqual(request("/api/experiments")[0]["id"], created["id"])
            memories = request(f'/api/experiments/{created["id"]}/memories')
            self.assertTrue(all(len(p["learned_games"]) == 1 for p in memories))
            self.assertEqual(len(request("/api/archives")), 3)
            gid = summary["games"][0]["game_id"]
            view = request(f'/api/archives/{gid}?cursor=0')
            self.assertFalse(any("role" in p for p in view["players"]))
            with urllib.request.urlopen(base + "/lab") as response:
                self.assertIn("个人记忆柜", response.read().decode())
            with self.assertRaises(urllib.error.HTTPError) as caught:
                request("/api/experiments/missing")
            self.assertEqual(caught.exception.code, 404)
            with self.assertRaises(urllib.error.HTTPError):
                request("/api/experiments", {"train": 0})
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
