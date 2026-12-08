"""客户卡 MCP 服务（stdio）。

MCP 是什么：Agent 接工具的通用插头。这个程序由 Claude Code 启动，两边通过标准输入输出一行一条 JSON 说话
（JSON-RPC 2.0）。Claude Code 先问“你有哪些工具”（tools/list），模型决定要用时再说“调这个工具、参数是这些”
（tools/call），这里执行完把结果交回去。只用 Python 标准库，容器里不用装任何包。

规矩写在工具里，而不是只写在提示词里：
- 只能看、只能改本顾问（环境变量 CONSULTANT_ID）名下的客户；
- 只能写白名单里的字段；需求类字段只认学生和家长的话，主管、销代说的不算；
- 除顾问自己说的以外，每项必须带原话；推断出来的一律标“待确认”；
- 每次写都留历史，旧值不丢。
CRM 商机字段只读：要改 CRM 只能“建议”，由顾问确认（不在这个工具里）。

环境变量：CARD_DB（SQLite 文件路径，必填）、CONSULTANT_ID（必填）、CARD_NOW（可选，模拟“现在”的时间）。
"""
import json
import os
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "common"))
from mcp_stdio import ToolError, serve  # noqa: E402
import ctx  # noqa: E402

SERVER_INFO = {"name": "customer-card", "version": "0.1.0"}

FOLLOW_STATUS = {1: "未处理", 2: "未联系上", 3: "已联系上", 4: "暂无需求", 5: "跑单",
                 6: "申请中", 7: "订房成功", 8: "待顾问处理", 9: "无房"}
DEGREE = {2: "本科", 3: "硕士", 4: "博士"}

# 客户卡字段白名单：键 → (中文名, 类别, 是否列表)。类别决定谁的话算数。
FIELDS = {
    "stage":            ("阶段", "判断", False),
    "move_in":          ("起租时间", "需求", False),
    "school":           ("学校", "需求", False),
    "city":             ("城市", "需求", False),
    "room_type":        ("户型", "需求", False),
    "lease":            ("租期", "需求", False),
    "gender_pref":      ("男女生房", "需求", False),
    "orientation":      ("朝向", "需求", False),
    "budget_said":      ("预算（学生说的）", "需求", False),
    "budget_confirmed": ("预算（确认过的）", "顾问", False),
    "named_buildings":  ("点名楼", "需求", True),
    "rejected":         ("拒绝过的", "需求", True),
    "materials":        ("材料进展", "需求", False),
    "decision_maker":   ("谁做决定", "事实", False),
    "last_touch":       ("最近一次联系和由头", "事实", False),
    "consultant_class": ("顾问的分类", "顾问", False),
    "call_notes":       ("电话要点", "顾问", False),
    "deadline":         ("要在哪天前定", "需求", False),
    "cares":            ("最在意什么", "需求", True),
    "viewed":           ("看过或候选的房", "事实", True),
    "aftersale":        ("售后诉求（只记要办什么，不记卡号证件）", "事实", True),
    "others_said":      ("旁人说的（主管、销代、公寓；不改需求）", "旁注", True),
}
STAGES = ["接入", "探需", "推房", "确认房态", "申请", "已入住"]
SPEAKERS = {"学生", "家长", "顾问", "系统"}
BYSTANDERS = {"主管", "销代", "公寓"}          # 他们的话不改需求，只能记进 others_said
DEMAND_SPEAKERS = {"学生", "家长", "顾问"}


def db() -> sqlite3.Connection:
    if not os.environ.get("CARD_DB"):
        raise ToolError("服务没配 CARD_DB，找管理员")
    return ctx.connect()


def me() -> str:
    cid = os.environ.get("CONSULTANT_ID")
    if not cid:
        raise ToolError("服务没配 CONSULTANT_ID，找管理员")
    return cid


def own_intent(conn, intent_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM crm_rent_intent WHERE id = ?", (intent_id,)).fetchone()
    # 不是自己名下的，和不存在一样回答：不泄露别的顾问有这个客户。
    if row is None or row["assistant_id"] != me():
        raise ToolError(f"你名下没有商机 {intent_id}。先用 list_my_customers 找到正确的商机号；听不清是哪位学生就问顾问，不要猜。")
    return row


def crm_view(r: sqlite3.Row) -> dict:
    budget = None
    if r["budget_start"] is not None:
        lo, hi = r["budget_start"], r["budget_end"]
        rng = f"{lo:g}" if lo == hi else f"{lo:g}–{hi:g}"
        budget = f"{rng} {r['budget_currency']}/{ {'week': '周', 'month': '月'}.get(r['budget_unit'], r['budget_unit']) }"
    return {"商机号": r["id"], "姓名": r["account_name"], "城市": r["city_name"], "学校": r["school_name"],
            "年级": DEGREE.get(r["degree"]), "预计入住": r["check_in_time"], "预算": budget,
            "跟进状态": FOLLOW_STATUS.get(r["follow_status"]), "优先级": r["level"], "备注": r["remark"],
            "创建时间": r["created_at"]}


def field_view(f: sqlite3.Row) -> dict:
    label, _, is_list = FIELDS.get(f["field"], (f["field"], "", False))
    return {"字段": f["field"], "名称": label,
            "值": json.loads(f["value"]) if is_list else f["value"],
            "原话": f["quote"], "说话人": f["speaker"], "说的时间": f["said_at"],
            "状态": f["status"], "更新": f"{f['updated_at']} · {f['updated_by']}"}


# ---------------- 工具 ----------------

def list_my_customers(args: dict) -> dict:
    kw = (args.get("keyword") or "").strip()
    conn = db()
    sql = "SELECT * FROM crm_rent_intent WHERE assistant_id = ?"
    params: list = [me()]
    if kw:
        sql += " AND (account_name LIKE ? OR id LIKE ? OR city_name LIKE ? OR school_name LIKE ?)"
        params += [f"%{kw}%"] * 4
    rows = conn.execute(sql + " ORDER BY id", params).fetchall()
    out = []
    for r in rows:
        last = conn.execute("SELECT max(updated_at) FROM card_field WHERE intent_id = ? AND updated_by != 'seed'",
                            (r["id"],)).fetchone()[0]
        out.append({"商机号": r["id"], "姓名": r["account_name"], "城市": r["city_name"],
                    "跟进状态": FOLLOW_STATUS.get(r["follow_status"]), "客户卡最后更新": last})
    return {"顾问": me(), "共": len(out), "客户": out}


def read_customer_card(args: dict) -> dict:
    intent_id = str(args.get("intent_id") or "").strip()
    conn = db()
    r = own_intent(conn, intent_id)
    fields = conn.execute("SELECT * FROM card_field WHERE intent_id = ? ORDER BY field", (intent_id,)).fetchall()
    filled = {f["field"] for f in fields}
    return {"CRM（只读，要改请建议顾问）": crm_view(r),
            "客户卡": [field_view(f) for f in fields],
            "还空着的字段": [f"{k}（{v[0]}）" for k, v in FIELDS.items() if k not in filled],
            "改动历史条数": conn.execute("SELECT count(*) FROM card_history WHERE intent_id = ?",
                                   (intent_id,)).fetchone()[0]}


def _check_update(u: dict) -> tuple:
    field = str(u.get("field") or "").strip()
    if field not in FIELDS:
        raise ToolError(f"没有字段 {field!r}。能写的字段：{', '.join(FIELDS)}。CRM 字段（预算、入住时间、跟进状态）不能在这里改。")
    label, kind, is_list = FIELDS[field]
    value = u.get("value")
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ToolError(f"{label}：值不能为空")
    value = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    speaker = str(u.get("speaker") or "").strip()
    if field == "others_said":
        if speaker not in BYSTANDERS:
            raise ToolError("others_said 只记主管、销代、公寓说的话；学生、家长、顾问说的写到对应字段。")
        if not (u.get("quote") or "").strip():
            raise ToolError("旁人说的也要带原话（quote）")
    elif speaker in BYSTANDERS:
        raise ToolError(f"{label}：{speaker}说的不能改需求。要记就记到 others_said（旁人说的，不改需求），"
                        "需要的话提醒顾问去问学生本人。")
    elif speaker not in SPEAKERS:
        raise ToolError(f"{label}：说话人 {speaker!r} 不认。只认 学生 / 家长 / 顾问 / 系统；主管、销代说的不能写进客户卡。")
    if kind == "需求" and speaker not in DEMAND_SPEAKERS:
        raise ToolError(f"{label} 是需求类字段，只有学生、家长或顾问的话能改。")
    if kind == "顾问" and speaker != "顾问":
        raise ToolError(f"{label} 只能由顾问自己说了才写。")
    quote = (u.get("quote") or "").strip() or None
    if re.search(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)", f"{value} {quote or ''}"):
        raise ToolError(f"{label}：里面有像银行卡号、证件号的长数字。客户卡不记这些，去掉再写。")
    if speaker in ("学生", "家长") and not quote:
        raise ToolError(f"{label}：{speaker}说的必须带原话（quote）。聊天里找不到原话就不写。")
    if quote and len(quote) > 300:
        raise ToolError(f"{label}：原话太长，只摘关键的一两句（300 字以内）")
    if field == "stage" and value not in STAGES:
        raise ToolError(f"阶段只能是：{' / '.join(STAGES)}")
    status = "待确认" if u.get("inferred") else "确认"
    return field, label, is_list, value, speaker, quote, status, (u.get("said_at") or None)


def update_customer_card(args: dict) -> dict:
    intent_id = str(args.get("intent_id") or "").strip()
    updates = args.get("updates") or []
    reason = (args.get("reason") or "").strip()
    if not updates:
        raise ToolError("updates 不能为空")
    if not reason:
        raise ToolError("写一句为什么改（reason），顾问回头看历史要用")
    checked = [_check_update(u) for u in updates]   # 先全部检查，有一条不行就一条都不写
    conn = db()
    own_intent(conn, intent_id)
    t, changes = ctx.now(conn), []
    with conn:
        for field, label, is_list, value, speaker, quote, status, said_at in checked:
            old = conn.execute("SELECT value FROM card_field WHERE intent_id = ? AND field = ?",
                               (intent_id, field)).fetchone()
            old_v = old["value"] if old else None
            if is_list:   # 点名楼、拒绝过的：往里加，不覆盖
                items = json.loads(old_v) if old_v else []
                if value not in items:
                    items.append(value)
                new_v = json.dumps(items, ensure_ascii=False)
            else:
                new_v = value
            conn.execute("INSERT OR REPLACE INTO card_field VALUES (?,?,?,?,?,?,?,?,?)",
                         (intent_id, field, new_v, quote, speaker, said_at, status, t, "agent"))
            conn.execute("INSERT INTO card_history (intent_id, field, old_value, new_value, quote, speaker, reason,"
                         " changed_at, changed_by) VALUES (?,?,?,?,?,?,?,?,?)",
                         (intent_id, field, old_v, new_v, quote, speaker, reason, t, "agent"))
            changes.append({"字段": label, "旧值": json.loads(old_v) if (is_list and old_v) else old_v,
                            "新值": json.loads(new_v) if is_list else new_v, "状态": status})
    return {"商机号": intent_id, "已写入": changes, "时间": t}


def card_history(args: dict) -> dict:
    intent_id = str(args.get("intent_id") or "").strip()
    conn = db()
    own_intent(conn, intent_id)
    sql, params = "SELECT * FROM card_history WHERE intent_id = ?", [intent_id]
    if args.get("field"):
        sql += " AND field = ?"
        params.append(args["field"])
    rows = conn.execute(sql + " ORDER BY id DESC LIMIT 30", params).fetchall()
    return {"商机号": intent_id, "历史": [
        {"编号": h["id"], "字段": FIELDS.get(h["field"], (h["field"],))[0], "旧值": h["old_value"],
         "新值": h["new_value"], "原话": h["quote"], "说话人": h["speaker"], "原因": h["reason"],
         "时间": h["changed_at"], "谁改的": h["changed_by"]} for h in rows]}


def _extra(conn, intent_id: str) -> dict:
    try:
        x = conn.execute("SELECT * FROM crm_extra WHERE intent_id = ?", (intent_id,)).fetchone()
    except sqlite3.OperationalError:
        x = None
    if x is None:
        return {}
    out = {"加微信": x["wechat_added_at"], "最后聊天": x["last_chat_at"], "标记": json.loads(x["flags"] or "[]"),
           "材料": x["materials"], "订单": x["order_status"], "订的楼": x["order_building"],
           "合同到": x["lease_end"], "备注": x["note"]}
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def _days(a: str | None, b: str) -> int | None:
    if not a:
        return None
    return (datetime.fromisoformat(b[:10]) - datetime.fromisoformat(a[:10])).days


def _brief(conn, r: sqlite3.Row, t: str) -> dict:
    """一位客户压成一小段：CRM 要点 + 客户卡每项一行（带说话人、时间、原话）。"""
    x = _extra(conn, r["id"])
    lines = []
    for f in conn.execute("SELECT * FROM card_field WHERE intent_id = ? ORDER BY field", (r["id"],)):
        label = FIELDS.get(f["field"], (f["field"],))[0]
        q = f"，原话“{f['quote']}”" if f["quote"] else ""
        lines.append(f"{label}：{f['value']}（{f['speaker']} {f['said_at'] or ''}{q}，{f['status']}）")
    d = _days(x.get("最后聊天"), t)
    try:      # 最近两句学生或家长的话：很多人卡片是空的，要紧的那句在聊天里
        recent = [f"{m['sent_at']} {m['role']}：{m['text']}" for m in conn.execute(
            "SELECT * FROM chat_msg WHERE intent_id = ? AND role IN ('学生','家长') AND sent_at <= ? "
            "ORDER BY sent_at DESC, id DESC LIMIT 2", (r["id"], t))][::-1]
    except sqlite3.OperationalError:
        recent = []
    return {"商机号": r["id"], "姓名": r["account_name"], "学校": r["school_name"], "预计入住": r["check_in_time"],
            "CRM预算": crm_view(r)["预算"], "跟进状态": FOLLOW_STATUS.get(r["follow_status"]),
            "多少天没聊": d, **x, "客户卡": lines, "最近两句": recent}


def read_customer_cards(args: dict) -> dict:
    ids = [str(i).strip() for i in (args.get("intent_ids") or []) if str(i).strip()]
    if not ids:
        raise ToolError("intent_ids 不能为空")
    if len(ids) > 30:
        raise ToolError("一次最多读 30 位，分几次读")
    conn = db()
    t, out, missing = ctx.now(conn), [], []
    for i in ids:
        r = conn.execute("SELECT * FROM crm_rent_intent WHERE id = ? AND assistant_id = ?", (i, me())).fetchone()
        if r is None:
            missing.append(i)
        else:
            out.append(_brief(conn, r, t))
    return {"现在": t, "客户": out, "你名下没有的": missing}


def screen_customers(args: dict) -> dict:
    """规则粗筛：按城市、起租月、户型、价位（学生说的预算 ±15%）、多久没聊，筛出可能对得上的人。不做判断，只缩小范围。"""
    conn = db()
    t = ctx.now(conn)
    rows = conn.execute("SELECT * FROM crm_rent_intent WHERE assistant_id = ? ORDER BY id", (me(),)).fetchall()
    city = (args.get("city") or "").strip()
    month = (args.get("move_in_month") or "").strip()          # 2027-02
    room = (args.get("room_type") or "").strip().lower()
    price = args.get("price")
    min_silent = args.get("min_days_silent")
    include_done = bool(args.get("include_closed"))
    out, skipped = [], {"已成交": 0, "退群或删好友": 0}
    for r in rows:
        x = _extra(conn, r["id"])
        flags = x.get("标记", [])
        if not include_done:
            if r["follow_status"] == 7:
                skipped["已成交"] += 1
                continue
            if any(f in ("退群", "删好友") for f in flags):
                skipped["退群或删好友"] += 1
                continue
        if city and city not in (r["city_name"] or ""):
            continue
        if month and not (r["check_in_time"] or "").startswith(month):
            continue
        card = {f["field"]: f["value"] for f in conn.execute(
            "SELECT field, value FROM card_field WHERE intent_id = ?", (r["id"],))}
        if room and room not in (card.get("room_type") or "").lower():
            continue
        if price is not None:
            said = re.search(r"\d+", card.get("budget_said") or "") or None
            base = float(said.group(0)) if said else (r["budget_end"] or r["budget_start"])
            if base is not None and not (base * 0.85 <= float(price) <= base * 1.15):
                continue
        d = _days(x.get("最后聊天"), t)
        if min_silent is not None and (d is None or d < int(min_silent)):
            continue
        out.append({"商机号": r["id"], "姓名": r["account_name"], "预计入住": r["check_in_time"],
                    "户型": card.get("room_type"), "预算（学生说的）": card.get("budget_said"),
                    "点名楼": json.loads(card["named_buildings"]) if "named_buildings" in card else [],
                    "拒绝过的": json.loads(card["rejected"]) if "rejected" in card else [],
                    "多少天没聊": d, "标记": flags, "订单": x.get("订单"), "订的楼": x.get("订的楼")})
    return {"现在": t, "对得上的": out, "共": len(out), "已按规则跳过": skipped,
            "提醒": "这只是粗筛。每个人现在碰不碰，还要读他的客户卡和聊天再判断；点名楼、拒绝项、已订别处的要拿掉并写原因。"}


ID_PROP = {"type": "string", "description": "商机号，例如 U020。不知道就先调 list_my_customers"}
TOOLS = [
    {"name": "list_my_customers",
     "description": "列出本顾问名下的客户（商机号、姓名、城市、CRM 跟进状态、客户卡最后更新时间）。可按姓名、商机号、城市、学校搜。",
     "inputSchema": {"type": "object", "properties": {"keyword": {"type": "string", "description": "可选，搜索词"}}},
     "fn": list_my_customers},
    {"name": "read_customer_card",
     "description": "读一位客户的客户卡：CRM 商机字段（只读）+ 客户卡每个字段的值、原话、说话人、时间、确认状态 + 还空着的字段。处理任何一位客户前先读。",
     "inputSchema": {"type": "object", "properties": {"intent_id": ID_PROP}, "required": ["intent_id"]},
     "fn": read_customer_card},
    {"name": "read_customer_cards",
     "description": "一次读多位客户（最多 30 位）的要点：CRM 要点、多少天没聊、标记、材料、订单，加客户卡每项一行。早报分拣、一个变化对多个人时用，省得一位一位读。",
     "inputSchema": {"type": "object", "required": ["intent_ids"], "properties": {
         "intent_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 30}}},
     "fn": read_customer_cards},
    {"name": "screen_customers",
     "description": ("规则粗筛：变化事件（活动、房态、新房）进来时，先用它按城市、起租月、户型、价位、多久没聊缩小范围，"
                     "价位按学生说的预算 ±15% 算。默认跳过已成交、退群、删好友的。结果只是候选，不是结论。"),
     "inputSchema": {"type": "object", "properties": {
         "city": {"type": "string"}, "move_in_month": {"type": "string", "description": "如 2027-02"},
         "room_type": {"type": "string", "description": "如 studio"},
         "price": {"type": "number", "description": "这套房的周租，用来和学生说的预算 ±15% 比"},
         "min_days_silent": {"type": "integer", "description": "只要至少这么多天没聊的"},
         "include_closed": {"type": "boolean", "description": "把已成交、退群、删好友的也列出来"}}},
     "fn": screen_customers},
    {"name": "update_customer_card",
     "description": ("写客户卡。每项必须带说话人；学生、家长说的必须带聊天里的原话；推断的把 inferred 设为 true（会标“待确认”）。"
                     "点名楼、拒绝过的会追加不覆盖。一次可写多项，有一项不合规则整批不写，并说明原因。"
                     f"可写字段：{'；'.join(f'{k}={v[0]}' for k, v in FIELDS.items())}。阶段取值：{'/'.join(STAGES)}。"),
     "inputSchema": {"type": "object", "required": ["intent_id", "updates", "reason"], "properties": {
         "intent_id": ID_PROP,
         "reason": {"type": "string", "description": "为什么改，一句话"},
         "updates": {"type": "array", "minItems": 1, "items": {
             "type": "object", "required": ["field", "value", "speaker"], "properties": {
                 "field": {"type": "string", "enum": list(FIELDS)},
                 "value": {"type": "string"},
                 "speaker": {"type": "string", "enum": sorted(SPEAKERS | BYSTANDERS)},
                 "quote": {"type": "string", "description": "原话，学生/家长说的必填"},
                 "said_at": {"type": "string", "description": "原话的时间，如 2027-05-20T10:12"},
                 "inferred": {"type": "boolean", "description": "是推断不是原话时设 true"}}}}}},
     "fn": update_customer_card},
    {"name": "card_history",
     "description": "看一位客户的客户卡改动历史（最近 30 条，可按字段筛）。",
     "inputSchema": {"type": "object", "required": ["intent_id"], "properties": {
         "intent_id": ID_PROP, "field": {"type": "string", "enum": list(FIELDS)}}},
     "fn": card_history},
]
INSTRUCTIONS = "顾问助理的客户卡。只看得到本顾问名下的客户；需求类字段只认学生和家长的原话。"

if __name__ == "__main__":
    serve(TOOLS, SERVER_INFO, INSTRUCTIONS)
