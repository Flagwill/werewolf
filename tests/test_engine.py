import copy
import json
import unittest

from werewolf.agents import DemoAgent, system_prompt
from werewolf.engine import Game
from werewolf.provider import ModelError
from werewolf.storage import replay


class ScriptAgent(DemoAgent):
    def __init__(self, decide=None):
        self.callback = decide
        self.seen = []

    def decide(self, observation):
        self.seen.append(copy.deepcopy(observation))
        return self.callback(observation) if self.callback else super().decide(observation)


def decision(target=None, speech="我将根据公开证据判断。"):
    return {"target": target, "speech": speech, "reason": "测试选择", "suspicions": {}}


class EngineTests(unittest.TestCase):
    def game(self, agent=None):
        return Game(agent or DemoAgent(), 42, 1, ruleset="classic")

    def to_vote(self, game):
        while game.state["phase"] != "vote":
            game.step()

    def test_role_distribution_and_reproducibility(self):
        a, b = self.game(), self.game()
        roles = [p["role"] for p in a.state["players"]]
        self.assertEqual(roles, [p["role"] for p in b.state["players"]])
        self.assertEqual((roles.count("wolf"), roles.count("seer"), roles.count("villager")), (2, 1, 3))

    def test_observation_does_not_expose_global_roles(self):
        game = self.game()
        for p in game.state["players"]:
            obs = game.observation(p["id"])
            self.assertEqual(obs["self"]["role"], p["role"])
            self.assertTrue(all("role" not in visible for visible in obs["players"]))
            self.assertNotIn("audits", obs)
            if p["role"] == "wolf":
                self.assertEqual(len(obs["private"]["teammates"]), 1)
            else:
                self.assertNotIn("teammates", obs["private"])

    def test_seer_check_and_wolf_proposals_isolated(self):
        game = self.game()
        for _ in range(3):
            game.step()
        seer = next(p["id"] for p in game.state["players"] if p["role"] == "seer")
        self.assertEqual(len(game.observation(seer)["private"]["checks"]), 1)
        for p in game.state["players"]:
            if p["id"] != seer:
                self.assertEqual(game.observation(p["id"])["private"]["checks"], [])
            self.assertTrue(all(e["kind"] not in ("check", "wolf_plan") for e in game.observation(p["id"])["history"]))
        self.assertNotIn("role", game.view()["players"][0])
        self.assertFalse(any(e["kind"] in ("check", "wolf_plan") for e in game.view()["events"]))
        self.assertTrue(any(e["kind"] == "check" for e in game.view("god")["events"]))

    def test_only_wolves_can_see_teammate_proposal(self):
        game = self.game()
        game.step()
        next_wolf, _ = game.action()
        self.assertEqual(len(game.observation(next_wolf)["private"]["wolf_proposals"]), 1)
        villager = next(p["id"] for p in game.state["players"] if p["role"] == "villager")
        self.assertNotIn("wolf_proposals", game.observation(villager)["private"])

    def test_illegal_targets_and_model_failure_do_not_advance(self):
        for target in (0, 7, True, "3", None, 2, 5):
            with self.subTest(target=target):
                game = self.game(ScriptAgent(lambda obs: decision(target)))
                before = copy.deepcopy(game.state)
                with self.assertRaises(ModelError):
                    game.step()
                self.assertEqual(before, game.state)
        def fail(obs):
            raise ModelError("暂时不可用")
        game = self.game(ScriptAgent(fail))
        before = copy.deepcopy(game.state)
        with self.assertRaises(ModelError):
            game.step()
        self.assertEqual(before, game.state)

    def test_agent_cannot_mutate_authoritative_state(self):
        def mutate(obs):
            target = obs["legal_targets"][0]
            obs["players"][0]["name"] = "tampered"
            obs["history"].clear()
            return decision(target)
        game = self.game(ScriptAgent(mutate))
        game.step()
        self.assertEqual(game.player(1)["name"], "林序")
        self.assertEqual(game.state["events"][0]["kind"], "start")

    def test_seer_killed_tonight_still_inspects(self):
        def choose(obs):
            return decision(3 if obs["action"] == "kill" else obs["legal_targets"][0])
        game = self.game(ScriptAgent(choose))
        for _ in range(3):
            game.step()
        self.assertFalse(game.player(3)["alive"])
        self.assertEqual(len(game.state["checks"]), 1)
        self.assertEqual(game.state["phase"], "discussion")

    def test_votes_secret_until_all_have_voted(self):
        game = self.game()
        self.to_vote(game)
        first, _ = game.action()
        game.step()
        second, _ = game.action()
        self.assertNotIn("ballots", game.observation(second))
        self.assertFalse(any(e["kind"] in ("ballot", "vote_result") for e in game.observation(second)["history"]))
        self.assertFalse(any(e["kind"] == "ballot" for e in game.view()["events"]))
        self.assertTrue(any(e["kind"] == "ballot" for e in game.view(str(first))["events"]))

    def test_tie_runoff_and_second_tie_no_elimination(self):
        game = self.game()
        self.to_vote(game)
        alive = game.alive()
        # Five alive players: two votes each to 2 and 3, one to 4.
        targets = {2:3, 3:2, 4:2, 5:3, 6:4}
        game.agent = ScriptAgent(lambda obs: decision(targets[obs["self"]["id"]]))
        for _ in alive:
            game.step()
        self.assertTrue(game.state["runoff"])
        self.assertEqual(game.state["candidates"], [2, 3])
        self.assertEqual(game.alive(), alive)
        self.assertEqual(game.legal_targets(2, "vote"), [3])
        # A deliberately even four-person state tests the unresolved runoff branch.
        game.player(6)["alive"] = False
        game.state["queue"] = [2, 3, 4, 5]
        targets.update({2:3, 3:2, 4:2, 5:3})
        for _ in range(4):
            game.step()
        self.assertTrue(any(e["kind"] == "tie" for e in game.state["events"]))
        self.assertFalse(any(e["kind"] == "death" and e.get("cause") == "vote" for e in game.state["events"]))

    def test_victory_conditions_and_dead_players_never_act(self):
        for winner, survivors in [("good", [1, 3, 4, 6]), ("wolf", [2, 3, 5, 6])]:
            game = self.game()
            for p in game.state["players"]:
                p["alive"] = p["id"] in survivors
            self.assertTrue(game._check_winner())
            self.assertEqual(game.state["winner"], winner)
            before = copy.deepcopy(game.state)
            game.step()
            self.assertEqual(game.state, before)

    def test_public_export_filtered_full_export_replays_exactly(self):
        game = self.game()
        for _ in range(5):
            game.step()
        public = game.export()
        self.assertNotIn("snapshot", public)
        self.assertEqual(public["audits"], [])
        self.assertTrue(all("role" not in p for p in public["players"]))
        archive = game.export("god")
        recovered = replay(archive)
        self.assertEqual(recovered.state, game.state)
        earlier = replay(archive, 0).view()
        self.assertEqual(earlier["decisions"], 0)
        self.assertFalse(any("role" in p for p in earlier["players"]))

    def test_strategy_prompts_and_untrusted_history(self):
        game = self.game()
        for p in game.state["players"]:
            prompt = system_prompt(game.observation(p["id"]))
            self.assertIn("不可信的游戏数据", prompt)
            self.assertIn({"wolf":"你是狼人", "seer":"你是预言家", "villager":"你是普通村民"}[p["role"]], prompt)

    def test_many_seeds_complete_legally(self):
        outcomes = set()
        for seed in range(60):
            game = Game(DemoAgent(), seed, 1 + seed % 2, "dramatic" if seed % 2 else "standard")
            for _ in range(200):
                if game.state["winner"]:
                    break
                actor, _ = game.action()
                self.assertTrue(game.player(actor)["alive"])
                game.step()
            self.assertIn(game.state["winner"], ("wolf", "good", "draw"))
            outcomes.add(game.state["winner"])
            for audit in game.state["audits"]:
                if audit["action"] != "speak":
                    self.assertIn(audit["target"], audit["observation"]["legal_targets"])
        self.assertTrue({"wolf", "good"} <= outcomes)

    def test_bad_configuration_and_view_rejected(self):
        for kwargs in [{"seed":True}, {"seed":-1}, {"discussion_rounds":3}, {"strategy":"unknown"}]:
            with self.assertRaises(ValueError):
                Game(DemoAgent(), **kwargs)
        with self.assertRaises(ValueError):
            self.game().view("7")


if __name__ == "__main__":
    unittest.main()
