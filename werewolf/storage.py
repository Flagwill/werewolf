"""Local full-fidelity archives. Export filtering stays in the engine."""

import fcntl
import json
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .arena import ArenaAgent
from .engine import Game
from .provider import ModelError


ROOT = Path(__file__).resolve().parent.parent


def save_game(game: Game, path: Path) -> None:
    write_json(game.export("god"), path)


def write_json(value: dict | list, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     suffix=".tmp", delete=False) as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path)


@contextmanager
def arena_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ModelError("另一进程正在推进该局，请等待其暂停。") from None
        yield


def start_arena(game, path):
    with arena_lock(path):
        if path.exists():
            raise ValueError("目标档案已存在，请使用 --resume 或指定新路径。")
        save_game(game, path)


def change_provider(game: Game, path: Path, seat: int, provider: str, protocol: str | None = None) -> Game:
    """Explicit operator change for a failed seat. Never called by the play loop."""
    with arena_lock(path):
        s = game.state
        if json.loads(path.read_text(encoding="utf-8"))["snapshot"] != s:
            raise ModelError("档案已更新，请重新检查断点。")
        if (game.agent.mode != "arena" or game.action()[0] != seat or not s["interruptions"]
                or s["interruptions"][-1]["index"] != len(s["audits"]) + 1
                or s["interruptions"][-1].get("unconfirmed")):
            raise ValueError("只可显式调整当前失败座位的供应商。")
        rows = [row.copy() for row in s["lineup"]]
        row = rows[seat - 1]
        previous_protocol = row.get("protocol", "chat")
        # The former Micu Gemini adapter used a CLI transport for a chat binding.
        transport = game.agent.metadata(seat)["protocol"]
        failed = s["interruptions"][-1]["generation"]
        if ((row["provider"], previous_protocol) == (provider, protocol or previous_protocol)
                or (row["provider"], transport) != (failed["provider"], failed["protocol"])
                or any(c["after_interruptions"] == len(s["interruptions"]) for c in s.get("provider_changes", []))):
            raise ValueError("请选择与本次失败不同的供应商或协议，且每次失败只能变更一次。")
        change = {"seat": seat, "index": len(s["audits"]) + 1, "after_interruptions": len(s["interruptions"]),
                  "previous": row["provider"], "provider": provider}
        if protocol and protocol != previous_protocol:
            change.update(previous_protocol=previous_protocol, protocol=protocol)
            row["protocol"] = protocol
        row["provider"] = provider
        agent = ArenaAgent(rows, s["generation"])
        new_transport = agent.metadata(seat)["protocol"]
        if transport != previous_protocol or new_transport != row.get("protocol", "chat"):
            change.update(previous_transport=transport, transport=new_transport)
        agent.restore_usage(s)
        updated = Game.restore(agent, s)
        updated.state.setdefault("initial_lineup", updated.state["lineup"])
        updated.state.setdefault("provider_changes", []).append(change)
        updated.state["lineup"] = rows
        save_game(updated, path)
        return updated


def pause_arena(game: Game, path: Path, reason: str):
    with arena_lock(path):
        if json.loads(path.read_text(encoding="utf-8"))["snapshot"] != game.state:
            raise ModelError("档案已更新，暂停未覆盖最新进度。")
        game.state["pause_reason"] = reason
        save_game(game, path)


def arena_step(game: Game, path: Path):
    """Serialize callers, journal an attempt, then replace it with one committed action."""
    with arena_lock(path):
        s = game.state
        if json.loads(path.read_text(encoding="utf-8"))["snapshot"] != s:
            raise ModelError("档案已由其他进程更新，请重新加载最新断点。")
        if s["winner"]:
            return
        actor, action = game.action()
        attempt = {"index": len(s["audits"]) + 1, "actor": actor, "action": action,
                   "day": s["day"], "phase": s["phase"], "generation": game.agent.metadata(actor),
                   "unconfirmed": True, "error": "请求未确认完成（在途或进程中断），用量未知。"}
        s.pop("pause_reason", None)
        s["interruptions"].append(attempt)
        save_game(game, path)
        s["interruptions"].pop()
        try:
            game.step()
        except (Exception, KeyboardInterrupt) as exc:
            message = "用户中断当前请求。" if isinstance(exc, KeyboardInterrupt) else (
                str(exc) if isinstance(exc, ModelError) else "模型行动执行异常，已暂停。")
            if game.agent.current == actor:
                attempt["generation"] = game.agent.call_metadata()
            attempt.update(error=message, unconfirmed=False)
            s["interruptions"].append(attempt)
            save_game(game, path)
            raise ModelError(message) from None
        save_game(game, path)


class RecordedAgent:
    def __init__(self, archive: dict):
        self.mode = archive["provider"]
        self.lineup = archive["snapshot"].get("initial_lineup", archive["snapshot"].get("lineup"))
        self.model = archive["model"]
        self.records = archive["snapshot"]["audits"]
        self.position = 0
        self.decisions = iter(self.records)
        self.usage = archive.get("stats", {})
        self.parameters = archive.get("snapshot", {}).get("generation")
        self.current = {}

    def _next_record(self, observation: dict) -> dict:
        decision = next(self.decisions)
        self.position += 1
        self.current = decision
        if decision["actor"] != observation["self"]["id"] or decision["action"] != observation["action"]:
            raise ValueError("回放记录与规则版本不兼容。")
        return decision

    def decide(self, observation: dict) -> dict:
        return self._next_record(observation)

    def consume_human(self, observation: dict) -> dict:
        """Advance the recorded cursor for a human-seat decision without calling a model."""
        return self._next_record(observation)

    def learning_context(self, actor, role):
        if self.position < len(self.records):
            return self.records[self.position].get("observation", {}).get("private", {}).get("long_term_memory")
        return None

    def stats(self) -> dict:
        return self.usage

    def generation(self) -> dict | None:
        return self.parameters

    def call_metadata(self) -> dict:
        return self.current.get("generation", {})


def replay(archive: dict, cursor: int | None = None) -> Game:
    total = len(archive["snapshot"]["audits"])
    cursor = total if cursor is None else max(0, min(cursor, total))
    snapshot = archive["snapshot"]
    agent = RecordedAgent(archive)
    human_seat = snapshot.get("human_seat")
    game = Game(agent, archive["seed"], archive["discussion_rounds"], archive["strategy"],
                snapshot.get("ruleset", "classic"), human_seat=human_seat)
    game.state.update(id=archive["id"], created_at=archive["created_at"])
    if "learning" in archive["snapshot"]:
        game.state["learning"] = archive["snapshot"]["learning"].copy()
    if agent.mode == "arena":
        for change in archive["snapshot"].get("provider_changes", []):
            if change["index"] > cursor and cursor != total:
                break
            row = game.state["lineup"][change["seat"] - 1]
            if row["provider"] != change["previous"]:
                raise ValueError("供应商变更记录不一致。")
            game.state.setdefault("initial_lineup", agent.lineup)
            game.state.setdefault("provider_changes", []).append(change)
            row["provider"] = change["provider"]
            if "protocol" in change:
                if row.get("protocol", "chat") != change["previous_protocol"]:
                    raise ValueError("协议变更记录不一致。")
                row["protocol"] = change["protocol"]
        if cursor == total and "pause_reason" in archive["snapshot"]:
            game.state["pause_reason"] = archive["snapshot"]["pause_reason"]
        game.state["interruptions"] = [i for i in archive["snapshot"]["interruptions"]
                                       if i["index"] <= cursor or cursor == total]
    for _ in range(cursor):
        if game.is_human_turn():
            actor = game.state["queue"][0]
            observation = game.observation(actor)
            game.step(agent.consume_human(observation), human=True)
        else:
            game.step()
    return game


class ArchiveStore:
    def __init__(self, directory: Path | None = None, examples: Path | None = None):
        self.directory = directory or ROOT / "data"
        self.examples = examples or ROOT / "examples"

    def files(self) -> list[Path]:
        return (list(self.directory.glob("*.json")) + list(self.examples.glob("*.json"))
                + list(self.directory.glob("experiments/*/games/*.json")))

    def list(self) -> list[dict]:
        results = {}
        for path in self.files():
            try:
                archive = json.loads(path.read_text(encoding="utf-8"))
                if "snapshot" not in archive:
                    continue
                results[archive["id"]] = {k: archive[k] for k in ("id", "created_at", "seed", "provider", "model", "day", "winner", "decisions")}
                results[archive["id"]].update(ruleset=archive["snapshot"].get("ruleset", "classic"), generation=archive.get("generation"))
                if archive["snapshot"].get("human_seat") is not None:
                    results[archive["id"]]["human_seat"] = archive["snapshot"]["human_seat"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(results.values(), key=lambda x: x["created_at"], reverse=True)

    def locate(self, game_id: str) -> tuple[Path, dict]:
        if not re.fullmatch(r"[a-f0-9]{12}", game_id):
            raise ValueError("无效对局编号。")
        for path in self.files():
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                if value.get("id") == game_id and "snapshot" in value:
                    return path, value
            except (OSError, ValueError):
                continue
        raise KeyError("未找到对局记录。")

    def load(self, game_id: str) -> dict:
        return self.locate(game_id)[1]

    def save(self, game: Game) -> None:
        save_game(game, self.directory / (game.state["id"] + ".json"))
