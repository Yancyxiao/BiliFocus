import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(BASE_DIR, "bili_config.json")
REPORT_DIR = os.path.join(BASE_DIR, "reports")
# 仅用于对比「名单有没有变」，永远不作为数据源
SNAPSHOT_PATH = os.path.join(BASE_DIR, ".bili_follows_snapshot.json")
# 上次成功运行**覆盖到的时间点**（窗口终点），用于滑动窗口起点
DAILY_PATH = os.path.join(BASE_DIR, ".bili_daily.json")
LAST_RUN_PATH = os.path.join(BASE_DIR, ".bili_last_run.json")
# 日报只保留最近 N 份，更早的自动清理
KEEP_REPORTS = 5


def load_config():
    if not os.path.exists(CONFIG_PATH):
        raise RuntimeError(f"缺少配置文件: {CONFIG_PATH}")
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    for key in ("uid", "sessdata"):
        if not cfg.get(key):
            raise RuntimeError(f"配置文件缺少字段: {key}")
    return cfg


def read_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("状态应为对象")
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ValueError("读取状态失败，保留原文件") from exc


def write_state(path, data):
    # 同目录临时文件写完再替换，避免中途中断损坏原进度。
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=os.path.dirname(path),
                                         encoding="utf-8", delete=False) as f:
            temp = f.name
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(temp, path)
    except OSError as exc:
        print(f"警告：保存状态失败 {path}：{exc}", file=sys.stderr)
        if temp:
            try:
                os.unlink(temp)
            except OSError:
                pass


def diff_snapshot(users):
    prev = read_state(SNAPSHOT_PATH).get("mids")
    if not isinstance(prev, dict):
        return [], [], False
    cur = {u["mid"]: u["uname"] for u in users}
    added = [(m, n) for m, n in cur.items() if m not in prev]
    removed = [(m, n) for m, n in prev.items() if m not in cur]
    return added, removed, True


def save_snapshot(users):
    write_state(SNAPSHOT_PATH, {
        "updated_at": datetime.now(CST).isoformat(timespec="seconds"),
        "mids": {u["mid"]: u["uname"] for u in users},
    })


def _parse_dt(text):
    text = text.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=CST)
        except ValueError:
            continue
    raise SystemExit(f"❌ 时间格式无法解析: {text}（示例：2026-11-13 21:00）")


def resolve_window(args_date, args_since=None, state=None):
    """
    返回 (win_start, win_end, explicit)。
    默认滑动窗口：上次运行覆盖到的时间 → 现在，保证 21:00 之后发布的作品不会漏。
    首次运行 / 间隔超过 48 小时 / 指定 --date 时，退回按自然日计算。
    """
    now = datetime.now(CST)
    if args_since:
        return int(_parse_dt(args_since).timestamp()), int(now.timestamp()), True
    if args_date:
        d = datetime.strptime(args_date, "%Y-%m-%d").replace(tzinfo=CST)
        return int(d.timestamp()), int(d.timestamp()) + 86400, True

    if state is None:
        state = read_state(LAST_RUN_PATH)
    if "last_run" in state:
        try:
            last = datetime.fromisoformat(state["last_run"])
            gap = (now - last).total_seconds()
            if 0 < gap < 48 * 3600:
                return int(last.timestamp()), int(now.timestamp()), False
        except (ValueError, TypeError) as exc:
            print(f"警告：上次运行时间无效：{exc}", file=sys.stderr)

    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int(day_start.timestamp()), int(now.timestamp()), False


REPORT_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.md$")


def prune_reports(keep=5):
    """
    只保留最近 keep 份日报，删除更早的。
    严格限定：仅 reports/ 目录下、名称完全匹配 YYYY-MM-DD.md 的文件，不递归、不动其他文件。
    按文件名日期排序（而非修改时间），避免补抓历史日期时误删新报告。
    """
    if not os.path.isdir(REPORT_DIR):
        return []
    names = [n for n in os.listdir(REPORT_DIR) if REPORT_NAME_RE.match(n)]
    names.sort(reverse=True)  # 日期新的在前
    removed = []
    for name in names[keep:]:
        try:
            os.remove(os.path.join(REPORT_DIR, name))
            removed.append(name)
        except OSError:
            pass
    return removed
