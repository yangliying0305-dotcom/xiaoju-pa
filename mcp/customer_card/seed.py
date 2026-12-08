"""用 app/data/customers.json 的模拟客户建一个客户卡数据库。

用法：python3 seed.py <输出的 .db 路径> [customers.json 路径]
已存在的库会先删掉重建。全部是模拟数据。
"""
import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SRC = HERE.parent.parent / "app" / "data" / "customers.json"
LISTINGS = HERE.parent.parent / "app" / "data" / "listings.json"
# 模拟房源之外，访谈和场景里出现过的几个品牌，守门要认得。
EXTRA_BUILDINGS = [("Iglu", None, ["iglu"]), ("Scape", None, []), ("Unite Students", None, ["Unite"]),
                   ("Uni Lodge", None, []), ("Murano Street", "格拉斯哥", ["Murano"])]

# 演示“个人 Agent 只看自己的客户”：U021、U022 分给另一位顾问 C02，其余归试点顾问 C01。
OTHER_CONSULTANT = {"U021", "U022"}
# 模拟数据的阶段 → CRM 跟进状态（1 未处理 2 未联系上 3 已联系上 4 暂无需求 5 跑单 6 申请中 7 订房成功 8 待顾问处理 9 无房）
STAGE_TO_FOLLOW = {"需求确认": 3, "选房": 3, "看房": 3, "申请中": 6, "已成交": 7}


def main() -> None:
    out = Path(sys.argv[1])
    src = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_SRC
    customers = json.loads(src.read_text(encoding="utf-8"))["customers"]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    conn = sqlite3.connect(out)
    conn.executescript((HERE / "schema.sql").read_text(encoding="utf-8"))
    now = "2027-05-20T09:00"
    for c in customers:
        sup = c.get("supplement") or {}
        lead = sup.get("lead") or {}
        conn.execute(
            "INSERT INTO crm_rent_intent VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (c["id"], c["name"], "C02" if c["id"] in OTHER_CONSULTANT else "C01",
             c.get("city"), sup.get("school"), None, sup.get("move_in_date"),
             c.get("budget_week"), c.get("budget_week"), "week", "GBP",
             STAGE_TO_FOLLOW.get(c.get("stage"), 1), None, None,
             lead.get("assigned_at") or now))
        # 旧系统里已有的户型、租期，导进客户卡但标“待确认”：没有原话，不当事实用。
        for field, val in (("room_type", c.get("room_type")), ("lease", c.get("lease_weeks"))):
            if val:
                v = f"{val} 周" if field == "lease" else str(val)
                conn.execute("INSERT INTO card_field VALUES (?,?,?,?,?,?,?,?,?)",
                             (c["id"], field, v, None, "系统", None, "待确认", now, "seed"))
    names = {x["name"]: x.get("city") for x in json.loads(LISTINGS.read_text(encoding="utf-8"))["listings"]}
    rows = [(n, c, "[]") for n, c in names.items()] + [(n, c, json.dumps(a)) for n, c, a in EXTRA_BUILDINGS]
    conn.executemany("INSERT OR IGNORE INTO building VALUES (?,?,?)", rows)
    conn.commit()
    n = conn.execute("SELECT count(*) FROM crm_rent_intent").fetchone()[0]
    print(f"已建库 {out}：{n} 个商机（C01 {n - len(OTHER_CONSULTANT)} 个，C02 {len(OTHER_CONSULTANT)} 个）")


if __name__ == "__main__":
    main()
