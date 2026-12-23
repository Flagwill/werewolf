"""Authoritative, resumable state machine. Visibility is enforced here."""

from __future__ import annotations

import copy
import random
import uuid
from collections import Counter
from datetime import datetime, timezone

from .arena import ArenaAgent, arena_stats
from .agents import Agent, PERSONALITIES, validate_decision
from .provider import ModelError


ROLE_NAMES = {"wolf": "狼人", "seer": "预言家", "villager": "村民"}
PHASE_NAMES = {"night": "夜晚行动", "discussion": "白天讨论", "defense": "平票辩护", "vote": "放逐投票", "finished": "对局结束"}


class Game:
    def __init__(self, agent: Agent, seed: int = 42, discussion_rounds: int = 2, strategy: str = "standard", ruleset: str = "immersive", human_seat: int | None = None):
        if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
            raise ValueError("种子应为 0–4294967295 的整数。")
        if type(discussion_rounds) is not int or discussion_rounds not in (1, 2) or strategy not in ("standard", "dramatic"):
            raise ValueError("不支持的讨论轮数或策略。")
        if ruleset not in ("classic", "immersive"):
            raise ValueError("不支持的规则模式。")
        if human_seat is not None:
            if type(human_seat) is not int or not 1 <= human_seat <= 6:
                raise ValueError("人类座位应为 1–6 的整数。")
            if agent.mode == "arena":
                raise ValueError("多模型竞技不支持人类座位。")
        self.agent = agent
        roles = ["wolf", "wolf", "seer", "villager", "villager", "villager"]
        random.Random(seed).shuffle(roles)
        self.state = {
            "schema_version": 1, "id": uuid.uuid4().hex[:12],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "seed": seed, "discussion_rounds": discussion_rounds, "strategy": strategy,
            "provider": agent.mode, "model": agent.model, "day": 1, "phase": "night",
            "round": 1, "runoff": False, "candidates": [], "pending": [], "queue": [],
            "players": [{"id": i + 1, "name": p[0], "style": p[1], "personality": p[2], "role": roles[i], "alive": True} for i, p in enumerate(PERSONALITIES)],
            "events": [], "audits": [], "checks": [], "winner": None,
        }
        if human_seat is not None:
            self.state["human_seat"] = human_seat
        if isinstance(agent, ArenaAgent):
            agent.bind_game(self.state["id"])
        if agent.mode == "arena":
            self.state.update(lineup=copy.deepcopy(agent.lineup), interruptions=[])
        if ruleset == "immersive":
            self.state.update(schema_version=2, ruleset=ruleset, generation=getattr(agent, "generation", lambda: None)())
        elif getattr(agent, "generation", lambda: None)() is not None:
            self.state["generation"] = agent.generation()
        self._emit("start", "六位玩家入席。身份已秘密分配，天黑请闭眼。")
        self._start_night()

    @classmethod
    def restore(cls, agent: Agent, snapshot: dict) -> "Game":
        game = cls.__new__(cls)
        game.agent = agent
        game.state = copy.deepcopy(snapshot)
        if isinstance(agent, ArenaAgent):
            agent.bind_game(game.state["id"])
        return game

    def player(self, player_id: int) -> dict:
        return self.state["players"][player_id - 1]

    def alive(self) -> list[int]:
        return [p["id"] for p in self.state["players"] if p["alive"]]

    def immersive(self) -> bool:
        return self.state.get("ruleset") == "immersive"

    def speaker_order(self) -> list[int]:
        order = self.alive()
        if self.immersive():
            offset = (self.state["seed"] + self.state["day"] - 1) % len(order)
            order = order[offset:] + order[:offset]
            if self.state["round"] == 2:
                order.reverse()
        return order

    def _emit(self, kind: str, text: str, actor: int | None = None, audience: list[int] | None = None, **data) -> None:
        self.state["events"].append({"id": len(self.state["events"]) + 1, "day": self.state["day"], "phase": self.state["phase"], "kind": kind, "actor": actor, "text": text, "audience": audience, **data})

    def _start_night(self) -> None:
        s = self.state
        s.update(phase="night", round=1, runoff=False, candidates=[], pending=[])
        s["queue"] = [p["id"] for p in s["players"] if p["alive"] and p["role"] == "wolf"] + [p["id"] for p in s["players"] if p["alive"] and p["role"] == "seer"]
        self._emit("phase", f'第 {s["day"]} 夜，狼人商议袭击，预言家秘密查验。')

    def action(self) -> tuple[int | None, str]:
        if self.state["phase"] == "finished":
            return None, "finished"
        actor = self.state["queue"][0]
        phase = self.state["phase"]
        action = ("kill" if self.player(actor)["role"] == "wolf" else "inspect") if phase == "night" else ("speak" if phase in ("discussion", "defense") else "vote")
        return actor, action

    def is_human_turn(self) -> bool:
        seat = self.state.get("human_seat")
        if seat is None or self.state["winner"]:
            return False
        return self.action()[0] == seat

    def legal_targets(self, actor: int, action: str) -> list[int]:
        if action == "speak":
            return []
        candidates = self.state["candidates"] if action == "vote" and self.state["runoff"] else self.alive()
        return [i for i in candidates if i != actor and (action != "kill" or self.player(i)["role"] != "wolf")]

    def observation(self, actor: int) -> dict:
        if actor not in range(1, 7):
            raise ValueError("无效座位。")
        s = self.state
        _, action = self.action()
        own = copy.deepcopy(self.player(actor))
        private = {"checks": [copy.deepcopy(c) for c in s["checks"] if c["seer"] == actor]}
        if own["role"] == "wolf":
            private["teammates"] = [p["id"] for p in s["players"] if p["role"] == "wolf" and p["id"] != actor]
            private["wolf_proposals"] = [copy.deepcopy(x) for x in s["pending"] if s["phase"] == "night" and x["action"] == "kill"]
        private["own_decisions"] = [{k: copy.deepcopy(a[k]) for k in ("day", "action", "target", "reason", "suspicions")} for a in s["audits"] if a["actor"] == actor]
        history = [{k: copy.deepcopy(v) for k, v in e.items() if k != "audience"} for e in s["events"] if e["audience"] is None]
        result = {"self": own, "alive": self.alive(), "players": [{k: p[k] for k in ("id", "name", "style", "alive")} for p in s["players"]], "private": private, "history": history, "action": action, "legal_targets": self.legal_targets(actor, action), "day": s["day"], "round": s["round"], "runoff": s["runoff"], "seed": s["seed"], "strategy": s["strategy"]}
        if "lineup" in s:
            del result["seed"]  # Do not expose the role shuffle input.
        if self.immersive():
            own_audits = [a for a in s["audits"] if a["actor"] == actor]
            private["memory"] = next((a["memory"] for a in reversed(own_audits) if a.get("memory")), "")
            speeches = [e for e in history if e["kind"] == "speech"]
            result.update(ruleset="immersive", phase=s["phase"], speaker_order=self.speaker_order(), interaction={
                "questions_for_you": [{"actor": e["actor"], "question": e["question"], "event_id": e["id"]} for e in speeches if e["day"] == s["day"] and e.get("question_to") == actor],
                "public_stances": [{"actor": e["actor"], "day": e["day"], "claim": e.get("claim"), "stance": e.get("stance"), "speech": e["text"]} for e in speeches],
                "guidance": "回应对你提出的问题，说明是否改票及原因；身份声明是玩家的说法，不是查验事实。",
            })
            if "lineup" in s:
                # Keep the verbatim speech once in history, reference it in the stance index.
                for stance, event in zip(result["interaction"]["public_stances"], speeches):
                    del stance["speech"]
                    stance["event_id"] = event["id"]
        context = getattr(self.agent, "learning_context", lambda actor, role: None)(actor, own["role"])
        if context is not None:
            private["long_term_memory"] = copy.deepcopy(context)
        return result

    def step(self, decision: dict | None = None, *, human: bool = False) -> dict:
        """One decision per step; invalid decisions leave game state unchanged.

        Human seats never call the model: ``human=True`` requires an explicit
        decision for the current human actor. Other callers cannot advance a
        human turn automatically.
        """
        s = self.state
        if s["winner"]:
            return self.view()
        if human != self.is_human_turn():
            if human:
                raise ValueError("当前不是人类玩家的回合。")
            raise ValueError(f"轮到 {s['human_seat']} 号人类玩家行动，需要人类玩家提交。")
        if human and decision is None:
            raise ValueError("缺少人类玩家的行动。")
        actor, action = self.action()
        observation = self.observation(actor)
        if human:
            try:
                validated = validate_decision(decision, observation)
            except ModelError as exc:
                raise ValueError(str(exc)) from None
        else:
            validated = validate_decision(self.agent.decide(copy.deepcopy(observation)), observation)
        audit = {"index": len(s["audits"]) + 1, "day": s["day"], "phase": s["phase"], "action": action, "actor": actor, **validated, "observation": observation}
        if human:
            audit["source"] = "human"
            audit["generation"] = {"source": "human"}
        elif self.immersive() or s.get("generation") is not None:
            audit["generation"] = copy.deepcopy(getattr(self.agent, "call_metadata", lambda: {})())
        if "lineup" in s:
            audit["event_id"] = len(s["events"]) + 1
        s["audits"].append(audit)
        s["queue"].pop(0)
        if action == "kill":
            s["pending"].append({"actor": actor, "action": action, "target": validated["target"]})
            wolves = [p["id"] for p in s["players"] if p["role"] == "wolf"]
            self._emit("wolf_plan", f'{actor}号提议袭击{validated["target"]}号。', actor, wolves, target=validated["target"])
        elif action == "inspect":
            target = validated["target"]
            role = "wolf" if self.player(target)["role"] == "wolf" else "good"
            s["checks"].append({"day": s["day"], "seer": actor, "target": target, "role": role})
            self._emit("check", f'查验{target}号：'+("狼人" if role == "wolf" else "好人")+"。", actor, [actor], target=target, result=role)
        elif action == "speak":
            public = {k: validated[k] for k in ("claim", "stance", "question_to", "question")} if self.immersive() else {}
            self._emit("speech", validated["speech"], actor, **public)
        elif action == "vote":
            s["pending"].append({"actor": actor, "action": action, "target": validated["target"]})
            self._emit("ballot", "已秘密提交投票。", actor, [actor], target=validated["target"])
        if not s["queue"]:
            self._advance()
        return self.view()

    def _advance(self) -> None:
        s = self.state
        if s["phase"] == "night":
            nominations = Counter(p["target"] for p in s["pending"])
            victim = min(nominations, key=lambda t: (-nominations[t], t))
            self.player(victim)["alive"] = False
            self._emit("death", f'天亮了，{victim}号昨夜出局。身份暂不公开。', target=victim, cause="night")
            s["pending"] = []
            if self._check_winner():
                return
            s.update(phase="discussion", round=1)
            s["queue"] = self.speaker_order()
            self._emit("phase", "进入白天讨论，存活玩家依次发言。")
        elif s["phase"] == "discussion":
            if s["round"] < s["discussion_rounds"]:
                s["round"] += 1
                s["queue"] = self.speaker_order()
                self._emit("phase", "进入第二轮讨论，请回应其他玩家的发言。")
            else:
                s.update(phase="vote", pending=[], queue=self.alive(), candidates=self.alive())
                self._emit("phase", "开始秘密投票，全部提交后同时公开。")
        elif s["phase"] == "defense":
            s.update(phase="vote", pending=[], queue=self.alive())
            self._emit("phase", "候选人辩护结束，存活玩家对平票候选人秘密复投。")
        else:
            ballots = copy.deepcopy(s["pending"])
            counts = Counter(x["target"] for x in ballots if x["target"] is not None)
            leaders = sorted(i for i, count in counts.items() if count == max(counts.values())) if counts else []
            self._emit("vote_result", "投票公开：" + "；".join(f'{b["actor"]}号 → '+(f'{b["target"]}号' if b["target"] else "弃票") for b in ballots), ballots=ballots, counts={str(k): v for k, v in counts.items()}, runoff=s["runoff"])
            s["pending"] = []
            if len(leaders) > 1 and not s["runoff"]:
                s.update(runoff=True, candidates=leaders, queue=self.alive())
                if self.immersive():
                    s.update(phase="defense", queue=leaders.copy())
                    self._emit("phase", "最高票并列，候选人先各自进行一次PK辩护，再复投：" + "、".join(map(str, leaders)) + "号。")
                else:
                    self._emit("phase", "最高票并列，进行一次复投，候选人：" + "、".join(map(str, leaders)) + "号。")
                return
            if len(leaders) == 1:
                victim = leaders[0]
                self.player(victim)["alive"] = False
                self._emit("death", f'{victim}号被投票放逐，身份暂不公开。', target=victim, cause="vote")
            else:
                self._emit("tie", "复投仍平票，本日无人被放逐。")
            if self._check_winner():
                return
            if s["day"] >= 8:
                self._finish("draw")
                return
            s["day"] += 1
            self._start_night()

    def _check_winner(self) -> bool:
        wolves = sum(p["alive"] and p["role"] == "wolf" for p in self.state["players"])
        good = len(self.alive()) - wolves
        if wolves == 0:
            self._finish("good")
        elif wolves >= good:
            self._finish("wolf")
        return self.state["winner"] is not None

    def _finish(self, winner: str) -> None:
        self.state.update(phase="finished", winner=winner, queue=[], pending=[])
        self._emit("finish", {"good": "好人阵营获胜：全部狼人已出局。", "wolf": "狼人阵营获胜：存活狼人不少于好人。", "draw": "达到 8 天上限，本局平局。"}[winner])

    def view(self, perspective: str = "public") -> dict:
        if perspective not in ("public", "god", "1", "2", "3", "4", "5", "6"):
            raise ValueError("无效观察视角。")
        s = self.state
        actor = int(perspective) if perspective.isdigit() else None
        god = perspective == "god"
        result = {k: copy.deepcopy(s[k]) for k in ("schema_version", "id", "created_at", "seed", "discussion_rounds", "strategy", "provider", "model", "day", "phase", "round", "runoff", "candidates", "winner")}
        result["perspective"] = perspective
        if self.immersive():
            result.update(ruleset="immersive", generation=copy.deepcopy(s["generation"]))
        elif "generation" in s:
            result["generation"] = copy.deepcopy(s["generation"])
        result["players"] = []
        for p in s["players"]:
            visible = {k: p[k] for k in ("id", "name", "style", "personality", "alive")}
            knows_mate = actor and self.player(actor)["role"] == "wolf" and p["role"] == "wolf"
            if god or s["winner"] or p["id"] == actor or knows_mate:
                visible["role"] = p["role"]
            result["players"].append(visible)
        result["events"] = [{k: copy.deepcopy(v) for k, v in e.items() if k != "audience"} | {"private": e["audience"] is not None} for e in s["events"] if god or e["audience"] is None or (actor and actor in e["audience"])]
        result["audits"] = [{k: copy.deepcopy(v) for k, v in a.items() if k != "observation"} for a in s["audits"] if god or a["actor"] == actor]
        result["next_actor"], result["next_action"] = self.action()
        if not god and s["phase"] == "night" and not s["winner"]:
            result["next_actor"] = None
            result["next_action"] = "night"
        human_seat = s.get("human_seat")
        if human_seat is not None:
            result["human_seat"] = human_seat
            if god or actor == human_seat:
                actor_now, action_now = self.action()
                turn = actor_now == human_seat and not s["winner"]
                human = {"seat": human_seat, "turn": turn, "action": action_now if turn else None,
                         "legal_targets": self.legal_targets(human_seat, action_now) if turn else []}
                if turn:
                    # Observation is built for the active actor only. Never call it
                    # for a waiting human seat: at night it would expose the
                    # acting role's action and target pool.
                    human["observation"] = self.observation(human_seat)
                result["human"] = human
        if "lineup" in s:
            result["lineup"] = copy.deepcopy(s["lineup"])
            totals = arena_stats(s)
            if not god:
                # Night request counts by seat would reveal wolves and the seer.
                del totals["seats"]
            else:
                last = s["interruptions"][-1] if s["interruptions"] else None
                result["checkpoint"] = {
                    "pause_reason": s.get("pause_reason"),
                    "completed": len(s["audits"]), "actor": result["next_actor"], "action": result["next_action"],
                    "error": last["error"] if last and last["index"] == len(s["audits"]) + 1 else None,
                }
            result["stats"] = totals
        else:
            result["stats"] = self.agent.stats()
        result["decisions"] = len(s["audits"])
        return result

    def export(self, perspective: str = "public") -> dict:
        result = self.view(perspective)
        result["export_type"] = "full" if perspective == "god" else "filtered"
        if perspective == "god":
            result["snapshot"] = copy.deepcopy(self.state)
        return result
