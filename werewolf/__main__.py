import argparse
import json
import sys
from pathlib import Path

from .engine import Game
from .provider import ModelError
from .server import make_agent, serve
from .storage import save_game
from .review import ReviewJob
import time


def main():
    parser = argparse.ArgumentParser(description="AI 狼人杀：六个独立玩家，一个程序主持人")
    sub = parser.add_subparsers(dest="command", required=True)
    web = sub.add_parser("serve", help="启动本地演示界面")
    web.add_argument("--port", type=int, default=8765)
    play = sub.add_parser("play", help="运行一场完整对局并保存记录")
    play.add_argument("--provider", choices=["demo", "myai", "openai"], default="demo")
    play.add_argument("--seed", type=int, default=42)
    play.add_argument("--rounds", type=int, choices=[1, 2], default=2)
    play.add_argument("--ruleset", choices=["immersive", "classic"], default="immersive")
    play.add_argument("--strategy", choices=["standard", "dramatic"], default="standard")
    play.add_argument("--output", type=Path, default=Path("data/game.json"))
    play.add_argument("--resume", type=Path, help="继续本机完整记录，保留已完成行动")
    review = sub.add_parser("review",help="六名玩家与独立教练进行赛后复盘")
    review.add_argument("--archive",type=Path,required=True)
    review.add_argument("--provider",choices=["myai","openai","demo"],default="myai")
    review.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.port)
        return
    try:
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
        agent = make_agent(args.provider)
        if args.resume:
            archive = json.loads(args.resume.read_text(encoding="utf-8"))
            if archive["provider"] != agent.mode or archive["model"] != agent.model:
                raise ValueError("续局模型必须与原记录一致，请选择对应 provider/model。")
            game = Game.restore(agent, archive["snapshot"])
            if hasattr(agent, "provider"):
                agent.provider.requests = archive["stats"]["requests"]
                agent.provider.tokens = archive["stats"]["tokens"]
                agent.provider.elapsed = archive["stats"]["seconds"]
        else:
            game = Game(agent, args.seed, args.rounds, args.strategy, args.ruleset)
        save_game(game, args.output)
        seen = 0
        while not game.state["winner"]:
            actor, action = game.action()
            print(f'第{game.state["day"]}天 / {action} / {actor}号行动中…', flush=True)
            try:
                game.step()
            except ModelError:
                save_game(game, args.output)
                raise
            save_game(game, args.output)
            events = game.view()["events"]
            for event in events[seen:]:
                print((f'{event["actor"]}号：' if event["actor"] else "主持人：") + event["text"], flush=True)
            seen = len(events)
        print(f'记录：{args.output}；模型：{game.agent.model}；统计：{game.agent.stats()}', flush=True)
    except (ModelError, ValueError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
