"""草稿 MCP 服务（stdio）：Agent 写给学生、家长的话，只能从这里交给顾问。

- submit_draft：交一份草稿。必须先过守门钩子：钩子放行时发了一张一次性凭证，这里核对凭证再收；
  没凭证（钩子没跑、或内容在检查之后被改过）一律拒收。所以就算钩子配置丢了，草稿也溜不出去。
- list_drafts：看本顾问名下还在等确认的草稿。
这里只“交给顾问”，不发给学生：发送永远是顾问自己点。

环境变量：CARD_DB、CONSULTANT_ID、CARD_NOW（同客户卡服务）。
"""
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "common"))
sys.path.insert(0, str(ROOT / "gate"))
from mcp_stdio import ToolError, serve  # noqa: E402
from rules import args_hash, expires_at  # noqa: E402
import ctx  # noqa: E402


def db() -> sqlite3.Connection:
    return ctx.connect()


def me() -> str:
    return os.environ["CONSULTANT_ID"]


def submit_draft(args: dict) -> dict:
    intent_id = str(args.get("intent_id") or "").strip()
    text = str(args.get("text") or "")
    reason = (args.get("reason") or "").strip()
    sources = args.get("sources") or []
    to = str(args.get("to") or "学生").strip()
    if to not in ("学生", "家长", "对接群"):
        raise ToolError("to 只能是 学生 / 家长 / 对接群")
    if not reason:
        raise ToolError("写一句为什么现在发（reason），顾问要靠它判断发不发")
    conn = db()
    h = args_hash(intent_id, text)
    with conn:
        permit = conn.execute("SELECT id FROM gate_log WHERE args_hash = ? AND passed = 1 AND permit_used = 0 "
                              "AND consultant = ? ORDER BY id DESC LIMIT 1", (h, me())).fetchone()
        if permit is None:
            raise ToolError("没有守门的放行凭证，草稿没收。可能是守门没跑，或者内容在检查之后被改过。告诉顾问。")
        conn.execute("UPDATE gate_log SET permit_used = 1 WHERE id = ?", (permit["id"],))
        cur = conn.execute("INSERT INTO draft (intent_id, consultant, text, reason, sources, status, created_at,"
                           " expires_at, to_whom) VALUES (?,?,?,?,?,?,?,?,?)",
                           (intent_id, me(), text, reason, json.dumps(sources, ensure_ascii=False),
                            "待顾问确认", ctx.now(conn), expires_at(sources), to))
    return {"草稿编号": cur.lastrowid, "发给": to, "状态": "待顾问确认", "已过守门": True,
            "有效到": expires_at(sources) or "不含会过期的事实",
            "提醒": "已交给顾问，由顾问自己复制或点发送。不要告诉学生“已经发了”。"}


def list_drafts(args: dict) -> dict:
    conn = db()
    rows = conn.execute("SELECT d.*, c.account_name FROM draft d JOIN crm_rent_intent c ON c.id = d.intent_id "
                        "WHERE d.consultant = ? AND d.status = '待顾问确认' ORDER BY d.id DESC", (me(),)).fetchall()
    t = ctx.now(conn)
    return {"待确认": [{"编号": r["id"], "学生": r["account_name"], "商机号": r["intent_id"], "发给": r["to_whom"],
                     "草稿": r["text"],
                     "为什么": r["reason"], "交的时间": r["created_at"],
                     "有效到": r["expires_at"] or "—",
                     "过期了要再查": bool(r["expires_at"] and r["expires_at"] < t)} for r in rows]}


TOOLS = [
    {"name": "submit_draft",
     "description": ("把写给学生、家长或公寓对接群的一条消息交给顾问确认（不会直接发出去，发送永远是顾问自己点）。"
                     "发给对接群的问话把 to 设成“对接群”，只问房态和申请进度，不带学生姓名和联系方式（G8）。交之前守门会自动检查："
                     "G1 只发给本人（不出现别人的名字、内部编号、证件号）、G2 点名楼、G3 拒绝项、"
                     "G4 价格/返现/房态要带出处且 24 小时内查的、G5 不承诺退款退租价格和一定有房、G6 每天每人一轮。"
                     "被拦下会告诉你原因，改好再交。"),
     "inputSchema": {"type": "object", "required": ["intent_id", "text", "reason"], "properties": {
         "intent_id": {"type": "string", "description": "商机号（对接群问话也填是为哪位学生问的，问话里不要出现他的名字）"},
         "to": {"type": "string", "enum": ["学生", "家长", "对接群"], "description": "发给谁，默认学生"},
         "text": {"type": "string", "description": "要发给学生的原文，1–3 条短消息，用空行隔开"},
         "reason": {"type": "string", "description": "为什么现在发、依据是什么（给顾问看，不发给学生）"},
         "sources": {"type": "array", "description": "草稿里每个价格、返现、活动、房态的出处。活动要填情报库那条的 intel_id", "items": {
             "type": "object", "required": ["fact", "source", "checked_at"], "properties": {
                 "fact": {"type": "string"}, "source": {"type": "string"},
                 "intel_id": {"type": "integer", "description": "出自情报库的，填 read_intel 返回的编号；守门按那条的确认状态和保质期核对"},
                 "checked_at": {"type": "string", "description": "什么时候查的，如 2027-05-20T09:30"}}}}}},
     "fn": submit_draft},
    {"name": "list_drafts",
     "description": "列出本顾问名下还在等确认的草稿，标出哪些已经过期要再查。",
     "inputSchema": {"type": "object", "properties": {}},
     "fn": list_drafts},
]

if __name__ == "__main__":
    serve(TOOLS, {"name": "drafts", "version": "0.1.0"}, "顾问助理的草稿箱。草稿只交给顾问，发送由顾问自己点。")
