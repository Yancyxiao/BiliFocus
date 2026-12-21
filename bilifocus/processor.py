from .models import Digest, Source

NEW_UP_LOOKBACK = 24 * 3600


def normalize(user, videos, start, end):
    seen = set()
    hits = []
    for v in videos:
        ts = v.published
        key = v.bvid
        if not key or ts <= 0:
            raise ValueError("缺少视频标识或发布时间")
        if key in seen or not start <= ts < end:
            continue
        seen.add(key)
        hits.append(
            {
                "uname": user["uname"],
                "mid": user["mid"],
                "title": v.title,
                "bvid": v.bvid,
                "pubdate": ts,
            }
        )

    return hits


def collect(source: Source, win_start, win_end, apply_lookback=True, pending=None, snapshot=None):
    name, users = source.roster()
    added, removed, _ = snapshot(users) if snapshot is not None else ([], [], False)
    new = {mid for mid, _ in added} if apply_lookback else set()
    starts = {}
    for user in users:
        mid = user["mid"]
        start = win_start - NEW_UP_LOOKBACK if mid in new else win_start
        starts[mid] = min(start, (pending or {}).get(mid, start))

    # 上次跳过的账号排在已尝试账号前面，名单变化后仅保留仍在关注的账号。
    queue = {mid: starts[mid] for mid in pending or {} if mid in starts}
    queue.update(starts)
    batch = source.fetch(queue.copy(), win_end)
    batch.validate(starts)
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
    order = [mid for mid in queue if mid in batch.skipped]
    order.extend(mid for mid in queue if mid not in batch.skipped and mid in unfinished)
    unfinished = {mid: unfinished[mid] for mid in order}
    return Digest(name, users, hits, failures, unfinished, added, removed, batch.skipped)
