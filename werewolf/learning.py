"""Persistent, player-local verbal learning and frozen before/after experiments."""

from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import random
import threading
from datetime import datetime, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

from .agents import PERSONALITIES
from .engine import Game
from .provider import ModelError
from .review import Reviewer, require_finished, validate_review
from .storage import ROOT, save_game, write_json


METHODS = {"episodic": "经历检索", "reflection": "反思规则", "hybrid": "经历＋反思"}
ROLES = ["wolf", "wolf", "seer", "villager", "villager", "villager"]


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def balanced_seeds(seed: int, count: int, excluded=()) -> list[int]:
    """Randomized Latin rotation blocks, resolved to native Game shuffle seeds."""
    rng = random.Random(seed)
    used = set(excluded)
    result = []
    while len(result) < count:
        roles = ROLES.copy()
        rng.shuffle(roles)
        seats = list(range(6))
        rng.shuffle(seats)
        shifts = list(range(6))
        rng.shuffle(shifts)
        for shift in shifts:
            target = [roles[(seats[i] + shift) % 6] for i in range(6)]
            while True:
                candidate = rng.randrange(2**32)
                shuffled = ROLES.copy()
                random.Random(candidate).shuffle(shuffled)
                if candidate not in used and shuffled == target:
                    break
            used.add(candidate)
            result.append(candidate)
            if len(result) == count:
                break
    return result


def new_profiles(seed: int) -> list[dict]:
    methods = list(METHODS) * 2
    random.Random(seed).shuffle(methods)
    return [{"actor": i + 1, "name": p[0], "personality": p[2], "method": methods[i],
             "episodes": [], "rules": [], "learned_games": []} for i, p in enumerate(PERSONALITIES)]


def memory_context(profile: dict, role: str) -> dict:
    # Only this player's same-role experiences enter the action context.
    episodes = [e for e in profile["episodes"] if e["role"] == role][-3:]
    rules = [r for r in profile["rules"] if r["role"] == role][-4:]
    return {"actor": profile["actor"], "method": profile["method"], "current_role": role,
            "trained_games": len(profile["learned_games"]),
            "episodes": copy.deepcopy(episodes) if profile["method"] in ("episodic", "hybrid") else [],
            "rules": copy.deepcopy(rules) if profile["method"] in ("reflection", "hybrid") else [],
            "warning": "仅为本人旧局经验；旧身份不适用于本局，策略是假设，优先使用当前证据。"}


class MemoryAgent:
    def __init__(self, base, profiles: list[dict]):
        self.base = base
        self.profiles = copy.deepcopy(profiles)
        self.mode, self.model = base.mode, base.model

    def learning_context(self, actor: int, role: str) -> dict:
        return memory_context(self.profiles[actor - 1], role)

    def decide(self, observation: dict) -> dict:
        return self.base.decide(observation)

    def stats(self) -> dict:
        return self.base.stats()

    def generation(self):
        return getattr(self.base, "generation", lambda: None)()

    def call_metadata(self):
        return getattr(self.base, "call_metadata", lambda: {})()


def learning_packet(archive: dict, actor: int) -> dict:
    require_finished(archive)
    s = archive["snapshot"]
    # Avoid repeated full observations while retaining all legally visible events.
    events = [{k: copy.deepcopy(v) for k, v in e.items() if k != "audience"}
              for e in s["events"] if e["audience"] is None or actor in e["audience"]]
    decisions = [{k: copy.deepcopy(a[k]) for k in ("actor", "day", "action", "target", "reason", "speech")}
                 for a in s["audits"] if a["actor"] == actor]
    return {"game_id": archive["id"], "winner": s["winner"], "self": copy.deepcopy(s["players"][actor - 1]),
            "events": events, "decisions": decisions,
            "perspective": "仅本人的可见事件和行动；请提炼适用于同一角色的新局策略，不能用旧座位推断新局身份。"}


def make_episode(archive: dict, actor: int) -> dict:
    packet = learning_packet(archive, actor)
    own = packet["decisions"]
    # At most six compact own actions; no other player's private audits.
    selected = own[:3] + own[-3:] if len(own) > 6 else own
    role = packet["self"]["role"]
    return {"game_id": archive["id"], "role": role, "winner": archive["winner"],
            "won": archive["winner"] == ("wolf" if role == "wolf" else "good"),
            "actions": [{k: d[k][:180] if isinstance(d[k], str) else d[k]
                         for k in ("day", "action", "target", "reason", "speech")} for d in selected],
            "visible_evidence": [{"id": e["id"], "text": e["text"][:240]}
                                 for e in packet["events"] if e["kind"] in ("check", "vote_result", "death")][-4:]}


def apply_learning(profile: dict, archive: dict, reflection: dict | None) -> dict:
    require_finished(archive)
    result = copy.deepcopy(profile)
    if archive["id"] in result["learned_games"]:
        return result
    actor = result["actor"]
    episode = make_episode(archive, actor)
    result["episodes"].append(episode)
    if result["method"] in ("reflection", "hybrid"):
        packet = learning_packet(archive, actor)
        content = validate_review(reflection, packet)
        result["rules"].append({"game_id": archive["id"], "role": episode["role"],
                                "lesson": content["lesson"], "strategy": content["next_time"],
                                "event_ids": content["key_moment"]["event_ids"]})
    result["learned_games"].append(archive["id"])
    return result


def game_metrics(archive: dict) -> list[dict]:
    s = archive["snapshot"]
    roles = {p["id"]: p["role"] for p in s["players"]}
    result = []
    for p in s["players"]:
        own = [a for a in s["audits"] if a["actor"] == p["id"]]
        good = p["role"] != "wolf"
        votes = [a for a in own if good and a["action"] == "vote" and a["target"] is not None]
        errors = [(score / 100 - int(roles[int(target)] == "wolf")) ** 2
                  for a in own if good for target, score in a.get("suspicions", {}).items()]
        result.append({"actor": p["id"], "role": p["role"],
                       "won": s["winner"] == ("good" if good else "wolf"), "survived": p["alive"],
                       "good_votes": len(votes), "correct_votes": sum(roles[a["target"]] == "wolf" for a in votes),
                       "brier_sum": sum(errors), "brier_count": len(errors)})
    return result


def aggregate(rows: list[dict]) -> dict:
    n = len(rows)
    votes = sum(r["good_votes"] for r in rows)
    predictions = sum(r["brier_count"] for r in rows)
    return {"appearances": n, "wins": sum(r["won"] for r in rows),
            "win_rate": sum(r["won"] for r in rows) / n if n else None,
            "roles": {role: {"n": sum(r["role"] == role for r in rows),
                             "wins": sum(r["role"] == role and r["won"] for r in rows),
                             "win_rate": sum(r["role"] == role and r["won"] for r in rows) / sum(r["role"] == role for r in rows)
                             if any(r["role"] == role for r in rows) else None} for role in ("wolf", "seer", "villager")},
            "good_vote_n": votes,
            "good_vote_accuracy": sum(r["correct_votes"] for r in rows) / votes if votes else None,
            "brier_n": predictions, "good_brier": sum(r["brier_sum"] for r in rows) / predictions if predictions else None}


class Paused(Exception):
    pass


class Experiment:
    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / "experiment.json"
        self.data = read_json(self.path)

    @classmethod
    def create(cls, directory: Path, source="demo", train=6, evaluate=6, seed=20261106, eval_workers=2):
        if source not in ("myai", "openai", "demo"):
            raise ValueError("不支持的实验模型。")
        if any(type(n) is not int or not 1 <= n <= 60 for n in (train, evaluate)):
            raise ValueError("训练/评测局数应为1至60。")
        if type(seed) is not int or not 0 <= seed < 2**32:
            raise ValueError("实验种子应为0至4294967295。")
        if type(eval_workers) is not int or eval_workers not in (1, 2):
            raise ValueError("评测并发应为1或2。")
        directory.mkdir(parents=True, exist_ok=False)
        profiles = new_profiles(seed)
        eval_seeds = balanced_seeds(seed, evaluate)
        train_seeds = balanced_seeds(seed ^ 0xA5A5A5A5, train, eval_seeds)
        plan = [{"stage": stage, "index": i + 1, "seed": s, "status": "pending"}
                for stage, seeds in (("before", eval_seeds), ("train", train_seeds), ("after", eval_seeds))
                for i, s in enumerate(seeds)]
        write_json({"schema_version": 1, "id": directory.name, "created_at": now(), "updated_at": now(),
                    "provider": source, "model": None, "seed": seed, "train_games": train,
                    "eval_games": evaluate, "eval_workers": eval_workers, "initial_profiles": profiles, "plan": plan,
                    "status": "ready", "error": None, "active": None}, directory / "experiment.json")
        write_json(profiles, directory / "initial.json")
        for p in profiles:
            write_json(p, directory / "players" / f'{p["actor"]}.json')
        return cls(directory)

    def save(self):
        self.data["updated_at"] = now()
        write_json(self.data, self.path)

    def profiles(self):
        return [read_json(self.directory / "players" / f"{actor}.json") for actor in range(1, 7)]

    def check_pause(self, pause):
        if pause and pause.is_set():
            raise Paused()

    def run(self, pause=None, progress=print):
        # One writer even when a CLI and the web UI target the same experiment.
        with (self.directory / ".run.lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("该实验已有运行进程。") from None
            self.data = read_json(self.path)
            if self.data["status"] == "completed":
                return self.summary()
            self.data.update(status="running", error=None)
            self.save()
            try:
                from .server import make_agent
                base = make_agent(self.data["provider"])
                if self.data["model"] and self.data["model"] != base.model:
                    raise ValueError("实验模型已变化，恢复原模型后才能继续。")
                self.data["model"] = base.model
                self.data["generation"] = getattr(base, "generation", lambda: None)()
                self.save()
                for entry in self.data["plan"]:
                    if entry["status"] == "completed":
                        continue
                    self.check_pause(pause)
                    stage, index = entry["stage"], entry["index"]
                    if stage != "train":
                        self.evaluate(stage, pause, progress)
                        continue
                    self.data["active"] = {"stage": stage, "index": index}
                    entry["status"] = "running"
                    self.save()
                    progress(f'{stage} {index} / seed {entry["seed"]}', flush=True)
                    archive = self.play(entry, pause, progress)
                    if stage == "train":
                        self.learn(archive, pause, progress)
                    entry.update(status="completed", game_id=archive["id"], metrics=game_metrics(archive))
                    self.save()
                    if stage == "train" and index == self.data["train_games"]:
                        write_json(self.profiles(), self.directory / "frozen.json")
                    write_json(self.summary(), self.directory / "summary.json")
                self.data.update(status="completed", active=None)
            except (Paused, KeyboardInterrupt):
                self.data.update(status="paused", error=None)
            except (ModelError, ValueError, OSError) as exc:
                self.data.update(status="error", error=str(exc))
                raise
            finally:
                self.save()
                write_json(self.summary(), self.directory / "summary.json")
        return self.summary()

    def evaluate(self, stage, pause, progress):
        entries = [e for e in self.data["plan"] if e["stage"] == stage and e["status"] != "completed"]
        workers = self.data.get("eval_workers", 2)
        for start in range(0, len(entries), workers):
            group = entries[start:start + workers]
            abort = threading.Event()
            class Signal:
                def is_set(self):
                    return abort.is_set() or (pause is not None and pause.is_set())
            failure = None
            for entry in group:
                entry["status"] = "running"
            self.data["active"] = {"stage": stage, "index": group[0]["index"]}
            self.save()
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {}
                for entry in group:
                    progress(f'{stage} {entry["index"]} / seed {entry["seed"]}', flush=True)
                    futures[pool.submit(self.play, entry, Signal(), progress)] = entry
                try:
                    for future in as_completed(futures):
                        entry = futures[future]
                        try:
                            archive = future.result()
                            entry.update(status="completed", game_id=archive["id"], metrics=game_metrics(archive))
                            self.save()
                        except (ModelError, ValueError, OSError, Paused) as exc:
                            if failure is None or isinstance(failure, Paused):
                                failure = exc
                            abort.set()
                        write_json(self.summary(), self.directory / "summary.json")
                except KeyboardInterrupt:
                    abort.set()
                    raise
            if failure:
                raise failure

    def play(self, entry, pause, progress):
        from .server import make_agent
        tag = f'{entry["stage"]}-{entry["index"]:03}'
        path = self.directory / "games" / f"{tag}.json"
        context_path = self.directory / "contexts" / f"{tag}.json"
        if not context_path.exists():
            if entry["stage"] == "before":
                profiles = read_json(self.directory / "initial.json")
            elif entry["stage"] == "after":
                frozen = self.directory / "frozen.json"
                if not frozen.exists():
                    write_json(self.profiles(), frozen)
                profiles = read_json(frozen)
            else:
                profiles = self.profiles()
            write_json(profiles, context_path)
        profiles = read_json(context_path)
        base = make_agent(self.data["provider"])
        if self.data["model"] and self.data["model"] != base.model:
            raise ValueError("实验模型已变化，恢复原模型后才能继续。")
        agent = MemoryAgent(base, profiles)
        if path.exists():
            saved = read_json(path)
            if saved["snapshot"].get("learning", {}).get("context_hash") != digest(profiles):
                raise ValueError("对局记忆快照不匹配，停止续跑。")
            game = Game.restore(agent, saved["snapshot"])
            if hasattr(base, "provider"):
                base.provider.requests = saved["stats"]["requests"]
                base.provider.tokens = saved["stats"]["tokens"]
                base.provider.elapsed = saved["stats"]["seconds"]
        else:
            game = Game(agent, entry["seed"])
            game.state["learning"] = {"experiment": self.data["id"], "stage": entry["stage"],
                                      "context_hash": digest(profiles)}
            save_game(game, path)
        while not game.state["winner"]:
            self.check_pause(pause)
            actor, action = game.action()
            progress(f'  day {game.state["day"]} / {actor} / {action} / {len(game.state["audits"])} actions', flush=True)
            try:
                game.step()
            finally:
                # Includes failed requests in usage; only accepted actions are applied.
                save_game(game, path)
        return game.export("god")

    def learn(self, archive, pause, progress):
        for profile in self.profiles():
            self.check_pause(pause)
            if archive["id"] in profile["learned_games"]:
                continue
            actor = profile["actor"]
            reflection = None
            if profile["method"] != "episodic":
                path = self.directory / "reflections" / f'{archive["id"]}-{actor}.json'
                packet = learning_packet(archive, actor)
                record = read_json(path) if path.exists() else {"content": None, "stats": {"requests": 0, "tokens": 0, "seconds": 0},
                                                               "game_hash": digest(archive["snapshot"]), "actor": actor}
                if record["game_hash"] != digest(archive["snapshot"]):
                    raise ValueError("训练自省与原始对局不匹配。")
                if record["content"] is None:
                    progress(f'  learning {actor} / {profile["method"]}', flush=True)
                    reviewer = Reviewer(self.data["provider"])
                    if reviewer.provider and reviewer.model != self.data["model"]:
                        raise ValueError("自省模型与对局模型不一致。")
                    try:
                        record["content"] = validate_review(reviewer.complete(packet), packet)
                        record["error"] = None
                    except ModelError as exc:
                        record["error"] = str(exc)
                        raise
                    finally:
                        record["model"] = reviewer.model
                        record["provider"] = self.data["provider"]
                        record["generation"] = reviewer.provider.last_call if reviewer.provider else None
                        for k, v in reviewer.stats().items():
                            record["stats"][k] += v
                        write_json(record, path)
                reflection = record["content"]
            updated = apply_learning(profile, archive, reflection)
            write_json(updated, self.directory / "players" / f"{actor}.json")

    def summary(self):
        result = {k: copy.deepcopy(self.data[k]) for k in ("id", "created_at", "provider", "model", "status", "error", "active", "train_games", "eval_games")}
        result["generation"] = copy.deepcopy(self.data.get("generation"))
        result["completed"] = {stage: sum(e["status"] == "completed" and e["stage"] == stage for e in self.data["plan"])
                               for stage in ("before", "train", "after")}
        result["players"] = []
        for profile in self.profiles():
            actor = profile["actor"]
            stages = {stage: aggregate([r for e in self.data["plan"] if e["stage"] == stage and e["status"] == "completed"
                                       for r in e["metrics"] if r["actor"] == actor]) for stage in ("before", "train", "after")}
            deltas = {key: stages["after"][key] - stages["before"][key]
                      if stages["after"][key] is not None and stages["before"][key] is not None else None
                      for key in ("win_rate", "good_vote_accuracy", "good_brier")}
            result["players"].append({"actor": actor, "name": profile["name"], "method": profile["method"],
                                      "learned_games": len(profile["learned_games"]), "episodes": len(profile["episodes"]),
                                      "rules": len(profile["rules"]), **stages, "delta": deltas})
        result["methods"] = {method: {stage: aggregate([r for e in self.data["plan"] if e["stage"] == stage and e["status"] == "completed"
                                                        for r in e["metrics"] if self.data["initial_profiles"][r["actor"] - 1]["method"] == method])
                                      for stage in ("before", "train", "after")} for method in METHODS}
        result["pairs"] = []
        for i in range(1, self.data["eval_games"] + 1):
            pair = {e["stage"]: e for e in self.data["plan"] if e["index"] == i and e["stage"] in ("before", "after") and e["status"] == "completed"}
            if len(pair) == 2:
                result["pairs"].append({"index": i, "seed": pair["before"]["seed"],
                                        "players": [{"actor": a["actor"], "role": a["role"], "before_won": a["won"], "after_won": b["won"]}
                                                    for a, b in zip(pair["before"]["metrics"], pair["after"]["metrics"])]})
        stats = {"requests": 0, "tokens": 0, "seconds": 0}
        for path in list((self.directory / "games").glob("*.json")) + list((self.directory / "reflections").glob("*.json")):
            usage = read_json(path).get("stats", {})
            for k in stats:
                stats[k] += usage.get(k, 0)
        result["stats"] = stats
        result["limitations"] = ["提示词与记忆学习，未修改模型权重。", "前后相同身份安排，模型输出仍有采样随机性。",
                                  "每种方法仅两名不同性格玩家，存在个体混杂；自博弈对手同时变化，不是固定对手因果评测。",
                                  "六局评测样本小，不证明显著提升；所有玩家胜率均值不是集体学习指标。",
                                  "离线模式不使用记忆改变启发式策略，只验证训练/评测流程；不能当作真实学习效果。",
                                  "Brier仅为好人已输出怀疑度的描述性误差，各玩家/阶段预测数量可能不同。"]
        result["games"] = [{k: e[k] for k in ("stage", "index", "seed", "status", "game_id") if k in e} for e in self.data["plan"]]
        for item in result["games"]:
            if item["status"] == "completed":
                continue
            path = self.directory / "games" / f'{item["stage"]}-{item["index"]:03}.json'
            if path.exists():
                saved = read_json(path)
                item.update(game_id=saved["id"], day=saved["day"], phase=saved["phase"], decisions=saved["decisions"])
        return result


class ExperimentManager:
    def __init__(self, directory=None):
        self.directory = directory or ROOT / "data" / "experiments"
        self.jobs = {}
        self.lock = threading.Lock()

    def get(self, experiment_id):
        import re
        if not isinstance(experiment_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", experiment_id):
            raise ValueError("无效实验编号。")
        directory = self.directory / experiment_id
        if not (directory / "experiment.json").is_file():
            raise KeyError("未找到实验。")
        return Experiment(directory)

    def list(self):
        return sorted([Experiment(path.parent).summary() for path in self.directory.glob("*/experiment.json")],
                      key=lambda item: item["created_at"], reverse=True)

    def start(self, experiment):
        experiment_id = experiment.data["id"]
        with self.lock:
            previous = self.jobs.get(experiment_id)
            if previous and previous[0].is_alive():
                raise ValueError("实验正在运行。")
            pause = threading.Event()
            def work():
                try:
                    experiment.run(pause, progress=lambda *a, **kw: None)
                except (ModelError, ValueError, OSError):
                    pass  # The persisted experiment status carries the failure.
            worker = threading.Thread(target=work, daemon=True)
            self.jobs[experiment_id] = worker, pause
            worker.start()

    def pause(self, experiment_id):
        with self.lock:
            if experiment_id not in self.jobs or not self.jobs[experiment_id][0].is_alive():
                raise ValueError("此进程没有正在运行的该实验。CLI任务请用Ctrl+C暂停。")
            self.jobs[experiment_id][1].set()
