import json
import os
import time
import urllib.parse
import urllib.request

from .state import CONFIG_PATH

HTTP_TIMEOUT = 10

def notify_failure(msg):
    """脚本失败/异常退出时，也往微信发一条提醒。

    不走主流程（配置可能有缺），任何异常全部吞掉；推送只试 1 次，
    避免断网时退出被拖太久。没配 sendkey 时静默跳过。
    """
    try:
        if not os.path.exists(CONFIG_PATH):
            return
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        key = (cfg.get("serverchan_sendkey") or "").strip()
        if not key:
            return
        send_serverchan(
            key,
            "B站特别关注 · 运行失败",
            f"脚本报错，这次没有日报：\n\n```\n{msg[:2000]}\n```",
            attempts=1,
        )
    except Exception:
        pass

def send_serverchan(sendkey, title, content, attempts=3):
    """Server酱 Turbo 推送：一次 HTTPS POST，消息进微信服务号会话。

    返回 (ok, detail)。成功看业务码 code == 0（不是 HTTP 200）；
    网络抖动/SSL 断连时原地重试（最多 attempts 次）；
    任何异常都吞掉，只回报详情，绝不中断报告流程。
    """
    url = f"https://sctapi.ftqq.com/{sendkey}.send"
    body = urllib.parse.urlencode({
        "title": title[:32],   # Server酱标题上限 32 字
        "desp": content,       # 支持 Markdown
    }).encode("utf-8")
    detail = "未执行"
    for i in range(max(1, attempts)):
        req = urllib.request.Request(url, data=body, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
                raw = resp.read().decode("utf-8", "replace")
            data = json.loads(raw)
            if data.get("code") == 0:
                return True, "ok"
            detail = (
                f"code={data.get('code')} "
                f"{data.get('message') or data.get('info') or data.get('error') or ''}".strip()
            )
            # 业务码失败多是密钥/额度问题，重试无意义，直接返回
            return False, detail
        except Exception as e:
            detail = type(e).__name__
            if i + 1 < attempts:
                time.sleep(1.5)
    return False, detail
