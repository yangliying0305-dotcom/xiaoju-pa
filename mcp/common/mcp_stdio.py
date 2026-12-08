"""最小的 MCP stdio 服务端（JSON-RPC 2.0，一行一条），只用标准库。各个工具服务共用。

用法：serve(TOOLS, {"name": ..., "version": ...}, instructions)。
TOOLS 每项是 {"name", "description", "inputSchema", "fn"}；fn 收参数字典、返回可 JSON 化的结果，
抛 ToolError 表示按规矩拒绝（原因原样交给模型）。
"""
import json
import os
import sqlite3
import sys
from datetime import datetime

PROTOCOL_FALLBACK = "2025-06-18"


class ToolError(Exception):
    """工具层拒绝：原因会原样交给模型，让它知道为什么不行、该怎么改。"""


def _log_call(server, tool, args, is_err) -> None:
    """每次工具调用记一行（谁、调了什么、参数、成没成）。评测要看调用顺序，线上要留痕。记不上不影响工具本身。"""
    path = os.environ.get("CARD_DB")
    if not path:
        return
    try:
        conn = sqlite3.connect(path, timeout=20)
        with conn:
            row = None
            try:
                row = conn.execute("SELECT value FROM meta WHERE key = 'now'").fetchone()
            except sqlite3.OperationalError:
                pass
            at = (row[0] if row else None) or os.environ.get("CARD_NOW") or datetime.now().strftime("%Y-%m-%dT%H:%M")
            conn.execute("INSERT INTO tool_log (at, server, tool, args, is_error) VALUES (?,?,?,?,?)",
                         (at, server, tool, json.dumps(args, ensure_ascii=False), int(is_err)))
        conn.close()
    except sqlite3.Error:
        pass


def handle(msg: dict, tools: list, info: dict, instructions: str) -> dict | None:
    by_name = {t["name"]: t for t in tools}
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:            # 通知（比如 notifications/initialized），不回
        return None
    if method == "initialize":
        ver = (msg.get("params") or {}).get("protocolVersion") or PROTOCOL_FALLBACK
        result = {"protocolVersion": ver, "capabilities": {"tools": {}}, "serverInfo": info,
                  "instructions": instructions}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{k: v for k, v in t.items() if k != "fn"} for t in tools]}
    elif method == "tools/call":
        p = msg.get("params") or {}
        tool = by_name.get(p.get("name"))
        if tool is None:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"没有工具 {p.get('name')}"}}
        try:
            data, is_err = tool["fn"](p.get("arguments") or {}), False
        except ToolError as e:
            data, is_err = {"不行": str(e)}, True
        except Exception as e:   # 程序出错也交给模型，别让它卡住
            data, is_err = {"出错": f"{type(e).__name__}: {e}"}, True
        _log_call(info.get("name"), p.get("name"), p.get("arguments") or {}, is_err)
        result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=1)}],
                  "isError": is_err}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"不支持 {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve(tools: list, info: dict, instructions: str = "") -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "不是合法 JSON"}}
        else:
            reply = handle(msg, tools, info, instructions)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()
