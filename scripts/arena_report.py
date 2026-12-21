"""Read a full arena archive offline. Write private transcript and slide notes."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from werewolf.arena import TOKEN_FIELDS
from werewolf.engine import PHASE_NAMES, ROLE_NAMES
from werewolf.storage import ROOT, replay

ACTION = {"kill": "狼人提名", "inspect": "预言家查验", "speak": "公开发言", "vote": "秘密投票"}
RESULT = {"wolf": "狼人胜", "good": "好人胜", "draw": "平局", None: "暂停"}
NOTE = ("投票准确率按投向敌对阵营的票数 / 有效票数计算，含复投。狼人投好人、好人投狼人均计中。"
        "无票用 — 标记。耗时为请求累计秒数。用量仅累计已报告值，* 表示有请求缺少用量。"
        "OS 为玩家自报决策摘要，不代表完整内部推理。")


def seat_name(state, seat):
    return f'{seat}号 {state["lineup"][seat - 1]["label"]}' if seat else "无"


def scoreboard(s, stats):
    rows = []
    roles = {p["id"]: p["role"] for p in s["players"]}
    deaths = {e["target"]: e for e in s["events"] if e["kind"] == "death"}
    for entry in s["lineup"]:
        seat = entry["seat"]
        wolf = roles[seat] == "wolf"
        votes = [a["target"] for a in s["audits"] if a["actor"] == seat and a["action"] == "vote" and a["target"]]
        hits = sum((roles[target] == "wolf") != wolf for target in votes)
        death = deaths.get(seat)
        status = "存活"
        if death:
            status = f'第{death["day"]}' + ("夜遇袭" if death["cause"] == "night" else "天放逐")
        result = RESULT[s["winner"]]
        if s["winner"] in ("wolf", "good"):
            result = "胜" if wolf == (s["winner"] == "wolf") else "负"
        rows.append(entry | {"role": ROLE_NAMES[roles[seat]], "status": status, "result": result,
                             "hits": hits, "votes": len(votes), "accuracy": hits / len(votes) if votes else None}
                    | stats["seats"][str(seat)])
    return rows


def highlights(s):
    candidates = []
    for a in s["audits"]:
        if a["action"] != "speak" or not a["reason"]:
            continue
        actor = a["actor"]
        wolf = s["players"][actor - 1]["role"] == "wolf"
        tags = []
        score = 0
        if wolf:
            tags.append("狼人自称预言家" if a.get("claim") == "seer" else "狼人的公开立场")
            score += 6 if a.get("claim") == "seer" else 3
        if a["phase"] == "defense":
            tags.append("平票 PK")
            score += 4
        vote = next((v for v in s["audits"][a["index"]:] if v["actor"] == actor
                     and v["day"] == a["day"] and v["action"] == "vote"), None)
        if vote and a.get("stance") and vote["target"] != a["stance"]:
            tags.append(f'倾向 {a["stance"]} 号，最终投 {vote["target"]} 号（#{vote["event_id"]}）')
            score += 4
        if a.get("stance") and a["suspicions"].get(str(a["stance"]), 100) <= 30:
            tags.append("矛头指向低怀疑对象")
            score += 3
        if a.get("stance") and str(a["stance"]) in a["suspicions"]:
            focus = a["suspicions"][str(a["stance"])]
            top = max(a["suspicions"], key=a["suspicions"].get)
            if a["suspicions"][top] - focus >= 15:
                tags.append(f'最疑 {top} 号（{a["suspicions"][top]}），却倾向投 {a["stance"]} 号（{focus}）')
                score += 3
        if a.get("claim") == "seer" and not wolf:
            tags.append("公开跳预言家")
            score += 2
        candidates.append((score, {"event_id": a["event_id"], "day": a["day"], "seat": actor,
                                   "title": " · ".join(tags) or "现场交锋", "speech": a["speech"], "os": a["reason"]}))
    chosen = []
    while candidates and len(chosen) < 3:
        seen = {h["seat"] for h in chosen}
        pick = max(candidates, key=lambda pair: pair[0] - 5 * (pair[1]["seat"] in seen))
        candidates.remove(pick)
        chosen.append(pick[1])
    return sorted(chosen, key=lambda h: h["event_id"])


def cost(call):
    usage = call["usage"]
    counts = " / ".join(str(usage.get(k, "未知")) for k in TOKEN_FIELDS)
    return (f'{call["provider"]} / {call.get("protocol", "chat")} · 请求 {call["requested_model"]} · 返回 {call.get("served_model") or "未报告"} · '
            f'{call["parameters"]["reasoning_effort"]} · {call.get("seconds", "未知")} 秒 · 输入 / 输出 / 总计 {counts}')


def header(s, report):
    checkpoint = report["checkpoint"]
    lines = [f'对局 {s["id"]} · 种子 {s["seed"]} · {s.get("ruleset", "classic")} · 每日 {s["discussion_rounds"]} 轮 · '
             f'{s["strategy"]} · {s["generation"]["reasoning_effort"]} / {s["generation"]["max_tokens"]} · '
             f'已完成 {checkpoint["completed"]} 步 · **{RESULT[s["winner"]]}**', ""]
    if not s["winner"]:
        lines.extend([f'断点｜第 {s["day"]} 天 · {PHASE_NAMES[s["phase"]]} · 下一步 {seat_name(s, checkpoint["actor"])} '
                      f'{ACTION[checkpoint["action"]]}。{checkpoint["error"] or checkpoint["pause_reason"] or "等待手动继续。"}', ""])
    lines += ["## 阵容与战绩", "", "| 座位 | 模型 | 身份 | 状态 | 胜负 | 投票准确率 | 请求 | 输入 | 输出 | 总计 | 秒 |",
              "|---:|---|---|---|---|---:|---:|---:|---:|---:|---:|"]
    for r in report["players"]:
        missing = r["requests"] and r["requests"] == r["incomplete_usage"] and not any(r[k] for k in TOKEN_FIELDS)
        counts = "未知 | 未知 | 未知" if missing else " | ".join(str(r[k]) for k in TOKEN_FIELDS)
        accuracy = f'{r["hits"]}/{r["votes"]} ({r["accuracy"]:.0%})' if r["votes"] else "—"
        lines.append(f'| {r["seat"]} | {r["label"]} | {r["role"]} | {r["status"]} | {r["result"]} | {accuracy} | '
                     f'{r["requests"]} | {counts}'
                     f'{"*" if r["incomplete_usage"] else ""} | {r["seconds"]:.2f} |')
    t = report["totals"]
    lines += ["", f'共 {t["requests"]} 次请求，已知输入 {t["prompt_tokens"]}、输出 {t["completion_tokens"]}、'
              f'合计 {t["total_tokens"]} tokens，累计 {t["seconds"]:.2f} 秒。'
              f'用量不全 {t["incomplete_usage"]} 次，未确认完成 {t["unconfirmed"]} 次。', "", NOTE, ""]
    for d in report["usage_differences"]:
        lines.extend([f'{seat_name(s, d["seat"])} 的 {d["calls"]} 次请求中，总量与输入加输出不一致，'
                      f'累计差额为 {d["difference"]:+d} tokens。保留原始统计，不重复加计。', ""])
    return lines


def transcript(s, intro):
    lines = ["# 电子斗蛐蛐 · 全知实录（含私有信息）", "", *intro]
    for row in s["lineup"]:
        attempts = s["audits"] + s["interruptions"]
        latest = max((a for a in attempts if a["actor"] == row["seat"]),
                     key=lambda a: (a["index"], "error" not in a), default=None)
        protocol = latest["generation"]["protocol"] if latest else row.get("protocol", "chat")
        lines.append(f'- {seat_name(s, row["seat"])} · {row["provider"]} / {row["model"]} · {protocol}')
    lines += ["", "## 逐事件记录", ""]
    audits = {a["event_id"]: a for a in s["audits"]}

    def interruptions(index):
        for n, failure in enumerate(s["interruptions"], 1):
            if failure["index"] == index:
                lines.extend([f'**步骤 {index} 中断** · {seat_name(s, failure["actor"])} · '
                              f'{ACTION[failure["action"]]} · {failure["error"]}', "", cost(failure["generation"]), ""])

                for change in s.get("provider_changes", []):
                    if change["after_interruptions"] == n:
                        route = f'{change["previous"]} → {change["provider"]}'
                        if "transport" in change:
                            route += f' · {change["previous_transport"]} → {change["transport"]}'
                        elif "protocol" in change:
                            route += f' · {change["previous_protocol"]} → {change["protocol"]}'
                        lines.extend([f'**手动变更线路** · {change["seat"]}号 · {route} · 模型和推理参数不变', ""])

    for e in s["events"]:
        a = audits.get(e["id"])
        if a:
            interruptions(a["index"])
        heading = f'### #{e["id"]} · 第 {e["day"]} 天 · {PHASE_NAMES[e["phase"]]}'
        if a:
            obs = a["observation"]
            act = "PK 辩护" if a["phase"] == "defense" else ACTION[a["action"]]
            if a["phase"] == "discussion":
                act += f'第 {obs["round"]} 轮'
            if a["action"] == "vote" and obs["runoff"]:
                act += "（复投）"
            heading += f' · 步骤 {a["index"]} · {seat_name(s, a["actor"])} · {act}'
        lines.extend([heading, "", e["text"], ""])
        if not a:
            continue
        if a["action"] == "speak":
            lines += [f'自称 {ROLE_NAMES.get(a.get("claim"), "未声明")} · 倾向 {seat_name(s, a.get("stance"))}', "",
                      f'追问 {seat_name(s, a.get("question_to"))}　{a.get("question", "")}', ""]
        else:
            lines += [f'行动目标 · {seat_name(s, a["target"])}', ""]
        lines += [f'OS · {a["reason"] or "未提供"}', "", f'自报怀疑度 · {json.dumps(a["suspicions"], ensure_ascii=False)}', "",
                  f'私有记忆 · {a.get("memory") or "未提供"}', "", cost(a["generation"]), ""]
    interruptions(len(audits) + 1)
    return lines


def export(archive_path, directory=ROOT / "artifacts"):
    archive = json.loads(archive_path.read_text(encoding="utf-8"))
    if archive.get("provider") != "arena" or "snapshot" not in archive:
        raise ValueError("请选择多模型主持人完整档案。")
    game = replay(archive)
    s = game.state
    if s != archive["snapshot"]:
        raise ValueError("事件与审计不一致，无法生成实录。")
    view = game.view("god")
    stats = view["stats"]
    report = {k: s[k] for k in ("id", "seed", "winner", "generation", "day", "phase", "strategy", "discussion_rounds")}
    report.update(checkpoint=view["checkpoint"], players=scoreboard(s, stats), highlights=highlights(s),
                  totals={k: v for k, v in stats.items() if k != "seats"}, note=NOTE)
    report.update(initial_lineup=s.get("initial_lineup", s["lineup"]), provider_changes=s.get("provider_changes", []))
    report["usage_differences"] = []
    for row in s["lineup"]:
        calls = (a["generation"]["usage"] for a in s["audits"] + s["interruptions"] if a["actor"] == row["seat"])
        gaps = [u["total_tokens"] - u["prompt_tokens"] - u["completion_tokens"]
                for u in calls if all(k in u for k in TOKEN_FIELDS)]
        if any(gaps):
            report["usage_differences"].append({"seat": row["seat"], "calls": sum(bool(g) for g in gaps),
                                                "difference": sum(gaps)})
    report["timeline"] = [{"event_id": e["id"], "day": e["day"], "actor": e["actor"], "text": e["text"]} for e in s["events"]
                          if e["kind"] in ("check", "death", "vote_result", "tie", "finish")]
    intro = header(s, report)
    brief = ["# CS0502 · 电子斗蛐蛐", "", *intro]
    if report["timeline"]:
        brief += ["## 关键事件（全知视角）", ""]
        for e in report["timeline"]:
            actor = seat_name(s, e["actor"]) + " " if e["actor"] else ""
            brief.append(f'- #{e["event_id"]} · 第 {e["day"]} 天 · {actor}{e["text"]}')
    brief += ["", "## 公开发言 vs 内心 OS", ""]
    for h in report["highlights"]:
        brief += [f'### #{h["event_id"]} · {seat_name(s, h["seat"])} · {h["title"]}', "",
                  f'公开发言　{h["speech"]}', "", f'内心 OS　{h["os"]}', ""]
    if not report["highlights"]:
        brief.append("尚无同时包含发言与决策摘要的事件。")
    outputs = {"transcript.md": "\n".join(transcript(s, intro)), "ppt.md": "\n".join(brief),
               "ppt.json": json.dumps(report, ensure_ascii=False, indent=2)}
    directory.mkdir(parents=True, exist_ok=True)
    paths = [directory / f"{archive_path.stem}-{name}" for name in outputs]
    for path, data in zip(paths, outputs.values()):
        if path.is_symlink() or (path.exists() and path.samefile(archive_path)):
            raise ValueError("导出文件不能指向输入档案或符号链接。")
        path.touch(mode=0o600)
        path.chmod(0o600)
        path.write_text(data + "\n", encoding="utf-8")
    return paths


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    for path in export(parser.parse_args().archive):
        print(path)
