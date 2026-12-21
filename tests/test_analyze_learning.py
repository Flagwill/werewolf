import copy
import json
import tempfile
import unittest
from pathlib import Path

import scripts.analyze_learning as analyze

ROOT = Path(__file__).resolve().parent.parent


def make_memory(profile, role):
    return {
        "actor": profile["actor"],
        "method": profile["method"],
        "current_role": role,
        "trained_games": len(profile.get("learned_games", [])),
        "episodes": [e for e in profile.get("episodes", []) if e.get("role") == role],
        "rules": [r for r in profile.get("rules", []) if r.get("role") == role],
        "warning": "仅为本人旧局经验；旧身份不适用于本局，策略是假设，优先使用当前证据。",
    }


def make_players():
    names = {1: "甲", 2: "乙", 3: "丙", 4: "丁", 5: "戊", 6: "己"}
    methods = {1: "reflection", 2: "hybrid", 3: "episodic", 4: "reflection", 5: "episodic", 6: "hybrid"}
    return [{"actor": i, "name": names[i], "personality": "测试玩家", "method": methods[i],
             "learned_games": [], "rules": [], "episodes": []} for i in range(1, 7)]


def make_snapshot_players():
    names = {1: "甲", 2: "乙", 3: "丙", 4: "丁", 5: "戊", 6: "己"}
    roles = {1: "wolf", 2: "wolf", 3: "seer", 4: "villager", 5: "villager", 6: "villager"}
    return [{"id": i, "name": names[i], "role": roles[i]} for i in range(1, 7)]


def game_fixture(game_id, stage, index, profiles, with_memory):
    players = make_snapshot_players()
    role_by_id = {p["id"]: p["role"] for p in players}
    profile_by_id = {p["actor"]: p for p in profiles}
    if stage == "before":
        events = [
            {"id": 1, "day": 1, "phase": "day", "kind": "phase", "actor": None,
             "text": "第 1 天白天", "audience": None},
            {"id": 2, "day": 1, "phase": "day", "kind": "speech", "actor": 1,
             "text": "我是预言家，3号是狼人。", "audience": None, "claim": "seer", "stance": 3},
            {"id": 3, "day": 1, "phase": "day", "kind": "speech", "actor": 3,
             "text": "我才是预言家，1号是狼人。", "audience": None, "claim": "seer", "stance": 1},
            {"id": 4, "day": 1, "phase": "day", "kind": "ballot", "actor": 4,
             "text": "投 3 号", "audience": None, "target": 3},
            {"id": 5, "day": 1, "phase": "day", "kind": "ballot", "actor": 5,
             "text": "投 3 号", "audience": None, "target": 3},
            {"id": 6, "day": 1, "phase": "day", "kind": "ballot", "actor": 6,
             "text": "投 3 号", "audience": None, "target": 3},
            {"id": 7, "day": 1, "phase": "day", "kind": "vote_result", "actor": None,
             "text": "3号出局", "audience": None, "counts": {"3": 3, "1": 2},
             "ballots": [{"actor": 4, "target": 3}, {"actor": 5, "target": 3},
                         {"actor": 6, "target": 3}, {"actor": 1, "target": 3},
                         {"actor": 2, "target": 1}]},
            {"id": 8, "day": 1, "phase": "day", "kind": "death", "actor": None,
             "text": "3号被放逐", "audience": None, "target": 3, "cause": "vote"},
            {"id": 9, "day": 1, "phase": "day", "kind": "finish", "actor": None,
             "text": "狼人胜利", "audience": None},
        ]
        audits_spec = [
            (1, 1, "speak", 3, {"1": 0, "3": 80}),
            (2, 3, "speak", 1, {"1": 90, "4": 10}),
            (3, 4, "vote", 3, {"1": 40, "3": 60}),
            (4, 5, "vote", 3, {"1": 70, "3": 30}),
            (5, 6, "vote", 3, {"1": 20, "3": 80}),
        ]
        winner = "wolf"
    else:
        events = [
            {"id": 1, "day": 1, "phase": "day", "kind": "phase", "actor": None,
             "text": "第 1 天白天", "audience": None},
            {"id": 2, "day": 1, "phase": "day", "kind": "speech", "actor": 1,
             "text": "我是预言家，2号是狼人。", "audience": None, "claim": "seer", "stance": 2},
            {"id": 3, "day": 1, "phase": "day", "kind": "speech", "actor": 3,
             "text": "我才是预言家，1号是狼人。", "audience": None, "claim": "seer", "stance": 1},
            {"id": 4, "day": 1, "phase": "day", "kind": "speech", "actor": 4,
             "text": "相信 3 号，投 1 号。", "audience": None, "claim": "undisclosed", "stance": 1},
            {"id": 5, "day": 1, "phase": "day", "kind": "ballot", "actor": 4,
             "text": "投 1 号", "audience": None, "target": 1},
            {"id": 6, "day": 1, "phase": "day", "kind": "ballot", "actor": 5,
             "text": "投 1 号", "audience": None, "target": 1},
            {"id": 7, "day": 1, "phase": "day", "kind": "ballot", "actor": 6,
             "text": "投 1 号", "audience": None, "target": 1},
            {"id": 8, "day": 1, "phase": "day", "kind": "vote_result", "actor": None,
             "text": "1号出局", "audience": None, "counts": {"1": 3, "3": 2},
             "ballots": [{"actor": 4, "target": 1}, {"actor": 5, "target": 1},
                         {"actor": 6, "target": 1}, {"actor": 1, "target": 3},
                         {"actor": 2, "target": 3}]},
            {"id": 9, "day": 1, "phase": "day", "kind": "death", "actor": None,
             "text": "1号被放逐", "audience": None, "target": 1, "cause": "vote"},
            {"id": 10, "day": 1, "phase": "day", "kind": "finish", "actor": None,
             "text": "好人胜利", "audience": None},
        ]
        audits_spec = [
            (1, 3, "speak", 1, {"1": 80, "4": 20}),
            (2, 4, "speak", 1, {"1": 80, "3": 20}),
            (3, 4, "vote", 1, {"1": 80, "3": 20}),
            (4, 5, "vote", 1, {"1": 60, "3": 40}),
            (5, 6, "vote", 1, {"1": 20, "3": 80}),
        ]
        winner = "good"
    audits = []
    for idx, actor, action, target, suspicions in audits_spec:
        role = role_by_id[actor]
        memory = make_memory(profile_by_id[actor], role) if with_memory else {
            "actor": actor, "method": profile_by_id[actor]["method"], "current_role": role,
            "trained_games": 0, "episodes": [], "rules": [],
            "warning": "仅为本人旧局经验；旧身份不适用于本局，策略是假设，优先使用当前证据。",
        }
        audits.append({
            "index": idx, "day": 1, "phase": "day", "action": action, "actor": actor,
            "target": target, "speech": "", "reason": "测试", "suspicions": suspicions,
            "observation": {"private": {"long_term_memory": memory}},
        })
    return {
        "id": game_id,
        "snapshot": {
            "players": players, "winner": winner, "events": events, "audits": audits,
            "learning": {"experiment": "synthetic", "stage": stage, "context_hash": "x"},
        },
    }


def build_experiment(root: Path):
    profiles = make_players()
    # Add training-derived memory to the reflection/hybrid players.
    profiles[3]["learned_games"] = ["traingame001"]
    profiles[3]["rules"] = [
        {"game_id": "traingame001", "role": "villager",
         "lesson": "首日不要只凭对跳声量站边。",
         "strategy": "先核对 3号 的查验链，再决定投票。", "event_ids": [3, 4]},
        {"game_id": "traingame001", "role": "villager",
         "lesson": "记录票型。", "strategy": "投票前核对发言与票型。", "event_ids": [7]},
    ]
    profiles[5]["learned_games"] = ["traingame001"]
    profiles[5]["episodes"] = [{
        "game_id": "traingame001", "role": "villager", "won": False,
        "actions": [{"action": "vote", "target": 3}],
        "visible_evidence": [{"id": 3, "text": "我才是预言家，1号是狼人。"}],
    }]
    initial = copy.deepcopy(profiles)
    for profile in initial:
        profile.update({"learned_games": [], "rules": [], "episodes": []})
    (root / "players").mkdir(parents=True)
    for profile in profiles:
        (root / "players" / f'{profile["actor"]}.json').write_text(
            json.dumps(profile, ensure_ascii=False), encoding="utf-8")
    (root / "initial.json").write_text(json.dumps(initial, ensure_ascii=False), encoding="utf-8")
    (root / "frozen.json").write_text(json.dumps(profiles, ensure_ascii=False), encoding="utf-8")
    plan = [
        {"stage": "before", "index": 1, "seed": 42, "status": "completed"},
        {"stage": "train", "index": 1, "seed": 43, "status": "completed"},
        {"stage": "after", "index": 1, "seed": 44, "status": "completed"},
    ]
    (root / "games").mkdir()
    (root / "contexts").mkdir()
    archives = {
        ("before", 1): game_fixture("beforegame001", "before", 1, profiles, False),
        ("train", 1): game_fixture("traingame001", "train", 1, profiles, False),
        ("after", 1): game_fixture("aftergame001", "after", 1, profiles, True),
    }
    for (stage, index), archive in archives.items():
        tag = f"{stage}-{index:03d}"
        (root / "games" / f"{tag}.json").write_text(
            json.dumps(archive, ensure_ascii=False), encoding="utf-8")
        context = initial if stage in ("before", "train") else profiles
        (root / "contexts" / f"{tag}.json").write_text(
            json.dumps(context, ensure_ascii=False), encoding="utf-8")
    (root / "experiment.json").write_text(json.dumps({
        "id": "synthetic-learning", "provider": "demo", "model": None,
        "status": "completed", "plan": plan,
    }, ensure_ascii=False), encoding="utf-8")
    (root / "reflections").mkdir()
    (root / "reflections" / "aftergame001-4.json").write_text(json.dumps({
        "game_id": "aftergame001", "actor": 4, "content": {"key_moment": {"event_ids": [4, 8]}},
    }, ensure_ascii=False), encoding="utf-8")
    return root


class AnalyzeLearningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = build_experiment(Path(self.temp.name) / "experiment")

    def tearDown(self):
        self.temp.cleanup()

    def test_full_experiment_metrics_verification_and_slices(self):
        files_before = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))
        report = analyze.analyze_full(self.root)
        files_after = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))
        self.assertEqual(files_before, files_after, "analysis must be read-only")
        self.assertTrue(report["read_only"])
        self.assertEqual(report["source"]["mode"], "full_offline_demo")
        self.assertEqual(report["source"]["games_loaded"], 3)
        checks = report["verification"]
        self.assertEqual(checks["missing_games"], [])
        self.assertTrue(checks["event_mapping_complete"])
        self.assertEqual(checks["reflections_valid_citations"], 1)
        self.assertTrue(checks["frozen_matches_players"])
        self.assertTrue(checks["frozen_eval_contexts_ok"])
        self.assertTrue(checks["memory_scope_ok"])
        self.assertEqual(checks["summary_cross_check"], "not-available")
        before, after = report["stages"]["before"], report["stages"]["after"]
        self.assertEqual(before["predictions"], 8)
        self.assertAlmostEqual(before["brier"], 2.20 / 8, places=5)
        self.assertAlmostEqual(before["good_target_error"], 1.10, places=5)
        self.assertAlmostEqual(before["wolf_target_error"], 1.10, places=5)
        self.assertAlmostEqual(before["good_vote_accuracy"], 0.0, places=5)
        self.assertEqual(before["top_suspicion_n"], 4)
        self.assertAlmostEqual(before["top_suspicion_accuracy"], 0.5, places=5)
        self.assertEqual(after["predictions"], 10)
        self.assertAlmostEqual(after["brier"], 1.84 / 10, places=5)
        self.assertAlmostEqual(after["good_vote_accuracy"], 1.0, places=5)
        self.assertEqual(after["overconfident_wrong_n"], 2)
        self.assertAlmostEqual(report["headline"]["delta_brier"], 1.84 / 10 - 2.20 / 8, places=5)
        # Methods: each method has two players; check reflection (actors 1, 4).
        reflection_before = report["methods"]["reflection"]["stages"]["before"]
        self.assertEqual(reflection_before["predictions"], 2)
        # Memory injection: actor 4 has 2 rules in 2 audits, actor 6 has 1 episode in 1 audit.
        memory = report["memory"]
        self.assertEqual(memory["rules_total"], 2)
        self.assertEqual(memory["episodes_total"], 1)
        self.assertEqual(memory["injection"]["after_audits"], 5)
        self.assertEqual(memory["injection"]["with_rules"], 2)
        self.assertEqual(memory["injection"]["with_episodes"], 1)
        self.assertEqual(memory["injection"]["rules_ever_injected"], 2)
        self.assertEqual(memory["injection"]["episodes_ever_injected"], 1)
        self.assertEqual(memory["seat_reference_rules"]["count"], 1)
        # Slices use real event ids.
        slices = report["slices"]
        self.assertTrue(slices["successful_deception"])
        self.assertEqual(slices["successful_deception"][0]["event_id"], 2)
        self.assertEqual(slices["successful_deception"][0]["vote_result_event_id"], 7)
        self.assertEqual(slices["successful_deception"][0]["exiled_event_id"], 8)
        self.assertEqual(slices["successful_deception"][0]["exiled_target"], 3)
        self.assertTrue(slices["ballot_insight"])
        self.assertEqual(slices["ballot_insight"][0]["event_id"], 8)
        self.assertEqual(slices["ballot_insight"][0]["wolf_target"], 1)
        self.assertTrue(slices["reasoning_failure"])
        top_failure = slices["reasoning_failure"][0]
        self.assertEqual(top_failure["stage"], "after")
        self.assertEqual(top_failure["actor"], 6)
        self.assertEqual(top_failure["event_id"], 7)
        self.assertEqual(top_failure["vote_result_event_id"], 8)
        # Markdown renders all key sections with real ids and numbers.
        markdown = analyze.render_markdown(report)
        self.assertIn("## 数据核验", markdown)
        self.assertIn("## Brier 分解与怀疑度分布", markdown)
        self.assertIn("## 记忆、规则与经历", markdown)
        self.assertIn("aftergame001", markdown)
        self.assertIn("事件 #8", markdown)
        self.assertIn("## 证据限制", markdown)

    def test_markdown_report_is_json_serializable(self):
        report = analyze.analyze_full(self.root)
        text = json.dumps(report, ensure_ascii=False)
        self.assertIn("synthetic-learning", text)
        self.assertNotIn("set()", text)

    def test_map_audits_detects_unmatched(self):
        snapshot = game_fixture("g", "after", 1, make_players(), False)["snapshot"]
        mapping, unmatched = analyze.map_audits_to_events(snapshot)
        self.assertEqual(unmatched, [])
        self.assertEqual(mapping[3], 5)
        snapshot["audits"].append({"index": 99, "actor": 6, "action": "vote",
                                   "day": 1, "target": 2})
        _, unmatched = analyze.map_audits_to_events(snapshot)
        self.assertEqual(len(unmatched), 1)
        self.assertEqual(unmatched[0]["audit_index"], 99)

    def test_summary_only_fallback(self):
        summary_path = ROOT / "examples" / "learning" / "summary.json"
        report = analyze.analyze_summary_only(summary_path, self.root)
        self.assertEqual(report["source"]["mode"], "summary_only")
        self.assertEqual(report["source"]["games_loaded"], 18)
        self.assertAlmostEqual(report["headline"]["before_brier"], 0.21436, places=5)
        self.assertAlmostEqual(report["headline"]["after_brier"], 0.274128, places=5)
        self.assertEqual(report["brier_decomposition"], None)
        self.assertIsNotNone(report["detail_source"])
        self.assertEqual(report["detail_source"]["source"]["experiment_id"], "synthetic-learning")
        markdown = analyze.render_markdown(report)
        self.assertEqual(markdown.count("## 证据限制"), 1)
        self.assertIn("## 离线演示细节", markdown)
        self.assertIn("## 核心结论", markdown)
        # Detail sections come before the final limitations section.
        self.assertLess(markdown.index("## 离线演示细节"), markdown.index("## 证据限制"))

    def test_real_experiment_if_available(self):
        real = ROOT / "data" / "experiments" / "myai-max-learning-20261106"
        if not (real / "experiment.json").is_file():
            self.skipTest("real MAX experiment directory is not present locally")
        report = analyze.analyze_full(real)
        self.assertEqual(report["source"]["mode"], "full_experiment")
        self.assertEqual(report["source"]["games_loaded"], 18)
        self.assertEqual(report["source"]["reflections"], 24)
        checks = report["verification"]
        self.assertTrue(checks["event_mapping_complete"])
        self.assertEqual(checks["reflections_valid_citations"], 24)
        self.assertTrue(checks["frozen_eval_contexts_ok"])
        self.assertTrue(checks["memory_scope_ok"])
        self.assertEqual(checks["summary_cross_check"], "match")
        self.assertEqual(checks["summary_mismatches"], [])
        self.assertAlmostEqual(report["headline"]["before_brier"], 0.21436, places=5)
        self.assertAlmostEqual(report["headline"]["after_brier"], 0.274128, places=5)
        self.assertAlmostEqual(report["headline"]["before_vote_accuracy"], 7 / 9, places=5)
        self.assertAlmostEqual(report["headline"]["after_vote_accuracy"], 2 / 3, places=5)
        self.assertEqual(report["memory"]["rules_total"], 24)
        self.assertEqual(report["memory"]["episodes_total"], 36)
        self.assertEqual(report["memory"]["injection"]["after_audits"], 141)
        self.assertGreater(report["memory"]["injection"]["rules_ever_injected"], 0)
        self.assertGreater(report["memory"]["seat_reference_rules"]["count"], 0)
        for group in ("successful_deception", "ballot_insight", "reasoning_failure"):
            self.assertTrue(report["slices"][group], group)
            for item in report["slices"][group]:
                self.assertTrue(item["game_id"])
                self.assertIsNotNone(item["event_id"])


if __name__ == "__main__":
    unittest.main()
