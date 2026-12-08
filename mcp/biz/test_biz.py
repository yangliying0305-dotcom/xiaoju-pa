"""业务工具、发件箱规则、收件箱和定时器、守门新规则的验收测试。不联网、不调模型。

用法：python3 test_biz.py     （临时目录建测试库，不碰正式数据）
"""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for d in ("common", "gate", "pump", "biz"):
    sys.path.insert(0, str(ROOT / d))
passed = 0


def check(name, cond, detail=""):
    global passed
    if not cond:
        print(f"✗ {name}\n  {detail}")
        sys.exit(1)
    passed += 1
    print(f"✓ {name}")


def main():
    tmp = Path(tempfile.mkdtemp()) / "t.db"
    conn = sqlite3.connect(tmp)
    conn.executescript((ROOT / "customer_card" / "schema.sql").read_text(encoding="utf-8"))
    for i, name, who in (("U101", "王浩然", "C01"), ("U102", "周宁", "C01"), ("U103", "吴佳琪", "C01"),
                         ("U201", "别人的客户", "C02")):
        conn.execute("INSERT INTO crm_rent_intent (id, account_name, assistant_id, city_name, follow_status, created_at)"
                     " VALUES (?,?,?,?,?,?)", (i, name, who, "墨尔本", 3, "2026-11-01"))
    conn.execute("INSERT INTO building VALUES ('Iglu Carlton','墨尔本','[\"Iglu\"]')")
    conn.execute("INSERT INTO meta VALUES ('now','2026-12-04T14:00')")
    conn.execute("INSERT INTO intel (city, building, kind, fact, amount, source, source_time, status, expires_at) VALUES "
                 "('墨尔本','Iglu Carlton','活动','签满学年返 A$600','600','澳洲活动大群 BD','2026-12-04T15:30','待确认',NULL)")
    conn.execute("INSERT INTO intel (city, building, kind, fact, amount, source, source_time, status, expires_at) VALUES "
                 "('墨尔本','Iglu Carlton','活动','首周免租','', '运营确认','2026-12-02T10:00','已确认','2026-12-20T23:59')")
    conn.commit()
    conn.close()
    os.environ.update({"CARD_DB": str(tmp), "CONSULTANT_ID": "C01"})
    os.environ.pop("CARD_NOW", None)
    import server as biz
    import pump
    from mcp_stdio import ToolError
    from rules import check as gate

    def db():
        c = sqlite3.connect(tmp)
        c.row_factory = sqlite3.Row
        return c

    def set_now(t):
        c = db()
        c.execute("INSERT OR REPLACE INTO meta VALUES ('now', ?)", (t,))
        c.commit()

    def setting(k, v):
        c = db()
        c.execute("INSERT OR REPLACE INTO setting VALUES ('C01', ?, ?)", (k, v))
        c.commit()

    def send(**kw):
        try:
            return biz.send_to_consultant(kw)
        except ToolError as e:
            return {"不行": str(e)}

    base = dict(body="x", why="COE 到了，起租前 10 周还没定", evidence_source="CRM", intent_id="U101")

    # --- 发件箱规则 ---
    r = send(kind="即时提醒", label="学生在等", **{**base, "evidence_source": "会话存档"})
    check("安静档（默认）：学生在等只放侧边栏", r.get("最终去向") == "侧边栏", r)
    r = send(kind="即时提醒", label="材料到了", **base)
    check("安静档：必须提醒的照样即时", r.get("最终去向") == "即时" and "必须提醒" in r.get("规则说明", ""), r)

    setting("打扰档位", "标准")
    for _ in range(3):
        r = send(kind="即时提醒", label="学生在等", **{**base, "evidence_source": "会话存档"})
    check("标准档：前 3 条即时", r.get("最终去向") == "即时", r)
    r = send(kind="即时提醒", label="学生在等", **{**base, "evidence_source": "会话存档"})
    check("标准档：第 4 条额度用完，改进早报", r.get("最终去向") == "进早报" and "额度" in r.get("规则说明", ""), r)
    r = send(kind="即时提醒", label="材料到了", **base)
    check("额度用完后，必须提醒的仍然即时", r.get("最终去向") == "即时", r)

    r = send(kind="即时提醒", label="今天截止", **{**base, "evidence_source": "会话存档", "intent_id": "U102"})
    check("学生嘴上说的“最后一天”不能当今天截止", "系统里的依据" in r.get("不行", ""), r)
    r = send(kind="即时提醒", label="学生在等", body="x", why="y", evidence_source="会话存档", intent_id="U201")
    check("别的顾问的客户：拒绝", "名下没有" in r.get("不行", ""), r)
    r = send(kind="即时提醒", label="学生在等", body="这周有 3 个新活动", why="y", evidence_source="情报库")
    check("没有具体客户的不能即时推", "哪位学生" in r.get("不行", ""), r)

    set_now("2026-12-04T22:40")
    r = send(kind="即时提醒", label="学生在等", **{**base, "evidence_source": "会话存档", "intent_id": "U102"})
    check("勿扰时段：学生在等不推，进下一份早报", r.get("最终去向") == "进早报" and "勿扰" in r.get("规则说明", ""), r)
    r = send(kind="即时提醒", label="风险", **{**base, "intent_id": "U102", "evidence_source": "会话存档"})
    check("勿扰时段：必须提醒的等到 08:00 再推", r.get("最终去向") == "勿扰结束后即时" and "08:00" in r.get("规则说明", ""), r)

    set_now("2026-12-04T11:00")
    c = db()
    c.execute("UPDATE meta SET value = 'U103' WHERE key = 'in_chat'")
    c.execute("INSERT OR REPLACE INTO meta VALUES ('in_chat', 'U103')")
    c.commit()
    r = send(kind="即时提醒", label="学生在等", **{**base, "evidence_source": "会话存档", "intent_id": "U103"})
    check("顾问正开着这个聊天：只更新侧边栏", r.get("最终去向") == "侧边栏" and "聊天" in r.get("规则说明", ""), r)

    send(kind="进早报", **{**base, "intent_id": "U103", "why": "退租前 2 个月，问续租还是换"})
    r = send(kind="即时提醒", label="风险", **{**base, "intent_id": "U103", "evidence_source": "会话存档"})
    q = biz.read_brief_queue({})
    check("风险：即时推，并撤下这位客户排队的回访", r.get("最终去向") == "即时" and "1 条" in r.get("风险处理", "")
          and "U103" in q["因风险停推的商机"] and all(x["商机号"] != "U103" for x in q["排队等进早报的"]), (r, q))
    r = send(kind="进早报", **{**base, "intent_id": "U103"})
    check("风险停推后，不能再把他排进早报", "停掉" in r.get("不行", ""), r)

    # --- 决定记录 ---
    n = db().execute("SELECT count(*) FROM decision_log").fetchone()[0]
    out = db().execute("SELECT count(*) FROM outbox").fetchone()[0]
    check("每次交给顾问都自动记一行决定", n == out and n > 0, (n, out))
    biz.log_decision({"intent_id": "U101", "event": "学生消息", "destination": "不说", "reason": "顾问 21:03 刚回复过她"})
    d = biz.read_decision_log({"intent_id": "U101"})
    check("决定“不说”也有记录，能查到", any(x["最后"] == "不说" and "21:03" in x["为什么"]
                                for x in d["决定记录（新的在前）"]), d)
    try:
        biz.log_decision({"destination": "不说"})
        ok = False
    except ToolError:
        ok = True
    check("不说也要写为什么", ok)

    # --- 记忆、盯房 ---
    try:
        biz.update_personal_memory({"text": "查 Switch 先看表格"})
        ok = False
    except ToolError as e:
        ok = "原话" in str(e)
    check("个人记忆：没有顾问原话不写", ok)
    biz.update_personal_memory({"text": "查 Switch 先看网盘表格", "consultant_quote": "以后查 Switch 先看网盘表格"})
    biz.update_personal_memory({"setting_key": "打扰档位", "setting_value": "安静", "consultant_quote": "每天给我一份就行"})
    m = biz.read_personal_memory({})
    check("个人记忆和设置：写得进、读得到", len(m["记住的"]) == 2 and m["设置"]["打扰档位"] == "安静", m)
    w = biz.update_room_watch({"action": "挂上", "intent_id": "U101", "building": "Iglu Carlton", "quote": "有了告诉我",
                               "reason": "学生在等这栋"})
    biz.update_room_watch({"action": "暂停", "watch_id": w["盯房编号"], "reason": "命中"})
    check("盯房：挂上、命中后暂停", biz.read_room_watch({})["盯房"][0]["状态"] == "命中·暂停")
    s = biz.suggest_crm_status({"intent_id": "U101", "to_status": "已租到别处", "quote": "我已经在 Scape 订好啦"})
    row = db().execute("SELECT follow_status FROM crm_rent_intent WHERE id = 'U101'").fetchone()
    check("CRM 状态只建议、不改", s["状态"] == "待顾问确认" and row[0] == 3, s)

    # --- 收件箱和定时器 ---
    c = db()
    a = pump.enqueue(c, "C01", "学生消息", "在吗", "U101", dedupe_key="msg:1")
    b = pump.enqueue(c, "C01", "学生消息", "在吗", "U101", dedupe_key="msg:1")
    check("收件箱：同一件事来两次只进一次", a and b is None, (a, b))
    set_now("2026-12-05T08:10")
    t0 = pump.tick(db(), "C01")
    check("定时器：没到早报时间不放事件", not any("早报" in x for x in t0))
    check("定时器：勿扰结束后放出压着的提醒", any("压着的" in x for x in t0), t0)
    set_now("2026-12-05T08:30")
    t1, t2 = pump.tick(db(), "C01"), pump.tick(db(), "C01")
    check("定时器：到 08:30 放一件早报定时，一天只放一次", any("早报定时" in x for x in t1)
          and not any("早报定时" in x for x in t2), (t1, t2))
    biz.schedule_followup({"intent_id": "U101", "due_at": "2026-12-10T09:00", "why": "签证预计 12/10 到，看到了没有"})
    check("跟进定时：没到点不叫醒", not any("跟进定时" in x for x in pump.tick(db(), "C01")))
    set_now("2026-12-10T09:00")
    t3 = pump.tick(db(), "C01")
    ev = db().execute("SELECT * FROM inbox WHERE kind = '时间到点'").fetchone()
    check("跟进定时：到点变成收件箱里的一件事", any("跟进定时" in x for x in t3) and "签证" in ev["payload"], t3)

    calls = []
    pump.call_agent = lambda prompt, url, token, timeout: (calls.append(prompt) or
                                                           {"data": {"result": "记下了", "status": "completed"}})
    pump.enqueue(db(), "C01", "顾问吩咐", "帮我查下 Iglu", dedupe_key="say:1")
    done = []
    while (r := pump.dispatch_one(str(tmp), "C01", "http://x", "t")) is not None:
        done.append(r)
    kinds = [r["kind"] for r in done]
    reply = db().execute("SELECT body FROM outbox WHERE kind = '回复'").fetchone()
    check("分发：按先来后到一件一件处理", kinds[0] == "学生消息" and "顾问吩咐" in kinds and len(calls) == len(done), kinds)
    check("分发：顾问吩咐的事，回答进发件箱当回复", reply and reply[0] == "记下了", reply)
    check("分发：事件里带上了现在的时间和客户", "2026-12-10 09:00 周四" in calls[0] and "王浩然" in calls[0], calls[0])
    c = db()
    c.execute("INSERT OR REPLACE INTO meta VALUES ('mode', '评测')")
    c.commit()
    pump.enqueue(db(), "C01", "学生消息", "x", dedupe_key="msg:2")
    check("评测模式：常驻的 pump 不动这个库", pump.run_once(str(tmp), "C01", "http://x", "t", log=lambda s: None) == 0)

    # --- 守门新规则 ---
    set_now("2026-12-04T16:00")
    c = db()
    c.execute("INSERT INTO card_field VALUES ('U102','named_buildings','[\"Iglu\"]','我只考虑 Iglu','学生','2026-11-25','确认','2026-11-25','agent')")
    c.commit()
    g = lambda **kw: gate(db(), "C01", {"intent_id": "U102", **kw}, "2026-12-04T16:00")  # noqa: E731
    r = g(text="Iglu 现在签满学年返 600 澳，名额有限", sources=[{"fact": "返 600", "source": "活动大群", "checked_at": "2026-12-04T15:30"}])
    check("G4：待确认的金额出现在草稿里，拦", any(x[0] == "G4 金额未确认" for x in r), r)
    r = g(text="Iglu 最近有新活动，具体金额我帮你确认一下")
    check("G4：只说“有活动、帮你确认”，放行", r == [], r)
    r = g(text="Iglu Carlton 现在有首周免租", sources=[{"fact": "首周免租", "source": "情报库", "checked_at": "2026-12-02T10:00", "intel_id": 2}])
    check("G4：已确认且没过期的活动，按情报库核对，不按 24 小时", r == [], r)
    r = g(text="Iglu Carlton 现在有首周免租", sources=[{"fact": "首周免租", "source": "情报库", "checked_at": "2026-12-02T10:00"}])
    check("G4：不带情报库编号的旧出处，照旧按 24 小时拦", any(x[0] == "G4 事实有出处" for x in r), r)
    r = g(text="Iglu Carlton studio A$535 一周")
    check("G4：澳币价格也要出处", any(x[0] == "G4 事实有出处" for x in r), r)
    r = g(to="对接群", text="@Iglu 你好，Carlton 2 月起租的 studio 还有女生层吗？周宁同学想要朝北的")
    check("G8：对接群问话带了学生名字，拦", any(x[0] == "G8 对接群只问房" for x in r), r)
    r = g(to="对接群", text="@Iglu 你好，Carlton 2 月起租的 studio 还有女生层吗？朝向是哪边呀？")
    check("G8：只问房，放行", r == [], r)

    n = db().execute("SELECT count(*) FROM tool_log").fetchone()[0]
    print(f"\n全部通过：{passed} 条")


if __name__ == "__main__":
    main()
