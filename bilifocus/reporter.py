def display_text(value):
    text = " ".join(value.splitlines())
    for char in "\\`*_[]<>~":
        text = text.replace(char, "\\" + char)
    return text


def render(digest):
    if not digest.hits:
        return "查询未完成，暂时无法确认更新。" if digest.pending else "统计区间内没有新投稿。"

    groups = {}
    for hit in digest.hits:
        groups.setdefault(hit["mid"], []).append(hit)

    lines = []
    for videos in groups.values():
        lines.append("### " + display_text(videos[0]["uname"]))
        for video in videos:
            lines.append(f"- {display_text(video['title'])}  \n  https://www.bilibili.com/video/{video['bvid']}")
    return "\n\n".join(lines)
