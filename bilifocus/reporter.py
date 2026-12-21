from datetime import datetime

from .state import CST


def fmt_time(ts):
    return datetime.fromtimestamp(int(ts), CST).strftime("%m-%d %H:%M")


def render(digest, win_start, win_end, report_day=None, local=False):
    users, hits = digest.users, digest.hits
    failures = [(u, reason) for u, reason in digest.failures if u["mid"] not in digest.skipped]
    added, removed = digest.added, digest.removed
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
    total = len(users)
    success = total - len(digest.pending)
    rate = f"{success/total:.1%}" if total else "无"
    lines.append(f"**{digest.status}** · 成功 {success}/{total}（{rate}） · "
                 f"失败 {len(digest.pending)-len(digest.skipped)} · 跳过 {len(digest.skipped)}")
    if digest.skipped:
        lines.append("> 连续 3 位 UP 主访问受限，已停止后续查询。")
    if local:
        lines.append("> 本地导入，仅统计文件声明的覆盖范围。")
        lines.append("")
    lines.append(f"特别关注共 {total} 位，本次汇总 **{len(hits)} 条投稿**。" if local else
        f"**{digest.name or '你'}** 的特别关注共 {total} 位，本次汇总 **{len(hits)} 条投稿**。")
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
            grouped.setdefault(h["mid"], []).append(h)
        for items in grouped.values():
            name = items[0]["uname"]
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
    elif digest.pending:
        lines.append("未取得可展示的投稿，无法确认全部更新。")
    elif total:
        lines.append("统计区间内没有新投稿。")

    if failures:
        lines.append("---")
        lines.append(f"_未成功抓取（{len(failures)}）：_" +
                     "、".join(f"{u['uname']}（{r}）" for u, r in failures[:8]))
        lines.append("")

    return "\n".join(lines)
