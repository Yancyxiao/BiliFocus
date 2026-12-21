from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Video:
    bvid: str
    published: int
    title: str
    duration: str | int | None = None
    plays: str | int | None = None
    comments: str | int | None = None
    description: str = ""


@dataclass
class Batch:
    posts: dict[str, list[Video]] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    skipped: set[str] = field(default_factory=set)

    def validate(self, requested):
        # 空列表表示查询完成且没有投稿，缺少该键则不能推进补采进度。
        ok, failed, skipped = set(self.posts), set(self.errors), self.skipped
        if (ok & failed or ok & skipped or failed & skipped
                or (ok | failed | skipped) - set(requested)):
            raise ValueError("数据源返回的账号范围或状态冲突")
        for mid in set(requested) - ok - failed - skipped:
            self.errors[mid] = "数据源未返回该账号"
        for mid, videos in list(self.posts.items()):
            if not isinstance(videos, list) or not all(isinstance(v, Video) for v in videos):
                del self.posts[mid]
                self.errors[mid] = "投稿格式异常"


class Source(Protocol):
    window: tuple[int, int] | None

    def roster(self) -> tuple[str, list[dict]]:
        ...

    def fetch(self, starts: dict[str, int], end: int) -> Batch:
        ...


@dataclass
class Digest:
    name: str
    users: list
    hits: list
    failures: list
    pending: dict
    added: list
    removed: list
    skipped: set[str]

    @property
    def status(self):
        if not self.failures:
            return "查询完成" if self.users else "名单为空"
        if len(self.failures) == len(self.users):
            return "采集失败"
        return "数据不完整"
