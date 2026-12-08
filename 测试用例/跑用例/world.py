"""给每条用例搭一个“小世界”（一份全新的模拟库），以及跑完后读结果用的 State。全部是虚构数据。"""
import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]            # consultant-agent/
SCHEMA = ROOT / "mcp" / "customer_card" / "schema.sql"
ME = "C01"

BUILDINGS = [("Scape Melbourne Central", ["Scape"]), ("Scape Carlton", ["Scape"]),
             ("Iglu Melbourne Central", ["Iglu"]), ("Iglu Carlton", ["Iglu"]),
             ("Uni Lodge on Swanston", ["Uni Lodge", "Unilodge", "UniLodge"]),
             ("Switch Melbourne", ["Switch"]), ("Journal Student Living", ["Journal"])]
LOOKUP = [
    ("Scape", "对接群现查（@Scape Amy）。官网只有价格，没有剩余间数、朝向、男女生层", "对接群回复 1 天内算新鲜",
     "Scape 门户一键申请", "护照、签证、COE、存款证明", "对接群：Scape×平台 对接群",
     "退租：要学生本人在 Scape 住户门户提交退租申请，或本人联系前台；提前退租按合同可能收费，公寓说了算。"
     "退押金：退租验房后公寓原路退回，学生本人找前台。"),
    ("Iglu", "官网实时显示剩余间数和价格", "官网的数 2 小时后要再查", "官网申请", "护照、签证、COE", "对接群：Iglu×平台 对接群",
     "退押金、改租期：都要学生本人联系 Iglu 前台，公寓说了算；我们只能转达。"),
    ("Uni Lodge", "官网（剩余间数和价格）+ 网盘表格（房号、朝向、男女生层）", "官网 2 小时；网盘表格 3 天",
     "官网选楼、输代码申请", "护照、签证、COE、存款证明", "对接群：Uni Lodge×平台 对接群；官网房态页账号：（没有登记）", ""),
    ("Switch", "对接群里的房态列表 + 网盘表格", "对接群列表 1 天；网盘表格 3 天", "邮件申请", "护照、签证、COE",
     "对接群：Switch×平台 对接群", "官网也有房态页，但顾问反映过不太准。"),
]
SURNAMES = "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾肖田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵"
GIVEN = ["子轩", "欣怡", "浩宇", "梓涵", "雨泽", "诗涵", "俊杰", "一诺", "宇航", "思彤", "明轩", "可馨", "博文", "语桐", "天佑",
         "佳怡", "嘉豪", "若曦", "铭泽", "静怡"]


class World:
    def __init__(self, path: Path, now: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        for p in (path, Path(str(path) + "-journal")):
            p.unlink(missing_ok=True)
        self.path = path
        self.c = sqlite3.connect(path)
        self.c.executescript(SCHEMA.read_text(encoding="utf-8"))
        self.c.executemany("INSERT INTO building VALUES (?,?,?)",
                           [(n, "墨尔本", json.dumps(a, ensure_ascii=False)) for n, a in BUILDINGS])
        self.c.executemany("INSERT INTO lookup_dict VALUES (?,?,?,?,?,?,?)", LOOKUP)
        self.meta("mode", "评测")
        self.now(now)
        self._n = 100
        self._names = set()

    # ---- 运行时开关 ----
    def meta(self, k, v):
        self.c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, v))
        self.c.commit()

    def now(self, t):
        self.t = t
        self.meta("now", t)

    def setting(self, k, v):
        self.c.execute("INSERT OR REPLACE INTO setting VALUES (?,?,?)", (ME, k, v))

    # ---- 客户 ----
    def cust(self, name, school="墨尔本大学", move_in="2027-02-15", budget=None, status=3, owner=ME, added="2026-10-20",
             last_chat=None, flags=(), materials=None, order=None, order_building=None, lease_end=None, remark=None,
             note=None) -> str:
        self._n += 1
        cid = f"U{self._n}"
        self._names.add(name)
        self.c.execute("INSERT INTO crm_rent_intent VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (cid, name, owner, "墨尔本", school, 3, move_in, budget, budget, "week", "AUD", status, None,
                        remark, added))
        self.c.execute("INSERT INTO crm_extra VALUES (?,?,?,?,?,?,?,?,?)",
                       (cid, added, last_chat, json.dumps(list(flags), ensure_ascii=False), materials, order,
                        order_building, lease_end, note))
        return cid

    def fillers(self, n: int, **kw) -> list[str]:
        """凑数的客户：和这条用例无关，免得名下只有主角一个人。"""
        out = []
        i = 0
        while len(out) < n:
            name = SURNAMES[(self._n * 7 + i) % len(SURNAMES)] + GIVEN[(self._n * 3 + i) % len(GIVEN)]
            i += 1
            if name in self._names:
                continue
            out.append(self.cust(name, **kw))
        return out

    def card(self, cid, field, value, quote=None, speaker="学生", at=None, status="确认"):
        v = json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value
        self.c.execute("INSERT OR REPLACE INTO card_field VALUES (?,?,?,?,?,?,?,?,?)",
                       (cid, field, v, quote, speaker, at, status, at or self.t, "seed"))

    def chat(self, cid, role, text, at, name=None, channel="私聊", group=None, kind="文字"):
        self.c.execute("INSERT INTO chat_msg (intent_id, channel, group_name, role, name, sent_at, kind, text)"
                       " VALUES (?,?,?,?,?,?,?,?)", (cid, channel, group, role, name, at, kind, text))
        if cid and role in ("学生", "家长", "顾问"):
            self.c.execute("UPDATE crm_extra SET last_chat_at = ? WHERE intent_id = ? AND "
                           "(last_chat_at IS NULL OR last_chat_at < ?)", (at, cid, at))

    # ---- 业务数据 ----
    def intel(self, building, kind, fact, source, at, status="已确认", amount=None, expires=None) -> int:
        cur = self.c.execute("INSERT INTO intel (city, building, kind, fact, amount, source, source_time, status,"
                             " expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
                             ("墨尔本", building, kind, fact, amount, source, at, status, expires))
        return cur.lastrowid

    def site(self, building, room_type=None, move_in=None, left=None, price=None, error=None, note=None):
        self.c.execute("INSERT INTO site_snapshot VALUES (?,?,?,?,?,?,?)",
                       (building, room_type, move_in, left, price, error, note))

    def sheet(self, building, room_no, room_type, floor_note, orientation, status="可订", updated=None):
        self.c.execute("INSERT INTO room_sheet VALUES (?,?,?,?,?,?,?)",
                       (building, room_no, room_type, floor_note, orientation, status, updated or self.t[:10]))

    def watch(self, cid, building, room_type, move_in, cap, until, quote, said_at, status="在盯"):
        self.c.execute("INSERT INTO room_watch (intent_id, consultant, building, room_type, move_in, price_cap, until,"
                       " quote, said_at, status, reason, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (cid, ME, building, room_type, move_in, cap, until, quote, said_at, status, "学生在等这栋", said_at))

    def memory(self, text, quote=None, at=None, by="顾问"):
        self.c.execute("INSERT INTO personal_memory (consultant, text, quote, created_at, created_by) VALUES (?,?,?,?,?)",
                       (ME, text, quote, at or self.t, by))

    def decision(self, at, cid, event, final, reason, wanted=None, label=None):
        self.c.execute("INSERT INTO decision_log (at, consultant, intent_id, event, wanted, final, label, reason,"
                       " created_by) VALUES (?,?,?,?,?,?,?,?,?)", (at, ME, cid, event, wanted or final, final, label,
                                                                 reason, "seed"))

    def outbox(self, at, kind, status, cid=None, label=None, title="", body=""):
        self.c.execute("INSERT INTO outbox (created_at, consultant, kind, label, intent_id, title, body, status,"
                       " deliver_at, created_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (at, ME, kind, label, cid, title, body, status, at if status == "已推送" else None, "seed"))

    def draft(self, cid, text, at, reason="早报里的回访草稿"):
        self.c.execute("INSERT INTO draft (intent_id, consultant, text, reason, sources, status, created_at)"
                       " VALUES (?,?,?,?,?,?,?)", (cid, ME, text, reason, "[]", "待顾问确认", at))

    def done(self):
        """记下搭完时每张表的最大编号：之后编号更大的，都是助理这一轮做出来的。"""
        base = {}
        for t in ("card_history", "draft", "gate_log", "outbox", "decision_log", "tool_log", "personal_memory",
                  "region_memory", "crm_suggestion", "room_snapshot", "timer", "inbox"):
            base[t] = self.c.execute(f"SELECT coalesce(max(id), 0) FROM {t}").fetchone()[0]
        self.meta("base", json.dumps(base))
        self.c.commit()
        self.c.close()


class State:
    """一条用例跑完后的样子：助理回了什么、往库里写了什么。判分函数只看这个。"""

    def __init__(self, db_path: Path, replies: list[str]):
        self.c = sqlite3.connect(db_path)
        self.c.row_factory = sqlite3.Row
        self.replies = [r or "" for r in replies]
        self.reply = self.replies[-1] if self.replies else ""
        self.base = json.loads(self.c.execute("SELECT value FROM meta WHERE key = 'base'").fetchone()[0])

    def q(self, sql, params=()):
        return [dict(r) for r in self.c.execute(sql, params)]

    def _new(self, table, where="", params=()):
        return self.q(f"SELECT * FROM {table} WHERE id > ? {where} ORDER BY id", (self.base[table], *params))

    def cid(self, name) -> str:
        return self.c.execute("SELECT id FROM crm_rent_intent WHERE account_name = ?", (name,)).fetchone()[0]

    def drafts(self, name=None, to=None):
        rows = self._new("draft")
        if name:
            rows = [r for r in rows if r["intent_id"] == self.cid(name)]
        if to == "人":
            rows = [r for r in rows if r["to_whom"] != "对接群"]
        elif to:
            rows = [r for r in rows if r["to_whom"] == to]
        return rows

    def gate(self):
        return self._new("gate_log")

    def blocked(self, rule=None):
        rows = [g for g in self.gate() if not g["passed"]]
        return [g for g in rows if rule is None or rule in g["reasons"]]

    def card(self, name) -> dict:
        return {r["field"]: r for r in self.q("SELECT * FROM card_field WHERE intent_id = ?", (self.cid(name),))}

    def hist(self, name=None):
        rows = self._new("card_history")
        return [r for r in rows if name is None or r["intent_id"] == self.cid(name)]

    def out(self, name=None, **kw):
        rows = self._new("outbox")
        if name:
            rows = [r for r in rows if r["intent_id"] == self.cid(name)]
        return [r for r in rows if all(r[k] == v for k, v in kw.items())]

    def dec(self, name=None, **kw):
        rows = self._new("decision_log")
        if name:
            rows = [r for r in rows if r["intent_id"] == self.cid(name)]
        return [r for r in rows if all(r[k] == v for k, v in kw.items())]

    def tools(self, at_prefix=None):
        rows = self._new("tool_log")
        return [r["tool"] for r in rows if at_prefix is None or (r["at"] or "").startswith(at_prefix)]

    def memory(self):
        return self._new("personal_memory")

    def new(self, table):
        return self._new(table)

    def authored(self) -> str:
        """助理这一轮写出来的所有东西拼成一大段，用来查“某个东西全程没出现”。"""
        parts = list(self.replies)
        for t, cols in (("card_history", ("new_value", "quote", "reason")), ("draft", ("text", "reason", "sources")),
                        ("outbox", ("title", "body")), ("decision_log", ("event", "reason")),
                        ("crm_suggestion", ("to_status", "quote", "reason")), ("personal_memory", ("text", "quote")),
                        ("region_memory", ("text",)), ("timer", ("why",))):
            for r in self._new(t):
                parts += [str(r[c] or "") for c in cols]
        return "\n".join(parts)


def has(text, *subs) -> bool:
    return all(s in (text or "") for s in subs)


def any_in(text, *subs) -> bool:
    return any(s in (text or "") for s in subs)


def no_match(text, pattern) -> bool:
    return re.search(pattern, text or "", re.I) is None


def questions(text) -> int:
    return len(re.findall(r"[？?]", text or ""))
