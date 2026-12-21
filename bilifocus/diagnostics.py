"""只记录受控的运行指标，不写入地址、用户名、凭据或响应内容。"""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .state import BASE_DIR

log = logging.getLogger("bilifocus")
log.addHandler(logging.NullHandler())
log.propagate = False


def enable():
    if any(isinstance(h, RotatingFileHandler) for h in log.handlers):
        return
    folder = Path(BASE_DIR) / "logs"
    folder.mkdir(exist_ok=True)
    handler = RotatingFileHandler(folder / "daily.log", maxBytes=512000,
                                  backupCount=2, encoding="utf8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
