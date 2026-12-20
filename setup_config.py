"""在本机填写日报配置，不向终端输出账号或凭据。"""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


CONFIG = Path(__file__).resolve().with_name("bili_config.json")


def save_config(path, uid, session, sendkey):
    original = path.read_bytes() if path.exists() else None
    cfg = json.loads(original) if original is not None else {}
    if not isinstance(cfg, dict):
        raise ValueError("已有配置格式异常，请先检查原文件。")
    for name, value in (("uid", uid), ("sessdata", session), ("serverchan_sendkey", sendkey)):
        if value.strip():
            cfg[name] = value.strip()
    number = str(cfg.get("uid", ""))
    if not number.isascii() or not number.isdecimal() or not int(number):
        raise ValueError("请填写个人空间地址中的数字 UID。")
    token = cfg.get("sessdata")
    if not isinstance(token, str) or not token.strip():
        raise ValueError("请填写 SESSDATA。")
    if ";" in token or token.upper().startswith("SESSDATA=") or any(c.isspace() for c in token):
        raise ValueError("请只粘贴 SESSDATA 的值，不要粘贴整行 Cookie。")
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf8", delete=False) as f:
            temp = Path(f.name)
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(temp, path)
    finally:
        if temp and temp.exists():
            temp.unlink()


def main():
    import tkinter as tk
    from tkinter import ttk, messagebox

    root = tk.Tk()
    root.title("Bili Focus · 本机配置")
    pane = ttk.Frame(root, padding=24)
    pane.pack(fill="both", expand=True)
    ttk.Label(pane, text="设置你的 B 站日报", font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w")
    note = "已有配置不会显示。留空保留原值，填写后替换对应项。" if CONFIG.exists() else "只需填写前两项，微信推送可稍后设置。"
    ttk.Label(pane, text=note).pack(anchor="w", pady=(6, 0))
    fields = []
    for title, hint in [
        ("个人 UID", "打开自己的 B 站个人空间，复制网址中 space.bilibili.com/ 后面的数字。"),
        ("登录凭据 SESSDATA", "在浏览器开发者工具的 Cookies 中找到 SESSDATA，只复制值。"),
        ("微信推送 SendKey（可选）", "仅在需要通过 Server酱接收日报时填写。"),
    ]:
        ttk.Label(pane, text=title).pack(anchor="w", pady=(16, 3))
        entry = ttk.Entry(pane, width=54, show="*" if fields else "")
        entry.pack(fill="x")
        fields.append(entry)
        ttk.Label(pane, text=hint, wraplength=460).pack(anchor="w", pady=(4, 0))
    ttk.Label(pane, text="配置以明文保存在本机。不要向 Agent 发送凭据或截图。").pack(anchor="w", pady=16)

    def submit():
        try:
            save_config(CONFIG, *(entry.get() for entry in fields))
        except (OSError, json.JSONDecodeError, UnicodeError):
            messagebox.showerror("保存失败", "请检查配置文件格式和目录权限。", parent=root)
            return
        except ValueError as exc:
            messagebox.showwarning("请检查输入", str(exc), parent=root)
            return
        root.destroy()

    ttk.Button(pane, text="保存到本机", command=submit).pack(fill="x")
    fields[0].focus_set()
    root.mainloop()


if __name__ == "__main__":
    main()
