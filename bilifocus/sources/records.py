"""将投稿接口或导入文件的记录转换成统一视频模型。"""
from ..models import Video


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


def parse_video(record):
    if not isinstance(record, dict):
        raise ValueError("投稿记录必须是对象")
    key = record.get("bvid")
    timestamp = video_ts(record)
    if not isinstance(key, str) or not key.strip() or not 0 < timestamp < 253402272000:
        raise ValueError("缺少视频标识或有效的秒级时间戳")
    return Video(
        bvid=key.strip(), published=timestamp,
        title=str(record.get("title") or "(无标题)"),
        duration=record.get("length"), plays=record.get("play"),
        comments=record.get("comment"), description=str(record.get("description") or ""),
    )
