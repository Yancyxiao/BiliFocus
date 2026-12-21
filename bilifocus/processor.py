from .models import Digest, Source
from .state import diff_snapshot

NEW_UP_LOOKBACK = 24 * 3600


def video_ts(v):
    """投稿接口的时间字段是 created（部分场景叫 pubdate），统一取值。"""
    for key in ("created", "pubdate"):
        try:
            ts = int(v.get(key) or 0)
        except (TypeError, ValueError):
            ts = 0
        if ts:
            return ts
    return 0


def human_duration(sec):
    """投稿接口返回的 length 是 "08:33" 这种字符串，另有场景是秒数。"""
    if isinstance(sec, str):
        s = sec.strip()
        if not s:
            return "--:--"
        if ":" in s:
            return s
        try:
            sec = int(s)
        except ValueError:
            return "--:--"
    try:
        sec = int(sec)
    except (TypeError, ValueError):
        return "--:--"
    if sec >= 3600:
        return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"
    return f"{sec // 60}:{sec % 60:02d}"


def human_count(n):
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "0"
    if n >= 100_000_000:
        return f"{n / 100_000_000:.1f}亿"
    if n >= 10_000:
        return f"{n / 10_000:.1f}万"
    return str(n)



def normalize(user, videos, start, end):
    seen = set()
    hits = []
    for v in videos:
        ts = video_ts(v)
        key = v.get("bvid")
        if not key or ts <= 0:
            raise ValueError("缺少视频标识或发布时间")
        if key in seen or not start <= ts < end:
            continue
        seen.add(key)
        hits.append(
            {
                "uname": user["uname"],
                "mid": user["mid"],
                "title": v.get("title") or "(无标题)",
                "bvid": v.get("bvid") or "",
                "pubdate": ts,
                "length": human_duration(v.get("length")),
                "play": human_count(v.get("play")),
                "comment": human_count(v.get("comment")),
                "desc": (v.get("description") or "").strip().replace("\n", " ")[:80],
            }
        )

    return hits


def collect(source: Source, win_start, win_end, apply_lookback=True, pending=None):
    name, users = source.roster()
    added, removed, _ = diff_snapshot(users) if not source.local else ([], [], False)
    new = {mid for mid, _ in added} if apply_lookback else set()
    starts = {}
    for user in users:
        mid = user["mid"]
        start = win_start - NEW_UP_LOOKBACK if mid in new else win_start
        starts[mid] = min(start, (pending or {}).get(mid, start))

    batch = source.fetch(starts, win_end)
    hits, failures, unfinished = [], [], {}
    for user in users:
        mid = user["mid"]
        error = batch.errors.get(mid)
        if not error and mid in batch.posts:
            try:
                hits.extend(normalize(user, batch.posts[mid], starts[mid], win_end))
                continue
            except (ValueError, TypeError, AttributeError):
                error = "投稿格式异常"
        failures.append((user, error or "暂停查询"))
        unfinished[mid] = starts[mid]
    hits.sort(key=lambda item: item["pubdate"], reverse=True)
    return Digest(name, users, hits, failures, unfinished, added, removed, batch.skipped)
