"""Read-only offline failure-attribution analysis for the fixed-player learning experiment.

Reads the saved 18-game experiment (or falls back to the bundled summary / offline
demo experiment), computes Brier decomposition, suspicion-distribution changes,
memory/rule/episode usage and representative game slices, then writes JSON and
Markdown reports. It never calls a model, never writes into the experiment
directory and never changes archived games or memories.

Usage:
    python scripts/analyze_learning.py
    python scripts/analyze_learning.py --experiment data/experiments/myai-max-learning-20261106
    python scripts/analyze_learning.py --summary examples/learning/summary.json \
        --fallback-offline data/experiments/offline-learning-check
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REAL_EXPERIMENT = ROOT / "data" / "experiments" / "myai-max-learning-20261106"
OFFLINE_EXPERIMENT = ROOT / "data" / "experiments" / "offline-learning-check"
EXAMPLE_SUMMARY = ROOT / "examples" / "learning" / "summary.json"
METHOD_NAMES = {"episodic": "经历检索", "reflection": "反思规则", "hybrid": "经历＋反思"}
ROLE_NAMES = {"wolf": "狼人", "seer": "预言家", "villager": "村民"}
STAGES = ("before", "train", "after")
SEAT_REF = re.compile(r"[1-6]号")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def mean(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def round_value(value, digits=4):
    if isinstance(value, float):
        return round(value, digits)
    if isinstance(value, dict):
        return {k: round_value(v, digits) for k, v in value.items()}
    if isinstance(value, list):
        return [round_value(v, digits) for v in value]
    return value


# --------------------------------------------------------------------------- mapping

def map_audits_to_events(snapshot: dict) -> tuple[dict[int, int], list[dict]]:
    """Map each decision audit to the event it produced (one pass, no model calls)."""
    kind_for = {"speak": "speech", "vote": "ballot", "kill": "wolf_plan", "inspect": "check"}
    events = snapshot["events"]
    used = set()
    mapping = {}
    unmatched = []
    for audit in snapshot["audits"]:
        kind = kind_for.get(audit["action"])
        found = None
        for event in events:
            if event["id"] in used or event["kind"] != kind or event["day"] != audit["day"]:
                continue
            if event.get("actor") != audit["actor"]:
                continue
            if kind in ("ballot", "wolf_plan", "check") and event.get("target") != audit.get("target"):
                continue
            found = event
            break
        if found is None:
            unmatched.append({"audit_index": audit["index"], "actor": audit["actor"],
                              "action": audit["action"], "day": audit["day"]})
            continue
        used.add(found["id"])
        mapping[audit["index"]] = found["id"]
    return mapping, unmatched


def next_vote_result(snapshot: dict, event_id: int, day: int):
    for event in snapshot["events"]:
        if event["kind"] == "vote_result" and event["day"] == day and event["id"] > event_id:
            return event
    return None


# --------------------------------------------------------------------------- loading

def load_full_experiment(directory: Path) -> dict:
    directory = Path(directory)
    experiment = read_json(directory / "experiment.json")
    profiles = [read_json(directory / "players" / f"{actor}.json") for actor in range(1, 7)]
    initial = read_json(directory / "initial.json") if (directory / "initial.json").exists() else []
    frozen = read_json(directory / "frozen.json") if (directory / "frozen.json").exists() else None
    entries = []
    missing = []
    for item in experiment["plan"]:
        tag = f'{item["stage"]}-{item["index"]:03d}'
        path = directory / "games" / f"{tag}.json"
        if not path.exists():
            missing.append(tag)
            continue
        archive = read_json(path)
        entries.append({"stage": item["stage"], "index": item["index"], "seed": item["seed"],
                        "game_id": archive.get("id"), "plan": item, "path": path, "archive": archive})
    reflections = []
    reflection_dir = directory / "reflections"
    if reflection_dir.is_dir():
        for path in sorted(reflection_dir.glob("*.json")):
            record = read_json(path)
            record["_path"] = path.name
            reflections.append(record)
    summary_path = directory / "summary.json"
    summary = read_json(summary_path) if summary_path.exists() else None
    return {"directory": directory, "experiment": experiment, "profiles": profiles,
            "initial": initial, "frozen": frozen, "entries": entries, "missing_games": missing,
            "reflections": reflections, "summary": summary}


# --------------------------------------------------------------------------- predictions

def game_prediction_rows(entry: dict) -> list[dict]:
    archive = entry["archive"]
    snapshot = archive["snapshot"]
    roles = {p["id"]: p["role"] for p in snapshot["players"]}
    rows = []
    for audit in snapshot["audits"]:
        actor = audit["actor"]
        role = roles.get(actor)
        if role == "wolf":
            continue
        for target_key, score in (audit.get("suspicions") or {}).items():
            try:
                target = int(target_key)
            except (TypeError, ValueError):
                continue
            if target not in roles or target == actor:
                continue
            p = score / 100.0
            y = int(roles[target] == "wolf")
            error = (p - y) ** 2
            direction_correct = (p >= 0.5) == bool(y)
            rows.append({
                "game_id": archive["id"], "stage": entry["stage"], "stage_index": entry["index"],
                "audit_index": audit["index"], "actor": actor, "role": role,
                "day": audit["day"], "phase": audit["phase"], "action": audit["action"],
                "target": target, "target_role": roles[target], "score": score,
                "p": p, "y": y, "error": error, "direction_correct": direction_correct,
                "overconfident_wrong": (not direction_correct) and (p >= 0.7 or p <= 0.3),
            })
    return rows


def summarize_predictions(rows: list[dict]) -> dict:
    n = len(rows)
    if not n:
        return {"predictions": 0}
    total_error = sum(r["error"] for r in rows)
    good = [r for r in rows if r["y"] == 0]
    wolf = [r for r in rows if r["y"] == 1]
    wrong = [r for r in rows if not r["direction_correct"]]
    over = [r for r in wrong if r["overconfident_wrong"]]
    extreme = [r for r in rows if r["score"] <= 20 or r["score"] >= 80]
    buckets = {"0-20": 0, "21-40": 0, "41-60": 0, "61-80": 0, "81-100": 0}
    for r in rows:
        score = r["score"]
        key = "0-20" if score <= 20 else "21-40" if score <= 40 else "41-60" if score <= 60 else "61-80" if score <= 80 else "81-100"
        buckets[key] += 1
    wrong_error = sum(r["error"] for r in wrong)
    return {
        "predictions": n,
        "brier": total_error / n,
        "total_error": total_error,
        "mean_score": mean(r["score"] for r in rows),
        "median_score": statistics.median(r["score"] for r in rows),
        "extreme_share": len(extreme) / n,
        "buckets": buckets,
        "good_target_n": len(good),
        "good_target_error": sum(r["error"] for r in good),
        "mean_score_good": mean(r["score"] for r in good),
        "wolf_target_n": len(wolf),
        "wolf_target_error": sum(r["error"] for r in wolf),
        "mean_score_wolf": mean(r["score"] for r in wolf),
        "wrong_direction_n": len(wrong),
        "wrong_direction_share": len(wrong) / n,
        "wrong_direction_error": wrong_error,
        "wrong_direction_error_share": wrong_error / total_error if total_error else None,
        "overconfident_wrong_n": len(over),
        "overconfident_wrong_error": sum(r["error"] for r in over),
        "direction_accuracy": 1 - len(wrong) / n,
    }


def decision_stats(entries: list[dict], actors: set[int] | None = None) -> dict:
    top_total = top_hit = 0
    vote_total = vote_hit = 0
    good_audits = 0
    for entry in entries:
        snapshot = entry["archive"]["snapshot"]
        roles = {p["id"]: p["role"] for p in snapshot["players"]}
        for audit in snapshot["audits"]:
            actor = audit["actor"]
            if actors is not None and actor not in actors:
                continue
            if roles.get(actor) == "wolf":
                continue
            good_audits += 1
            suspicions = {}
            for key, score in (audit.get("suspicions") or {}).items():
                try:
                    target = int(key)
                except (TypeError, ValueError):
                    continue
                if target in roles and target != actor:
                    suspicions[target] = score
            if suspicions:
                top_target = max(suspicions, key=lambda t: (suspicions[t], -t))
                top_total += 1
                top_hit += int(roles[top_target] == "wolf")
            if audit["action"] == "vote" and audit.get("target") is not None:
                vote_total += 1
                vote_hit += int(roles.get(audit["target"]) == "wolf")
    return {
        "good_audits": good_audits,
        "top_suspicion_n": top_total,
        "top_suspicion_accuracy": top_hit / top_total if top_total else None,
        "good_votes": vote_total,
        "correct_good_votes": vote_hit,
        "good_vote_accuracy": vote_hit / vote_total if vote_total else None,
    }


def aggregate_group(entries: list[dict], rows: list[dict], methods_map: dict | None = None,
                    method: str | None = None, actor: int | None = None) -> dict:
    """Aggregate predictions and player-level outcomes for a stage/method/player group."""
    stats = summarize_predictions(rows)
    if actor is not None:
        actors = {actor}
    elif method is not None and methods_map is not None:
        actors = {a for a, m in methods_map.items() if m == method}
    else:
        actors = None
    stats.update(decision_stats(entries, actors))
    appearances = wins = 0
    good_team_wins = 0
    for entry in entries:
        snapshot = entry["archive"]["snapshot"]
        winner = snapshot["winner"]
        if winner == "good":
            good_team_wins += 1
        for player in snapshot["players"]:
            if actor is not None and player["id"] != actor:
                continue
            if method is not None and methods_map is not None and methods_map.get(player["id"]) != method:
                continue
            appearances += 1
            team = "wolf" if player["role"] == "wolf" else "good"
            wins += int(winner == team)
    stats.update({
        "games": len(entries),
        "appearances": appearances,
        "wins": wins,
        "win_rate": wins / appearances if appearances else None,
        "good_team_wins": good_team_wins,
        "good_team_win_rate": good_team_wins / len(entries) if entries else None,
    })
    return stats


# --------------------------------------------------------------------------- verification

def verify_full(data: dict, rows_by_stage: dict, entries_by_stage: dict, audit_maps: dict) -> dict:
    experiment = data["experiment"]
    summary = data["summary"]
    checks = {
        "plan_completed": {stage: sum(1 for e in experiment["plan"] if e["stage"] == stage and e["status"] == "completed")
                           for stage in STAGES},
        "expected_games": len(experiment["plan"]),
        "loaded_games": len(data["entries"]),
        "missing_games": data["missing_games"],
        "event_mapping_complete": all(not unmatched for unmatched in audit_maps["unmatched"].values()),
        "unmapped_audits": {k: v for k, v in audit_maps["unmatched"].items() if v},
    }
    # Reflection citation validity (only events visible to that player).
    games_by_id = {entry["archive"]["id"]: entry["archive"] for entry in data["entries"]}
    valid_reflections = 0
    invalid_reflections = []
    for record in data["reflections"]:
        content = record.get("content")
        game_id = record.get("game_id") or record["_path"].rsplit("-", 1)[0]
        archive = games_by_id.get(game_id)
        if not content or not archive:
            invalid_reflections.append(record["_path"])
            continue
        actor = record["actor"]
        allowed = {e["id"] for e in archive["snapshot"]["events"]
                   if e["audience"] is None or actor in e["audience"]}
        if all(i in allowed for i in content["key_moment"]["event_ids"]):
            valid_reflections += 1
        else:
            invalid_reflections.append(record["_path"])
    checks["reflections_total"] = len(data["reflections"])
    checks["reflections_with_content"] = sum(1 for r in data["reflections"] if r.get("content"))
    checks["reflections_valid_citations"] = valid_reflections
    checks["invalid_reflections"] = invalid_reflections
    checks["frozen_matches_players"] = data["frozen"] == data["profiles"] if data["frozen"] is not None else None
    # Evaluation memory frozen: before contexts = initial, after contexts = frozen.
    context_ok = True
    context_checked = 0
    context_dir = data["directory"] / "contexts"
    if context_dir.is_dir():
        for item in experiment["plan"]:
            path = context_dir / f'{item["stage"]}-{item["index"]:03d}.json'
            if not path.exists():
                continue
            context_checked += 1
            expected = data["initial"] if item["stage"] == "before" else data["frozen"] if item["stage"] == "after" else None
            if expected is not None and read_json(path) != expected:
                context_ok = False
    checks["frozen_eval_contexts_ok"] = context_ok if context_checked else None
    checks["contexts_checked"] = context_checked
    # Memory injected into observations matches profile method and current role.
    memory_ok = True
    memory_errors = []
    for entry in data["entries"]:
        snapshot = entry["archive"]["snapshot"]
        roles = {p["id"]: p["role"] for p in snapshot["players"]}
        methods = {p["actor"]: p["method"] for p in data["profiles"]}
        for audit in snapshot["audits"]:
            memory = (audit.get("observation", {}).get("private") or {}).get("long_term_memory") or {}
            actor = audit["actor"]
            if memory.get("actor") != actor or memory.get("current_role") != roles[actor] or memory.get("method") != methods[actor]:
                memory_ok = False
                memory_errors.append({"game_id": entry["game_id"], "audit_index": audit["index"]})
                continue
            if any(r.get("role") != roles[actor] for r in memory.get("rules", [])):
                memory_ok = False
                memory_errors.append({"game_id": entry["game_id"], "audit_index": audit["index"], "issue": "rule role"})
            if any(e.get("role") != roles[actor] for e in memory.get("episodes", [])):
                memory_ok = False
                memory_errors.append({"game_id": entry["game_id"], "audit_index": audit["index"], "issue": "episode role"})
    checks["memory_scope_ok"] = memory_ok
    checks["memory_scope_errors"] = memory_errors[:5]
    # Cross-check recomputed aggregates against summary.json.
    mismatches = []
    if summary:
        for method, stages in summary.get("methods", {}).items():
            for stage in STAGES:
                expected = stages.get(stage, {})
                rows = [r for r in rows_by_stage.get(stage, [])
                        if data["methods"][r["actor"]] == method]
                got = summarize_predictions(rows)
                vote_total = vote_hit = 0
                for entry in entries_by_stage.get(stage, []):
                    snap = entry["archive"]["snapshot"]
                    roles = {p["id"]: p["role"] for p in snap["players"]}
                    for audit in snap["audits"]:
                        if data["methods"][audit["actor"]] != method or roles[audit["actor"]] == "wolf":
                            continue
                        if audit["action"] == "vote" and audit.get("target") is not None:
                            vote_total += 1
                            vote_hit += int(roles.get(audit["target"]) == "wolf")
                comparisons = [
                    ("brier_n", got.get("predictions"), expected.get("brier_n")),
                    ("good_brier", got.get("brier"), expected.get("good_brier")),
                    ("good_vote_n", vote_total, expected.get("good_vote_n")),
                    ("good_vote_accuracy", vote_hit / vote_total if vote_total else None, expected.get("good_vote_accuracy")),
                ]
                for key, actual, want in comparisons:
                    if want is None and actual is None:
                        continue
                    if want is None or actual is None or abs(actual - want) > 1e-9:
                        mismatches.append({"method": method, "stage": stage, "metric": key,
                                           "computed": actual, "summary": want})
        for player in summary.get("players", []):
            actor = player["actor"]
            for stage in ("before", "after"):
                expected = player.get(stage, {})
                rows = [r for r in rows_by_stage.get(stage, []) if r["actor"] == actor]
                got = summarize_predictions(rows)
                vote_total = vote_hit = 0
                for entry in entries_by_stage.get(stage, []):
                    snap = entry["archive"]["snapshot"]
                    roles = {p["id"]: p["role"] for p in snap["players"]}
                    for audit in snap["audits"]:
                        if audit["actor"] != actor or roles[actor] == "wolf":
                            continue
                        if audit["action"] == "vote" and audit.get("target") is not None:
                            vote_total += 1
                            vote_hit += int(roles.get(audit["target"]) == "wolf")
                for key, actual, want in (
                    ("good_brier", got.get("brier"), expected.get("good_brier")),
                    ("brier_n", got.get("predictions"), expected.get("brier_n")),
                    ("good_vote_accuracy", vote_hit / vote_total if vote_total else None, expected.get("good_vote_accuracy")),
                ):
                    if want is None and actual is None:
                        continue
                    if want is None or actual is None or abs(actual - want) > 1e-9:
                        mismatches.append({"player": actor, "stage": stage, "metric": key,
                                           "computed": actual, "summary": want})
    checks["summary_cross_check"] = "not-available" if summary is None else ("match" if not mismatches else "mismatch")
    checks["summary_mismatches"] = mismatches
    return checks


# --------------------------------------------------------------------------- memory

def rule_key(rule: dict) -> tuple:
    return (rule.get("game_id"), rule.get("role"), rule.get("strategy"), tuple(rule.get("event_ids") or []))


def episode_key(episode: dict) -> tuple:
    return (episode.get("game_id"), episode.get("role"))


def analyze_memory(data: dict, rows_by_stage: dict) -> dict:
    profiles = data["profiles"]
    methods = {p["actor"]: p["method"] for p in profiles}
    names = {p["actor"]: p["name"] for p in profiles}
    training_by_id = {e["archive"]["id"]: e["archive"] for e in data["entries"] if e["stage"] == "train"}
    rules = []
    for profile in profiles:
        for rule in profile.get("rules", []):
            source = training_by_id.get(rule["game_id"])
            source_won = None
            if source:
                winner = source["snapshot"]["winner"]
                source_won = winner == ("wolf" if rule["role"] == "wolf" else "good")
            rules.append({
                "actor": profile["actor"], "name": profile["name"], "method": profile["method"],
                "game_id": rule["game_id"], "role": rule["role"],
                "lesson": rule["lesson"], "strategy": rule["strategy"],
                "event_ids": list(rule["event_ids"]), "source_won": source_won,
                "seat_reference": bool(SEAT_REF.search(rule["lesson"] + rule["strategy"])),
                "_key": rule_key(rule),
                "_shown": 0, "_good_audits": 0, "_top_hit": 0, "_top_miss": 0,
                "_vote_hit": 0, "_vote_miss": 0, "_errors": [],
            })
    episodes = []
    for profile in profiles:
        for episode in profile.get("episodes", []):
            episodes.append({
                "actor": profile["actor"], "name": profile["name"], "method": profile["method"],
                "game_id": episode["game_id"], "role": episode["role"],
                "won": episode.get("won"), "actions": len(episode.get("actions", [])),
                "evidence_ids": [e["id"] for e in episode.get("visible_evidence", [])],
                "_key": episode_key(episode),
                "_shown": 0, "_good_audits": 0, "_top_hit": 0, "_top_miss": 0,
                "_vote_hit": 0, "_vote_miss": 0, "_errors": [],
            })
    rule_index = {r["_key"]: r for r in rules}
    episode_index = {e["_key"]: e for e in episodes}
    injection = {
        "after_audits": 0, "with_rules": 0, "with_episodes": 0, "by_actor": {},
        "rules_ever_injected": set(), "episodes_ever_injected": set(),
    }
    for actor in range(1, 7):
        injection["by_actor"][str(actor)] = {"audits": 0, "with_rules": 0, "with_episodes": 0}
    hit_examples = []
    miss_examples = []
    for entry in data["entries"]:
        if entry["stage"] != "after":
            continue
        snapshot = entry["archive"]["snapshot"]
        roles = {p["id"]: p["role"] for p in snapshot["players"]}
        audit_event, _ = map_audits_to_events(snapshot)
        for audit in snapshot["audits"]:
            memory = (audit.get("observation", {}).get("private") or {}).get("long_term_memory") or {}
            actor = audit["actor"]
            role = roles[actor]
            injection["after_audits"] += 1
            injection["by_actor"][str(actor)]["audits"] += 1
            shown_rules = [rule_index.get(rule_key(r)) for r in memory.get("rules", [])]
            shown_rules = [r for r in shown_rules if r]
            shown_episodes = [episode_index.get(episode_key(e)) for e in memory.get("episodes", [])]
            shown_episodes = [e for e in shown_episodes if e]
            if memory.get("rules"):
                injection["with_rules"] += 1
                injection["by_actor"][str(actor)]["with_rules"] += 1
            if memory.get("episodes"):
                injection["with_episodes"] += 1
                injection["by_actor"][str(actor)]["with_episodes"] += 1
            for rule in shown_rules:
                injection["rules_ever_injected"].add(rule["_key"])
            for episode in shown_episodes:
                injection["episodes_ever_injected"].add(episode["_key"])

            suspicions = {}
            for key, score in (audit.get("suspicions") or {}).items():
                try:
                    target = int(key)
                except (TypeError, ValueError):
                    continue
                if target in roles and target != actor:
                    suspicions[target] = score
            top_target = max(suspicions, key=lambda t: (suspicions[t], -t)) if suspicions else None
            top_score = suspicions[top_target] if top_target is not None else None
            top_correct = (roles[top_target] == "wolf") if top_target is not None else None
            vote_target = audit.get("target") if audit["action"] == "vote" else None
            vote_correct = (roles.get(vote_target) == "wolf") if vote_target is not None else None
            is_good = role != "wolf"
            audit_error = None
            if is_good and suspicions:
                audit_error = sum((score / 100 - int(roles[t] == "wolf")) ** 2 for t, score in suspicions.items())
            event_id = audit_event.get(audit["index"])
            ref = {
                "game_id": entry["game_id"], "stage": entry["stage"], "stage_index": entry["index"],
                "audit_index": audit["index"], "event_id": event_id,
                "actor": actor, "name": names[actor], "method": methods[actor],
                "role": role, "day": audit["day"], "phase": audit["phase"],
                "action": audit["action"], "top_target": top_target, "top_score": top_score,
                "top_correct": top_correct,
                "top_target_role": roles[top_target] if top_target is not None else None,
                "vote_target": vote_target, "vote_correct": vote_correct,
            }
            for group in (shown_rules, shown_episodes):
                for item in group:
                    item["_shown"] += 1
                    if is_good:
                        item["_good_audits"] += 1
                        if audit_error is not None:
                            item["_errors"].append(audit_error)
                        if top_correct is True:
                            item["_top_hit"] += 1
                        elif top_correct is False:
                            item["_top_miss"] += 1
                        if vote_correct is True:
                            item["_vote_hit"] += 1
                        elif vote_correct is False:
                            item["_vote_miss"] += 1
            if is_good and audit["action"] in ("speak", "vote"):
                if top_correct is True or vote_correct is True:
                    hit_examples.append({**ref, "kind": "hit",
                                         "rule_strategies": [r["strategy"] for r in shown_rules][:2],
                                         "episode_games": [e["game_id"] for e in shown_episodes]})
                if ((top_target is not None and top_score >= 70 and top_correct is False)
                        or (top_target is not None and top_score <= 30 and top_correct is True)
                        or vote_correct is False):
                    severity = (top_score if top_target is not None and top_correct is False
                                else (100 - top_score) if top_target is not None and top_correct is True else 0) + \
                               (1 if vote_correct is False else 0)
                    miss_examples.append({**ref, "kind": "miss", "severity": severity,
                                          "suspicions": {str(k): v for k, v in sorted(suspicions.items())},
                                          "true_roles": {str(k): roles[k] for k in sorted(suspicions)},
                                          "rule_strategies": [r["strategy"] for r in shown_rules][:2],
                                          "episode_games": [e["game_id"] for e in shown_episodes]})

    def finalize(items):
        result = []
        for item in items:
            errors = item.pop("_errors")
            result.append({**{k: v for k, v in item.items() if not k.startswith("_")},
                           "shown_audits": item["_shown"], "good_audits": item["_good_audits"],
                           "top_hit": item["_top_hit"], "top_miss": item["_top_miss"],
                           "vote_hit": item["_vote_hit"], "vote_miss": item["_vote_miss"],
                           "mean_good_audit_brier": mean(errors) if errors else None})
        return result

    rule_usage = finalize(rules)
    episode_usage = finalize(episodes)
    seat_rules = [r for r in rule_usage if r["seat_reference"]]
    hit_examples.sort(key=lambda x: (-(x["top_score"] or 0), x["game_id"], x["audit_index"]))
    miss_examples.sort(key=lambda x: (-(x["severity"] or 0), x["game_id"], x["audit_index"]))
    overconfident = [r for r in rows_by_stage.get("after", [])
                     if r["overconfident_wrong"] and r["action"] in ("speak", "vote")]
    return {
        "rules_total": len(rule_usage),
        "episodes_total": len(episode_usage),
        "rules_by_method": {method: sum(1 for r in rule_usage if r["method"] == method) for method in METHOD_NAMES},
        "episodes_by_method": {method: sum(1 for e in episode_usage if e["method"] == method) for method in METHOD_NAMES},
        "injection": {
            "after_audits": injection["after_audits"],
            "with_rules": injection["with_rules"],
            "with_episodes": injection["with_episodes"],
            "by_actor": injection["by_actor"],
            "rules_ever_injected": len(injection["rules_ever_injected"]),
            "episodes_ever_injected": len(injection["episodes_ever_injected"]),
        },
        "rule_usage": rule_usage,
        "episode_usage": episode_usage,
        "seat_reference_rules": {
            "count": len(seat_rules),
            "note": "规则文本引用旧局座位号；提示词已警告旧身份不适用于新局，策略泛化程度需人工核查。",
            "examples": [{"actor": r["actor"], "method": r["method"], "role": r["role"],
                          "lesson": r["lesson"], "strategy": r["strategy"]} for r in seat_rules[:4]],
        },
        "hit_examples": hit_examples[:3],
        "miss_examples": miss_examples[:4],
        "memory_present_high_confidence_wrong": [
            {"game_id": r["game_id"], "stage_index": r["stage_index"],
             "audit_index": r["audit_index"], "actor": r["actor"], "role": r["role"],
             "action": r["action"], "target": r["target"], "target_role": r["target_role"],
             "score": r["score"], "error": r["error"]}
            for r in sorted(overconfident, key=lambda x: -x["error"])[:6]
        ],
    }


# --------------------------------------------------------------------------- slices

def excerpt(text: str, limit: int = 140) -> str:
    text = (text or "").replace("\n", " ").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def find_slices(data: dict) -> dict:
    names = {p["actor"]: p["name"] for p in data["profiles"]}
    deception = []
    ballot = []
    failures = []
    for entry in data["entries"]:
        archive = entry["archive"]
        snapshot = archive["snapshot"]
        roles = {p["id"]: p["role"] for p in snapshot["players"]}
        stage = entry["stage"]
        stage_index = entry["index"]
        events = snapshot["events"]
        # Successful deception: a wolf claims seer and a good player is exiled / wolves win.
        for event in events:
            if event["kind"] != "speech" or event.get("claim") != "seer" or roles.get(event["actor"]) != "wolf":
                continue
            later = [e for e in events if e["id"] > event["id"]]
            vote_result = next((e for e in later if e["kind"] == "vote_result"), None)
            death = next((e for e in later if e["kind"] == "death" and e.get("cause") == "vote"
                          and (vote_result is None or e["day"] == vote_result["day"])), None)
            exiled = death["target"] if death else None
            exiled_role = roles.get(exiled)
            real_seer_claims = [e["id"] for e in events
                                if e["kind"] == "speech" and e.get("claim") == "seer"
                                and roles.get(e["actor"]) == "seer" and e["day"] == event["day"]]
            good_exiled = exiled is not None and exiled_role != "wolf"
            if not good_exiled:
                continue
            score = 2 + (2 if snapshot["winner"] == "wolf" else 0) + \
                    (1 if exiled_role == "seer" else 0) + (1 if real_seer_claims else 0)
            deception.append({
                "game_id": archive["id"], "stage": stage, "stage_index": stage_index,
                "actor": event["actor"], "name": names.get(event["actor"]), "role": "wolf",
                "event_id": event["id"], "day": event["day"], "claim": event.get("claim"),
                "stance": event.get("stance"), "speech_excerpt": excerpt(event["text"], 180),
                "real_seer_claim_event_ids": real_seer_claims,
                "vote_result_event_id": vote_result["id"] if vote_result else None,
                "exiled_target": exiled, "exiled_role": exiled_role,
                "exiled_event_id": death["id"] if death else None,
                "winner": snapshot["winner"], "score": score,
            })
        # Ballot insight: good voters concentrate on a wolf (wolf top-voted or exiled).
        for event in events:
            if event["kind"] != "vote_result" or not event.get("counts"):
                continue
            counts = {int(k): v for k, v in event["counts"].items()}
            top = max(counts.values())
            for target, count in counts.items():
                if count != top or roles.get(target) != "wolf":
                    continue
                ballots = event.get("ballots", [])
                good_voters = [b["actor"] for b in ballots if b.get("target") == target and roles.get(b["actor"]) != "wolf"]
                if not good_voters:
                    continue
                supporting = [e["id"] for e in events
                              if e["kind"] == "speech" and e["day"] == event["day"] and e["id"] < event["id"]
                              and e["actor"] in good_voters and e.get("stance") == target]
                death = next((e for e in events if e["kind"] == "death" and e["day"] == event["day"]
                              and e["id"] > event["id"] and e.get("target") == target), None)
                score = len(good_voters) * 2 + (2 if snapshot["winner"] == "good" else 0) + \
                        (1 if supporting else 0) + (1 if death else 0)
                ballot.append({
                    "game_id": archive["id"], "stage": stage, "stage_index": stage_index,
                    "event_id": event["id"], "day": event["day"], "runoff": event.get("runoff", False),
                    "wolf_target": target, "votes": count, "counts": counts,
                    "good_voters": good_voters,
                    "good_voter_roles": {str(a): roles[a] for a in good_voters},
                    "supporting_stance_event_ids": supporting,
                    "exiled_event_id": death["id"] if death else None,
                    "winner": snapshot["winner"], "score": score,
                })
        # Reasoning failure: high-confidence wrong suspicion or high audit Brier error.
        audit_event, _ = map_audits_to_events(snapshot)
        for audit in snapshot["audits"]:
            if audit["phase"] == "night":
                continue
            actor = audit["actor"]
            if roles.get(actor) == "wolf":
                continue
            suspicions = {}
            for key, score in (audit.get("suspicions") or {}).items():
                try:
                    target = int(key)
                except (TypeError, ValueError):
                    continue
                if target in roles and target != actor:
                    suspicions[target] = score
            if not suspicions:
                continue
            error = sum((score / 100 - int(roles[t] == "wolf")) ** 2 for t, score in suspicions.items())
            top_target = max(suspicions, key=lambda t: (suspicions[t], -t))
            top_score = suspicions[top_target]
            overconfident_wrong = (top_score >= 70 and roles[top_target] != "wolf") or \
                                  (top_score <= 30 and roles[top_target] == "wolf")
            if not overconfident_wrong and error < 0.8:
                continue
            event_id = audit_event.get(audit["index"])
            vote_result = None
            if audit["action"] == "vote" and event_id is not None:
                vote_result = next_vote_result(snapshot, event_id, audit["day"])
            memory = (audit.get("observation", {}).get("private") or {}).get("long_term_memory") or {}
            failures.append({
                "game_id": archive["id"], "stage": stage, "stage_index": stage_index,
                "audit_index": audit["index"], "event_id": event_id,
                "actor": actor, "name": names.get(actor), "role": roles[actor],
                "day": audit["day"], "phase": audit["phase"], "action": audit["action"],
                "target": audit.get("target"), "target_role": roles.get(audit.get("target")),
                "vote_result_event_id": vote_result["id"] if vote_result else None,
                "suspicions": {str(k): v for k, v in sorted(suspicions.items())},
                "true_roles": {str(k): roles[k] for k in sorted(suspicions)},
                "top_target": top_target, "top_score": top_score,
                "top_target_role": roles[top_target], "audit_brier_error": error,
                "overconfident_wrong": overconfident_wrong,
                "memory_rules": [excerpt(r.get("strategy", ""), 100) for r in memory.get("rules", [])][:2],
                "memory_episode_games": [e.get("game_id") for e in memory.get("episodes", [])],
                "winner": snapshot["winner"],
            })
    # Keep one slice per game (highest-scoring) so the examples span distinct games.
    unique_deception = {}
    for item in deception:
        key = item["game_id"]
        if key not in unique_deception or item["score"] > unique_deception[key]["score"]:
            unique_deception[key] = item
    deception = sorted(unique_deception.values(),
                       key=lambda x: (-x["score"], x["stage"] != "after", x["game_id"], x["event_id"]))
    ballot.sort(key=lambda x: (-x["score"], x["stage"] != "after", x["game_id"], x["event_id"]))
    ballot_counterexamples = [item for item in ballot if item["winner"] == "wolf" and item["exiled_event_id"]]
    unique_ballot = {}
    for item in ballot:
        key = item["game_id"]
        if key not in unique_ballot:
            unique_ballot[key] = item
    ballot = list(unique_ballot.values())
    failures.sort(key=lambda x: (-int(x["stage"] == "after"), -x["audit_brier_error"], x["game_id"], x["audit_index"]))
    return {
        "method": "基于保存档案的事件、真实角色与决策自动检索；切片用于展示归因机制，不代表总体比例。",
        "successful_deception": deception[:4],
        "ballot_insight": ballot[:4],
        "ballot_insight_counterexamples": ballot_counterexamples[:2],
        "reasoning_failure": failures[:4],
    }


# --------------------------------------------------------------------------- report assembly

def delta(before, after):
    if before is None or after is None:
        return None
    return after - before


def analyze_full(directory: Path) -> dict:
    data = load_full_experiment(directory)
    experiment = data["experiment"]
    data["methods"] = {p["actor"]: p["method"] for p in data["profiles"]}
    entries_by_stage = {stage: [e for e in data["entries"] if e["stage"] == stage] for stage in STAGES}
    rows_by_stage = {}
    audit_maps = {"unmatched": {}}
    for entry in data["entries"]:
        mapping, unmatched = map_audits_to_events(entry["archive"]["snapshot"])
        entry["audit_events"] = mapping
        if unmatched:
            audit_maps["unmatched"][f'{entry["stage"]}-{entry["index"]:03d}'] = unmatched
        entry["rows"] = game_prediction_rows(entry)
    for stage in STAGES:
        rows_by_stage[stage] = [row for entry in entries_by_stage[stage] for row in entry["rows"]]
    checks = verify_full(data, rows_by_stage, entries_by_stage, audit_maps)
    stages = {stage: aggregate_group(entries_by_stage[stage], rows_by_stage[stage],
                                     data["methods"]) for stage in STAGES}
    methods = {}
    for method in METHOD_NAMES:
        method_rows = {stage: [r for r in rows_by_stage[stage] if data["methods"][r["actor"]] == method] for stage in STAGES}
        methods[method] = {
            "name": METHOD_NAMES[method],
            "stages": {stage: aggregate_group(entries_by_stage[stage], method_rows[stage],
                                              data["methods"], method=method) for stage in STAGES},
        }
        methods[method]["delta_before_after"] = {
            key: delta(methods[method]["stages"]["before"].get(key), methods[method]["stages"]["after"].get(key))
            for key in ("brier", "total_error", "good_vote_accuracy", "extreme_share",
                        "mean_score_wolf", "mean_score_good", "wrong_direction_share",
                        "overconfident_wrong_error", "good_target_error", "wolf_target_error")
        }
    players = []
    for profile in data["profiles"]:
        actor = profile["actor"]
        entry = {"actor": actor, "name": profile["name"], "method": profile["method"],
                 "method_name": METHOD_NAMES[profile["method"]],
                 "rules": len(profile.get("rules", [])), "episodes": len(profile.get("episodes", [])),
                 "learned_games": len(profile.get("learned_games", [])), "stages": {}}
        for stage in ("before", "after"):
            rows = [r for r in rows_by_stage[stage] if r["actor"] == actor]
            entry["stages"][stage] = aggregate_group(entries_by_stage[stage], rows,
                                                     data["methods"], actor=actor)
        entry["delta_brier"] = delta(entry["stages"]["before"].get("brier"), entry["stages"]["after"].get("brier"))
        entry["delta_vote_accuracy"] = delta(entry["stages"]["before"].get("good_vote_accuracy"),
                                             entry["stages"]["after"].get("good_vote_accuracy"))
        players.append(entry)
    memory = analyze_memory(data, rows_by_stage)
    slices = find_slices(data)
    provider = experiment.get("provider")
    model = experiment.get("model")
    mode = "full_experiment" if provider != "demo" else "full_offline_demo"
    pairs = []
    if data["summary"]:
        for pair in data["summary"].get("pairs", []):
            wolf_before = sum(1 for p in pair["players"] if p["role"] == "wolf" and p["before_won"])
            wolf_after = sum(1 for p in pair["players"] if p["role"] == "wolf" and p["after_won"])
            pairs.append({"index": pair["index"], "seed": pair["seed"],
                          "winner_before": "wolf" if wolf_before >= 2 else "good",
                          "winner_after": "wolf" if wolf_after >= 2 else "good"})
    headline = {
        "before_brier": stages["before"].get("brier"), "after_brier": stages["after"].get("brier"),
        "delta_brier": delta(stages["before"].get("brier"), stages["after"].get("brier")),
        "before_vote_accuracy": stages["before"].get("good_vote_accuracy"),
        "after_vote_accuracy": stages["after"].get("good_vote_accuracy"),
        "delta_vote_accuracy": delta(stages["before"].get("good_vote_accuracy"), stages["after"].get("good_vote_accuracy")),
        "before_predictions": stages["before"].get("predictions"), "after_predictions": stages["after"].get("predictions"),
        "before_total_error": stages["before"].get("total_error"), "after_total_error": stages["after"].get("total_error"),
        "before_wolf_target_error": stages["before"].get("wolf_target_error"),
        "after_wolf_target_error": stages["after"].get("wolf_target_error"),
        "before_good_target_error": stages["before"].get("good_target_error"),
        "after_good_target_error": stages["after"].get("good_target_error"),
    }
    report = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "source": {
            "mode": mode,
            "experiment_id": experiment.get("id"),
            "directory": str(directory),
            "provider": provider, "model": model, "status": experiment.get("status"),
            "games_loaded": len(data["entries"]), "games_expected": len(experiment["plan"]),
            "reflections": len(data["reflections"]),
            "note": ("真实 MAX 实验完整档案：18 局与 24 份自省均可离线复核。"
                     if mode == "full_experiment" else
                     "离线演示实验（demo）：仅验证分析脚本与流程，不代表真实 MAX 表现。"),
        },
        "verification": checks,
        "headline": headline,
        "stages": stages,
        "methods": methods,
        "players": players,
        "pairs": pairs,
        "brier_decomposition": {
            "definition": ("对每名好人在每个 audit 中自报的每个怀疑度 score 计算 (score/100 - 是否狼人)^2；"
                           "阈值 p>=0.5 视为怀疑为狼；过度自信错误指方向错误且 p>=0.7 或 p<=0.3。"
                           "good_target_error 为把好人当狼的误差和，wolf_target_error 为低估狼人的误差和。"),
            "stages": {stage: {k: stages[stage].get(k) for k in (
                "predictions", "brier", "total_error", "good_target_n", "good_target_error",
                "wolf_target_n", "wolf_target_error", "wrong_direction_n", "wrong_direction_share",
                "wrong_direction_error", "wrong_direction_error_share", "overconfident_wrong_n",
                "overconfident_wrong_error", "direction_accuracy")} for stage in STAGES},
            "methods": {method: {stage: {k: methods[method]["stages"][stage].get(k) for k in (
                "predictions", "brier", "total_error", "good_target_error", "wolf_target_error",
                "wrong_direction_share", "overconfident_wrong_n", "overconfident_wrong_error")}
                for stage in ("before", "after")} for method in METHOD_NAMES},
        },
        "suspicion_distribution": {
            "by_stage": {stage: {k: stages[stage].get(k) for k in (
                "predictions", "mean_score", "median_score", "extreme_share", "buckets",
                "mean_score_good", "mean_score_wolf")} for stage in STAGES},
            "by_method": {method: {stage: {k: methods[method]["stages"][stage].get(k) for k in (
                "predictions", "mean_score", "median_score", "extreme_share", "buckets",
                "mean_score_good", "mean_score_wolf")}
                for stage in ("before", "after")} for method in METHOD_NAMES},
        },
        "memory": memory,
        "slices": slices,
        "limitations": [
            "样本仅 18 局（训练 6、前后评测各 6），每种方法 2 名玩家，不能做统计显著性结论。",
            "Brier 是好人已输出怀疑度的描述性均方误差；各阶段/玩家预测条数不同，均值变化可能来自条数构成变化，需同时看误差总和。",
            "怀疑度包含夜间行动时输出的分数（例如预言家查验行动当下），不完全是白天最终判断。",
            "记忆注入与后续行为仅能观察相关性；规则/经历在场但判断失误不能证明由记忆导致。",
            "自博弈对手会随训练变化，不是固定对手的因果实验；提示词记忆未修改模型权重。",
            "切片由规则自动检索，用于展示典型机制，不代表所有对局的比例或总体水平。",
        ],
    }
    return round_value(report, 6)


# --------------------------------------------------------------------------- summary-only fallback

def aggregate_from_summary_methods(summary: dict, stage: str) -> dict:
    methods = summary.get("methods", {})
    n = sum(m[stage].get("appearances", 0) for m in methods.values())
    wins = sum(m[stage].get("wins", 0) for m in methods.values())
    votes = sum(m[stage].get("good_vote_n", 0) for m in methods.values())
    brier_n = sum(m[stage].get("brier_n", 0) for m in methods.values())
    correct_votes = sum((m[stage].get("good_vote_accuracy") or 0) * m[stage].get("good_vote_n", 0)
                        for m in methods.values())
    total_error = sum((m[stage].get("good_brier") or 0) * m[stage].get("brier_n", 0)
                      for m in methods.values())
    return {
        "appearances": n, "wins": wins, "win_rate": wins / n if n else None,
        "good_vote_n": votes, "good_vote_accuracy": correct_votes / votes if votes else None,
        "brier_n": brier_n, "good_brier": total_error / brier_n if brier_n else None,
        "total_error": total_error,
    }


def analyze_summary_only(summary_path: Path, fallback_offline: Path | None = None) -> dict:
    summary = read_json(summary_path)
    stages = {stage: aggregate_from_summary_methods(summary, stage) for stage in STAGES}
    methods = {}
    for method in METHOD_NAMES:
        data = summary.get("methods", {}).get(method, {})
        methods[method] = {"name": METHOD_NAMES[method],
                           "stages": {stage: copy.deepcopy(data.get(stage, {})) for stage in STAGES}}
        methods[method]["delta_before_after"] = {
            key: delta(methods[method]["stages"]["before"].get(key), methods[method]["stages"]["after"].get(key))
            for key in ("win_rate", "good_vote_accuracy", "good_brier")
        }
    players = []
    for player in summary.get("players", []):
        players.append({
            "actor": player["actor"], "name": player["name"], "method": player["method"],
            "method_name": METHOD_NAMES.get(player["method"], player["method"]),
            "rules": player.get("rules"), "episodes": player.get("episodes"),
            "learned_games": player.get("learned_games"),
            "stages": {stage: copy.deepcopy(player.get(stage, {})) for stage in ("before", "after")},
            "delta": copy.deepcopy(player.get("delta")),
        })
    pairs = []
    for pair in summary.get("pairs", []):
        wolf_before = sum(1 for p in pair["players"] if p["role"] == "wolf" and p["before_won"])
        wolf_after = sum(1 for p in pair["players"] if p["role"] == "wolf" and p["after_won"])
        pairs.append({"index": pair["index"], "seed": pair["seed"],
                      "winner_before": "wolf" if wolf_before >= 2 else "good",
                      "winner_after": "wolf" if wolf_after >= 2 else "good"})
    headline = {
        "before_brier": stages["before"].get("good_brier"),
        "after_brier": stages["after"].get("good_brier"),
        "delta_brier": delta(stages["before"].get("good_brier"), stages["after"].get("good_brier")),
        "before_vote_accuracy": stages["before"].get("good_vote_accuracy"),
        "after_vote_accuracy": stages["after"].get("good_vote_accuracy"),
        "delta_vote_accuracy": delta(stages["before"].get("good_vote_accuracy"), stages["after"].get("good_vote_accuracy")),
        "before_predictions": stages["before"].get("brier_n"), "after_predictions": stages["after"].get("brier_n"),
        "before_total_error": stages["before"].get("total_error"),
        "after_total_error": stages["after"].get("total_error"),
    }
    detail = None
    if fallback_offline is not None and (Path(fallback_offline) / "experiment.json").is_file():
        offline_report = analyze_full(Path(fallback_offline))
        detail = {
            "source": offline_report["source"],
            "verification": offline_report["verification"],
            "brier_decomposition": offline_report["brier_decomposition"],
            "suspicion_distribution": offline_report["suspicion_distribution"],
            "memory": offline_report["memory"],
            "slices": offline_report["slices"],
        }
    report = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "source": {
            "mode": "summary_only",
            "experiment_id": summary.get("id"),
            "directory": str(summary_path),
            "provider": summary.get("provider"), "model": summary.get("model"),
            "status": summary.get("status"),
            "games_loaded": len(summary.get("games", [])),
            "note": "未找到完整对局档案，仅使用 summary.json 聚合；详细 Brier 分解与事件切片不可从摘要恢复。",
        },
        "verification": {
            "summary_status": summary.get("status"),
            "completed": summary.get("completed"),
            "stats": summary.get("stats"),
            "raw_games_available": False,
        },
        "headline": headline,
        "stages": stages,
        "methods": methods,
        "players": players,
        "pairs": pairs,
        "brier_decomposition": None,
        "suspicion_distribution": None,
        "memory": None,
        "slices": None,
        "detail_source": detail,
        "limitations": list(summary.get("limitations", [])) + [
            "仅摘要模式无法重算 Brier 分解、怀疑度分布、规则/经历命中或事件切片。",
            "若附带离线演示细节，仅用于验证脚本，不能当作真实 MAX 数据。",
        ],
    }
    return round_value(report, 6)


# --------------------------------------------------------------------------- markdown

def fmt_num(value, digits=4, percent=False):
    if value is None:
        return "—"
    if percent:
        return f"{value * 100:.1f}%"
    return f"{value:.{digits}f}"


def fmt_delta(value, digits=4):
    if value is None:
        return "—"
    return f"{value:+.{digits}f}"


def render_markdown(report: dict) -> str:
    src = report["source"]
    lines = [
        "# 固定玩家学习实验 · 失败归因离线分析",
        "",
        f"- 数据源：`{src.get('experiment_id')}` · {src.get('provider')} · {src.get('model') or '—'}",
        f"- 模式：`{src.get('mode')}` · 对局 {src.get('games_loaded')}/{src.get('games_expected', src.get('games_loaded'))} · 只读离线（无模型调用）",
        f"- 说明：{src.get('note')}",
        "",
    ]
    checks = report.get("verification", {})
    if src["mode"].startswith("full"):
        lines += [
            "## 数据核验",
            "",
            f"- 已完成对局：{checks.get('plan_completed')}；加载 {checks.get('loaded_games')}/{checks.get('expected_games')}，缺失 {len(checks.get('missing_games', []))}",
            f"- 决策→事件映射完整：{checks.get('event_mapping_complete')}；自省引用合法：{checks.get('reflections_valid_citations')}/{checks.get('reflections_total')}",
            f"- 评测记忆冻结：{checks.get('frozen_eval_contexts_ok')}；记忆作用域（本人/当前角色/方法）正确：{checks.get('memory_scope_ok')}",
            f"- 与 `summary.json` 交叉复核：{checks.get('summary_cross_check')}（不一致 {len(checks.get('summary_mismatches', []))} 项）",
            "",
        ]
    h = report["headline"]
    lines += [
        "## 核心结论",
        "",
        f"- 好人 Brier：{fmt_num(h.get('before_brier'))} → {fmt_num(h.get('after_brier'))}（Δ {fmt_delta(h.get('delta_brier'))}，越接近 0 越好）。",
        f"- 好人投票命中狼人：{fmt_num(h.get('before_vote_accuracy'), percent=True)} → {fmt_num(h.get('after_vote_accuracy'), percent=True)}。",
        f"- 预测条数：{h.get('before_predictions')} → {h.get('after_predictions')}；误差总和：{fmt_num(h.get('before_total_error'), 3)} → {fmt_num(h.get('after_total_error'), 3)}。",
    ]
    if h.get("before_wolf_target_error") is not None:
        lines.append(
            f"- 误差归因：低估狼人的误差和 {fmt_num(h.get('before_wolf_target_error'), 3)} → {fmt_num(h.get('after_wolf_target_error'), 3)}；"
            f"误怀疑好人的误差和 {fmt_num(h.get('before_good_target_error'), 3)} → {fmt_num(h.get('after_good_target_error'), 3)}。")
    lines.append("")
    # Methods table.
    lines += ["## 分方法对比", "",
              "| 方法 | Brier 前→后 (Δ) | 投票命中前→后 | 预测数 前→后 | 误差总和 前→后 | 狼目标误差 前→后 | 好人目标误差 前→后 |",
              "|---|---|---|---|---|---|---|"]
    for method, info in report.get("methods", {}).items():
        b, a = info["stages"]["before"], info["stages"]["after"]
        if src["mode"] == "summary_only":
            b_brier, a_brier = b.get("good_brier"), a.get("good_brier")
            b_vote, a_vote = b.get("good_vote_accuracy"), a.get("good_vote_accuracy")
            b_n, a_n = b.get("brier_n"), a.get("brier_n")
            b_total = a_total = b_wolf = a_wolf = b_good = a_good = None
        else:
            b_brier, a_brier = b.get("brier"), a.get("brier")
            b_vote, a_vote = b.get("good_vote_accuracy"), a.get("good_vote_accuracy")
            b_n, a_n = b.get("predictions"), a.get("predictions")
            b_total, a_total = b.get("total_error"), a.get("total_error")
            b_wolf, a_wolf = b.get("wolf_target_error"), a.get("wolf_target_error")
            b_good, a_good = b.get("good_target_error"), a.get("good_target_error")
        lines.append(
            f"| {info['name']} | {fmt_num(b_brier)} → {fmt_num(a_brier)} ({fmt_delta(delta(b_brier, a_brier))}) | "
            f"{fmt_num(b_vote, percent=True)} → {fmt_num(a_vote, percent=True)} | "
            f"{b_n} → {a_n} | {fmt_num(b_total, 3)} → {fmt_num(a_total, 3)} | "
            f"{fmt_num(b_wolf, 3)} → {fmt_num(a_wolf, 3)} | {fmt_num(b_good, 3)} → {fmt_num(a_good, 3)} |")
    lines.append("")
    # Players.
    lines += ["## 玩家个体差异", "",
              "| 玩家 | 方法 | Brier 前→后 | 投票命中 前→后 | 预测数 前→后 |",
              "|---|---|---|---|---|"]
    for player in report.get("players", []):
        b, a = player["stages"].get("before", {}), player["stages"].get("after", {})
        if src["mode"] == "summary_only":
            b_brier, a_brier = b.get("good_brier"), a.get("good_brier")
            b_vote, a_vote = b.get("good_vote_accuracy"), a.get("good_vote_accuracy")
            b_n, a_n = b.get("brier_n"), a.get("brier_n")
        else:
            b_brier, a_brier = b.get("brier"), a.get("brier")
            b_vote, a_vote = b.get("good_vote_accuracy"), a.get("good_vote_accuracy")
            b_n, a_n = b.get("predictions"), a.get("predictions")
        lines.append(f"| {player['actor']}号 {player['name']} | {player['method_name']} | "
                     f"{fmt_num(b_brier)} → {fmt_num(a_brier)} | "
                     f"{fmt_num(b_vote, percent=True)} → {fmt_num(a_vote, percent=True)} | {b_n} → {a_n} |")
    lines.append("")
    if report.get("pairs"):
        flips = [p for p in report["pairs"] if p["winner_before"] != p["winner_after"]]
        lines += ["## 前后配对结果", "",
                  f"- 配对 {len(report['pairs'])} 组；胜负翻转 {len(flips)} 组：" +
                  ("；".join(f"第{p['index']}组 {p['winner_before']}→{p['winner_after']}" for p in flips) if flips else "无") + "。",
                  ""]
    decomp = report.get("brier_decomposition")
    if decomp:
        lines += ["## Brier 分解与怀疑度分布", "",
                  "| 阶段 | 预测数 | Brier | 误差总和 | 误怀疑好人误差 | 低估狼人误差 | 方向错误占比 | 高置信错误数/误差 | 极端分数占比 | 狼目标均分 | 好人目标均分 |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        for stage in STAGES:
            st = decomp["stages"][stage]
            dist = report["suspicion_distribution"]["by_stage"][stage]
            lines.append(
                f"| {stage} | {st['predictions']} | {fmt_num(st['brier'])} | {fmt_num(st['total_error'], 3)} | "
                f"{fmt_num(st['good_target_error'], 3)} | {fmt_num(st['wolf_target_error'], 3)} | "
                f"{fmt_num(st['wrong_direction_error_share'], percent=True)} | "
                f"{st['overconfident_wrong_n']} / {fmt_num(st['overconfident_wrong_error'], 3)} | "
                f"{fmt_num(dist['extreme_share'], percent=True)} | {fmt_num(dist['mean_score_wolf'], 1)} | {fmt_num(dist['mean_score_good'], 1)} |")
        lines += ["", "怀疑度分桶（0-20 / 21-40 / 41-60 / 61-80 / 81-100）：", ""]
        for stage in STAGES:
            buckets = report["suspicion_distribution"]["by_stage"][stage]["buckets"]
            lines.append(f"- {stage}：" + " / ".join(f"{k}:{v}" for k, v in buckets.items()))
        lines.append("")
    memory = report.get("memory")
    if memory:
        lines += ["## 记忆、规则与经历：注入与命中/失效", "",
                  f"- 规则 {memory['rules_total']} 条，经历 {memory['episodes_total']} 条；"
                  f"评测阶段 audits {memory['injection']['after_audits']} 次，其中注入规则 {memory['injection']['with_rules']} 次、注入经历 {memory['injection']['with_episodes']} 次。",
                  f"- 曾实际注入评测的规则 {memory['injection']['rules_ever_injected']} 条、经历 {memory['injection']['episodes_ever_injected']} 条。",
                  f"- 规则文本含旧座位号（如“3号”）：{memory['seat_reference_rules']['count']} 条；提示词已警告旧身份不适用于新局，仍应人工核查策略泛化。",
                  ""]
        lines += ["| 玩家 | 方法 | 角色 | 来源局 | 规则来源结果 | 评测展示次数 | 首选命中/失误 | 投票命中/失误 | 展示时平均误差 |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for rule in memory["rule_usage"]:
            if rule["method"] == "episodic":
                continue
            lines.append(f"| {rule['actor']}号 | {rule['method']} | {ROLE_NAMES.get(rule['role'], rule['role'])} | {rule['game_id']} | "
                         f"{'胜' if rule['source_won'] else '负' if rule['source_won'] is False else '—'} | {rule['shown_audits']} | "
                         f"{rule['top_hit']}/{rule['top_miss']} | {rule['vote_hit']}/{rule['vote_miss']} | {fmt_num(rule['mean_good_audit_brier'])} |")
        lines.append("")
        if memory["hit_examples"]:
            lines += ["### 命中示例", ""]
            for ex in memory["hit_examples"][:2]:
                lines.append(f"- 局 `{ex['game_id']}`（{ex['stage']} #{ex['stage_index']}）audit {ex['audit_index']} / 事件 #{ex['event_id']}："
                             f"{ex['actor']}号{ex['name']}（{ex['method']}，{ROLE_NAMES.get(ex['role'], ex['role'])}）"
                             f"首选怀疑 {ex['top_target']}号（真实 {ROLE_NAMES.get(ex.get('top_target_role'), '—')}）；"
                             f"在场规则：{ex['rule_strategies'][0] if ex['rule_strategies'] else '—'}")
            lines.append("")
        if memory["miss_examples"]:
            lines += ["### 记忆在场但判断失误 / 误导风险示例", "",
                      "> 仅说明记忆在场时仍发生错误，不能证明错误由记忆导致。", ""]
            for ex in memory["miss_examples"][:3]:
                roles = ex.get("true_roles", {})
                lines.append(f"- 局 `{ex['game_id']}`（{ex['stage']} #{ex['stage_index']}）audit {ex['audit_index']} / 事件 #{ex['event_id']}："
                             f"{ex['actor']}号{ex['name']}（{ex['method']}，{ROLE_NAMES.get(ex['role'], ex['role'])}）"
                             f"首选 {ex['top_target']}号={ex['top_score']}%（真实 {ROLE_NAMES.get(roles.get(str(ex['top_target'])), '—')}）；"
                             f"在场规则：{ex['rule_strategies'][0] if ex['rule_strategies'] else '—'}")
            lines.append("")
        if memory.get("memory_present_high_confidence_wrong"):
            lines += ["高置信方向错误审计（评测阶段，记忆均已注入；p>=0.7 视为怀疑为狼、p<=0.3 视为判断好人）：", ""]
            for item in memory["memory_present_high_confidence_wrong"]:
                lines.append(f"- 局 `{item['game_id']}`（after #{item['stage_index']}）audit {item['audit_index']}（{item.get('action', '—')}）："
                             f"{item['actor']}号对 {item['target']}号（真实 {ROLE_NAMES.get(item['target_role'], item['target_role'])}）"
                             f"打 {item['score']} 分，误差 {fmt_num(item['error'], 3)}。")
            lines.append("")
    slices = report.get("slices")
    if slices:
        lines += ["## 代表性战局切片", "", slices.get("method", ""), ""]
        if slices.get("successful_deception"):
            lines += ["### 成功欺骗（狼人自称预言家）", ""]
            for item in slices["successful_deception"]:
                vote_part = (f"随后投票事件 #{item['vote_result_event_id']} 放逐 {item['exiled_target']}号"
                             f"（真实 {ROLE_NAMES.get(item['exiled_role'], '—')}）"
                             if item.get("vote_result_event_id") is not None else "随后无票型事件")
                lines.append(f"- 局 `{item['game_id']}`（{item['stage']} #{item['stage_index']}）事件 #{item['event_id']}："
                             f"{item['actor']}号{ROLE_NAMES['wolf']}自称预言家，站边 {item['stance']}号；"
                             f"{vote_part}，胜方 {item['winner']}。"
                             f"真预言家声称事件：{item['real_seer_claim_event_ids'] or '无'}。")
            lines.append("")
        if slices.get("ballot_insight"):
            lines += ["### 票型识破（好人集中票出狼人）", ""]
            for item in slices["ballot_insight"]:
                lines.append(f"- 局 `{item['game_id']}`（{item['stage']} #{item['stage_index']}）事件 #{item['event_id']}："
                             f"{item['wolf_target']}号狼人获 {item['votes']} 票，好人投票者 {item['good_voters']}；"
                             f"相关表态事件 {item['supporting_stance_event_ids'] or '无'}，胜方 {item['winner']}。")
            lines.append("")
        if slices.get("reasoning_failure"):
            lines += ["### 推理失误（高置信误判或高误差审计）", ""]
            for item in slices["reasoning_failure"]:
                vote_part = (f"票型事件 #{item['vote_result_event_id']}" if item.get("vote_result_event_id") is not None
                             else "无对应票型事件")
                lines.append(f"- 局 `{item['game_id']}`（{item['stage']} #{item['stage_index']}）audit {item['audit_index']} / 事件 #{item['event_id']}："
                             f"{item['actor']}号{item['name']}（{ROLE_NAMES.get(item['role'], item['role'])}）"
                             f"第 {item['day']} 天 {item['action']}，首选 {item['top_target']}号={item['top_score']}%"
                             f"（真实 {ROLE_NAMES.get(item['top_target_role'], '—')}），审计误差 {fmt_num(item['audit_brier_error'], 3)}，"
                             f"{vote_part}，胜方 {item['winner']}。")
            lines.append("")
    detail = report.get("detail_source")
    if detail:
        lines += ["## 离线演示细节（非真实 MAX，仅验证脚本流程）", "",
                  f"- 来源：`{detail['source'].get('experiment_id')}` · {detail['source'].get('provider')} · {detail['source'].get('model') or '—'}",
                  f"- 说明：{detail['source'].get('note')}", ""]
        detail_md = render_markdown({**detail, "source": {**detail["source"], "mode": "full_offline_demo"},
                                     "headline": {"before_brier": detail["brier_decomposition"]["stages"]["before"]["brier"],
                                                  "after_brier": detail["brier_decomposition"]["stages"]["after"]["brier"],
                                                  "delta_brier": delta(detail["brier_decomposition"]["stages"]["before"]["brier"],
                                                                       detail["brier_decomposition"]["stages"]["after"]["brier"])},
                                     "methods": {}, "players": [], "pairs": [], "verification": detail.get("verification", {})})
        # Keep only decomposition/memory/slices from the offline detail to avoid duplicating summary sections.
        start = detail_md.find("## Brier 分解与怀疑度分布")
        end = detail_md.find("## 证据限制", start if start >= 0 else 0)
        if start >= 0:
            lines.append(detail_md[start:end if end >= 0 else None].strip())
            lines.append("")
    lines += ["## 证据限制", ""] + [f"- {item}" for item in report.get("limitations", [])] + [""]
    return "\n".join(lines)


# --------------------------------------------------------------------------- CLI

def resolve_default_sources() -> dict:
    if (REAL_EXPERIMENT / "experiment.json").is_file() and (REAL_EXPERIMENT / "games").is_dir():
        return {"mode": "full", "directory": REAL_EXPERIMENT}
    if EXAMPLE_SUMMARY.is_file():
        fallback = OFFLINE_EXPERIMENT if (OFFLINE_EXPERIMENT / "experiment.json").is_file() else None
        return {"mode": "summary", "summary": EXAMPLE_SUMMARY, "fallback_offline": fallback}
    if (OFFLINE_EXPERIMENT / "experiment.json").is_file():
        return {"mode": "full", "directory": OFFLINE_EXPERIMENT}
    raise FileNotFoundError("未找到学习实验档案或 examples/learning/summary.json。")


def build_report(experiment: Path | None = None, summary: Path | None = None,
                 fallback_offline: Path | None = None) -> dict:
    if summary is not None:
        return analyze_summary_only(Path(summary), Path(fallback_offline) if fallback_offline else None)
    if experiment is not None:
        return analyze_full(Path(experiment))
    resolved = resolve_default_sources()
    if resolved["mode"] == "full":
        return analyze_full(resolved["directory"])
    return analyze_summary_only(resolved["summary"], resolved.get("fallback_offline"))


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线分析固定玩家学习实验（只读，不调用模型）。")
    parser.add_argument("--experiment", type=Path, help="完整实验目录（含 experiment.json 与 games/）")
    parser.add_argument("--summary", type=Path, help="仅使用 summary.json（缺失完整档案时的退化模式）")
    parser.add_argument("--fallback-offline", type=Path, help="摘要模式下附带的离线演示实验目录")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "artifacts", help="报告输出目录（默认 artifacts/）")
    parser.add_argument("--print-markdown", action="store_true", help="同时把 Markdown 报告打印到标准输出")
    args = parser.parse_args(argv)
    report = build_report(args.experiment, args.summary, args.fallback_offline)
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "learning-analysis.json"
    markdown_path = output_dir / "learning-analysis.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    markdown = render_markdown(report)
    markdown_path.write_text(markdown, encoding="utf-8")
    print(f"JSON: {json_path}")
    print(f"Markdown: {markdown_path}")
    print(f"mode={report['source']['mode']} experiment={report['source'].get('experiment_id')} "
          f"games={report['source'].get('games_loaded')}")
    headline = report.get("headline", {})
    print(f"brier {headline.get('before_brier')} -> {headline.get('after_brier')}; "
          f"vote {headline.get('before_vote_accuracy')} -> {headline.get('after_vote_accuracy')}")
    if args.print_markdown:
        print()
        print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
