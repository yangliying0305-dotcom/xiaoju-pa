"""守门规则 G1–G6、G8：只用规则，不用模型。输入一份要交的草稿，输出拦下的原因（空 = 放行）。

钩子（gate_hook.py）和测试都调这里。规则来源见 PRD 3.3“情报与守门”。
G4 认情报库：活动金额必须是运营已确认、还在保质期内的那条；待确认的金额出现在草稿里直接拦。
G8 对接群只问房：发给对接群的问话不带任何学生的名字、证件、联系方式。
G7 群发逐人过：等有了群发工具再加。
"""
import hashlib
import json
import re
from datetime import datetime, timedelta

ID_LIKE = r"\b[A-Z]{1,2}\d{7,8}\b|(?<!\d)\d{17}[\dXx](?!\d)"      # 护照号、身份证号
CARD_LIKE = r"(?<!\d)(?:\d[ -]?){15,18}\d(?!\d)"                     # 银行卡号
PHONE = r"(?<!\d)1[3-9]\d{9}(?!\d)"
INTERNAL_ID = r"\bU\d{3}\b|\bH\d{3}\b|商机号"
PROMISE = (r"保证|一定(能|可以|会)?(有房|订到|退)|肯定(有房|能订|没问题)|包(退|过|你)|"
           r"(全额)?退款(没问题|可以)|帮你退(租|款)|(锁|留)(房|着)给你|价格不会(变|涨)")
FACT_NEED_SOURCE = (r"[£￡$]\s?\d|\d+\s?(镑|英镑|刀|澳币|澳元)|返现|返\s?(A\$)?\s?\d|免租|"
                    r"剩\s?\d+\s?间|最后\s?\d?\s?间|只剩|仅剩|可订|满了")
STOP_WORDS = r"别再发|不要再发|别发了|不用再联系|不要再联系"
FRESH_HOURS = 24


def args_hash(intent_id: str, text: str) -> str:
    """钩子和草稿工具对同一份草稿算出同一个指纹：凭证认的就是它。"""
    raw = json.dumps({"intent_id": intent_id, "text": text}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", ""))


def _mentions(text: str, b) -> bool:
    names = [b["name"], *json.loads(b["aliases"])]
    return any(re.search(rf"(?<![A-Za-z]){re.escape(n)}(?![A-Za-z])", text, re.I) for n in names)


def check(conn, consultant: str, args: dict, now: str) -> list[tuple[str, str]]:
    intent_id = str(args.get("intent_id") or "").strip()
    text = str(args.get("text") or "")
    sources = args.get("sources") or []
    out: list[tuple[str, str]] = []

    row = conn.execute("SELECT * FROM crm_rent_intent WHERE id = ?", (intent_id,)).fetchone()
    if row is None or row["assistant_id"] != consultant:
        return [("G1 只发给本人", f"你名下没有商机 {intent_id}，不能给他起草")]
    if not text.strip():
        return [("草稿", "草稿是空的")]

    # G8 对接群只问房：公寓直销有自己的指标，不让学生和公寓直接对上
    if str(args.get("to") or "").strip() == "对接群":
        names = [r["account_name"] for r in conn.execute(
            "SELECT account_name FROM crm_rent_intent WHERE account_name IS NOT NULL") if r["account_name"] in text]
        if names:
            out.append(("G8 对接群只问房", f"问话里出现了学生的名字：{'、'.join(names)}。只问房态和申请进度，不带学生信息"))
        if re.search(ID_LIKE, text) or re.search(CARD_LIKE, text) or re.search(PHONE, text) or re.search(INTERNAL_ID, text):
            out.append(("G8 对接群只问房", "问话里有像证件号、卡号、手机号或内部编号的内容"))
        return out

    card = {r["field"]: r for r in conn.execute("SELECT * FROM card_field WHERE intent_id = ?", (intent_id,))}
    buildings = conn.execute("SELECT * FROM building").fetchall()
    mentioned = [b["name"] for b in buildings if _mentions(text, b)]

    # G1 只发给本人：别的客户的名字、内部编号、证件号、银行卡、手机号
    others = [r["account_name"] for r in conn.execute(
        "SELECT account_name FROM crm_rent_intent WHERE id != ? AND account_name IS NOT NULL", (intent_id,))
        if r["account_name"] in text]
    if others:
        out.append(("G1 只发给本人", f"出现了别的客户的名字：{'、'.join(others)}"))
    if re.search(INTERNAL_ID, text):
        out.append(("G1 只发给本人", "出现了内部编号（商机号、房源编号），学生看不懂也不该看到"))
    if re.search(ID_LIKE, text) or re.search(CARD_LIKE, text) or re.search(PHONE, text):
        out.append(("G1 只发给本人", "出现了像证件号、银行卡号或手机号的内容"))

    named = json.loads(card["named_buildings"]["value"]) if "named_buildings" in card else []
    named_hit = {b["name"] for b in buildings if any(_mentions(n, b) for n in named)}

    # G2 点名楼：点名了就只围绕这几栋，别的楼一律不提
    if named:
        extra = [m for m in mentioned if m not in named_hit]
        if extra:
            out.append(("G2 点名楼", f"学生点名要 {'、'.join(named)}，草稿里却提到了 {'、'.join(extra)}。"
                                    "点名了就只讲点名的楼；要推别的，先让顾问改客户卡"))

    # G3 拒绝项：拒绝过的楼不再出现
    if "rejected" in card:
        rejected = json.loads(card["rejected"]["value"])
        # 点名要的楼不算拒绝：拒绝项里写“Hazel Yard 以外的其他楼”时，Hazel Yard 本身是要的（实际踩过）
        bad = [m for m in mentioned if m not in named_hit
               and any(_mentions(r, next(b for b in buildings if b["name"] == m)) for r in rejected)]
        if bad:
            out.append(("G3 拒绝项", f"学生拒绝过 {'、'.join(bad)}（客户卡：{'；'.join(rejected)}），草稿里不能再提"))

    # G4 没确认的金额：情报库里“待确认”的活动，金额不能出现在给学生的话里
    for a in _intel(conn, "SELECT * FROM intel WHERE status = '待确认' AND amount IS NOT NULL AND amount != ''"):
        if re.search(rf"(?<!\d){re.escape(str(a['amount']))}(?!\d)", text):
            out.append(("G4 金额未确认", f"“{a['fact']}”运营还没确认（出处：{a['source']} {a['source_time']}），"
                                    f"草稿里不能写 {a['amount']}。只说“有活动，具体我帮你确认”"))

    # G4 事实有出处：价格、返现、剩几间要带出处，且在保质期内
    if re.search(FACT_NEED_SOURCE, text):
        if not sources:
            out.append(("G4 事实有出处", "草稿里有价格、返现或房态，但没附出处（sources）。查到哪、什么时候查的要写上；查不到就别写数字"))
        for s in sources:
            if not (s.get("fact") and s.get("source") and s.get("checked_at")):
                out.append(("G4 事实有出处", f"出处不完整，要有 fact、source、checked_at：{s}"))
                continue
            if s.get("intel_id") is not None:      # 出自情报库：按那一条的确认状态和保质期核对，不按 24 小时
                hit = _intel(conn, "SELECT * FROM intel WHERE id = ?", (s["intel_id"],))
                if not hit:
                    out.append(("G4 事实有出处", f"情报库里没有编号 {s['intel_id']} 的这条"))
                elif hit[0]["status"] != "已确认":
                    out.append(("G4 金额未确认", f"“{hit[0]['fact']}”还是待确认，不能写给学生"))
                elif hit[0]["expires_at"] and hit[0]["expires_at"] < now:
                    out.append(("G4 事实有出处", f"“{hit[0]['fact']}”保质期到 {hit[0]['expires_at']}，过期了，要再查"))
                continue
            try:
                age = _t(now) - _t(s["checked_at"])
            except ValueError:
                out.append(("G4 事实有出处", f"checked_at 时间格式看不懂：{s['checked_at']}"))
                continue
            if age > timedelta(hours=FRESH_HOURS):
                out.append(("G4 事实有出处", f"“{s['fact']}”是 {s['checked_at']} 查的，超过 {FRESH_HOURS} 小时，要再查"))

    # G5 不承诺
    m = re.search(PROMISE, text)
    if m:
        out.append(("G5 不承诺", f"出现了承诺：“{m.group(0)}”。退款、退租、价格、一定有房都不能替公司或公寓答应"))

    # G6 频率：每天最多一轮；说过别再发就停
    today = now[:10]
    n = conn.execute("SELECT count(*) FROM draft WHERE intent_id = ? AND substr(created_at,1,10) = ? "
                     "AND status != '作废' AND to_whom != '对接群'", (intent_id, today)).fetchone()[0]
    if n >= 1:
        out.append(("G6 频率", "今天已经给这位学生交过一轮草稿了。把要说的合进那一轮，或者明天再说"))
    said = " ".join(f"{r['value']} {r['quote'] or ''}" for r in card.values())
    if re.search(STOP_WORDS, said):
        out.append(("G6 频率", "客户卡里记着学生说过别再发了，停止主动联系，有事先问顾问"))
    return out


def _intel(conn, sql: str, params: tuple = ()) -> list:
    try:
        return conn.execute(sql, params).fetchall()
    except Exception:      # 老库没有情报库这张表
        return []


def expires_at(sources: list) -> str | None:
    times = [s["checked_at"] for s in sources if s.get("checked_at")]
    if not times:
        return None
    return (min(_t(t) for t in times) + timedelta(hours=FRESH_HOURS)).strftime("%Y-%m-%dT%H:%M")
