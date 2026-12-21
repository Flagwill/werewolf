import argparse
import json
import signal
import sys
import time
from pathlib import Path

from .engine import Game
from .provider import ModelError
from .arena import read_lineup
from .server import make_agent, restore_game, serve
from .storage import save_game, arena_step, start_arena, pause_arena, change_provider
from .review import ReviewJob


def main():
    parser = argparse.ArgumentParser(description="AI 狼人杀：六个独立玩家，一个程序主持人")
    sub = parser.add_subparsers(dest="command", required=True)
    web = sub.add_parser("serve", help="启动本地演示界面")
    web.add_argument("--port", type=int, default=8765)
    web.add_argument("--base-path", default=None, help="反向代理子路径，如 /werewolf（默认从根路径提供）")
    web.add_argument("--allowed-origin", action="append", default=None, help="允许的同源 Origin，可重复或逗号分隔")
    play = sub.add_parser("play", help="运行一场完整对局并保存记录")
    play.add_argument("--provider", choices=["demo", "myai", "openai", "arena"])
    play.add_argument("--lineup", type=Path, help="六席 Magpie 阵容 JSON（默认使用仓库 lineup.json）")
    play.add_argument("--seed", type=int, default=42)
    play.add_argument("--rounds", type=int, choices=[1, 2], default=2)
    play.add_argument("--ruleset", choices=["immersive", "classic"], default="immersive")
    play.add_argument("--strategy", choices=["standard", "dramatic"], default="standard")
    play.add_argument("--output", type=Path)
    play.add_argument("--resume", type=Path, help="继续本机完整记录，保留已完成行动")
    play.add_argument("--change-provider", metavar="SEAT=ID", help="仅续局时明确变更当前失败席位的供应商，模型和参数保持不变")
    play.add_argument("--change-protocol", choices=("chat", "anthropic"), help="续局时显式变更当前失败席位的传输协议")
    review = sub.add_parser("review",help="六名玩家与独立教练进行赛后复盘")
    review.add_argument("--archive",type=Path,required=True)
    review.add_argument("--provider",choices=["myai","openai","demo"],default="myai")
    review.add_argument("--output",type=Path,required=True)
    experiment = sub.add_parser("experiment", help="固定六名玩家，跨局学习与冻结评测")
    experiment.add_argument("--provider", choices=["demo", "myai", "openai"], default="demo")
    experiment.add_argument("--train", type=int, default=6)
    experiment.add_argument("--evaluate", type=int, default=6)
    experiment.add_argument("--seed", type=int, default=20261106)
    experiment.add_argument("--eval-workers", type=int, choices=[1, 2], default=2, help="冻结评测最多同时两局；训练始终顺序执行")
    experiment.add_argument("--output", type=Path, required=True, help="新实验目录；须尚不存在")
    experiment.add_argument("--resume", action="store_true", help="恢复output目录的原实验；忽略新实验参数")
    experiment.add_argument("--status", action="store_true", help="只查看已有实验统计，不调用模型")
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.port, base_path=args.base_path, allowed_origins=args.allowed_origin)
        return
    try:
        if args.command == "experiment":
            from .learning import Experiment
            if args.status:
                print(json.dumps(Experiment(args.output).summary(), ensure_ascii=False, indent=2))
                return
            job = Experiment(args.output) if args.resume else Experiment.create(args.output, args.provider, args.train, args.evaluate, args.seed, args.eval_workers)
            result = job.run()
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
            return
        if args.command == "review":
            archive = json.loads(args.archive.read_text(encoding="utf-8"))
            saved = json.loads(args.output.read_text(encoding="utf-8")) if args.output.exists() else None
            job = ReviewJob(archive,args.output,saved)
            job.start(args.provider)
            last = -1
            while job.busy:
                view = job.view()
                if view["completed_steps"] != last:
                    last = view["completed_steps"]
                    print(f'AI复盘 {last}/7，模型 {view["model"]}',flush=True)
                time.sleep(.3)
            result = job.view()
            if result["status"] != "completed":
                raise ModelError(result["error"] or "复盘未完成。")
            print(f'复盘已保存：{args.output}；统计：{result["stats"]}',flush=True)
            return
        play_game(args)
    except (ModelError, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)


def play_game(args):
    if args.resume:
        archive = json.loads(args.resume.read_text(encoding="utf-8"))
        if args.lineup or (args.provider and args.provider != archive["provider"]):
            raise ValueError("续局从原档案恢复绑定，不能替换阵容或供应商。")
        if archive["provider"] == "arena" and args.output and args.output.resolve() != args.resume.resolve():
            raise ValueError("多模型续局须原地更新，避免同一局出现多个断点。")
        game = restore_game(archive)
        path = args.output or args.resume
        if args.change_provider:
            seat, _, provider = args.change_provider.partition("=")
            if seat not in ("1", "2", "3", "4", "5", "6") or not provider or game.agent.mode != "arena":
                raise ValueError("请为多模型断点指定 --change-provider 座位号=供应商ID。")
            game = change_provider(game, path, int(seat), provider, args.change_protocol)
        elif args.change_protocol:
            seat = game.action()[0]
            if not seat or game.agent.mode != "arena":
                raise ValueError("只有未完成的竞技模式支持变更协议。")
            game = change_provider(game, path, seat, game.state["lineup"][seat - 1]["provider"], args.change_protocol)
    else:
        if args.change_provider or args.change_protocol:
            raise ValueError("--change-provider 只适用于 --resume。")
        if args.lineup and args.provider not in (None, "arena"):
            raise ValueError("--lineup 只适用于 arena。")
        agent = make_agent("arena", read_lineup(args.lineup)) if args.lineup else make_agent(args.provider or "demo")
        game = Game(agent, args.seed, args.rounds, args.strategy, args.ruleset)
        path = args.output or Path("data/game.json")
        if agent.mode == "arena":
            start_arena(game, path)
        else:
            save_game(game, path)
    arena = game.agent.mode == "arena"
    paused = False

    def pause(*_):
        nonlocal paused
        paused = True

    original = signal.signal(signal.SIGINT, pause) if arena else None
    try:
        seen = len(game.view()["events"]) if args.resume else 0
        while not game.state["winner"] and not paused:
            actor, action = game.action()
            print(f'第{game.state["day"]}天 / {action} / {actor}号行动中…', flush=True)
            if arena:
                arena_step(game, path)
            else:
                try:
                    game.step()
                finally:
                    save_game(game, path)
            events = game.view()["events"]
            for event in events[seen:]:
                print((f'{event["actor"]}号：' if event["actor"] else "主持人：") + event["text"], flush=True)
            seen = len(events)
        if paused and not game.state["winner"]:
            pause_arena(game, path, "CLI 用户按 Ctrl+C 暂停。")
            print(f"已暂停，下一步 {game.action()}，续跑请使用 --resume {path}")
        print(f'记录：{path}；模型：{game.agent.model}；统计：{game.view("god")["stats"]}', flush=True)
    finally:
        if arena:
            signal.signal(signal.SIGINT, original)


if __name__ == "__main__":
    main()
