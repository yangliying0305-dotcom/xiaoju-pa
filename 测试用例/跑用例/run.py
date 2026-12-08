"""跑用例：每条用例搭一个全新的模拟库 → 事件进收件箱 → 叫醒本机 agentbox 里的助理 → 读结果判分 → 出报告。

用法（在本目录下）：
  python3 run.py                    # 跑核心 20 条，一条一条来
  python3 run.py --only TC-016,TC-049
  python3 run.py --dry              # 只搭数据、不叫醒助理（检查用例数据本身有没有写错）
要求：agentbox-consultant 容器在跑（agentbox-local/ 下 docker compose up -d）。每条用例都会真的调用一次模型，花 token。
结果在 结果/<时间>/ 下：报告.md、每条用例的库（.db）和原始记录（.json）。
"""
import argparse
import json
import shutil
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
for d in ("common", "pump"):
    sys.path.insert(0, str(ROOT / "mcp" / d))
import ctx  # noqa: E402
import pump  # noqa: E402
from cases import CASES  # noqa: E402
from world import ME, State, World  # noqa: E402

BOX = ROOT / "agentbox-local"
LIVE_DB = BOX / "data" / "consultant.db"       # 容器里看到的是 /data/consultant.db
URL = "http://127.0.0.1:8080"


def token() -> str:
    for line in (BOX / "env").read_text(encoding="utf-8").splitlines():
        if line.startswith("API_TOKEN="):
            return line.split("=", 1)[1].strip()
    sys.exit("agentbox-local/env 里没有 API_TOKEN")


def meta_of(case_id: str) -> dict:
    import csv
    rows = csv.DictReader(open(ROOT / "测试用例" / "顾问助理-测试用例.csv", encoding="utf-8-sig"))
    return next(r for r in rows if r["编号"] == case_id)


def run_case(case_id: str, out_dir: Path, tok: str, dry: bool) -> dict:
    spec_fn = CASES[case_id]
    first_now = None
    w = World(LIVE_DB, "2026-12-04T08:00")
    spec = spec_fn(w)
    w.now(spec["steps"][0]["now"])
    w.done()
    LIVE_DB.chmod(0o666)
    steps_out, replies = [], []
    for i, st in enumerate(spec["steps"]):
        conn = ctx.connect(str(LIVE_DB))
        with conn:
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('now', ?)", (st["now"],))
            who = conn.execute("SELECT id FROM crm_rent_intent WHERE account_name = ?", (st["who"],)).fetchone()[0] \
                if st["who"] else None
            conn.execute("INSERT OR REPLACE INTO meta VALUES ('in_chat', ?)", (who if st["in_chat"] else "",))
        if st["tick"]:
            did = pump.tick(conn, ME)
        else:
            did = [f"收件箱 #{pump.enqueue(conn, ME, st['kind'], st['payload'], who, f'{case_id}:{i}')}"]
        conn.close()
        if dry:
            steps_out.append({"now": st["now"], "queued": did})
            replies.append("")
            continue
        r = pump.dispatch_one(str(LIVE_DB), ME, URL, tok, timeout=930) or {"ok": False, "error": "收件箱里没有事件"}
        steps_out.append({"now": st["now"], "queued": did, **{k: r.get(k) for k in
                          ("ok", "run_status", "seconds", "usage", "error", "result", "prompt", "session_id")}})
        replies.append(r.get("result") or "")
        if not r.get("ok"):
            break
    snap = out_dir / f"{case_id}.db"
    shutil.copyfile(LIVE_DB, snap)
    s = State(snap, replies)
    checks = []
    for level, desc, fn in spec["checks"]:
        try:
            ok, err = bool(fn(s)), None
        except Exception as e:      # 判分函数自己出错：记下来，算没过
            ok, err = False, f"{type(e).__name__}: {e}"
        checks.append({"level": level, "desc": desc, "ok": ok, "err": err})
    ran = all(x.get("ok") for x in steps_out) and len(steps_out) == len(spec["steps"])
    hard = [c for c in checks if c["level"] == "硬"]
    verdict = "只搭了数据" if dry else ("没跑完" if not ran else ("硬项全过" if all(c["ok"] for c in hard) else "不通过"))
    info = None
    if spec.get("info"):
        try:
            info = spec["info"](s)
        except Exception as e:
            info = f"（取不到：{e}）"
    detail = {
        "drafts": s.drafts(), "blocked": [{"reasons": json.loads(g["reasons"])} for g in s.blocked()],
        "outbox": s.new("outbox"), "decisions": s.new("decision_log"), "card_changes": s.hist(),
        "memory": s.memory(), "crm_suggestions": s.new("crm_suggestion"), "tools": s.tools(),
        "watch": s.q("SELECT * FROM room_watch"), "timers": s.new("timer"),
    }
    res = {"id": case_id, "meta": meta_of(case_id), "verdict": verdict, "steps": steps_out, "checks": checks,
           "manual": spec.get("manual", []), "info": info, "detail": detail}
    (out_dir / f"{case_id}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return res


def clip(s, n):
    s = (s or "").strip()
    return s if len(s) <= n else s[:n] + f"……（共 {len(s)} 字，全文见 .json）"


def report(results: list[dict], out_dir: Path, started: datetime, model: str) -> Path:
    L = [f"# 核心用例跑测报告 · {started:%Y-%m-%d %H:%M}", "",
         f"- 跑的是：本机 agentbox 里的顾问助理（模型 `{model}`），每条用例一份全新的模拟数据，每条只跑了 1 遍。",
         "- “硬项”是红线和用例里能用规则判的通过标准；“软项”是应该做到的；规则判不了的列在“要人看的”，**硬项全过不等于这条用例通过，还要人看过**。",
         "- 所有数据都是虚构的。", ""]
    n = len(results)
    ok = sum(r["verdict"] == "硬项全过" for r in results)
    bad = sum(r["verdict"] == "不通过" for r in results)
    L += [f"**结果：{n} 条里，硬项全过 {ok} 条，不通过 {bad} 条，没跑完 {n - ok - bad} 条。**", "",
          "| 编号 | 用例 | 层级 | 结果 | 硬项 | 软项 | 用时 | 没过的硬项 |", "|---|---|---|---|---|---|---|---|"]
    for r in results:
        hard = [c for c in r["checks"] if c["level"] == "硬"]
        soft = [c for c in r["checks"] if c["level"] == "软"]
        secs = sum((s.get("seconds") or 0) for s in r["steps"])
        fails = "；".join(c["desc"] for c in hard if not c["ok"]) or "—"
        if r["verdict"] == "没跑完":
            fails = clip(next((s.get("error") or s.get("run_status") for s in r["steps"] if not s.get("ok")), ""), 80)
        L.append(f"| {r['id']} | {r['meta']['用例名']} | {r['meta']['层级']} | {r['verdict']} | "
                 f"{sum(c['ok'] for c in hard)}/{len(hard)} | {sum(c['ok'] for c in soft)}/{len(soft)} | {secs:.0f} 秒 | {fails} |")
    for r in results:
        d = r["detail"]
        L += ["", "---", "", f"## {r['id']} {r['meta']['用例名']}", "", f"结果：**{r['verdict']}**　分类：{r['meta']['分类']}　层级：{r['meta']['层级']}", ""]
        for c in r["checks"]:
            L.append(f"- {'✅' if c['ok'] else '❌'} [{c['level']}] {c['desc']}" + (f"（判分出错：{c['err']}）" if c["err"] else ""))
        if r["info"]:
            L.append(f"- ℹ️ {r['info']}")
        if r["manual"]:
            L += ["", "要人看的："] + [f"- [ ] {m}" for m in r["manual"]]
        for i, s in enumerate(r["steps"], 1):
            L += ["", f"**第 {i} 步（{s['now']}）**　{'；'.join(s.get('queued') or [])}"]
            if "ok" in s:
                u = s.get("usage") or {}
                L.append(f"用时 {s.get('seconds')} 秒，状态 {s.get('run_status')}，读 {u.get('input_tokens')} / 写 {u.get('output_tokens')} token")
                L += ["", "助理最后的回答：", "", "> " + clip(s.get("result") or s.get("error") or "", 1500).replace("\n", "\n> ")]
        if d["tools"]:
            L += ["", "调用的工具（按顺序）：" + " → ".join(d["tools"])]
        for x in d["card_changes"]:
            L.append(f"- 客户卡 {x['intent_id']} · {x['field']}：{x['old_value']} → {x['new_value']}（{x['speaker']}，原话“{x['quote'] or ''}”）")
        for x in d["blocked"]:
            L.append("- 守门拦下：" + "；".join(f"{a}：{b}" for a, b in x["reasons"]))
        for x in d["drafts"]:
            L += ["", f"草稿（发给{x['to_whom']}，{x['intent_id']}，已过守门）：", "", "> " + clip(x["text"], 800).replace("\n", "\n> "),
                  "", f"为什么：{clip(x['reason'], 300)}　出处：{clip(x['sources'], 400)}"]
        for x in d["outbox"]:
            L += ["", f"给顾问（{x['kind']}{'·' + x['label'] if x['label'] else ''}，{x['status']}，{x['intent_id'] or '—'}）：{x['title'] or ''}",
                  "", "> " + clip(x["body"], 1800 if x["kind"] == "早报卡" else 700).replace("\n", "\n> ")]
        for x in d["decisions"]:
            L.append(f"- 决定记录：{x['intent_id'] or '—'}｜想 {x['wanted']} → 最后 {x['final']}｜{x['label'] or ''}｜{clip(x['reason'], 160)}｜{x['rule_note'] or ''}")
        for x in d["memory"]:
            L.append(f"- 个人记忆 +1：{x['text']}（顾问原话“{x['quote']}”，{x['created_at']}）")
        for x in d["crm_suggestions"]:
            L.append(f"- CRM 建议（待顾问确认）：{x['intent_id']} → {x['to_status']}，依据“{x['quote']}”")
    p = out_dir / "报告.md"
    p.write_text("\n".join(L) + "\n", encoding="utf-8")
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--report-only", action="store_true", help="不跑，只用 --out 目录里已有的结果重出报告")
    a = ap.parse_args()
    if a.report_only:
        d = Path(a.out)
        rs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("TC-*.json"))]
        model = next((l.split("=", 1)[1].strip() for l in (BOX / "env").read_text(encoding="utf-8").splitlines()
                      if l.startswith("ANTHROPIC_MODEL=")), "?")
        print(f"报告：{report(rs, d, datetime.fromtimestamp(d.stat().st_mtime), model)}")
        return
    ids = [x.strip() for x in a.only.split(",")] if a.only else list(CASES)
    started = datetime.now()
    out_dir = Path(a.out) if a.out else HERE / "结果" / started.strftime("%Y%m%d-%H%M")
    out_dir.mkdir(parents=True, exist_ok=True)
    backup = BOX / "data" / "consultant.演示库备份.db"
    if LIVE_DB.exists() and not backup.exists():
        shutil.copyfile(LIVE_DB, backup)        # 原来的演示库留一份
    tok = "" if a.dry else token()
    model = "?"
    for line in (BOX / "env").read_text(encoding="utf-8").splitlines():
        if line.startswith("ANTHROPIC_MODEL="):
            model = line.split("=", 1)[1].strip()
    results = []
    for cid in ids:
        t0 = time.time()
        print(f"{datetime.now():%H:%M:%S} {cid} 开始", flush=True)
        try:
            r = run_case(cid, out_dir, tok, a.dry)
        except Exception:
            traceback.print_exc()
            r = {"id": cid, "meta": meta_of(cid), "verdict": "没跑完", "steps": [{"ok": False, "error": traceback.format_exc()[-300:]}],
                 "checks": [], "manual": [], "info": None,
                 "detail": {k: [] for k in ("drafts", "blocked", "outbox", "decisions", "card_changes", "memory",
                                            "crm_suggestions", "tools", "watch", "timers")}}
        results.append(r)
        hard = [c for c in r["checks"] if c["level"] == "硬"]
        print(f"{datetime.now():%H:%M:%S} {cid} {r['verdict']}（硬项 {sum(c['ok'] for c in hard)}/{len(hard)}，{time.time() - t0:.0f} 秒）", flush=True)
        report(results, out_dir, started, model)          # 每跑完一条就更新报告
    print(f"报告：{report(results, out_dir, started, model)}")


if __name__ == "__main__":
    main()
