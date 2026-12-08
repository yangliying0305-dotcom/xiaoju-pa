"""各个工具服务共用的小工具：连库、认人、取“现在”、读顾问设置。

“现在”的取法：库里 meta 表有 now 就用它（跑用例、回放历史时把时间拨到那一刻），
没有就用环境变量 CARD_NOW，再没有才用真实时间。
"""
import os
import sqlite3
from datetime import datetime

# 顾问设置的默认值：没问过顾问就按最安静的来。
DEFAULT_SETTINGS = {"打扰档位": "安静", "早报时间": "08:30", "勿扰开始": "22:00", "勿扰结束": "08:00",
                    "每日提醒上限": "12"}


def connect(path: str | None = None) -> sqlite3.Connection:
    path = path or os.environ.get("CARD_DB")
    if not path:
        raise RuntimeError("没配 CARD_DB")
    conn = sqlite3.connect(path, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def meta(conn, key: str, default=None):
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    except sqlite3.OperationalError:      # 老库没有 meta 表
        return default
    return row[0] if row and row[0] not in (None, "") else default


def now(conn=None) -> str:
    v = meta(conn, "now") if conn is not None else None
    return v or os.environ.get("CARD_NOW") or datetime.now().strftime("%Y-%m-%dT%H:%M")


def setting(conn, consultant: str, key: str) -> str:
    try:
        row = conn.execute("SELECT value FROM setting WHERE consultant = ? AND key = ?", (consultant, key)).fetchone()
    except sqlite3.OperationalError:
        row = None
    return row[0] if row else DEFAULT_SETTINGS.get(key, "")


def in_quiet_hours(conn, consultant: str, t: str) -> bool:
    """t 形如 2026-12-04T22:40。勿扰时段可以跨零点。"""
    hm = t[11:16]
    start, end = setting(conn, consultant, "勿扰开始"), setting(conn, consultant, "勿扰结束")
    return (start <= hm or hm < end) if start > end else (start <= hm < end)


def quiet_end(conn, consultant: str, t: str) -> str:
    """勿扰结束的那一刻（今天或明天）。"""
    from datetime import timedelta
    end = setting(conn, consultant, "勿扰结束")
    d = datetime.fromisoformat(t)
    target = d.replace(hour=int(end[:2]), minute=int(end[3:]))
    if target <= d:
        target += timedelta(days=1)
    return target.strftime("%Y-%m-%dT%H:%M")
