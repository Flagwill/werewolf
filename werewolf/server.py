"""Local HTTP UI and background runner; no third-party runtime dependencies."""

from __future__ import annotations

import json
import mimetypes
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .agents import DemoAgent, LLMAgent
from .engine import Game
from .provider import ChatProvider, ModelError, ProviderConfig
from .review import ReviewManager
from .learning import Experiment, ExperimentManager
from .storage import ArchiveStore, ROOT, replay


# Files served from web/ besides the two pages; an explicit allow-list, no path traversal.
STATIC_ASSETS = frozenset({"app.js", "common.js", "theme.js", "style.css", "lab.js", "lab.css", "favicon.svg"})


def make_agent(provider: str):
    if provider == "demo":
        return DemoAgent()
    if provider not in ("myai", "openai"):
        raise ValueError("不支持的模型来源。")
    return LLMAgent(ChatProvider(ProviderConfig.load(provider)), provider)


class Session:
    def __init__(self, game: Game, store: ArchiveStore):
        self.game = game
        self.store = store
        self.lock = threading.RLock()
        self.busy = False
        self.auto = False
        self.error = None
        self.action_started_at = None
        self.store.save(game)

    def view(self, perspective: str) -> dict:
        with self.lock:
            waited = round(time.monotonic() - self.action_started_at) if self.busy and self.action_started_at else 0
            return self.game.view(perspective) | {"busy": self.busy, "auto": self.auto, "error": self.error, "waiting_seconds": waited}

    def command(self, action: str) -> None:
        with self.lock:
            if action == "pause":
                self.auto = False
                return
            if action not in ("step", "run"):
                raise ValueError("未知操作。")
            if self.busy:
                raise ValueError("当前行动正在生成，请稍候。")
            if self.game.state["winner"]:
                raise ValueError("对局已结束，请新建对局或查看回放。")
            self.busy = True
            self.auto = action == "run"
            self.error = None
            threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        while True:
            with self.lock:
                working = Game.restore(self.game.agent, self.game.state)
                self.action_started_at = time.monotonic()
            try:
                working.step()
                self.store.save(working)
            except (ModelError, ValueError, OSError) as exc:
                with self.lock:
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
                    self.busy = self.auto = False
                    return
            time.sleep(0.35)
            with self.lock:
                if not self.auto:
                    self.busy = False
                    return


class Application:
    def __init__(self, store: ArchiveStore | None = None):
        self.store = store or ArchiveStore()
        self.sessions: dict[str, Session] = {}
        self.reviews = ReviewManager(self.store)
        self.experiments = ExperimentManager(self.store.directory / "experiments")

    def create(self, data: dict) -> Session:
        session = Session(Game(make_agent(data.get("provider", "demo")), data.get("seed", 42), data.get("discussion_rounds", 2), data.get("strategy", "standard"), data.get("ruleset", "immersive")), self.store)
        self.sessions[session.game.state["id"]] = session
        return session

    def resume(self, game_id: str) -> Session:
        if game_id in self.sessions:
            if self.sessions[game_id].game.state["winner"]:
                raise ValueError("已结束的对局只能回放。")
            return self.sessions[game_id]
        archive = self.store.load(game_id)
        if archive["winner"]:
            raise ValueError("已结束的对局只能回放。")
        if "learning" in archive["snapshot"]:
            raise ValueError("学习实验的对局请在学习实验室继续，以保留冻结的个人记忆。")
        agent = make_agent(archive["provider"])
        if agent.model != archive["model"]:
            raise ValueError("当前配置模型与原对局不一致，请先恢复模型配置。")
        if isinstance(agent, LLMAgent):
            agent.provider.requests = archive["stats"]["requests"]
            agent.provider.tokens = archive["stats"]["tokens"]
            agent.provider.elapsed = archive["stats"]["seconds"]
        session = Session(Game.restore(agent, archive["snapshot"]), self.store)
        self.sessions[game_id] = session
        return session


def handler_for(application: Application):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Request paths may become sensitive when extended; no noisy access logs.
            pass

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
            query = parse_qs(parsed.query)
            path = parsed.path.strip("/").split("/")
            perspective = query.get("perspective", ["public"])[0]
            if parsed.path == "/api/config":
                try:
                    config = ProviderConfig.load()
                    self.send(200, {"myai_available": True, "model": config.model, "generation": config.generation()})
                except ModelError:
                    self.send(200, {"myai_available": False, "model": None})
            elif parsed.path == "/api/archives":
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
                        self.send(200, game.export(perspective), download=f"werewolf-{game_id}-{perspective}.json")
                else:
                    self.send(200, view)
            else:
                static = {"/": "index.html", "/lab": "lab.html"}.get(parsed.path) or (
                    parsed.path[1:] if parsed.path[1:] in STATIC_ASSETS else None)
                if not static:
                    self.send(404, {"error": "页面不存在。"})
                    return
                file = ROOT / "web" / static
                self.send(200, file.read_bytes(), (mimetypes.guess_type(str(file))[0] or "application/octet-stream") + "; charset=utf-8")

        def do_POST(self):
            try:
                # Browser mutations must originate from this local app.
                if self.headers.get("Sec-Fetch-Site") == "cross-site":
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
                path = urlparse(self.path).path.strip("/").split("/")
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


def serve(port: int = 8765):
    server = ThreadingHTTPServer(("127.0.0.1", port), handler_for(Application()))
    print(f"AI 狼人杀已启动：http://127.0.0.1:{port}  （Ctrl+C 停止）", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
