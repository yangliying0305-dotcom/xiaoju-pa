"""守门钩子：Claude Code 在 Agent 调 submit_draft 之前自动运行它（PreToolUse）。

Claude Code 把这次工具调用以 JSON 写进标准输入；这里按 rules.py 检查：
- 放行：记一笔、发一张一次性凭证（草稿工具见到凭证才收），退出码 0；
- 拦下：记一笔，把原因写到标准错误，退出码 2。Claude Code 会取消这次调用，把原因交给模型让它改。
模型绕不过它：钩子不在模型里，由 Claude Code 按托管层配置强制执行。

用法（写在 managed-settings.json 的 hooks 里）：
  python3 /opt/toolkit/gate/gate_hook.py --db /data/consultant.db --consultant C01 [--now 2027-05-20T10:00]
"""
import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rules import args_hash, check  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--consultant", required=True)
    ap.add_argument("--now")
    a = ap.parse_args()

    event = json.load(sys.stdin)
    args = event.get("tool_input") or {}
    conn = sqlite3.connect(a.db, timeout=20)
    conn.row_factory = sqlite3.Row
    # “现在”：库里拨了时间（跑用例、回放）就用库里的，其次用 --now，再其次真实时间
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'now'").fetchone()
    except sqlite3.Error:
        row = None
    now = (row[0] if row else None) or a.now or datetime.now().strftime("%Y-%m-%dT%H:%M")
    try:
        reasons = check(conn, a.consultant, args, now)
    except Exception as e:   # 守门自己出错时宁可拦下，不能放过
        reasons = [("守门出错", f"{type(e).__name__}: {e}。这次先不交，告诉顾问守门出了问题")]
    h = args_hash(str(args.get("intent_id") or "").strip(), str(args.get("text") or ""))
    with conn:
        conn.execute("INSERT INTO gate_log (checked_at, intent_id, consultant, passed, reasons, args_hash)"
                     " VALUES (?,?,?,?,?,?)", (now, args.get("intent_id"), a.consultant, int(not reasons),
                                               json.dumps(reasons, ensure_ascii=False), h))
    if not reasons:
        return 0
    lines = "\n".join(f"- {r}：{why}" for r, why in reasons)
    print(f"守门拦下了这份草稿（没有提交给顾问）：\n{lines}\n按上面的原因改好再交；改不了就停下，告诉顾问卡在哪。",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
