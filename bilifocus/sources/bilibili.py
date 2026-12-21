import gzip
import hashlib
import http.client
import json
import random
import re
import ssl
import threading
import time
import urllib.parse
import zlib

from ..diagnostics import log
from ..models import Batch
from .records import parse_video, video_ts, video_fields

# 单次请求超时（秒）。
HTTP_TIMEOUT = 10
# 每次只查询一位，所有请求的开始时间至少相隔五秒。
MIN_INTERVAL = 5.0
# 单个 UP 主最多尝试次数
MAX_ATTEMPTS = 4
# 撞到风控后，全体线程一起暂停的时长（秒）
PENALTY = 15.0
RECOVERY_WAIT = 180

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# WBI 签名打乱表（bilibili-API-collect 公开算法）
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]

SSL_CTX = ssl.create_default_context()
_TLS = threading.local()
_RATE_LOCK = threading.Lock()
_LAST_REQ = [0.0]
# 撞到风控后的全局冷静期截止时刻（monotonic）
_PENALTY_UNTIL = [0.0]
def build_cookie(cfg):
    parts = [f"SESSDATA={cfg['sessdata']}"]
    if cfg.get("bili_jct"):
        parts.append(f"bili_jct={cfg['bili_jct']}")
    if cfg.get("buvid3"):
        parts.append(f"buvid3={cfg['buvid3']}")
    if cfg.get("buvid4"):
        parts.append(f"buvid4={cfg['buvid4']}")
    return "; ".join(parts)


class Banned(RuntimeError):
    """-412 / HTTP 412 / 返回 HTML 页面：停止当前请求并延后其他请求。"""


def _conn_key(host):
    return "conn::" + host


def _get_conn(host):
    conn = getattr(_TLS, _conn_key(host), None)
    if conn is None:
        conn = http.client.HTTPSConnection(host, timeout=HTTP_TIMEOUT, context=SSL_CTX)
        setattr(_TLS, _conn_key(host), conn)
    return conn


def _drop_conn(host):
    conn = getattr(_TLS, _conn_key(host), None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
        setattr(_TLS, _conn_key(host), None)


def _rate_wait():
    """全局节流：所有线程共享最小请求间隔 + 风控冷静期，避免并发打爆风控。"""
    while True:
        with _RATE_LOCK:
            wait = 0.0
            now = time.monotonic()
            if _PENALTY_UNTIL[0] > now:
                wait = _PENALTY_UNTIL[0] - now
            else:
                gap = now - _LAST_REQ[0]
                if gap < MIN_INTERVAL:
                    wait = MIN_INTERVAL - gap
            if wait <= 0:
                _LAST_REQ[0] = now
                return
        time.sleep(min(wait, 1.0))


def _apply_penalty():
    """某线程撞到风控 → 全体一起停一会儿，比各个线程各自重试更有效。"""
    with _RATE_LOCK:
        _PENALTY_UNTIL[0] = max(
            _PENALTY_UNTIL[0], time.monotonic() + PENALTY + random.random() * 0.8
        )


def _raw_get(host, path, headers):
    """复用 keep-alive 连接发一次 GET，返回 (status, body_bytes)。"""
    conn = _get_conn(host)
    try:
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        status = resp.status
        raw = resp.read()
        enc = (resp.getheader("Content-Encoding") or "").lower()
        keep = not resp.will_close
    except Exception:
        _drop_conn(host)
        raise
    if not keep:
        _drop_conn(host)
    return status, raw, enc


def http_get(url, params=None, cookie="", referer="https://www.bilibili.com/", retries=MAX_ATTEMPTS):
    """GET 并返回解析后的 JSON dict。失败抛异常。

    连接复用 + 全局节流 + 分类退避：遇到风控时暂停后续访问并上报，
    网络类（断连/超时）重连后指数退避。
    """
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)

    parts = urllib.parse.urlsplit(url)
    path = parts.path + (("?" + parts.query) if parts.query else "")

    headers = {
        "User-Agent": UA,
        "Referer": referer,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
    }
    if cookie:
        headers["Cookie"] = cookie

    last_err = None
    for attempt in range(retries):
        _rate_wait()
        try:
            started = time.monotonic()
            status, raw, enc = _raw_get(parts.netloc, path, headers)
            log.info("接口=%s HTTP=%d 用时毫秒=%d", {"nav": "登录", "tag": "名单", "search": "投稿"}.get(parts.path.rsplit("/", 1)[-1], "其他"),
                     status, (time.monotonic() - started) * 1000)
            if status == 412:
                raise Banned("HTTP 412 风控")
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            if "gzip" in enc:
                raw = gzip.decompress(raw)
            elif "deflate" in enc:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            text = raw.decode("utf-8", errors="replace")
            if text.lstrip().startswith("<"):
                raise Banned("被风控拦截（返回 HTML）")
            data = json.loads(text)
            if isinstance(data.get("code"), int) and data["code"]:
                log.info("业务码=%d", data["code"])
            if data.get("code") == -412:
                raise Banned("code=-412 风控")
            return data
        except Banned:
            _apply_penalty()
            raise
        except Exception as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(0.4 * (2 ** attempt) + random.random() * 0.3)

    short_url = parts.path.rsplit("/", 1)[-1]
    raise RuntimeError(f"{short_url}: {last_err}")


# --------------------------------------------------------------------------- #
# WBI 签名
# --------------------------------------------------------------------------- #
def _mixin_key(orig):
    return "".join(orig[i] for i in MIXIN_KEY_ENC_TAB)[:32]


def get_wbi_keys(cookie):
    data = http_get(
        "https://api.bilibili.com/x/web-interface/nav",
        cookie=cookie,
        referer="https://www.bilibili.com/",
    )
    if data.get("code") != 0:
        raise RuntimeError(f"导航接口异常，返回码：{data.get('code')}")
    wbi = data["data"]["wbi_img"]
    img_key = wbi["img_url"].rsplit("/", 1)[-1].split(".")[0]
    sub_key = wbi["sub_url"].rsplit("/", 1)[-1].split(".")[0]
    return img_key, sub_key, data["data"].get("isLogin", False), data["data"].get("uname")


def wbi_sign(params, img_key, sub_key):
    mixin = _mixin_key(img_key + sub_key)
    signed = dict(params)
    signed["wts"] = int(time.time())
    signed = {
        k: re.sub(r"[!'()*]", "", str(v)) for k, v in sorted(signed.items())
    }
    query = urllib.parse.urlencode(signed)
    signed["w_rid"] = hashlib.md5((query + mixin).encode()).hexdigest()
    return signed


# --------------------------------------------------------------------------- #
# 业务逻辑
# --------------------------------------------------------------------------- #
def fetch_special_follow(uid, cookie):
    """读取 tagid=-10（特别关注）分组下的全部 UP 主，自动翻页。"""
    users = []
    page = 1
    while True:
        data = http_get(
            "https://api.bilibili.com/x/relation/tag",
            params={"tagid": -10, "rid": uid, "pn": page, "ps": 50},
            cookie=cookie,
            referer=f"https://space.bilibili.com/{uid}/relation/follow?tagid=-10",
        )
        if data.get("code") != 0:
            raise RuntimeError(
                f"读取特别关注分组失败: code={data.get('code')} msg={data.get('message')}"
            )
        batch = data.get("data")
        if not isinstance(batch, list) or any(not isinstance(x, dict) or not x.get("mid") for x in batch):
            raise ValueError("关注名单格式异常")
        for item in batch:
            users.append(
                {
                    "mid": str(item.get("mid")),
                    "uname": item.get("uname") or "未知UP主",
                }
            )
        if len(batch) < 50:
            break
        if page >= 20:
            raise RuntimeError("特别关注名单达到分页上限，无法确认完整性")
        page += 1
    # 去重保序
    seen, unique = set(), []
    for u in users:
        if u["mid"] not in seen:
            seen.add(u["mid"])
            unique.append(u)
    return unique


def fetch_recent_videos(mid, cookie, img_key, sub_key, start):
    """按时间倒序翻页，直到越过窗口起点或读完投稿。"""
    videos = []
    seen = set()
    pn = 1
    while True:
        params = {
            "mid": mid,
            "ps": 30,
            "pn": pn,
            "order": "pubdate",
            "platform": "web",
            "web_location": 1550101,
            "keyword": "",
        }
        signed = wbi_sign(params, img_key, sub_key)
        data = http_get(
            "https://api.bilibili.com/x/space/wbi/arc/search",
            params=signed, retries=1,
            cookie=cookie,
            referer=f"https://space.bilibili.com/{mid}/video",
        )
        code = data.get("code")
        if code != 0:
            raise RuntimeError(f"code={code} {data.get('message')}")
        vlist = ((data.get("data") or {}).get("list") or {}).get("vlist")
        if not isinstance(vlist, list):
            raise ValueError("投稿列表缺失")
        before = len(videos)
        for video in vlist:
            key = video.get("bvid") or video.get("aid")
            if not key or not video_ts(video):
                raise ValueError("投稿缺少标识或发布时间")
            if key not in seen:
                seen.add(key)
                videos.append(video_fields(video))
        if len(vlist) < 30 or min(map(video_ts, vlist)) < start:
            break
        if len(videos) == before:
            raise RuntimeError("投稿分页重复，无法确认完整性")
        pn += 1
    return videos


class BilibiliSource:
    window = None

    def __init__(self, cfg):
        self.cookie = build_cookie(cfg)
        self.uid = str(cfg["uid"])

    def roster(self):
        self.img, self.sub, login, name = get_wbi_keys(self.cookie)
        if not login:
            raise RuntimeError("Cookie 已失效，请在本机重新配置")
        return name, fetch_special_follow(self.uid, self.cookie)

    def fetch(self, starts, end):
        result = Batch()
        streak = 0
        checked = False
        todo = list(starts)
        for round_no in (1, 2):
            retry = []
            for mid in todo:
                # 连续受限后只给下一位一次恢复检查机会，避免整批任务反复等待。
                probe = streak >= 3 and not checked and round_no == 1
                if probe:
                    checked = True
                    log.info("连续受限，等待恢复 秒=%d", RECOVERY_WAIT)
                    time.sleep(RECOVERY_WAIT)
                elif streak >= 3:
                    # 已失败和未尝试的任务都保留最初的补采起点。
                    result.skipped = set(starts) - result.posts.keys() - result.errors.keys()
                    log.info("连续受限，停止本轮查询 跳过=%d", len(result.skipped))
                    return result
                for attempt in range(MAX_ATTEMPTS):
                    try:
                        posts = fetch_recent_videos(mid, self.cookie, self.img, self.sub, starts[mid])
                    except Banned as exc:
                        streak += 1
                        result.errors[mid] = str(exc)
                        log.info("投稿访问受限 连续=%d", streak)
                        break
                    except Exception as exc:
                        if probe:
                            result.errors[mid] = "恢复检查失败"
                            break
                        streak = 0
                        log.info("查询异常 类型=%s 轮次=%d 尝试=%d", type(exc).__name__, round_no, attempt+1)
                        if attempt + 1 == MAX_ATTEMPTS:
                            result.errors[mid] = "查询失败：" + type(exc).__name__
                            retry.append(mid)
                        else:
                            time.sleep(0.6 * (attempt + 1) + random.random() * 0.4)
                    else:
                        streak = 0
                        try:
                            result.posts[mid] = [parse_video(post) for post in posts]
                        except ValueError:
                            if probe:
                                streak = 3
                            result.errors[mid] = "投稿格式异常"
                            break
                        result.errors.pop(mid, None)
                        break
            todo = retry
        return result
