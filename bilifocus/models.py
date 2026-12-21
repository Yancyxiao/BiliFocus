from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Batch:
    posts: dict[str, list] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    skipped: set[str] = field(default_factory=set)


class Source(Protocol):
    local: bool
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
