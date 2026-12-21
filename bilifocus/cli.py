import argparse
import os
import sys
import time
from datetime import datetime, timedelta

from . import state, diagnostics
from .sources import select_source
from .notifier import notify_failure, send_serverchan
from .processor import collect
from .reporter import render
from .state import CST, KEEP_REPORTS, load_config, read_state, resolve_window, write_state, save_snapshot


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
    parser.add_argument("--import-json", help="只读预览本地聚合文件，不联网、不写状态")
    args = parser.parse_args()
    spec = select_source(args.import_json)
    if spec.preview:
        if not args.import_json.strip():
            parser.error("请提供聚合文件路径")
        args.no_push = args.no_save = args.no_state = True
    if not args.no_state and not (args.date or args.since):
        try:
            diagnostics.enable()
        except OSError:
            print("诊断日志目录不可写", file=sys.stderr)
    try:
        run(args, spec)
    except Exception as exc:
        diagnostics.log.error("任务中止 类型=%s", type(exc).__name__)
        reason = type(exc).__name__
        if isinstance(exc, FileNotFoundError):
            reason = "未找到配置或导入文件"
        elif isinstance(exc, RuntimeError) and str(exc).startswith(("Cookie 已失效", "配置文件缺少", "缺少配置文件")):
            reason = "请检查本机配置和登录状态"
        elif isinstance(exc, ValueError):
            reason = "请检查日期、数据格式或状态文件"
        print(f"运行失败：{reason}", file=sys.stderr)
        if not args.no_push:
            notify_failure(reason)
        raise SystemExit(1) from exc


def run(args, spec):
    manual = bool(spec.preview or args.date or args.since)
    path_state = state.DAILY_PATH if args.yesterday else state.LAST_RUN_PATH
    progress_state = {} if manual else read_state(path_state)
    pending = progress_state.get("pending", {})
    if not isinstance(pending, dict) or not all(type(t) is int and t > 0 for t in pending.values()):
        raise ValueError("补采进度无效，已停止以防覆盖")

    # --yesterday：不让外部 bat/计划任务算日期，统一按北京时间算“昨天”
    if args.yesterday and not args.date and not args.since:
        args.date = (datetime.now(CST) - timedelta(days=1)).strftime("%Y-%m-%d")

    t_start = time.time()
    cfg = {} if spec.preview else load_config()
    source = spec.create(args.import_json if spec.preview else cfg)
    if source.window is not None and not (args.date or args.since):
        win_start, win_end = source.window
        explicit = True
    else:
        win_start, win_end, explicit = resolve_window(args.date, args.since, progress_state)
    if win_start >= win_end:
        raise ValueError("统计起点必须早于终点")
    digest = collect(source, win_start, win_end, apply_lookback=not explicit, pending=pending,
                     snapshot=None if spec.preview else state.diff_snapshot)
    diagnostics.log.info("结果=%s 总数=%d 未完成=%d 跳过=%d 投稿=%d 耗时秒=%.1f",
                         digest.status, len(digest.users), len(digest.pending), len(digest.skipped),
                         len(digest.hits), time.time()-t_start)
    # 归档日：指定 --since 时按窗口起始日，避免跨零点补漏写到次日文件
    stamp_dt = (datetime.fromtimestamp(win_start, CST) if args.since
                else datetime.fromtimestamp(max(win_start, win_end - 1), CST))
    total = len(digest.users)
    print(f"{digest.status} · 成功 {total-len(digest.pending)}/{total} · 跳过 {len(digest.skipped)}", file=sys.stderr)
    if spec.notice:
        print(spec.notice, file=sys.stderr)
    for label, changes in (("新增", digest.added), ("移除", digest.removed)):
        for _, name in changes or []:
            print(label, name, file=sys.stderr)
    report = render(digest)

    if not args.no_save:
        os.makedirs(state.REPORT_DIR, exist_ok=True)
        path = os.path.join(state.REPORT_DIR, f"{stamp_dt:%Y-%m-%d}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(report)
        sys.stderr.write(f"已保存: {path}\n")

        pruned = state.prune_reports(max(1, args.keep))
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
            title = f"B站特别关注 {stamp_dt:%m-%d}"
            if digest.pending:
                title += f" · {digest.status}"
            ok, detail = send_serverchan(sendkey, title, report)
            diagnostics.log.info("推送成功=%s", ok)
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
        progress = {"pending": digest.pending}
        if not args.yesterday:
            progress["last_run"] = datetime.fromtimestamp(win_end, CST).isoformat(timespec="seconds")
        write_state(path_state, progress)
        save_snapshot(digest.users)
