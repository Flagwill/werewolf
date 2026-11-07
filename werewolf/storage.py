"""Local full-fidelity archives. Export filtering stays in the engine."""

import json
import os
import re
from pathlib import Path

from .engine import Game


ROOT = Path(__file__).resolve().parent.parent


def save_game(game: Game, path: Path) -> None:
    write_json(game.export("god"), path)


def write_json(value: dict | list, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    fd = os.open(temporary, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
    os.replace(temporary, path)


class RecordedAgent:
    def __init__(self, archive: dict):
        self.mode = archive["provider"]
        self.model = archive["model"]
        self.records = archive["snapshot"]["audits"]
        self.position = 0
        self.decisions = iter(self.records)
        self.usage = archive.get("stats", {})
        self.parameters = archive.get("snapshot", {}).get("generation")
        self.current = {}

    def decide(self, observation: dict) -> dict:
        decision = next(self.decisions)
        self.position += 1
        self.current = decision
        if decision["actor"] != observation["self"]["id"] or decision["action"] != observation["action"]:
            raise ValueError("回放记录与规则版本不兼容。")
        return decision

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
    agent = RecordedAgent(archive)
    game = Game(agent, archive["seed"], archive["discussion_rounds"], archive["strategy"], archive["snapshot"].get("ruleset", "classic"))
    game.state.update(id=archive["id"], created_at=archive["created_at"])
    if "learning" in archive["snapshot"]:
        game.state["learning"] = archive["snapshot"]["learning"].copy()
    for _ in range(cursor):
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
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(results.values(), key=lambda x: x["created_at"], reverse=True)

    def load(self, game_id: str) -> dict:
        if not re.fullmatch(r"[a-f0-9]{12}", game_id):
            raise ValueError("无效对局编号。")
        for path in self.files():
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                if value.get("id") == game_id and "snapshot" in value:
                    return value
            except (OSError, ValueError):
                continue
        raise KeyError("未找到对局记录。")

    def save(self, game: Game) -> None:
        save_game(game, self.directory / (game.state["id"] + ".json"))
