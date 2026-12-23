"""Local HTTP UI and background runner; no third-party runtime dependencies."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse, urlsplit

from .agents import DemoAgent, LLMAgent
from .engine import Game
from .arena import ArenaAgent, read_lineup
from .provider import ChatProvider, ModelError, ProviderConfig
from .review import ReviewManager
from .learning import Experiment, ExperimentManager
from .storage import ArchiveStore, ROOT, replay, arena_step, start_arena, pause_arena


# Files served from web/ besides the two pages; an explicit allow-list, no path traversal.
STATIC_ASSETS = frozenset({"app.js", "common.js", "theme.js", "style.css", "lab.js", "lab.css", "favicon.svg"})

_BASE_PATH_PATTERN = re.compile(r"^/(?:[A-Za-z0-9._~-]+)(?:/[A-Za-z0-9._~-]+)*$")


def normalize_base_path(value: str | None) -> str:
    """Normalize an optional reverse-proxy subpath such as /werewolf."""
    raw = (value or "").strip()
    if not raw or raw == "/":
        return ""
    if not raw.startswith("/"):
        raw = "/" + raw
    raw = raw.rstrip("/")
    if not _BASE_PATH_PATTERN.fullmatch(raw):
        raise ValueError("无效的部署子路径。")
    return raw


def canonical_origin(value: str | None) -> tuple[str, str, int] | None:
    """Parse a scheme://host[:port] origin and normalize default ports."""
    if not value:
        return None
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None
    scheme = parsed.scheme.lower()
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, parsed.hostname.lower(), port


def parse_allowed_origins(values) -> frozenset[tuple[str, str, int]]:
    if values is None:
        values = os.environ.get("WEREWOLF_ALLOWED_ORIGINS", "").split(",")
    elif isinstance(values, str):
        values = values.split(",")
    origins = set()
    for value in values:
        origin = canonical_origin(value)
        if origin:
            origins.add(origin)
    return frozenset(origins)


def make_agent(provider: str, lineup=None):
    if provider == "arena":
        return ArenaAgent(read_lineup() if lineup is None else lineup)
    if provider == "demo":
        return DemoAgent()
    if provider not in ("myai", "openai"):
        raise ValueError("不支持的模型来源。")
    return LLMAgent(ChatProvider(ProviderConfig.load(provider)), provider)


def ensure_human_perspective(state: dict, perspective: str, *, finished: bool | None = None) -> None:
    """Keep a human seat from peeking at hidden roles while its game is live."""
    if perspective not in ("public", "god", "1", "2", "3", "4", "5", "6"):
        raise ValueError("无效观察视角。")
    seat = state.get("human_seat")
    done = bool(state["winner"]) if finished is None else finished
    if seat is not None and not done and perspective not in ("public", str(seat)):
        raise ValueError("人类对局进行中仅可查看本人视角，终局后再复盘。")


def restore_game(archive):
    state = archive["snapshot"]
    if "learning" in state:
        raise ValueError("学习实验的对局请在学习实验室或 experiment --resume 继续，以保留冻结的个人记忆。")
    if archive["provider"] == "arena":
        if (not state.get("lineup") or not state.get("generation") or state["provider"] != "arena"
                or archive.get("lineup") != state["lineup"] or archive.get("generation") != state["generation"]
                or replay(archive).state != state):
            raise ValueError("阵容或行动记录与原局不一致，无法续局。")
        agent = ArenaAgent(state["lineup"], state["generation"])
        for n, record in enumerate(state["interruptions"] + state["audits"], 1):
            binding = agent.metadata(record["actor"])
            for change in reversed(state.get("provider_changes", [])):
                before = n <= change["after_interruptions"] or record["index"] < change["index"]
                if before and record["actor"] == change["seat"]:
                    binding["provider"] = change["previous"]
                    binding["protocol"] = change.get("previous_transport", change.get("previous_protocol", binding["protocol"]))
            if any(record["generation"].get(k) != binding[k] for k in
                   ("provider", "protocol", "label", "requested_model", "parameters")):
                raise ValueError("席位绑定与历史调用不一致。")
        agent.restore_usage(state)
    else:
        agent = make_agent(archive["provider"])
    if agent.model != archive["model"]:
        raise ValueError("当前配置模型与原对局不一致，请先恢复模型配置。")
    if isinstance(agent, LLMAgent):
        agent.provider.requests = archive["stats"]["requests"]
        agent.provider.tokens = archive["stats"]["tokens"]
        agent.provider.elapsed = archive["stats"]["seconds"]
    return Game.restore(agent, state)


class Session:
    def __init__(self, game: Game, store: ArchiveStore, path: Path | None = None):
        self.game = game
        self.store = store
        self.lock = threading.RLock()
        self.busy = False
        self.auto = False
        self.auto_after_human = False
        self.error = None
        self.pause_requested = False
        self.action_started_at = None
        self.path = path or store.directory / (game.state["id"] + ".json")
        if game.agent.mode == "arena":
            if path is None:
                start_arena(game, self.path)
            self.error = game.view("god")["checkpoint"]["error"]
        elif path is None:
            self.store.save(game)

    def view(self, perspective: str) -> dict:
        with self.lock:
            ensure_human_perspective(self.game.state, perspective)
            waited = round(time.monotonic() - self.action_started_at) if self.busy and self.action_started_at else 0
            return self.game.view(perspective) | {"busy": self.busy, "auto": self.auto, "error": self.error, "waiting_seconds": waited}

    def command(self, action: str) -> None:
        with self.lock:
            if action == "pause":
                self.pause_requested = True
                self.auto = False
                self.auto_after_human = False
                return
            if action not in ("step", "run"):
                raise ValueError("未知操作。")
            if self.busy:
                raise ValueError("当前行动正在生成，请稍候。")
            if self.game.state["winner"]:
                raise ValueError("对局已结束，请新建对局或查看回放。")
            if self.game.is_human_turn():
                raise ValueError("轮到人类玩家行动，请在行动面板提交你的决定。")
            self.busy = True
            self.pause_requested = False
            self.auto = action == "run"
            self.auto_after_human = False
            self.error = None
            threading.Thread(target=self._work, daemon=True).start()

    def human_action(self, decision: dict) -> None:
        """Validate and commit one explicit human-seat decision, never calling a model."""
        with self.lock:
            if self.busy:
                raise ValueError("当前行动正在生成，请稍候。")
            if self.game.state["winner"]:
                raise ValueError("对局已结束，请新建对局或查看回放。")
            if self.game.state.get("human_seat") is None:
                raise ValueError("该对局没有人类座位。")
            if not self.game.is_human_turn():
                raise ValueError("当前不是人类玩家的回合。")
            working = Game.restore(self.game.agent, self.game.state)
            working.step(decision, human=True)
            self.store.save(working)
            self.game = working
            self.error = None
            resume_auto = self.auto_after_human and not working.state["winner"]
            self.auto_after_human = False
            if resume_auto:
                self.busy = True
                self.auto = True
                self.pause_requested = False
                self.action_started_at = time.monotonic()
                threading.Thread(target=self._work, daemon=True).start()

    def _stop(self):
        if self.pause_requested and self.game.agent.mode == "arena" and not self.game.state["winner"]:
            try:
                pause_arena(self.game, self.path, "网页用户暂停。")
            except (ModelError, ValueError, OSError):
                self.error = "已暂停，未能写入暂停说明，请重新加载档案。"
        self.busy = self.auto = False

    def _work(self) -> None:
        while True:
            with self.lock:
                if self.game.is_human_turn():
                    self.auto_after_human = self.auto
                    self._stop()
                    return
                working = Game.restore(self.game.agent, self.game.state)
                self.action_started_at = time.monotonic()
            try:
                if working.agent.mode == "arena":
                    arena_step(working, self.path)
                else:
                    working.step()
                    self.store.save(working)
            except (ModelError, ValueError, OSError) as exc:
                with self.lock:
                    if working.agent.mode == "arena" and isinstance(exc, ModelError):
                        self.game = working
                    self.error = str(exc) if isinstance(exc, (ModelError, ValueError)) else "保存记录失败，请检查磁盘权限后重试。"
                    self.busy = self.auto = False
                return
            except Exception:
                with self.lock:
                    self.error = "行动执行异常，状态已保留，请重试。"
                    self.busy = self.auto = False
                return
            with self.lock:
                self.game = working
                if not self.auto or self.game.state["winner"]:
                    self._stop()
                    return
                if self.game.is_human_turn():
                    self.auto_after_human = True
                    self._stop()
                    return
            time.sleep(0.35)
            with self.lock:
                if not self.auto:
                    self._stop()
                    return


class Application:
    def __init__(self, store: ArchiveStore | None = None):
        self.store = store or ArchiveStore()
        self.sessions: dict[str, Session] = {}
        self.resume_lock = threading.Lock()
        self.reviews = ReviewManager(self.store)
        self.experiments = ExperimentManager(self.store.directory / "experiments")

    def create(self, data: dict) -> Session:
        agent = make_agent(data.get("provider", "demo"), data.get("lineup"))
        game = Game(agent, data.get("seed", 42), data.get("discussion_rounds", 2),
                    data.get("strategy", "standard"), data.get("ruleset", "immersive"),
                    human_seat=data.get("human_seat"))
        session = Session(game, self.store)
        self.sessions[session.game.state["id"]] = session
        return session

    def resume(self, game_id: str) -> Session:
        with self.resume_lock:
            session = self.sessions.get(game_id)
            if session and (session.busy or session.game.agent.mode != "arena"):
                if session.game.state["winner"]:
                    raise ValueError("已结束的对局只能回放。")
                return session
            path, archive = self.store.locate(game_id)
            if archive["winner"]:
                raise ValueError("已结束的对局只能回放。")
            game = restore_game(archive)
            session = Session(game, self.store, path)
            self.sessions[game_id] = session
            return session


def handler_for(application: Application, base_path: str = "", allowed_origins=None):
    normalized_base = normalize_base_path(base_path)
    allowed = parse_allowed_origins(allowed_origins)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Request paths may become sensitive when extended; no noisy access logs.
            pass

        def redirect(self, location: str):
            self.send_response(308)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()

        def route_path(self, raw_path: str):
            """Strip the configured deployment prefix; None means redirect, False means 404."""
            if not normalized_base:
                return raw_path
            if raw_path == normalized_base:
                return None
            if raw_path.startswith(normalized_base + "/"):
                return raw_path[len(normalized_base):] or "/"
            return False

        @staticmethod
        def first_header(value: str | None) -> str:
            return (value or "").split(",", 1)[0].strip()

        def same_origin(self, origin_value: str) -> bool:
            origin = canonical_origin(origin_value)
            if not origin:
                return False
            if origin in allowed:
                return True
            host = self.first_header(self.headers.get("X-Forwarded-Host")) or self.headers.get("Host", "")
            proto = self.first_header(self.headers.get("X-Forwarded-Proto")).lower() or "http"
            if proto not in ("http", "https") or not host:
                return False
            return origin == canonical_origin(f"{proto}://{host}")

        def send(self, code: int, data, content_type: str = "application/json; charset=utf-8", download: str | None = None):
            body = json.dumps(data, ensure_ascii=False).encode() if not isinstance(data, bytes) else data
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{download}"')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            try:
                self._get()
            except KeyError:
                self.send(404, {"error": "未找到对局。"})
            except (ValueError, TypeError):
                self.send(400, {"error": "请求参数或回放记录无效。"})

        def _get(self):
            parsed = urlparse(self.path)
            route = self.route_path(parsed.path)
            if route is None:
                location = normalized_base + "/" + (f"?{parsed.query}" if parsed.query else "")
                self.redirect(location)
                return
            if route is False:
                self.send(404, {"error": "页面不存在。"})
                return
            query = parse_qs(parsed.query)
            path = route.strip("/").split("/")
            perspective = query.get("perspective", ["public"])[0]
            if route == "/api/config":
                try:
                    config = ProviderConfig.load()
                    self.send(200, {"myai_available": True, "model": config.model, "generation": config.generation()})
                except ModelError:
                    self.send(200, {"myai_available": False, "model": None})
            elif route == "/api/archives":
                self.send(200, application.store.list())
            elif path == ["api", "experiments"]:
                self.send(200, application.experiments.list())
            elif len(path) in (3, 4) and path[:2] == ["api", "experiments"]:
                experiment = application.experiments.get(path[2])
                if len(path) == 4 and path[3] == "memories":
                    self.send(200, experiment.profiles())
                elif len(path) == 3:
                    self.send(200, experiment.summary())
                else:
                    raise KeyError()
            elif len(path) in (4,5) and path[:2] == ["api","archives"] and path[3] == "review":
                job = application.reviews.get(path[2])
                if len(path) == 5:
                    if path[4] != "export":
                        raise KeyError()
                    self.send(200,job.view(),download=f"werewolf-{path[2]}-ai-review.json")
                else:
                    self.send(200,job.view())
            elif len(path) in (3, 4) and path[:2] in (["api", "games"], ["api", "archives"]):
                game_id = path[2]
                if path[1] == "archives":
                    archive = application.store.load(game_id)
                    ensure_human_perspective(archive["snapshot"], perspective, finished=bool(archive["winner"]))
                    cursor = int(query["cursor"][0]) if "cursor" in query else None
                    game = replay(archive, cursor)
                    view = game.view(perspective) | {"replay": True, "total_decisions": archive["decisions"], "can_resume": not bool(archive["winner"]), "busy": False, "auto": False, "error": None}
                else:
                    session = application.sessions[game_id]
                    view = session.view(perspective)
                    game = session.game
                if len(path) == 4:
                    if path[3] != "export":
                        raise KeyError()
                    with (session.lock if path[1] == "games" else threading.RLock()):
                        if path[1] == "games":
                            game = session.game
                            ensure_human_perspective(game.state, perspective)
                        else:
                            ensure_human_perspective(archive["snapshot"], perspective, finished=bool(archive["winner"]))
                        self.send(200, game.export(perspective), download=f"werewolf-{game_id}-{perspective}.json")
                else:
                    self.send(200, view)
            else:
                static = {"/": "index.html", "/lab": "lab.html"}.get(route) or (
                    route[1:] if route[1:] in STATIC_ASSETS else None)
                if not static:
                    self.send(404, {"error": "页面不存在。"})
                    return
                file = ROOT / "web" / static
                self.send(200, file.read_bytes(), (mimetypes.guess_type(str(file))[0] or "application/octet-stream") + "; charset=utf-8")

        def do_POST(self):
            try:
                # Browser mutations must originate from this app. Behind the local
                # reverse proxy, trust its forwarded host/proto or explicit allowed origins.
                fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
                origin = self.headers.get("Origin")
                if fetch_site in ("cross-site", "same-site"):
                    self.send(403, {"error": "拒绝跨站操作。"})
                    return
                if origin is not None and not self.same_origin(origin):
                    self.send(403, {"error": "拒绝跨站操作。"})
                    return
                if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                    raise ValueError("请使用 JSON 请求。")
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 8192:
                    raise ValueError("请求体大小无效。")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError("请求体必须是对象。")
                route = self.route_path(urlparse(self.path).path)
                if not route:
                    raise KeyError()
                path = route.strip("/").split("/")
                if path == ["api", "games"]:
                    session = application.create(data)
                    self.send(201, session.view("public"))
                elif path == ["api", "experiments"]:
                    import uuid
                    experiment = Experiment.create(application.experiments.directory / uuid.uuid4().hex[:12],
                                                   data.get("provider", "demo"), data.get("train", 6),
                                                   data.get("evaluate", 6), data.get("seed", 20261106))
                    application.experiments.start(experiment)
                    self.send(202, experiment.summary())
                elif len(path) == 4 and path[:2] == ["api", "experiments"]:
                    experiment = application.experiments.get(path[2])
                    if path[3] == "resume":
                        application.experiments.start(experiment)
                    elif path[3] == "pause":
                        application.experiments.pause(path[2])
                    else:
                        raise KeyError()
                    self.send(202, experiment.summary())
                elif len(path) == 4 and path[:2] == ["api", "archives"] and path[3] == "resume":
                    session = application.resume(path[2])
                    self.send(200, session.view("public"))
                elif len(path) == 4 and path[:2] == ["api","archives"] and path[3] == "review":
                    job = application.reviews.get(path[2])
                    job.start(data.get("provider","myai"))
                    self.send(202,job.view())
                elif len(path) == 4 and path[:2] == ["api", "games"] and path[3] == "action":
                    session = application.sessions[path[2]]
                    session.command(data.get("action"))
                    self.send(202, session.view("public"))
                elif len(path) == 4 and path[:2] == ["api", "games"] and path[3] == "human":
                    session = application.sessions.get(path[2]) or application.resume(path[2])
                    session.human_action(data)
                    self.send(202, session.view("public"))
                else:
                    raise KeyError()
            except KeyError:
                self.send(404, {"error": "未找到对局或操作。"})
            except (ValueError, TypeError) as exc:
                self.send(400, {"error": str(exc)})
            except ModelError as exc:
                self.send(400, {"error": str(exc)})
            except OSError:
                self.send(500, {"error": "无法保存对局，请检查数据目录权限。"})

    return Handler


def serve(port: int = 8765, base_path: str | None = None, allowed_origins=None):
    normalized_base = normalize_base_path(
        base_path if base_path is not None else os.environ.get("WEREWOLF_BASE_PATH", "")
    )
    server = ThreadingHTTPServer(
        ("127.0.0.1", port),
        handler_for(Application(), base_path=normalized_base, allowed_origins=allowed_origins),
    )
    print(f"AI 狼人杀已启动：http://127.0.0.1:{port}{normalized_base}/  （Ctrl+C 停止）", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
