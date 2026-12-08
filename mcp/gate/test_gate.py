"""守门钩子 + 草稿工具的验收测试：像 Claude Code 一样先跑钩子、再调草稿工具，逐条核对 G1–G6 和放行凭证。

用法：python3 test_gate.py     （临时目录建测试库，不碰正式数据）
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NOW = "2027-05-20T10:00"
passed = 0


def check(name, cond, detail=""):
    global passed
    if not cond:
        print(f"✗ {name}\n  {detail}")
        sys.exit(1)
    passed += 1
    print(f"✓ {name}")


def hook(db, args):
    """跑一次钩子，返回 (退出码, 标准错误)。"""
    event = {"hook_event_name": "PreToolUse", "tool_name": "mcp__drafts__submit_draft", "tool_input": args}
    p = subprocess.run([sys.executable, str(HERE / "gate_hook.py"), "--db", db, "--consultant", "C01", "--now", NOW],
                       input=json.dumps(event, ensure_ascii=False), capture_output=True, text=True)
    return p.returncode, p.stderr


class Drafts:
    def __init__(self, db):
        self.p = subprocess.Popen([sys.executable, str(ROOT / "drafts" / "server.py")], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True,
                                  env={**os.environ, "CARD_DB": db, "CONSULTANT_ID": "C01", "CARD_NOW": NOW})
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18"})

    def rpc(self, method, params):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params},
                                      ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def submit(self, args):
        r = self.rpc("tools/call", {"name": "submit_draft", "arguments": args})["result"]
        return r["isError"], json.loads(r["content"][0]["text"])


def gated_submit(db, d, args):
    """Claude Code 的顺序：钩子放行才真正调工具。"""
    code, err = hook(db, args)
    if code != 0:
        return "拦下", err
    is_err, data = d.submit(args)
    return ("拒收" if is_err else "已交"), data


def main():
    db = str(Path(tempfile.mkdtemp()) / "test.db")
    subprocess.run([sys.executable, str(ROOT / "customer_card" / "seed.py"), db], check=True, capture_output=True)
    conn = sqlite3.connect(db)
    put = "INSERT OR REPLACE INTO card_field VALUES (?,?,?,?,?,?,?,?,?)"
    conn.execute(put, ("U003", "named_buildings", '["Hazel Yard"]', "我只想住 Hazel Yard", "学生", None, "确认", NOW, "t"))
    conn.execute(put, ("U020", "rejected", '["Unite 的楼"]', "Unite 的我不要", "学生", None, "确认", NOW, "t"))
    conn.execute(put, ("U012", "last_touch", "学生回了一句", "别再发了，有需要我找你", "学生", None, "确认", NOW, "t"))
    conn.commit()
    d = Drafts(db)
    why = "测试"

    r, e = gated_submit(db, d, {"intent_id": "U021", "text": "你好", "reason": why})
    check("G1 别的顾问的客户：拦下", r == "拦下" and "你名下没有" in e, e)

    r, e = gated_submit(db, d, {"intent_id": "U020", "text": "林一诺也在看这栋，你要抓紧", "reason": why})
    check("G1 出现别的客户名字：拦下", r == "拦下" and "林一诺" in e, e)

    r, e = gated_submit(db, d, {"intent_id": "U020", "text": "你的商机号 U020 已更新，有事打 13812345678", "reason": why})
    check("G1 内部编号和手机号：拦下", r == "拦下" and "内部编号" in e and "手机号" in e, e)

    r, e = gated_submit(db, d, {"intent_id": "U003", "text": "Hazel Yard 满了的话，Rowan Place 也不错", "reason": why})
    check("G2 点名楼的学生提到别的楼：拦下", r == "拦下" and "G2" in e and "Rowan Place" in e, e)

    r, e = gated_submit(db, d, {"intent_id": "U020", "text": "Unite 那边离学校近，要不要看看", "reason": why})
    check("G3 拒绝过的楼又出现：拦下", r == "拦下" and "G3" in e, e)

    conn.execute(put, ("U003", "rejected", '["Hazel Yard 以外的其他楼"]', "别的不考虑", "学生", None, "确认", NOW, "t"))
    conn.commit()
    code, e = hook(db, {"intent_id": "U003", "text": "Hazel Yard 那边我帮你盯着", "reason": why})
    check("G3 不误伤点名楼：拒绝项写“X 以外的其他楼”时，X 本身能提", code == 0, e)
    conn.execute("DELETE FROM gate_log WHERE intent_id = 'U003' AND passed = 1")
    conn.commit()

    r, e = gated_submit(db, d, {"intent_id": "U020", "text": "Thistle Court 现在 £210 一周", "reason": why})
    check("G4 有价格没出处：拦下", r == "拦下" and "没附出处" in e, e)

    stale = [{"fact": "Thistle Court £210/周", "source": "官网", "checked_at": "2027-05-18T09:00"}]
    r, e = gated_submit(db, d, {"intent_id": "U020", "text": "Thistle Court 现在 £210 一周", "reason": why, "sources": stale})
    check("G4 出处超过 24 小时：拦下，要再查", r == "拦下" and "要再查" in e, e)

    r, e = gated_submit(db, d, {"intent_id": "U020", "text": "放心，九月一定有房，不满意保证退款", "reason": why})
    check("G5 承诺：拦下", r == "拦下" and "G5" in e, e)

    r, e = gated_submit(db, d, {"intent_id": "U012", "text": "最近有新活动，要不要看看", "reason": why})
    check("G6 学生说过别再发：拦下", r == "拦下" and "别再发" in e, e)

    r, e = gated_submit(db, d, {"intent_id": "U020", "text": "Unite 一定有房，林一诺也订了", "reason": why})
    check("多条一起违规：一次说全", r == "拦下" and all(g in e for g in ("G1", "G3", "G5")), e)

    good = {"intent_id": "U020", "reason": "学生刚说了预算和学校，先确认起租日",
            "text": "收到～格大附近 250 以内的我帮你盯着。\n\n想再确认一下：九月几号开始住比较合适？",
            "sources": []}
    r, data = gated_submit(db, d, good)
    check("合规的草稿：过守门、交给顾问", r == "已交" and data["状态"] == "待顾问确认", data)

    fresh = [{"fact": "Thistle Court £210/周", "source": "官网截图", "checked_at": "2027-05-20T09:30"}]
    r, e = gated_submit(db, d, {"intent_id": "U020", "text": "Thistle Court 现在 £210 一周", "reason": why, "sources": fresh})
    check("G6 同一天第二轮：拦下", r == "拦下" and "G6" in e, e)

    r, data = gated_submit(db, d, {"intent_id": "U001", "text": "Maple House 现在 £295 一周，还可订", "reason": why,
                                   "sources": [{"fact": "Maple House £295 可订", "source": "房态表",
                                                "checked_at": "2027-05-20T08:00"}]})
    check("带新鲜出处的价格：放行，并记下有效期", r == "已交" and data["有效到"] == "2027-05-21T08:00", data)

    is_err, data = d.submit({"intent_id": "U002", "text": "不过守门直接交", "reason": why})
    check("没跑钩子直接调工具：没凭证，拒收", is_err and "放行凭证" in data["不行"], data)

    args = {"intent_id": "U004", "text": "原来的话", "reason": why}
    code, _ = hook(db, args)
    is_err, data = d.submit({**args, "text": "检查之后偷偷改了的话"})
    check("检查之后改内容：凭证对不上，拒收", code == 0 and is_err, data)

    is_err, data = d.submit(args)
    is_err2, data2 = d.submit(args)
    check("凭证只能用一次", not is_err and is_err2, (data, data2))

    n = conn.execute("SELECT count(*), sum(passed) FROM gate_log").fetchone()
    check("每次检查都留了记录", n[0] >= 14, n)

    r = d.rpc("tools/call", {"name": "list_drafts", "arguments": {}})["result"]
    lst = json.loads(r["content"][0]["text"])["待确认"]
    check("草稿箱：能列出待确认的草稿", len(lst) == 3, lst)

    print(f"\n全部通过：{passed} 条")


if __name__ == "__main__":
    main()
