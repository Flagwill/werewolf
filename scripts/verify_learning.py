"""Verify saved learning evidence without any model calls.

python scripts/verify_learning.py data/experiments/myai-max-learning-20261106
"""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from werewolf.learning import Experiment, digest, learning_packet, memory_context, read_json
from werewolf.review import validate_review
from werewolf.storage import replay


def verify(directory: Path) -> dict:
    experiment = Experiment(directory)
    summary = experiment.summary()
    if summary["status"] != "completed":
        raise ValueError("实验尚未完成；请先从断点继续。")
    initial = read_json(directory / "initial.json")
    frozen = read_json(directory / "frozen.json")
    if frozen != experiment.profiles():
        raise ValueError("评测后个人记忆发生了变化。")
    train_ids = {e["game_id"] for e in experiment.data["plan"] if e["stage"] == "train"}
    for profile in frozen:
        if set(profile["learned_games"]) != train_ids or len(profile["learned_games"]) != len(train_ids):
            raise ValueError("个人记忆包含非训练局或缺失训练局。")
    actions = reflections = 0
    roles = {stage: [] for stage in ("before", "train", "after")}
    for entry in experiment.data["plan"]:
        tag = f'{entry["stage"]}-{entry["index"]:03}'
        archive = read_json(directory / "games" / f"{tag}.json")
        profiles = read_json(directory / "contexts" / f"{tag}.json")
        if digest(profiles) != archive["snapshot"]["learning"]["context_hash"]:
            raise ValueError("冻结输入摘要不匹配。")
        expected = initial if entry["stage"] == "before" else frozen if entry["stage"] == "after" else None
        if expected is not None and profiles != expected:
            raise ValueError("评测输入不是指定的冻结记忆。")
        if replay(archive).state != archive["snapshot"]:
            raise ValueError("对局不能精确回放。")
        current_roles = [p["role"] for p in archive["snapshot"]["players"]]
        roles[entry["stage"]].append(current_roles)
        for audit in archive["snapshot"]["audits"]:
            actor = audit["actor"]
            context = audit["observation"]["private"]["long_term_memory"]
            if context != memory_context(profiles[actor - 1], current_roles[actor - 1]):
                raise ValueError("行动使用了错误玩家或错误角色的记忆。")
            if experiment.data["provider"] != "demo" and "minimax-m3" in experiment.data["model"].lower():
                if audit["generation"]["parameters"].get("reasoning_effort") != "max":
                    raise ValueError("存在非MAX模型行动。")
            actions += 1
        if entry["stage"] == "train":
            for profile in profiles:
                if len(profile["learned_games"]) != entry["index"] - 1:
                    raise ValueError("训练上下文没有按局顺序推进。")
                if profile["method"] == "episodic":
                    continue
                path = directory / "reflections" / f'{archive["id"]}-{profile["actor"]}.json'
                record = read_json(path)
                if record["game_hash"] != digest(archive["snapshot"]):
                    raise ValueError("自省来源与对局不匹配。")
                validate_review(record["content"], learning_packet(archive, profile["actor"]))
                if experiment.data["provider"] != "demo" and "minimax-m3" in experiment.data["model"].lower():
                    if record["generation"]["parameters"].get("reasoning_effort") != "max":
                        raise ValueError("存在非MAX训练自省。")
                reflections += 1
    if roles["before"] != roles["after"]:
        raise ValueError("前后评测的身份安排不一致。")
    return {"verified": True, "games": len(experiment.data["plan"]), "actions": actions,
            "reflections": reflections, "provider": experiment.data["provider"], "stats": summary["stats"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.directory), ensure_ascii=False, indent=2))
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(1, str(exc) + "\n")
