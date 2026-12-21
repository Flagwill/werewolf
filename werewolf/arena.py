"""Per-seat routing and accounting. Bindings never enter player observations."""

import json
import uuid
from pathlib import Path

from .agents import LLMAgent
from .provider import ChatProvider, ModelError, ProviderConfig

DEFAULT_LINEUP = Path(__file__).resolve().parent.parent / "lineup.json"
PARAMETERS = {"reasoning_effort": "high", "max_tokens": 8192}
TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")


def read_lineup(path=DEFAULT_LINEUP):
    return json.loads(path.read_text(encoding="utf-8"))


def validate_lineup(rows):
    if not isinstance(rows, list) or len(rows) != 6:
        raise ValueError("阵容需要六个座位。")
    for seat, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or set(row) - {"protocol"} != {"seat", "provider", "model", "label"}
                or row.get("protocol", "chat") not in ("chat", "anthropic")
                or type(row["seat"]) is not int or row["seat"] != seat
                or not all(isinstance(row[k], str) and row[k].isprintable() and row[k].strip()
                           and len(row[k]) <= 160 for k in ("provider", "model", "label"))):
            raise ValueError(f"请检查 {seat} 号阵容，仅按顺序提供 seat、provider、model 和 label，可选 protocol。")


class ArenaAgent:
    mode = "arena"
    model = "电子斗蛐蛐"

    def __init__(self, lineup, parameters=None):
        validate_lineup(lineup)
        self.lineup = [row.copy() for row in lineup]
        self.parameters = dict(PARAMETERS if parameters is None else parameters)
        if (set(self.parameters) != set(PARAMETERS) or self.parameters["reasoning_effort"] != "high"
                or type(self.parameters["max_tokens"]) is not int or not 4096 <= self.parameters["max_tokens"] <= 8192):
            raise ValueError("阵容推理参数无效。")
        self.players = {}
        self.current = None
        for row in self.lineup:
            try:
                config = ProviderConfig.magpie(row["provider"], row["model"], protocol=row.get("protocol", "chat"), **self.parameters)
            except ModelError as exc:
                raise ModelError(f'{row["seat"]} 号配置错误，{exc}') from None
            # Use Magpie's streaming preference for Claude on both Micu routes.
            config.stream = (row["provider"] in ("micu-claude", "micu-gemini")
                             and config.model.startswith("claude-"))
            self.players[row["seat"]] = LLMAgent(ChatProvider(config), row["provider"])

    def bind_game(self, game_id):
        # A routing header only, never a shared conversation or part of the prompt.
        for seat, player in self.players.items():
            if player.mode == "opencode-go":
                session = uuid.uuid5(uuid.NAMESPACE_URL, f"werewolf:{game_id}:{seat}")
                player.provider.opencode_session = str(session)

    def restore_usage(self, state):
        seats = arena_stats(state)["seats"]
        for actor, player in self.players.items():
            stats = seats[str(actor)]
            player.provider.requests = stats["requests"]
            player.provider.tokens = stats["total_tokens"]
            player.provider.elapsed = stats["seconds"]

    def generation(self):
        return self.parameters.copy()

    def decide(self, observation):
        self.current = observation["self"]["id"]
        player = self.players[self.current]
        player.provider.last_call = None
        return player.decide(observation)

    def metadata(self, seat):
        row = self.lineup[seat - 1]
        return {"provider": row["provider"], "protocol": self.players[seat].provider.config.protocol, "label": row["label"], "requested_model": row["model"],
                "parameters": self.generation(), "usage": {}, "served_model": None}

    def call_metadata(self):
        return self.metadata(self.current) | self.players[self.current].call_metadata()

    def stats(self):
        # Live transport counters only. Archive and replay totals use the durable ledger below.
        values = [player.stats() for player in self.players.values()]
        return {k: sum(v[k] for v in values) for k in ("requests", "tokens", "seconds")}


def arena_stats(state):
    fields = ("requests", "seconds", *TOKEN_FIELDS, "incomplete_usage", "unconfirmed")
    seats = {str(row["seat"]): dict.fromkeys(fields, 0) | {"served_models": []} for row in state["lineup"]}
    for item in state["audits"] + state["interruptions"]:
        stats = seats[str(item["actor"])]
        call = item["generation"]
        if call.get("request_sent") is False:
            continue
        stats["requests"] += 1
        stats["seconds"] = round(stats["seconds"] + call.get("seconds", 0), 2)
        stats["unconfirmed"] += int(item.get("unconfirmed", False))
        usage = call["usage"]
        stats["incomplete_usage"] += int(any(k not in usage for k in TOKEN_FIELDS))
        for k in TOKEN_FIELDS:
            stats[k] += usage.get(k, 0)
        if call["served_model"] and call["served_model"] not in stats["served_models"]:
            stats["served_models"].append(call["served_model"])
    totals = {k: round(sum(v[k] for v in seats.values()), 2) for k in fields}
    return totals | {"tokens": totals["total_tokens"], "seats": seats}
