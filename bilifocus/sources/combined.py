"""优先使用明确授权的本地聚合文件，只在线查询缺口。"""
from pathlib import Path

from ..diagnostics import log
from ..models import Batch
from ..state import BASE_DIR
from .local import LocalSource


class CombinedSource:
    window = None

    def __init__(self, online, path):
        self.online = online
        self.path = Path(BASE_DIR) / path

    def roster(self):
        return self.online.roster()

    def fetch(self, starts, end):
        try:
            local = LocalSource(self.path).fetch(starts, end)
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            log.warning("聚合文件不可用 类型=%s", type(exc).__name__)
            return self.online.fetch(starts, end)

        # 仅信任声明覆盖完整时间段且通过解析的账号，名单和昵称始终来自线上。
        missing = {mid: ts for mid, ts in starts.items() if mid not in local.posts}
        log.info("聚合覆盖=%d 在线待查=%d", len(local.posts), len(missing))
        result = self.online.fetch(missing, end) if missing else Batch()
        result.validate(missing)
        result.posts.update(local.posts)
        return result
