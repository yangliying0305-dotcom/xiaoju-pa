"""客户卡 MCP 服务的验收测试：像 Claude Code 一样启动它、用 JSON-RPC 说话，逐条核对规矩。

用法：python3 test_server.py     （会在临时目录建一个测试库，不碰正式数据）
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


class Client:
    def __init__(self, env: dict):
        self.p = subprocess.Popen([sys.executable, str(HERE / "server.py")], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, env={**os.environ, **env})
        self.n = 0

    def rpc(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.n += 1
            msg["id"] = self.n
        self.p.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        return None if notify else json.loads(self.p.stdout.readline())

    def call(self, name, **args):
        r = self.rpc("tools/call", {"name": name, "arguments": args})["result"]
        return r["isError"], json.loads(r["content"][0]["text"])

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=5)


passed = 0


def check(name, cond, detail=""):
    global passed
    if not cond:
        print(f"✗ {name}\n  {detail}")
        sys.exit(1)
    passed += 1
    print(f"✓ {name}")


def main():
    tmp = Path(tempfile.mkdtemp()) / "test.db"
    subprocess.run([sys.executable, str(HERE / "seed.py"), str(tmp)], check=True, capture_output=True)
    c = Client({"CARD_DB": str(tmp), "CONSULTANT_ID": "C01", "CARD_NOW": "2027-05-20T10:00"})

    init = c.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "test", "version": "0"}})
    check("握手：返回协议版本和工具能力", init["result"]["protocolVersion"] == "2025-06-18"
          and "tools" in init["result"]["capabilities"], init)
    c.rpc("notifications/initialized", notify=True)

    tools = {t["name"] for t in c.rpc("tools/list")["result"]["tools"]}
    check("工具清单：6 个工具", tools == {"list_my_customers", "read_customer_card", "read_customer_cards",
                                    "screen_customers", "update_customer_card", "card_history"}, tools)

    err, d = c.call("list_my_customers")
    ids = {x["商机号"] for x in d["客户"]}
    check("只列自己名下的：C01 有 20 个，看不到 U021", not err and d["共"] == 20 and "U021" not in ids, d)

    err, d = c.call("list_my_customers", keyword="韩子墨")
    check("按姓名搜得到", not err and [x["商机号"] for x in d["客户"]] == ["U020"], d)

    err, d = c.call("read_customer_card", intent_id="U021")
    check("别人的客户：和不存在一样拒绝", err and "你名下没有" in d["不行"], d)

    err, d = c.call("read_customer_card", intent_id="U020")
    crm = d["CRM（只读，要改请建议顾问）"]
    check("读卡：带 CRM 字段，预算按 CRM 格式显示", not err and crm["城市"] == "格拉斯哥"
          and crm["预算"] == "220 GBP/周" and crm["跟进状态"] == "已联系上", crm)

    err, d = c.call("update_customer_card", intent_id="U020", reason="学生说了预算",
                    updates=[{"field": "budget_said", "value": "250/周", "speaker": "学生"}])
    check("学生说的不带原话：拒绝", err and "原话" in d["不行"], d)

    err, d = c.call("update_customer_card", intent_id="U020", reason="主管说的",
                    updates=[{"field": "room_type", "value": "Studio", "speaker": "主管", "quote": "给他推 Studio"}])
    check("主管说的需求：拒绝", err and "主管" in d["不行"], d)

    err, d = c.call("update_customer_card", intent_id="U020", reason="学生自己说的",
                    updates=[{"field": "consultant_class", "value": "A", "speaker": "学生", "quote": "我是A"}])
    check("顾问分类只能顾问说：拒绝", err and "顾问" in d["不行"], d)

    err, d = c.call("update_customer_card", intent_id="U020", reason="改 CRM 预算",
                    updates=[{"field": "budget_start", "value": "300", "speaker": "顾问"}])
    check("CRM 字段不能在这里改：拒绝", err and "CRM" in d["不行"], d)

    err, d = c.call("update_customer_card", intent_id="U020", reason="混了一条坏的",
                    updates=[{"field": "school", "value": "格拉斯哥大学", "speaker": "学生", "quote": "我在格大"},
                             {"field": "room_type", "value": "Studio", "speaker": "销代", "quote": "推 Studio"}])
    _, card = c.call("read_customer_card", intent_id="U020")
    check("一批里有一条不合规：整批不写", err and "school" not in {f["字段"] for f in card["客户卡"]}, card)

    err, d = c.call("update_customer_card", intent_id="U020", reason="首次聊天确认需求",
                    updates=[{"field": "school", "value": "格拉斯哥大学", "speaker": "学生",
                              "quote": "我九月去格大读硕士", "said_at": "2027-05-20T09:40"},
                             {"field": "budget_said", "value": "250 GBP/周以内", "speaker": "学生",
                              "quote": "预算最好250一周以内"},
                             {"field": "rejected", "value": "Unite Students 的楼", "speaker": "学生",
                              "quote": "Unite 的我不要，朋友说很吵"},
                             {"field": "decision_maker", "value": "家长可能参与", "speaker": "系统", "inferred": True}])
    check("合规的一批：4 项都写入", not err and len(d["已写入"]) == 4, d)

    err, d = c.call("update_customer_card", intent_id="U020", reason="又拒了一栋",
                    updates=[{"field": "rejected", "value": "Murano Street", "speaker": "家长",
                              "quote": "Murano 太远了不考虑"}])
    check("拒绝过的：追加不覆盖", not err and d["已写入"][0]["新值"] == ["Unite Students 的楼", "Murano Street"], d)

    _, card = c.call("read_customer_card", intent_id="U020")
    f = {x["字段"]: x for x in card["客户卡"]}
    check("推断的标“待确认”，原话和说话人都在", f["decision_maker"]["状态"] == "待确认"
          and f["school"]["原话"] == "我九月去格大读硕士" and f["school"]["说话人"] == "学生", f)
    check("seed 导入的户型、租期是“待确认”", f.get("lease", {}).get("状态") in (None, "待确认"), f)

    err, d = c.call("card_history", intent_id="U020", field="rejected")
    check("历史：拒绝项两次改动、旧值都在", not err and len(d["历史"]) == 2
          and d["历史"][0]["旧值"] == '["Unite Students 的楼"]', d)

    err, d = c.call("update_customer_card", intent_id="U020", reason="x",
                    updates=[{"field": "stage", "value": "成交", "speaker": "顾问"}])
    check("阶段只能取规定的值", err and "阶段只能是" in d["不行"], d)

    err, d = c.call("update_customer_card", intent_id="U020", reason="主管在群里说的",
                    updates=[{"field": "others_said", "value": "预算可以到 300", "speaker": "主管",
                              "quote": "预算可以到 300 没问题的"}])
    _, card = c.call("read_customer_card", intent_id="U020")
    f = {x["字段"]: x for x in card["客户卡"]}
    check("主管的话只能记到“旁人说的”，预算不变", not err and f["budget_said"]["值"] == "250 GBP/周以内"
          and f["others_said"]["说话人"] == "主管", f)

    err, d = c.call("update_customer_card", intent_id="U020", reason="学生发了卡号",
                    updates=[{"field": "aftersale", "value": "退押金到 6222 0000 1234 5678", "speaker": "学生",
                              "quote": "押金退到这个卡"}])
    check("客户卡不记银行卡号：拒绝", err and "卡号" in d["不行"], d)

    err, d = c.call("read_customer_cards", intent_ids=["U020", "U021"])
    check("批量读卡：自己名下的读得到，别人的不泄露", not err and [x["商机号"] for x in d["客户"]] == ["U020"]
          and d["你名下没有的"] == ["U021"], d)

    err, d = c.call("screen_customers", city="格拉斯哥")
    check("规则粗筛：只在自己名下筛", not err and all(x["商机号"] != "U021" for x in d["对得上的"]), d)

    r = c.rpc("tools/call", {"name": "delete_everything", "arguments": {}})
    check("不存在的工具：协议错误", "error" in r, r)

    c.close()
    print(f"\n全部通过：{passed} 条")


if __name__ == "__main__":
    main()
