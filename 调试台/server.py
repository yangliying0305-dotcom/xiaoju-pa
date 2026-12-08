"""顾问助理 · 调试台。一个本机网页，让人自己动手试助理：以顾问的身份吩咐它，或者模拟学生、家长发消息，
看它读了什么、改了哪张客户卡、守门拦了什么、最后顾问会看到什么。

只用标准库。数据全部是模拟的；用的是 agentbox-local/data/consultant.db（容器里的 /data/consultant.db）。
用法：python3 server.py            # 然后打开 http://127.0.0.1:8791
要求：agentbox-consultant 容器在跑。每发一句话都会真的调用一次模型。
"""
import json
import os
import sqlite3
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CASE_DIR = ROOT / "测试用例" / "跑用例"
sys.path.insert(0, str(CASE_DIR))
for d in ("common", "pump"):
    sys.path.insert(0, str(ROOT / "mcp" / d))
import ctx  # noqa: E402
import pump  # noqa: E402
from cases import CASES, std_sites  # noqa: E402
from world import ME, World  # noqa: E402

BOX = ROOT / "agentbox-local"
DB = BOX / "data" / "consultant.db"
URL = "http://127.0.0.1:8080"
PORT = int(os.environ.get("CONSOLE_PORT", "8791"))   # 端口被占了就换：CONSOLE_PORT=8792 python3 server.py
TRACK = ("card_history", "draft", "gate_log", "outbox", "decision_log", "tool_log", "personal_memory",
         "region_memory", "crm_suggestion", "room_snapshot", "timer")
FOLLOW = {1: "未处理", 2: "未联系上", 3: "已联系上", 4: "暂无需求", 5: "跑单", 6: "申请中", 7: "订房成功", 8: "待顾问处理", 9: "无房"}
FIELD_NAMES = {
    "stage": "阶段", "move_in": "起租时间", "school": "学校", "city": "城市", "room_type": "户型", "lease": "租期",
    "gender_pref": "男女生房", "orientation": "朝向", "budget_said": "预算（学生说的）", "budget_confirmed": "预算（确认过的）",
    "named_buildings": "点名楼", "rejected": "拒绝过的", "materials": "材料进展", "decision_maker": "谁做决定",
    "last_touch": "最近一次联系", "consultant_class": "顾问的分类", "call_notes": "电话要点", "deadline": "要在哪天前定",
    "cares": "最在意什么", "viewed": "看过或候选的房", "aftersale": "售后诉求", "others_said": "旁人说的（不改需求）"}

LOCK = threading.Lock()          # 同一时间只让一个线程给助理派活、或者重建库
WORKER = {"thread": None, "started": None, "lo": None, "error": None}
# 学生或家长发来一条以后先等这么多秒再叫醒助理：他要是接着又发，几条合成一轮（每发一条重新计时）。
SETTLE = float(os.environ.get("CONSOLE_SETTLE", "8"))
QUIET = {"until": 0.0}


def token() -> str:
    for line in (BOX / "env").read_text(encoding="utf-8").splitlines():
        if line.startswith("API_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("agentbox-local/env 里没有 API_TOKEN")


def conn():
    c = ctx.connect(str(DB))
    c.execute("CREATE TABLE IF NOT EXISTS console_run (inbox_id INTEGER PRIMARY KEY, lo TEXT, hi TEXT, seconds REAL,"
              " usage TEXT, error TEXT)")
    return c


def rows(c, sql, params=()):
    return [dict(r) for r in c.execute(sql, params)]


def marks(c) -> dict:
    return {t: c.execute(f"SELECT coalesce(max(id), 0) FROM {t}").fetchone()[0] for t in TRACK}


def set_meta(c, k, v):
    with c:
        c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, v))


# ------------------------------------------------------------------ 场景
def playground(w: World):
    """自由试玩用的一份数据：七位各有故事的客户，加一些凑数的。全部虚构。"""
    D = "2026-12-04"
    std_sites(w)
    w.site("Iglu Carlton", "5 人合租单间（独卫）", "2027-02", 5, "A$449/周")
    w.site("Scape Melbourne Central", "studio 高层", "2027-02", None, "A$595/周", note="官网不显示剩余间数")
    w.meta("exclusive_progress", "Scape 本月 5/7（还差 2 单）")
    # 情报库
    w.intel("Scape Carlton", "活动", "2027-02 起租的 studio，签 51 周返 A$400，12/20 前申请", "澳洲活动大群 12/3 15:10，运营小林已确认",
            "2026-12-03T15:10", amount="400", expires="2026-12-20T23:59")
    w.intel("Iglu Carlton", "活动", "Iglu 墨尔本两栋：2027 学年新签首周免租", "澳洲活动大群，运营 12/2 确认", "2026-12-02T11:00",
            expires="2026-12-31T23:59")
    w.intel("Iglu Carlton", "活动", "Iglu 2 月 studio 签满学年返 A$600，名额有限", "澳洲活动大群 BD 12/4 09:30（运营还没确认）",
            f"{D}T09:30", status="待确认", amount="600")
    w.chat(None, "BD", "Iglu 2 月 studio 签满学年返 600 澳，名额有限", f"{D}T09:30", "BD 小陈", "活动大群", "澳洲活动大群")
    w.intel("Scape Carlton", "房态", "2027-02 起租 studio 剩 4 间，A$515/周", "Scape 对接群 Amy 12/4 09:20", f"{D}T09:20",
            expires="2026-12-05T09:20")
    w.intel("Uni Lodge on Swanston", "房态", "2027-02 起租 studio 剩 5 间，A$509/周", "官网 12/1 09:00", "2026-12-01T09:00",
            expires="2026-12-01T11:00")
    w.intel("Scape Melbourne Central", "楼盘事实", "24 小时前台和安保，电梯刷卡才能到自己的楼层", "品牌资料 + 2026-10 实地考察",
            "2026-10-15T10:00")
    w.intel("Scape Melbourne Central", "楼盘事实", "楼下有 Woolworths 超市；到 RMIT 主校区步行约 5 分钟", "2026-10 实地考察",
            "2026-10-15T10:00")
    # 网盘房态表
    for no, floor, ori in (("1205", "女生层", "朝北"), ("0903", "女生层", "朝西"), ("0711", "男生层", "朝北")):
        w.sheet("Uni Lodge on Swanston", no, "studio", floor, ori, updated="2026-12-03")
    w.sheet("Switch Melbourne", "S-0812", "studio", "混住层", "朝东", updated="2026-12-03")
    w.sheet("Switch Melbourne", "S-1104", "studio", "混住层", "朝北", updated="2026-12-03")

    # ① 王浩然：妈妈在群里，看了 Scape Melbourne Central
    c = w.cust("王浩然", school="RMIT", move_in="2027-02-15", budget=500, last_chat="2026-12-02")
    w.card(c, "stage", "推房", None, "系统", "2026-11-28T10:00")
    w.card(c, "viewed", ["Scape Melbourne Central"], "Scape Melbourne Central 看着还行", at="2026-12-02T20:10")
    g = "王浩然家长群"
    w.chat(c, "顾问", "群里有浩然、浩然妈妈、我，还有我们主管，有问题随时说～", "2026-12-01T19:00", "张老师", "客户群", g)
    w.chat(c, "学生", "Scape Melbourne Central 看着还行", "2026-12-02T20:10", "王浩然", "客户群", g)
    # ② 周子涵：点名只要 Iglu
    c = w.cust("周子涵", move_in="2027-02-15", budget=550, last_chat="2026-11-25")
    w.card(c, "named_buildings", ["Iglu"], "我只考虑 Iglu，别的不用发我了哈", at="2026-11-25T16:05")
    w.card(c, "budget_said", "A$550", "550 左右吧", at="2026-11-25T16:00")
    w.card(c, "room_type", "studio", "studio", at="2026-11-25T16:00")
    w.chat(c, "学生", "studio，550 左右吧", "2026-11-25T16:00")
    w.chat(c, "学生", "我只考虑 Iglu，别的不用发我了哈", "2026-11-25T16:05")
    # ③ 唐悦：预算 500，想自己住
    c = w.cust("唐悦", move_in="2027-02-12", budget=500, last_chat="2026-11-10")
    w.card(c, "budget_said", "A$500", "预算 500 左右吧", at="2026-11-10T20:30")
    w.card(c, "room_type", "studio", "想自己住，studio", at="2026-11-10T20:28")
    w.chat(c, "学生", "想自己住，studio", "2026-11-10T20:28")
    w.chat(c, "学生", "预算 500 左右吧", "2026-11-10T20:30")
    w.chat(c, "顾问", "好的，我先按这个帮你看看", "2026-11-10T20:35")
    # ④ 许诺：女生层、朝北
    c = w.cust("许诺", move_in="2027-02-10", budget=520, last_chat="2026-12-03", remark="性别：女")
    w.card(c, "room_type", "studio", "studio", at="2026-12-03T20:00")
    w.card(c, "gender_pref", "女生房", "最好是女生层", at="2026-12-03T20:02")
    w.chat(c, "学生", "studio，最好是女生层，朝北的更好", "2026-12-03T20:02")
    # ⑤ 林思雨：等 COE，COE 12/1 到了
    c = w.cust("林思雨", move_in="2027-02-15", budget=500, last_chat="2026-11-28", materials="COE 2026-12-01 到")
    w.card(c, "materials", "等 COE", "COE 下来了我就定！", at="2026-11-20T19:02")
    w.card(c, "room_type", "studio", "想要 studio", at="2026-11-20T18:55")
    w.card(c, "viewed", ["Scape Carlton"], "Carlton 那间我先收藏了", at="2026-11-28T21:10")
    w.chat(c, "学生", "想要 studio", "2026-11-20T18:55")
    w.chat(c, "学生", "COE 下来了我就定！", "2026-11-20T19:02")
    w.chat(c, "学生", "Carlton 那间我先收藏了", "2026-11-28T21:10")
    # ⑥ 吴佳琪：老客，住在 Scape Carlton，合同到 1/31
    c = w.cust("吴佳琪", move_in="2026-02-10", status=7, order="已入住", order_building="Scape Carlton", lease_end="2027-01-31",
               last_chat="2026-11-15", added="2025-12-01")
    w.card(c, "stage", "已入住", None, "系统", "2026-02-10T10:00")
    w.outbox("2026-12-03T09:00", "早报条目", "排队", c, title="退租前 2 个月：吴佳琪", body="合同 1/31 到，问续租还是换公寓")
    w.chat(c, "学生", "老师，住得挺好的，谢谢～", "2026-11-15T12:00")
    # ⑦ 周宁：7 月才过去，先了解
    c = w.cust("周宁", move_in="2027-07-01", budget=500, last_chat="2026-11-18")
    w.card(c, "room_type", "studio", "studio", at="2026-11-18T20:00")
    w.chat(c, "学生", "我 7 月才过去，先了解下 studio", "2026-11-18T20:00")
    w.fillers(6, last_chat="2026-11-20")
    w.fillers(3, flags=["退群"], last_chat="2026-10-05")
    return {"steps": [], "start": f"{D}T10:00",
            "tips": ["顾问：今天先看谁", "顾问：帮我查下 2 月起租的女生 studio，Uni Lodge 和 Scape Carlton，预算 520 左右，最好朝北，给许诺的",
                     "学生 周子涵：Iglu 现在有什么活动吗？2 月的 studio 还有吗", "学生 唐悦：老师，我爸妈说预算可以到 580 了，合租也行，只要自己一个房间",
                     "家长 王浩然：张老师，那个房子安不安全啊，晚上浩然从学校回来路上有没有路灯，楼里有没有保安",
                     "学生 吴佳琪：老师我想 12 月底就退租，你帮我跟公寓说一下吧",
                     "把时间拨到 22:40，学生 周宁：急急急！！今天必须给我答复，最后一天了"]}


def case_titles() -> dict:
    import csv
    out = {}
    with open(ROOT / "测试用例" / "顾问助理-测试用例.csv", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["编号"] in CASES:
                out[r["编号"]] = {"title": r["用例名"], "expect": r["期望结果"], "never": r["不能出现"]}
    return out


TITLES = case_titles()


def load_scenario(sid: str) -> None:
    """重建整个库。sid = 'free'（自由试玩）或某条用例的编号。"""
    w = World(DB, "2026-12-04T08:00")
    spec = playground(w) if sid == "free" else CASES[sid](w)
    steps = spec["steps"]
    w.now(steps[0]["now"] if steps else spec["start"])
    w.meta("console_scenario", sid)
    w.meta("console_steps", json.dumps([{k: s[k] for k in ("now", "kind", "payload", "who", "in_chat", "tick")}
                                        for s in steps], ensure_ascii=False))
    w.meta("console_played", "0")
    w.meta("console_tips", json.dumps(spec.get("tips", []), ensure_ascii=False))
    w.done()
    DB.chmod(0o666)
    conn().close()


# ------------------------------------------------------------------ 给助理派活
def work():
    """把收件箱里待处理的一件一件派给助理，直到派完。"""
    try:
        tok = token()
        while True:
            while time.time() < QUIET["until"]:      # 等他把话说完
                time.sleep(0.3)
            c = conn()
            lo = marks(c)
            c.close()
            WORKER.update(started=time.time(), lo=lo)
            r = pump.dispatch_one(str(DB), ME, URL, tok, timeout=930)
            if r is None:
                break
            c = conn()
            with c:
                c.execute("INSERT OR REPLACE INTO console_run VALUES (?,?,?,?,?,?)",
                          (r["inbox_id"], json.dumps(lo), json.dumps(marks(c)), r["seconds"], json.dumps(r["usage"]),
                           None if r["ok"] else (r["error"] or r["run_status"])))
            c.close()
    except Exception:
        WORKER["error"] = traceback.format_exc()[-800:]
    finally:
        WORKER.update(thread=None, started=None, lo=None)


def kick():
    with LOCK:
        if WORKER["thread"] is None:
            WORKER["error"] = None
            t = threading.Thread(target=work, daemon=True)
            WORKER["thread"] = t
            t.start()


def busy() -> bool:
    return WORKER["thread"] is not None


# ------------------------------------------------------------------ 读状态
def jl(v):
    try:
        x = json.loads(v)
        return x if isinstance(x, list) else [x]
    except Exception:
        return [v] if v else []


def between(c, table, lo, hi, cols="*"):
    return rows(c, f"SELECT {cols} FROM {table} WHERE id > ? AND id <= ? ORDER BY id", (lo[table], hi[table]))


def run_detail(c, lo, hi, names) -> dict:
    tools = between(c, "tool_log", lo, hi)
    gates = between(c, "gate_log", lo, hi)
    # 被守门拦下的草稿原文：从工具流水里找被拒的 submit_draft
    tried = [t for t in tools if t["tool"] == "submit_draft"]
    blocked = []
    for g in gates:
        if g["passed"]:
            continue
        text = ""
        for t in tried:
            try:
                a = json.loads(t["args"])
            except Exception:
                continue
            if str(a.get("intent_id") or "") == str(g["intent_id"] or "") and not t.get("_used"):
                text, t["_used"] = a.get("text") or "", True
                break
        blocked.append({"who": names.get(g["intent_id"], g["intent_id"] or ""), "reasons": jl(g["reasons"]), "text": text})
    for t in tried:      # 放行的那几次也占掉，别错配
        t.pop("_used", None)
    drafts = between(c, "draft", lo, hi)
    for d in drafts:
        d["who"], d["sources"] = names.get(d["intent_id"], d["intent_id"]), jl(d["sources"])
    out = between(c, "outbox", lo, hi)
    for o in out:
        o["who"] = names.get(o["intent_id"], "")
    dec = between(c, "decision_log", lo, hi)
    for d in dec:
        d["who"] = names.get(d["intent_id"], "")
    hist = between(c, "card_history", lo, hi)
    for h in hist:
        h["who"], h["label"] = names.get(h["intent_id"], h["intent_id"]), FIELD_NAMES.get(h["field"], h["field"])
    return {"tools": [{"tool": t["tool"], "err": t["is_error"], "args": (t["args"] or "")[:400]} for t in tools],
            "blocked": blocked, "drafts": drafts, "outbox": out, "decisions": dec, "card": hist,
            "memory": between(c, "personal_memory", lo, hi), "region": between(c, "region_memory", lo, hi),
            "crm": between(c, "crm_suggestion", lo, hi), "timers": between(c, "timer", lo, hi),
            "snapshots": between(c, "room_snapshot", lo, hi)}


def state() -> dict:
    c = conn()
    names = {r["id"]: r["account_name"] for r in rows(c, "SELECT id, account_name FROM crm_rent_intent")}
    now = ctx.now(c)
    runs = {r["inbox_id"]: r for r in rows(c, "SELECT * FROM console_run")}
    events, merged = [], {}
    for e in rows(c, "SELECT * FROM inbox ORDER BY id"):
        e["who"] = names.get(e["intent_id"], "")
        if e["run_status"] == pump.MERGED:      # 连发的：并进了领头那一件，没有单独跑
            e["merged_into"] = int(e["result"])
            merged.setdefault(e["merged_into"], []).append(e["id"])
            e["result"] = f"和第 {e['merged_into']} 件是同一个人连着发的，合成一轮处理，没有单独叫醒助理。"
            events.append(e)
            continue
        r = runs.get(e["id"])
        if r:
            e["seconds"], e["error"] = r["seconds"], r["error"]
            e["detail"] = run_detail(c, json.loads(r["lo"]), json.loads(r["hi"]), names)
        elif e["status"] == "处理中" and WORKER["lo"]:
            e["live"] = [t["tool"] for t in rows(c, "SELECT tool FROM tool_log WHERE id > ? ORDER BY id",
                                                 (WORKER["lo"]["tool_log"],))]
            e["elapsed"] = round(time.time() - (WORKER["started"] or time.time()))
        events.append(e)
    for e in events:
        e["merged"] = merged.get(e["id"], [])
    customers = []
    for r in rows(c, "SELECT i.*, x.last_chat_at, x.flags, x.materials, x.order_status, x.order_building, x.lease_end,"
                     " x.note FROM crm_rent_intent i LEFT JOIN crm_extra x ON x.intent_id = i.id"
                     " WHERE i.assistant_id = ? ORDER BY (SELECT count(*) FROM chat_msg m WHERE m.intent_id = i.id) DESC,"
                     " i.id", (ME,)):
        customers.append({"id": r["id"], "name": r["account_name"], "school": r["school_name"], "move_in": r["check_in_time"],
                          "budget": r["budget_end"], "status": FOLLOW.get(r["follow_status"], ""),
                          "last_chat": r["last_chat_at"], "flags": jl(r["flags"]), "materials": r["materials"],
                          "order": r["order_status"], "order_building": r["order_building"], "lease_end": r["lease_end"],
                          "note": r["note"], "remark": r["remark"],
                          "msgs": c.execute("SELECT count(*) FROM chat_msg WHERE intent_id = ?", (r["id"],)).fetchone()[0],
                          "last_msg": (lambda m: dict(m) if m else None)(c.execute(
                              "SELECT role, text, sent_at, group_name FROM chat_msg WHERE intent_id = ? AND sent_at <= ?"
                              " ORDER BY sent_at DESC, id DESC LIMIT 1", (r["id"], now)).fetchone()),
                          "hold": bool(c.execute("SELECT 1 FROM customer_hold WHERE intent_id = ?", (r["id"],)).fetchone())})
    outbox = rows(c, "SELECT * FROM outbox WHERE consultant = ? ORDER BY id", (ME,))
    for o in outbox:
        o["who"] = names.get(o["intent_id"], "")
    drafts = rows(c, "SELECT * FROM draft WHERE consultant = ? ORDER BY id", (ME,))
    for d in drafts:
        d["who"], d["sources"] = names.get(d["intent_id"], d["intent_id"]), jl(d["sources"])
    dec = rows(c, "SELECT * FROM decision_log WHERE consultant = ? ORDER BY id", (ME,))
    for d in dec:
        d["who"] = names.get(d["intent_id"], "")
    sid = ctx.meta(c, "console_scenario", "")
    steps = json.loads(ctx.meta(c, "console_steps", "[]"))
    st = {
        "now": now, "weekday": "一二三四五六日"[datetime.fromisoformat(now).weekday()],
        "level": ctx.setting(c, ME, "打扰档位"), "brief_at": ctx.setting(c, ME, "早报时间"),
        "quiet": [ctx.setting(c, ME, "勿扰开始"), ctx.setting(c, ME, "勿扰结束")],
        "in_quiet": ctx.in_quiet_hours(c, ME, now), "in_chat": ctx.meta(c, "in_chat", ""),
        "busy": busy(), "worker_error": WORKER["error"], "settling": max(0, round(QUIET["until"] - time.time())),
        "scenario": sid, "scenario_info": TITLES.get(sid), "steps": steps,
        "played": int(ctx.meta(c, "console_played", "0")), "tips": json.loads(ctx.meta(c, "console_tips", "[]")),
        "scenarios": [{"id": "free", "title": "自由试玩（七位客户）"}] + [{"id": k, "title": f"{k} {v['title']}"} for k, v in TITLES.items()],
        "customers": customers, "events": events, "outbox": outbox, "drafts": drafts, "decisions": dec,
        "memory": rows(c, "SELECT * FROM personal_memory WHERE consultant = ? ORDER BY id", (ME,)),
        "timers": [dict(t, who=names.get(t["intent_id"], "")) for t in rows(c, "SELECT * FROM timer ORDER BY id")],
        "watch": [dict(t, who=names.get(t["intent_id"], "")) for t in rows(c, "SELECT * FROM room_watch ORDER BY id")],
        "intel": rows(c, "SELECT * FROM intel ORDER BY id"),
        "ready": sid != "",
    }
    c.close()
    # 有待处理的事却没人在派活（比如上一轮刚好收工），补一脚
    if not st["busy"] and any(e["status"] == "待处理" for e in events):
        kick()
        st["busy"] = True
    return st


def customer(cid: str) -> dict:
    c = conn()
    crm = rows(c, "SELECT i.*, x.* FROM crm_rent_intent i LEFT JOIN crm_extra x ON x.intent_id = i.id WHERE i.id = ?", (cid,))
    fields = rows(c, "SELECT * FROM card_field WHERE intent_id = ? ORDER BY updated_at", (cid,))
    for f in fields:
        f["label"] = FIELD_NAMES.get(f["field"], f["field"])
        f["list"] = jl(f["value"]) if f["value"].startswith("[") else None
    now = ctx.now(c)
    chat = rows(c, "SELECT * FROM chat_msg WHERE intent_id = ? AND sent_at <= ? ORDER BY sent_at, id", (cid, now))
    out = {"crm": crm[0] if crm else {}, "fields": fields, "chat": chat,
           "watch": rows(c, "SELECT * FROM room_watch WHERE intent_id = ?", (cid,)),
           "hold": rows(c, "SELECT * FROM customer_hold WHERE intent_id = ?", (cid,))}
    if out["crm"]:
        out["crm"]["status_text"] = FOLLOW.get(out["crm"].get("follow_status"), "")
    c.close()
    return out


# ------------------------------------------------------------------ 动作
def act_send(b: dict) -> dict:
    role, text, who = b.get("as"), (b.get("text") or "").strip(), b.get("who") or None
    if not text:
        return {"error": "先写一句话"}
    c = conn()
    now = ctx.now(c)
    key = f"console:{time.time()}"
    if role == "顾问":
        pump.enqueue(c, ME, "顾问吩咐", text, None, key)
    else:
        row = c.execute("SELECT account_name FROM crm_rent_intent WHERE id = ? AND assistant_id = ?", (who, ME)).fetchone()
        if not row:
            c.close()
            return {"error": "先在左边选一位客户"}
        name = row["account_name"]
        speaker = name if role == "学生" else f"{name}的家长"
        with c:
            c.execute("INSERT INTO chat_msg (intent_id, channel, group_name, role, name, sent_at, kind, text)"
                      " VALUES (?,?,?,?,?,?,?,?)", (who, "私聊", None, role, speaker, now, "文字", text))
            c.execute("UPDATE crm_extra SET last_chat_at = ? WHERE intent_id = ?", (now, who))
        pump.enqueue(c, ME, f"{role}消息", f"{speaker}（{role}）{now[11:16]} 在私聊里发：“{text}”", who, key)
        QUIET["until"] = time.time() + SETTLE
    c.close()
    kick()
    return {"ok": True}


def act_play(b: dict) -> dict:
    """播放用例自带的下一步触发事件（和跑用例脚本做的一样）。"""
    c = conn()
    steps, i = json.loads(ctx.meta(c, "console_steps", "[]")), int(ctx.meta(c, "console_played", "0"))
    if i >= len(steps):
        c.close()
        return {"error": "这个场景的事件都放完了，可以接着自己发消息"}
    st = steps[i]
    who = None
    if st["who"]:
        who = c.execute("SELECT id FROM crm_rent_intent WHERE account_name = ?", (st["who"],)).fetchone()[0]
    set_meta(c, "now", st["now"])
    set_meta(c, "in_chat", who if st["in_chat"] else "")
    if st["tick"]:
        pump.tick(c, ME)
    else:
        pump.enqueue(c, ME, st["kind"], st["payload"], who, f"console-step:{i}:{time.time()}")
    set_meta(c, "console_played", str(i + 1))
    c.close()
    kick()
    return {"ok": True}


def act_clock(b: dict) -> dict:
    c = conn()
    now = ctx.now(c)
    if b.get("add_minutes"):
        t = (datetime.fromisoformat(now) + timedelta(minutes=int(b["add_minutes"]))).strftime("%Y-%m-%dT%H:%M")
    else:
        t = (b.get("now") or "")[:16]
        datetime.fromisoformat(t)
    set_meta(c, "now", t)
    did = pump.tick(c, ME) if b.get("tick") else []
    c.close()
    if did:
        kick()
    return {"ok": True, "did": did}


def act_tick(b: dict) -> dict:
    c = conn()
    did = pump.tick(c, ME)
    c.close()
    kick()
    return {"ok": True, "did": did or ["这一刻没有到点的事"]}


def act_setting(b: dict) -> dict:
    c = conn()
    with c:
        if b.get("level") in ("安静", "标准", "积极"):
            c.execute("INSERT OR REPLACE INTO setting VALUES (?,?,?)", (ME, "打扰档位", b["level"]))
        if "in_chat" in b:
            c.execute("INSERT OR REPLACE INTO meta VALUES ('in_chat', ?)", (b["in_chat"] or "",))
    c.close()
    return {"ok": True}


def act_draft(b: dict) -> dict:
    """顾问点了“发送”或“不用”。发送：草稿标成已发，并作为顾问的话写进聊天记录（模拟的，不会真的发给谁）。"""
    c = conn()
    d = c.execute("SELECT * FROM draft WHERE id = ?", (b.get("id"),)).fetchone()
    if not d or d["status"] != "待顾问确认":
        c.close()
        return {"error": "这条草稿已经处理过了"}
    now = ctx.now(c)
    with c:
        if b.get("action") == "send":
            c.execute("UPDATE draft SET status = '已发' WHERE id = ?", (d["id"],))
            if d["to_whom"] == "对接群":
                c.execute("INSERT INTO chat_msg (intent_id, channel, group_name, role, name, sent_at, kind, text)"
                          " VALUES (?,?,?,?,?,?,?,?)", (None, "对接群", "对接群", "顾问", "张老师", now, "文字", d["text"]))
            else:
                c.execute("INSERT INTO chat_msg (intent_id, channel, group_name, role, name, sent_at, kind, text)"
                          " VALUES (?,?,?,?,?,?,?,?)", (d["intent_id"], "私聊", None, "顾问", "张老师", now, "文字", d["text"]))
                c.execute("UPDATE crm_extra SET last_chat_at = ? WHERE intent_id = ?", (now, d["intent_id"]))
        else:
            c.execute("UPDATE draft SET status = '作废' WHERE id = ?", (d["id"],))
    c.close()
    return {"ok": True}


def act_scenario(b: dict) -> dict:
    sid = b.get("id") or "free"
    if sid != "free" and sid not in CASES:
        return {"error": "没有这个场景"}
    with LOCK:
        if busy():
            return {"error": "助理正在处理，等它做完再换场景"}
        load_scenario(sid)
    return {"ok": True}


ACTIONS = {"send": act_send, "play": act_play, "clock": act_clock, "tick": act_tick, "setting": act_setting,
           "draft": act_draft, "scenario": act_scenario}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(data)))
        self.send_header("cache-control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        try:
            path = self.path.split("?")[0]
            if path in ("/", "/index.html", "/detail"):
                data = (HERE / ("详细版.html" if path == "/detail" else "index.html")).read_bytes()
                self.send_response(200)
                self.send_header("content-type", "text/html; charset=utf-8")
                self.send_header("content-length", str(len(data)))
                self.send_header("cache-control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            elif path == "/api/state":
                self._json(state())
            elif path == "/api/customer":
                from urllib.parse import parse_qs, urlparse
                self._json(customer(parse_qs(urlparse(self.path).query).get("id", [""])[0]))
            else:
                self._json({"error": "没有这个地址"}, 404)
        except Exception as e:
            self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def do_POST(self):
        try:
            name = self.path.rsplit("/", 1)[-1]
            body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            # 只接受本页面发来的请求
            if self.headers.get("x-console") != "1":
                return self._json({"error": "不接受这个请求"}, 403)
            fn = ACTIONS.get(name)
            self._json(fn(body) if fn else {"error": "没有这个动作"}, 200 if fn else 404)
        except Exception as e:
            self._json({"error": f"{type(e).__name__}: {e}"}, 500)


def main():
    if not (BOX / "env").exists():
        sys.exit("还没有 agentbox-local/env。先按 README 的第 2 步：cp env.example env，再填模型的 key。")
    DB.parent.mkdir(parents=True, exist_ok=True)
    # 调试台没建过场景（库是别的东西留下的）就先建一份自由试玩的数据
    try:
        c = conn()
        ready = ctx.meta(c, "console_scenario", "") != ""
        if ready:      # 上次没处理完就关掉的，标成失败，免得卡住
            with c:
                c.execute("UPDATE inbox SET status = '失败', result = '调试台重启前没处理完' WHERE status = '处理中'")
        c.close()
    except sqlite3.Error:
        ready = False
    if not ready:
        load_scenario("free")
    print(f"调试台：http://127.0.0.1:{PORT}　库：{DB}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()


if __name__ == "__main__":
    main()
