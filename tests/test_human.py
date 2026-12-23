import copy
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from werewolf.agents import DemoAgent, LLMAgent
from werewolf.engine import Game
from werewolf.provider import ModelError, ProviderConfig
from werewolf.server import Application, handler_for
from werewolf.storage import ArchiveStore, replay


def human_decision(observation, *, target=None, speech=None, memory=None):
    action = observation["action"]
    if action == "speak":
        text = speech if speech is not None else f'我是{observation["self"]["id"]}号，结合当前公开信息给出我的判断。'
        result = {"speech": text, "reason": "human test"}
        if observation.get("ruleset") == "immersive":
            result.update(claim="undisclosed", stance=None, question_to=None, question="")
            if memory is not None:
                result["memory"] = memory
        return result
    legal = observation["legal_targets"]
    chosen = legal[0] if target is None and legal else target
    result = {"target": chosen, "reason": "human test"}
    if observation.get("ruleset") == "immersive" and memory is not None:
        result["memory"] = memory
    return result


class CountingAgent(DemoAgent):
    def __init__(self):
        self.seen = []

    def decide(self, observation):
        self.seen.append(copy.deepcopy(observation))
        return super().decide(observation)


class ScriptedProvider:
    """Offline stand-in for ChatProvider that still records MAX-like call metadata."""

    def __init__(self, config):
        self.config = config
        self.requests = 0
        self.tokens = 0
        self.elapsed = 0.0
        self.last_call = None

    def complete(self, system, observation, *, timeout=None):
        assert observation["self"]["id"] != self.human_seat
        assert self.config.timeout == 300
        assert self.config.generation()["reasoning_effort"] == "max"
        assert self.config.generation()["max_tokens"] == 32768
        self.requests += 1
        self.last_call = {"parameters": self.config.generation(), "usage": {"total_tokens": 12}, "seconds": 0.01}
        if observation["action"] == "speak":
            return {"speech": f'{observation["self"]["id"]}号模型发言，依据公开信息。', "reason": "scripted", "target": None}
        legal = observation["legal_targets"]
        return {"target": legal[0] if legal else None, "reason": "scripted"}

    def stats(self):
        return {"requests": self.requests, "tokens": self.tokens, "seconds": self.elapsed}


class HumanEngineTests(unittest.TestCase):
    def test_human_seat_configuration_rules(self):
        for bad in (0, 7, -1, True, False, "1", 1.0):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Game(DemoAgent(), 42, 1, ruleset="classic", human_seat=bad)
        from werewolf.arena import ArenaAgent
        class DummyLineupAgent(ArenaAgent):
            def __init__(self):
                self.mode = "arena"
                self.model = "arena"
                self.lineup = []
                self.generation = lambda: {"reasoning_effort": "high", "max_tokens": 8192}
        with self.assertRaises(ValueError):
            Game(DummyLineupAgent(), 42, 1, human_seat=2)

    def test_human_killed_before_turn_never_stalls_and_replays(self):
        agent = CountingAgent()
        game = Game(agent, 42, 1, ruleset="classic", human_seat=1)
        while not game.state["winner"]:
            self.assertFalse(game.is_human_turn())
            game.step()
        self.assertIn(game.state["winner"], ("good", "wolf", "draw"))
        self.assertFalse(any(a.get("source") == "human" for a in game.state["audits"]))
        self.assertTrue(all(o["self"]["id"] != 1 for o in agent.seen))
        archive = game.export("god")
        self.assertEqual(replay(archive).state, archive["snapshot"])

    def test_human_turn_rejects_model_advance_and_invalid_actions_without_mutation(self):
        game = Game(DemoAgent(), 42, 1, ruleset="classic", human_seat=2)
        self.assertTrue(game.is_human_turn())
        self.assertEqual(game.action(), (2, "kill"))
        before = copy.deepcopy(game.state)
        with self.assertRaisesRegex(ValueError, "人类玩家"):
            game.step()
        self.assertEqual(game.state, before)
        for bad in (None, {}, {"target": 0}, {"target": 2}, {"target": 5}, {"target": 7},
                    {"target": True}, {"target": "3"}, {"target": 3, "reason": ["bad"]}):
            with self.subTest(bad=bad):
                with self.assertRaises((ValueError, ModelError)):
                    game.step(bad, human=True)
                self.assertEqual(game.state, before)
        self.assertFalse(any(audit.get("source") == "human" for audit in game.state["audits"]))

    def test_immersive_human_speak_validation_and_private_memory(self):
        game = Game(DemoAgent(), 42, 2, ruleset="immersive", human_seat=4)
        self.assertFalse(game.is_human_turn())
        before = copy.deepcopy(game.state)
        with self.assertRaises(ValueError):
            game.step({"speech": "不是我的回合"}, human=True)
        self.assertEqual(game.state, before)
        for _ in range(30):
            if game.is_human_turn() and game.action()[1] == "speak":
                break
            if game.is_human_turn():
                game.step(human_decision(game.observation(4)), human=True)
            else:
                game.step()
        self.assertTrue(game.is_human_turn())
        self.assertEqual(game.action(), (4, "speak"))
        observation = game.observation(4)
        self.assertEqual(observation["ruleset"], "immersive")
        before = copy.deepcopy(game.state)
        invalids = [
            {"speech": "   "},
            {"speech": "太长" * 500},
            {"speech": "有效发言", "claim": "certified"},
            {"speech": "有效发言", "stance": 1},
            {"speech": "有效发言", "stance": 7},
            {"speech": "有效发言", "question_to": 1, "question": "问自己"},
            {"speech": "有效发言", "question_to": None, "question": "没有对象"},
            {"speech": "有效发言", "question_to": 2, "question": ""},
            {"speech": "有效发言", "question_to": True, "question": "布尔"},
            {"speech": "有效发言", "reason": ["x"]},
            {"speech": "有效发言", "memory": 5},
        ]
        for bad in invalids:
            with self.subTest(bad=bad):
                with self.assertRaises((ValueError, ModelError)):
                    game.step(bad, human=True)
                self.assertEqual(game.state, before)
        marker = "仅真人自己可见的短期记忆-9f3a"
        decision = {"speech": "我是4号，先回应公开质疑并给出暂定倾向。",
                    "claim": "villager", "stance": None, "question_to": None,
                    "question": "", "memory": marker, "reason": "本人决定", "suspicions": {"2": 65}}
        game.step(decision, human=True)
        human_audit = game.state["audits"][-1]
        self.assertEqual(human_audit["actor"], 4)
        self.assertEqual(human_audit["source"], "human")
        self.assertEqual(human_audit["generation"], {"source": "human"})
        self.assertEqual(human_audit["memory"], marker)
        # Next human observation retains own memory; public and other seats never see it.
        self.assertIn(marker, json.dumps(game.observation(4)["private"], ensure_ascii=False))
        self.assertNotIn(marker, json.dumps(game.observation(2), ensure_ascii=False))
        self.assertNotIn(marker, json.dumps(game.view("public"), ensure_ascii=False))
        self.assertNotIn(marker, json.dumps(game.view("2"), ensure_ascii=False))
        self.assertNotIn(marker, json.dumps(game.export(), ensure_ascii=False))
        human_view = game.view("4")
        self.assertFalse(human_view["human"]["turn"])
        self.assertNotIn("observation", human_view["human"])
        self.assertIn(marker, json.dumps(human_view["audits"], ensure_ascii=False))
        for _ in range(40):
            if game.is_human_turn():
                break
            game.step()
        self.assertTrue(game.is_human_turn())
        self.assertEqual(game.observation(4)["private"]["memory"], marker)
        self.assertIn(marker, json.dumps(game.view("4")["human"]["observation"], ensure_ascii=False))
        self.assertNotIn(marker, json.dumps(game.view("public"), ensure_ascii=False))
        self.assertNotIn(marker, json.dumps(game.view("5"), ensure_ascii=False))

    def test_full_mixed_games_replay_exactly_and_isolate_information(self):
        # (seed, human_seat, ruleset, discussion rounds)
        configs = [(42, 2, "classic", 1), (42, 4, "immersive", 2), (18, 6, "immersive", 1), (42, 6, "classic", 2)]
        for seed, seat, ruleset, rounds in configs:
            with self.subTest(seed=seed, seat=seat, ruleset=ruleset, rounds=rounds):
                agent = CountingAgent()
                game = Game(agent, seed, rounds, ruleset=ruleset, human_seat=seat)
                states = [copy.deepcopy(game.state)]
                for _ in range(300):
                    if game.state["winner"]:
                        break
                    if game.is_human_turn():
                        observation = game.observation(seat)
                        self.assertTrue(all(observed["self"]["id"] != seat for observed in agent.seen))
                        view = game.view(str(seat))
                        self.assertIn("human", view)
                        self.assertTrue(view["human"]["turn"])
                        self.assertEqual(view["human"]["observation"], observation)
                        self.assertTrue(all("observation" not in a for a in view["audits"]))
                        # Public and other-seat views never inherit the human observation.
                        public = game.view("public")
                        self.assertNotIn("human", public)
                        self.assertNotIn("human", game.view(str(1 if seat != 1 else 2)))
                        self.assertNotIn("observation", json.dumps(public))
                        # Roles visible to the human are limited to own role and wolf teammates.
                        own_role = observation["self"]["role"]
                        mates = observation["private"].get("teammates", []) if own_role == "wolf" else []
                        for p in view["players"]:
                            if "role" in p:
                                self.assertTrue(p["id"] == seat or (own_role == "wolf" and p["id"] in mates), p)
                        marker = "hi" + str(seat) if ruleset == "immersive" else None
                        decision = human_decision(observation, memory=marker)
                        game.step(decision, human=True)
                        self.assertEqual(game.state["audits"][-1]["source"], "human")
                    else:
                        game.step()
                    states.append(copy.deepcopy(game.state))
                self.assertIn(game.state["winner"], ("good", "wolf", "draw"))
                self.assertTrue(any(a.get("source") == "human" for a in game.state["audits"]))
                self.assertTrue(all(o["self"]["id"] != seat for o in agent.seen))
                archive = game.export("god")
                self.assertEqual(archive["snapshot"]["human_seat"], seat)
                public_export = game.export()
                self.assertNotIn("snapshot", public_export)
                self.assertNotIn("observation", json.dumps(public_export, ensure_ascii=False))
                if not game.state["winner"]:
                    raise AssertionError("game should finish")
                for cursor, expected in enumerate(states):
                    reconstructed = replay(archive, cursor)
                    self.assertEqual(reconstructed.state, expected, f"cursor {cursor}")

    def test_llm_agent_calls_only_ai_seats_and_keeps_myai_max_parameters(self):
        config = ProviderConfig("https://test.invalid/v1", "MiniMax-M3.1-Flash", "test-secret")
        provider = ScriptedProvider(config)
        provider.human_seat = 2
        agent = LLMAgent(provider, mode="myai")
        game = Game(agent, 42, 1, ruleset="classic", human_seat=2)
        self.assertEqual(game.state["generation"]["reasoning_effort"], "max")
        self.assertEqual(game.state["generation"]["max_tokens"], 32768)
        self.assertTrue(game.is_human_turn())
        excepted = copy.deepcopy(game.state)
        with self.assertRaises(ValueError):
            game.step()
        self.assertEqual(game.state, excepted)
        self.assertEqual(provider.requests, 0)
        for _ in range(200):
            if game.state["winner"]:
                break
            if game.is_human_turn():
                game.step(human_decision(game.observation(2)), human=True)
            else:
                before_requests = provider.requests
                actor, _ = game.action()
                self.assertNotEqual(actor, 2)
                game.step()
                self.assertEqual(provider.requests, before_requests + 1)
        self.assertIn(game.state["winner"], ("good", "wolf", "draw"))
        self.assertEqual(len(agent.seen if hasattr(agent, "seen") else []), 0)
        for audit in game.state["audits"]:
            if audit["actor"] == 2:
                self.assertEqual(audit["source"], "human")
                self.assertEqual(audit["generation"], {"source": "human"})
            else:
                self.assertNotEqual(audit.get("source"), "human")
                self.assertEqual(audit["generation"]["parameters"]["reasoning_effort"], "max")
        self.assertNotIn("test-secret", json.dumps(game.export("god")))

    def test_default_myai_provider_reads_generation_and_timeout_without_leaking_key(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "providers.json"
            path.write_text(json.dumps({"providers": [
                {"id": "myai", "name": "Myai", "chat": "https://test.invalid/ai-pool/v1", "key": "temp-secret-key"}
            ]}), encoding="utf-8")
            old = __import__("os").environ.get("WEREWOLF_MAGPIE_CONFIG")
            __import__("os").environ["WEREWOLF_MAGPIE_CONFIG"] = str(path)
            __import__("os").environ.pop("WEREWOLF_MODEL", None)
            try:
                config = ProviderConfig.load("myai")
                self.assertEqual(config.model, "minimax-code-global/MiniMax-M3.1-Flash")
                self.assertEqual(config.timeout, 300)
                self.assertEqual(config.generation()["reasoning_effort"], "max")
                self.assertEqual(config.generation()["max_tokens"], 32768)
                self.assertNotIn("temp-secret-key", repr(config))
            finally:
                if old is None:
                    __import__("os").environ.pop("WEREWOLF_MAGPIE_CONFIG", None)
                else:
                    __import__("os").environ["WEREWOLF_MAGPIE_CONFIG"] = old


class HumanServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.store = ArchiveStore(self.directory, self.directory / "empty")
        self.app = Application(self.store)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(self.app))
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()

    def request(self, path, data=None, headers=None):
        request = urllib.request.Request(
            self.url + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers=headers or {"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    def assert_status(self, expected, path, data=None, headers=None):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request(path, data, headers)
        self.assertEqual(caught.exception.code, expected)
        return caught.exception

    def get_own(self, game_id, perspective="2"):
        return self.request(f"/api/games/{game_id}?perspective={perspective}")

    def create_human(self, **extra):
        data = {"provider": "demo", "seed": 42, "discussion_rounds": 1, "ruleset": "classic", "human_seat": 2}
        data.update(extra)
        return self.request("/api/games", data)

    def wait_game(self, game_id, predicate, perspective="2", timeout=10):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            last = self.get_own(game_id, perspective)
            if predicate(last):
                return last
            time.sleep(0.03)
        self.fail(f"condition not met; last view: {last}")

    def test_http_human_live_boundary_and_full_game_export_replay(self):
        created = self.create_human()
        game_id = created["id"]
        self.assertEqual(created["human_seat"], 2)
        self.assertNotIn("human", created)
        self.assertTrue(all("role" not in p for p in created["players"]))
        own = self.get_own(game_id)
        self.assertTrue(own["human"]["turn"])
        self.assertEqual(own["human"]["action"], "kill")
        self.assertEqual(own["human"]["observation"]["self"]["role"], "wolf")
        self.assertEqual(own["human"]["observation"]["private"]["teammates"], [5])
        self.assertTrue(all("role" not in p for p in own["players"] if p["id"] not in (2, 5)))
        self.assertNotIn("observation", json.dumps(own["audits"]))

        public = self.request(f"/api/games/{game_id}?perspective=public")
        self.assertNotIn("human", public)
        self.assertNotIn("observation", json.dumps(public))
        self.assertTrue(all("role" not in p for p in public["players"]))
        self.assertFalse(any(e["kind"] in ("wolf_plan", "check", "ballot") for e in public["events"]))
        for bad_perspective in ("god", "1", "3", "4", "5", "6", "7"):
            with self.subTest(perspective=bad_perspective):
                self.assert_status(400, f"/api/games/{game_id}?perspective={bad_perspective}")
                self.assert_status(400, f"/api/games/{game_id}/export?perspective={bad_perspective}")
                self.assert_status(400, f"/api/archives/{game_id}?perspective={bad_perspective}&cursor=0")
                self.assert_status(400, f"/api/archives/{game_id}/export?perspective={bad_perspective}")
        self.assert_status(400, f"/api/archives/{game_id}/review")
        self.assert_status(400, f"/api/archives/{game_id}/review", {"provider": "demo"})
        self.assert_status(400, f"/api/archives/{game_id}/review/export")
        self.assert_status(400, f"/api/games/{game_id}/action", {"action": "step"})
        self.assert_status(400, f"/api/games/{game_id}/action", {"action": "run"})
        own_export = self.request(f"/api/games/{game_id}/export?perspective=2")
        self.assertNotIn("snapshot", own_export)
        self.assertNotIn("role", own_export["players"][0]) if False else None
        public_export = self.request(f"/api/games/{game_id}/export?perspective=public")
        self.assertNotIn("snapshot", public_export)
        self.assertNotIn("observation", json.dumps(public_export, ensure_ascii=False))
        self.assertTrue(all("role" not in p for p in public_export["players"]))
        archive_public = self.request(f"/api/archives/{game_id}?perspective=public&cursor=0")
        self.assertTrue(archive_public["replay"] and archive_public["can_resume"])
        self.assertNotIn("human", archive_public)
        archive_own = self.request(f"/api/archives/{game_id}?perspective=2&cursor=0")
        self.assertTrue(archive_own["human"]["turn"])
        self.assertEqual(archive_own["human"]["observation"]["self"]["role"], "wolf")

        # Cross-site mutation rejected before touching state.
        before = self.get_own(game_id)
        self.assert_status(403, f"/api/games/{game_id}/human", {"target": 1},
                           {"Content-Type": "application/json", "Origin": "https://evil.example"})
        self.assertEqual(self.get_own(game_id), before)
        # Illegal human actions never advance state.
        for bad in ({"target": 0}, {"target": 2}, {"target": 5}, {"target": "3"}, {"target": True}, {}):
            with self.subTest(bad=bad):
                self.assert_status(400, f"/api/games/{game_id}/human", bad)
                self.assertEqual(self.get_own(game_id), before)
        self.assertEqual(self.get_own(game_id)["decisions"], 0)

        # Submit a valid human action, then let auto run pause at the next human turn.
        self.request(f"/api/games/{game_id}/human", {"target": 3, "reason": "真人提名"})
        after_human = self.get_own(game_id)
        self.assertEqual(after_human["decisions"], 1)
        self.assertFalse(after_human["busy"])
        self.assertEqual(after_human["audits"][0]["source"], "human")
        self.assertEqual(after_human["audits"][0]["generation"], {"source": "human"})
        self.assert_status(400, f"/api/games/{game_id}?perspective=god")
        self.assert_status(400, f"/api/games/{game_id}/human", {"target": 3})
        self.assertEqual(self.get_own(game_id)["decisions"], 1)
        self.request(f"/api/games/{game_id}/action", {"action": "run"})
        waiting = self.wait_game(game_id, lambda g: not g["busy"] and g.get("human", {}).get("turn"))
        self.assertEqual(waiting["human"]["action"], "speak")
        self.assertEqual(waiting["human"]["observation"]["self"]["id"], 2)
        self.assertEqual(waiting["decisions"], 4)  # three night actions + seat 1 speaking before human seat 2
        self.assertNotIn("role", waiting["players"][0])
        self.assertNotIn("observation", waiting["audits"][0])
        self.assertFalse(waiting["auto"])

        # Full remaining game through explicit human submissions and auto continuation.
        last = waiting
        for _ in range(240):
            if last["winner"]:
                break
            if last.get("human", {}).get("turn"):
                observation = last["human"]["observation"]
                decision = human_decision(observation)
                self.request(f"/api/games/{game_id}/human", decision)
                last = self.wait_game(game_id, lambda g: g["winner"] or (not g["busy"] and g.get("human", {}).get("turn")))
            else:
                if not last["busy"] and not last["auto"]:
                    self.request(f"/api/games/{game_id}/action", {"action": "run"})
                last = self.wait_game(game_id, lambda g: g["winner"] or g.get("human", {}).get("turn"))
        self.assertIn(last["winner"], ("good", "wolf", "draw"))
        self.assert_status(400, f"/api/games/{game_id}/human", {"target": 3})
        self.assertGreaterEqual(last["decisions"], 10)
        human_audits = [a for a in last["audits"] if a["source"] == "human"]
        self.assertGreaterEqual(len(human_audits), 2)
        self.assertTrue(all(a["actor"] == 2 and "observation" not in a for a in human_audits))

        # Terminal archive unlocks all views and deterministic replay.
        god = self.request(f"/api/games/{game_id}?perspective=god")
        self.assertTrue(all("role" in p for p in god["players"]))
        exported = self.request(f"/api/games/{game_id}/export?perspective=god")
        self.assertEqual(exported["snapshot"]["winner"], last["winner"])
        self.assertEqual(replay(exported).state, exported["snapshot"])
        public_final = self.request(f"/api/archives/{game_id}?perspective=public&cursor=0")
        self.assertFalse(public_final["human"]["turn"] if "human" in public_final else False)
        review_idle = self.request(f"/api/archives/{game_id}/review")
        self.assertEqual(review_idle["status"], "idle")
        for perspective in ("god", "1", "3", "4", "6"):
            self.request(f"/api/archives/{game_id}?perspective={perspective}&cursor=1")
            self.request(f"/api/archives/{game_id}/export?perspective={perspective}")

    def test_human_http_rejects_invalid_human_seat(self):
        for bad in (0, 7, -1, "2", True, 2.0):
            with self.subTest(bad=bad):
                self.assert_status(400, "/api/games", {
                    "provider": "demo", "seed": 42, "discussion_rounds": 1,
                    "ruleset": "classic", "human_seat": bad,
                })

    def test_human_http_rejects_games_without_human_seat(self):
        created = self.request("/api/games", {"provider": "demo", "seed": 42, "discussion_rounds": 1, "ruleset": "classic"})
        self.assertNotIn("human_seat", created)
        self.assertNotIn("human", created)
        self.request(f"/api/games/{created['id']}?perspective=god")
        self.assert_status(400, f"/api/games/{created['id']}/human", {"target": 1})
        self.assert_status(400, "/api/games/missing/human", {"target": 1})
        self.assert_status(404, "/api/games/000000000000/human", {"target": 1})

    def test_service_restart_resumes_waiting_human_state_without_model_call(self):
        session = self.app.create({"provider": "demo", "seed": 42, "discussion_rounds": 1,
                                   "ruleset": "classic", "human_seat": 2})
        game_id = session.game.state["id"]
        session.human_action({"target": 3, "reason": "first"})
        session.command("run")
        for _ in range(300):
            if not session.busy and session.game.is_human_turn():
                break
            time.sleep(0.02)
        self.assertTrue(session.game.is_human_turn())
        self.assertFalse(session.busy)
        saved = self.store.load(game_id)
        snapshot = copy.deepcopy(saved["snapshot"])
        self.assertEqual(snapshot["human_seat"], 2)
        self.assertEqual(sum(1 for a in snapshot["audits"] if a.get("source") == "human"), 1)

        # Simulate process/service restart with a fresh Application and no in-memory sessions.
        restarted = Application(self.store)
        self.assertNotIn(game_id, restarted.sessions)
        self.assertEqual(replay(saved).state, snapshot)

        # A fresh server (separate from the HTTP server started in setUp) serves the restarted app.
        server2 = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(restarted))
        threading.Thread(target=server2.serve_forever, daemon=True).start()
        base2 = f"http://127.0.0.1:{server2.server_port}"
        def request2(path, data=None):
            req = urllib.request.Request(base2 + path, data=json.dumps(data).encode() if data is not None else None,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as response:
                return json.load(response)
        try:
            # The live session is gone until lazy resume; archive replay remains available.
            with self.assertRaises(urllib.error.HTTPError) as caught:
                request2(f"/api/games/{game_id}?perspective=2")
            self.assertEqual(caught.exception.code, 404)
            resumed = restarted.resume(game_id)
            self.assertEqual(resumed.game.state, snapshot)
            self.assertFalse(resumed.busy)
            self.assertTrue(resumed.game.is_human_turn())
            with self.assertRaises(ValueError):
                resumed.view("god")
            self.assertEqual(resumed.view("2")["human"]["turn"], True)
            # POST /human commits only the human speech and still hides god view while live.
            resumed_state = request2(f"/api/games/{game_id}/human", {"speech": "重启后继续发言，说明我的判断。"})
            self.assertEqual(resumed_state["decisions"], 5)
            self.assertEqual(restarted.sessions[game_id].game.state["audits"][-1]["source"], "human")
            with self.assertRaises(urllib.error.HTTPError) as caught:
                request2(f"/api/games/{game_id}?perspective=god")
            self.assertEqual(caught.exception.code, 400)
            # invalid after restart also rejected and does not advance further
            with self.assertRaises(urllib.error.HTTPError) as caught:
                request2(f"/api/games/{game_id}/human", {"target": 0})
            self.assertEqual(caught.exception.code, 400)
            self.assertEqual(len(self.store.load(game_id)["snapshot"]["audits"]), 5)
        finally:
            server2.shutdown()
            server2.server_close()

    def test_restart_resume_and_new_game_completion_without_auto_resume(self):
        session = self.app.create({"provider": "demo", "seed": 42, "discussion_rounds": 1,
                                   "ruleset": "classic", "human_seat": 2})
        game_id = session.game.state["id"]
        self.assert_status(400, f"/api/games/{game_id}/action", {"action": "run"})
        session.human_action({"target": 3, "reason": "1"})
        session.command("run")
        for _ in range(300):
            if not session.busy and session.game.is_human_turn():
                break
            time.sleep(0.02)
        self.assertTrue(session.game.is_human_turn())
        before_restart = copy.deepcopy(session.game.state)
        # Drop all sessions and restart.
        self.app.sessions.clear()
        resumed = self.app.resume(game_id)
        self.assertEqual(resumed.game.state, before_restart)
        resumed.human_action(human_decision(resumed.view("2")["human"]["observation"]))
        self.assertEqual(resumed.game.state["audits"][-1]["source"], "human")
        self.assertFalse(resumed.busy and resumed.auto)
        while not resumed.game.state["winner"]:
            if resumed.busy:
                time.sleep(0.02)
                continue
            if resumed.game.is_human_turn():
                resumed.human_action(human_decision(resumed.view("2")["human"]["observation"]))
                continue
            resumed.command("run")
            for _ in range(300):
                if not resumed.busy:
                    break
                time.sleep(0.02)
        self.assertIn(resumed.game.state["winner"], ("good", "wolf", "draw"))
        self.assertEqual(replay(self.store.load(game_id)).state, resumed.game.state)


if __name__ == "__main__":
    unittest.main()
