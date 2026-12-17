#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
B站「特别关注」UP主 投稿汇总

用法:
    python bili_special_follow.py                      # 滑动窗口：上次结束时间 → 现在
    python bili_special_follow.py --date 2026-11-04    # 指定自然日
    python bili_special_follow.py --yesterday          # 统计北京时间昨天全天（计划任务用）
    python bili_special_follow.py --since "2026-11-13 21:00"   # 指定窗口起点（补漏用）
    python bili_special_follow.py --no-save            # 不保存日报，仍更新日常任务状态
    python bili_special_follow.py --no-push            # 不推送到微信

配置: 同目录 bili_config.json
    {"uid": "", "sessdata": "...", "bili_jct": "...", "buvid3": "...",
     "serverchan_sendkey": "SCT..."}   # 可选；填了才推送到微信

微信推送: 可选，走 Server酱 Turbo（一次 HTTPS POST 发到服务号，消息进微信）。
    推送失败默认仅提示，可用 --strict-push 返回退出码 2。历史查询不改运行状态。

数据源: 仅视频投稿（x/space/wbi/arc/search），不含动态与专栏。
"""
import argparse
import concurrent.futures
import gzip
import hashlib
import http.client
import json
import os
import random
import re
import ssl
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

CST = timezone(timedelta(hours=8))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "bili_config.json")
REPORT_DIR = os.path.join(BASE_DIR, "reports")
# 仅用于对比「名单有没有变」，永远不作为数据源
SNAPSHOT_PATH = os.path.join(BASE_DIR, ".bili_follows_snapshot.json")
# 上次成功运行**覆盖到的时间点**（窗口终点），用于滑动窗口起点
DAILY_PATH = os.path.join(BASE_DIR, ".bili_daily.json")
LAST_RUN_PATH = os.path.join(BASE_DIR, ".bili_last_run.json")
# 日报只保留最近 N 份，更早的自动清理
KEEP_REPORTS = 5

# 单次请求超时（秒）。
HTTP_TIMEOUT = 10
# 全局最小请求间隔（秒），≈2.2 次/秒。
MIN_INTERVAL = 0.45
# 并发线程数（每个线程复用自己的 keep-alive 连接）
WORKERS = 3
# 新加入特别关注的 UP 主，回溯多久的投稿（秒）
NEW_UP_LOOKBACK = 24 * 3600
# 单个 UP 主最多尝试次数
MAX_ATTEMPTS = 4
# 撞到风控后，全体线程一起暂停的时长（秒）
PENALTY = 2.0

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
_KEYS_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def load_config():
    if not os.path.exists(CONFIG_PATH):
        raise RuntimeError(f"缺少配置文件: {CONFIG_PATH}")
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    for key in ("uid", "sessdata"):
        if not cfg.get(key):
            raise RuntimeError(f"配置文件缺少字段: {key}")
    return cfg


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
    """-412 / HTTP 412 / 返回 HTML 页面：风控随机拦截，短退避后重试通常可过。"""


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

    连接复用 + 全局节流 + 分类退避：风控类（412）短退避快速重试，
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
            status, raw, enc = _raw_get(parts.netloc, path, headers)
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
            if data.get("code") == -412:
                raise Banned("code=-412 风控")
            return data
        except Banned as exc:
            last_err = exc
            _apply_penalty()
            if attempt < retries - 1:
                # 风控是随机翻转的，短退避多试几次比长退避有效
                time.sleep(0.5 + random.random() * 0.5)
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
        batch = data.get("data") or []
        for item in batch:
            users.append(
                {
                    "mid": str(item.get("mid")),
                    "uname": item.get("uname") or "未知UP主",
                    "sign": (item.get("sign") or "").strip(),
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
        print(f"警告：读取状态失败 {path}：{exc}", file=sys.stderr)
        return {}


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
        vlist = ((data.get("data") or {}).get("list") or {}).get("vlist") or []
        before = len(videos)
        for video in vlist:
            key = video.get("bvid") or video.get("aid")
            if not key or not video_ts(video):
                raise ValueError("投稿缺少标识或发布时间")
            if key not in seen:
                seen.add(key)
                videos.append(video)
        if len(vlist) < 30 or min(map(video_ts, vlist)) < start:
            break
        if len(videos) == before:
            raise RuntimeError("投稿分页重复，无法确认完整性")
        pn += 1
    return videos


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


def fmt_time(ts):
    return datetime.fromtimestamp(int(ts), CST).strftime("%m-%d %H:%M")


def collect(cfg, win_start, win_end, apply_lookback=True, pending=None):
    cookie = build_cookie(cfg)
    uid = str(cfg["uid"])

    img_key, sub_key, is_login, uname = get_wbi_keys(cookie)
    if not is_login:
        raise RuntimeError("Cookie 已失效（导航接口显示未登录），请重新获取 SESSDATA")

    users = fetch_special_follow(uid, cookie)
    added, removed, has_prev = diff_snapshot(users)
    # 新加入特别关注的 UP 主：滑动窗口模式下回溯更早的区间，避免「刚加就看不到最近投稿」。
    # 按自然日统计时（--date）不回溯，否则会把前天的投稿混进「昨天」的报告里。
    added_mids = {m for m, _ in added} if apply_lookback else set()
    pending = pending or {}
    starts = {}
    for user in users:
        mid = user["mid"]
        start = win_start - NEW_UP_LOOKBACK if mid in added_mids else win_start
        starts[mid] = min(start, pending.get(mid, start))

    keys = {"img": img_key, "sub": sub_key, "refreshed": 0}
    hits = []
    hits_lock = threading.Lock()

    def refresh_keys():
        with _KEYS_LOCK:
            if keys["refreshed"] >= 3:
                return
            try:
                i, s, _, _ = get_wbi_keys(cookie)
                keys["img"], keys["sub"] = i, s
                keys["refreshed"] += 1
            except Exception:
                pass

    def scan_one(user):
        """抓单个 UP 主，命中窗口内投稿则写入 hits；返回错误字符串或 None。"""
        start = starts[user["mid"]]
        last = None
        vids = None
        for attempt in range(MAX_ATTEMPTS):
            try:
                vids = fetch_recent_videos(user["mid"], cookie, keys["img"], keys["sub"], start)
                break
            except Exception as exc:
                last = str(exc)
                if attempt < MAX_ATTEMPTS - 1:
                    if "412" in last or "风控" in last:
                        refresh_keys()
                        time.sleep(0.8 + random.random() * 0.7)
                    else:
                        time.sleep(0.6 * (attempt + 1) + random.random() * 0.4)
        if vids is None:
            return (last or "未知错误")[:100]

        for v in vids:
            ts = video_ts(v)
            if not (start <= ts < win_end):
                continue
            with hits_lock:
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
        return None

    total = len(users)
    failures = []

    def run_batch(batch, label="", show_total=None):
        n = 0
        tot = show_total or total
        with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = {pool.submit(scan_one, u): u for u in batch}
            for fut in concurrent.futures.as_completed(futs):
                user = futs[fut]
                try:
                    err = fut.result()
                except Exception as exc:
                    err = str(exc)[:100]
                if err:
                    failures.append((user, err))
                n += 1
                sys.stderr.write(f"\r{label}[{n}/{tot}] {user['uname']:<24}")
                sys.stderr.flush()

    run_batch(users)

    # 收尾：对仍失败的重跑一轮（此时风控窗口多半已过）
    if failures:
        retry = [u for u, _ in failures]
        failures = []
        sys.stderr.write(f"\n  收尾重试 {len(retry)} 位失败项...\n")
        run_batch(retry, label="重试 ", show_total=len(retry))

    sys.stderr.write("\r" + " " * 60 + "\r")
    hits.sort(key=lambda x: x["pubdate"], reverse=True)
    # 成功者使用公共截止时间，失败者单独保留最早未完成的起点。
    unfinished = {u["mid"]: starts[u["mid"]] for u, _ in failures}
    return uname, users, hits, failures, added, removed, has_prev, unfinished


def render(uname, users, hits, failures, win_start, win_end, added=None, removed=None,
           has_prev=False, report_day=None):
    s = datetime.fromtimestamp(win_start, CST)
    e = datetime.fromtimestamp(win_end, CST)
    # 区间终点是开区间（如 24:00），标题日期默认取终点前一刻；
    # 补漏（--since）跨零点时按归档日，保证标题与文件名一致
    end_day = report_day or datetime.fromtimestamp(max(win_start, win_end - 1), CST)
    lines = []
    lines.append(f"# B站特别关注 · {end_day:%Y-%m-%d} 更新")
    lines.append("")
    lines.append(f"_统计区间：{s:%m-%d %H:%M} ～ {e:%m-%d %H:%M}_")
    lines.append("")
    lines.append(
        f"**{uname or '你'}** 的特别关注共 {len(users)} 位（本次实时读取），"
        f"区间内 **{len(hits)} 条新作品**。"
    )

    if any(v["pubdate"] < win_start for v in hits):
        lines.append("> 含统计区间之前的补采或新关注回溯投稿。")

    # 名单变动提示
    added = added or []
    removed = removed or []
    if added or removed:
        bits = []
        if added:
            bits.append("新增 " + "、".join(n for _, n in added[:6]) +
                        (f" 等 {len(added)} 位" if len(added) > 6 else ""))
        if removed:
            bits.append("移除 " + "、".join(n for _, n in removed[:6]) +
                        (f" 等 {len(removed)} 位" if len(removed) > 6 else ""))
        lines.append("")
        lines.append("> 🔄 名单有变动：" + "；".join(bits))
    lines.append("")

    if hits:
        # 按 UP 主归并
        grouped = {}
        for h in hits:
            grouped.setdefault(h["uname"], []).append(h)
        for name, items in grouped.items():
            lines.append(f"### {name}")
            for v in items:
                lines.append(
                    f"- **{v['title']}**  \n"
                    f"  ⏱ {fmt_time(v['pubdate'])} · {v['length']} · "
                    f"▶ {v['play']} · 💬 {v['comment']}  \n"
                    f"  https://www.bilibili.com/video/{v['bvid']}"
                )
                if v["desc"]:
                    lines.append(f"  > {v['desc']}")
            lines.append("")
    else:
        lines.append("已成功查询的范围内未发现新投稿。" if failures else "区间内特别关注的 UP 主都没有新投稿，安静的一天。")
        lines.append("")

    if failures:
        lines.append("---")
        lines.append(f"_未成功抓取（{len(failures)}）：_" +
                     "、".join(f"{u['uname']}（{r}）" for u, r in failures[:8]))
        lines.append("")

    return "\n".join(lines)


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
            detail = f"{type(e).__name__}: {e}"
            if i + 1 < attempts:
                time.sleep(1.5)
    return False, detail


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", help="指定自然日 YYYY-MM-DD（默认走滑动窗口）")
    parser.add_argument("--yesterday", action="store_true",
                        help="统计北京时间昨天全天（计划任务用；保留任务状态，--date 优先）")
    parser.add_argument("--since", help='指定窗口起点，如 "2026-11-13 21:00"（补漏用）')
    parser.add_argument("--no-save", action="store_true", help="不写入 reports 目录")
    parser.add_argument("--no-push", action="store_true", help="不推送到微信")
    parser.add_argument("--keep", type=int, default=KEEP_REPORTS,
                        help=f"日报保留份数，默认 {KEEP_REPORTS}")
    parser.add_argument("--no-state", action="store_true", help="不更新关注名单和采集进度")
    parser.add_argument("--strict-push", action="store_true", help="微信推送失败时返回退出码 2")
    args = parser.parse_args()
    try:
        run(args)
    except Exception as exc:
        traceback.print_exc()
        if not args.no_push:
            notify_failure(f"脚本异常退出：{type(exc).__name__}: {exc}")
        raise SystemExit(1) from exc


def run(args):
    manual = bool(args.date or args.since)
    path_state = DAILY_PATH if args.yesterday else LAST_RUN_PATH
    state = {} if manual else read_state(path_state)
    pending = state.get("pending", {})
    if not isinstance(pending, dict) or not all(type(t) is int and t > 0 for t in pending.values()):
        print("警告：补采进度无效，忽略该记录", file=sys.stderr)
        pending = {}

    # --yesterday：不让外部 bat/计划任务算日期，统一按北京时间算“昨天”
    if args.yesterday and not args.date and not args.since:
        args.date = (datetime.now(CST) - timedelta(days=1)).strftime("%Y-%m-%d")

    t_start = time.time()
    win_start, win_end, explicit = resolve_window(args.date, args.since, state)

    cfg = load_config()
    uname, users, hits, failures, added, removed, has_prev, unfinished = collect(
        cfg, win_start, win_end, apply_lookback=not explicit, pending=pending
    )

    # 归档日：指定 --since 时按窗口起始日，避免跨零点补漏写到次日文件
    stamp_dt = (datetime.fromtimestamp(win_start, CST) if args.since
                else datetime.fromtimestamp(max(win_start, win_end - 1), CST))
    report = render(uname, users, hits, failures, win_start, win_end, added, removed,
                    has_prev, report_day=stamp_dt)

    if not args.no_save:
        os.makedirs(REPORT_DIR, exist_ok=True)
        path = os.path.join(REPORT_DIR, f"{stamp_dt:%Y-%m-%d}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(report)
        sys.stderr.write(f"已保存: {path}\n")

        pruned = prune_reports(max(1, args.keep))
        if pruned:
            sys.stderr.write(
                f"已清理超出保留期限的旧报告 {len(pruned)} 份: "
                + "、".join(sorted(pruned))
                + "\n"
            )

    sys.stderr.write(f"耗时 {time.time() - t_start:.1f}s\n")
    print(report)

    # 严格模式下推送失败保留原进度，便于重新执行。
    if not args.no_push:
        sendkey = (cfg.get("serverchan_sendkey") or "").strip()
        if sendkey:
            title = f"B站特别关注 {stamp_dt:%m-%d} · {len(hits)} 条新投稿"
            ok, detail = send_serverchan(sendkey, title, report)
            if ok:
                sys.stderr.write("已推送到微信（Server酱）\n")
            else:
                sys.stderr.write(f"⚠️ 微信推送失败：{detail}\n")
                if args.strict_push:
                    raise SystemExit(2)
        else:
            sys.stderr.write("未配置 serverchan_sendkey，已跳过微信推送\n")
            if args.strict_push:
                raise SystemExit(2)

    if not manual and not args.no_state:
        progress = {"pending": unfinished}
        if not args.yesterday:
            progress["last_run"] = datetime.fromtimestamp(win_end, CST).isoformat(timespec="seconds")
        write_state(path_state, progress)
        save_snapshot(users)


if __name__ == "__main__":
    main()
