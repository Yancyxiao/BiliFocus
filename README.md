![Bili Focus · B 站特别关注日报，右侧为虚构投稿示意](assets/bili-focus.png)

<p align="center">
  <a href="https://github.com/Yancyxiao/BiliFocus/stargazers"><img alt="GitHub Stars" src="https://img.shields.io/github/stars/Yancyxiao/BiliFocus?style=flat-square&amp;label=GitHub%20Stars&amp;color=f5b942"></a>
  <a href="https://github.com/Yancyxiao/BiliFocus/forks"><img alt="GitHub Forks" src="https://img.shields.io/github/forks/Yancyxiao/BiliFocus?style=flat-square&amp;label=GitHub%20Forks&amp;color=538ac4"></a>
  <a href="https://github.com/Yancyxiao/BiliFocus/commits/main/"><img alt="GitHub 最近提交" src="https://img.shields.io/github/last-commit/Yancyxiao/BiliFocus?style=flat-square&amp;label=GitHub%20last%20commit&amp;color=16857b"></a>
  <img alt="推荐 Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&amp;logo=python&amp;logoColor=white">
</p>

<p align="center"><strong>零第三方依赖　·　Markdown 日报　·　微信推送可选</strong></p>

[能做什么](#能做什么)　·　[让 Agent 带你上手](#让-agent-带你上手)　·　[日报预览](#日报预览)　·　[使用手册](GUIDE.md)　·　[更新日志](CHANGELOG.md)

## Bili Focus

**把 B 站「特别关注」里的视频更新，整理成一份能直接点开观看的日报。**

比如你关注了几百位 UP 主，只想追其中 20 位。把他们加入 B 站「特别关注」，设置每天早上 8 点推送，就能在微信里看完昨天的更新清单。通勤只有十分钟？先挑一条短视频，其他的晚上再看。

## 能做什么

| 你想知道 | Bili Focus 会怎样处理 |
| --- | --- |
| **我特别关注的人，谁更新了？** | 每次读取当前分组，只列出有投稿的 UP 主，同一人的多条视频放在一起，最新的排在前面。 |
| **视频值得现在点开吗？** | 正文只列 UP 主名称、视频标题和原视频链接，点击链接即可观看。 |
| **我刚换了一批关注，名单同步了吗？** | 只需在 B 站增删特别关注。首次保存名单作为基准，后续运行时终端会提示新增和移除的名字，无需再维护一份 UID 列表。 |
| **上次查看之后，又发了什么？** | 直接运行脚本，按上次记录的截止时间接着查。滑动模式还会为新加入的 UP 主从本次起点向前多查 24 小时。 |
| **错过了某天的日报，能补看吗？** | 可以指定某个日期，或从某个时刻一直查到现在。手动查询不改变日常任务进度，适合补看周末或出差期间的更新。 |
| **没看到某位 UP 主，是没更新还是查询失败？** | 微信标题会提示数据不完整或采集失败。网络故障会重试，遇到 412 则停止本轮对该账号的查询。连续受限时暂停三分钟，尝试恢复一次。下次优先查上轮跳过的账号，再补查失败的账号。 |

只统计当前特别关注名单中可见的视频投稿。不含直播提醒、文字动态或 AI 总结。

## 让 Agent 带你上手

任选一款能在本机读写文件、运行命令的 AI 助手（如 WorkBuddy、Codex、Claude Code 等），把下面这段话发给它。

```text
请帮我安装 Bili Focus，并按照仓库里的 AGENT_SETUP.md 一次带我做一步，直到看到第一份日报。
https://github.com/Yancyxiao/BiliFocus.git
请打开本地填写窗口，告诉我每项去哪找。不要在聊天里索要或显示任何凭据。
```

准备好已登录 B 站的浏览器即可。Agent 会引导你在本机填写两项信息，**不用改配置文件，也不用自己敲命令**。微信推送可跳过。

已有获授权的订阅数据时，可以[让定时任务先读取本地聚合文件](GUIDE.md#定时任务使用本地聚合文件)，只对未覆盖的账号查询投稿。

## 日报预览

无需登录即可[用示例文件预览日报](GUIDE.md#本地聚合预览)。下方使用虚构数据，视频地址为占位符。

> **代码茶馆**
>
> - 定时任务的统计边界<br>
>   `https://www.bilibili.com/video/BV_EXAMPLE_1`
>
> **城市观察笔记**
>
> - 清晨六点的菜市场<br>
>   `https://www.bilibili.com/video/BV_EXAMPLE_2`

---

**Vibe Coding 作品** · 安装后可独立运行，无需 Agent 或模型密钥。

[常用命令](GUIDE.md#常用命令) · [工作原理](GUIDE.md#工作原理) · [文件与隐私](GUIDE.md#文件与隐私) · [故障排查](GUIDE.md#故障排查)

## ⭐ 支持这个项目

如果 BiliFocus 帮你少刷了一会儿首页，又没错过喜欢的 UP 主，欢迎点击右上角的 **Star**。每一颗星都是我持续维护项目的动力。

*If you find BiliFocus useful, please consider giving it a star!*

- 🍴 **Fork** 项目，定制自己的订阅助手。
- 🐛 [反馈问题](https://github.com/Yancyxiao/BiliFocus/issues) 时，请先隐去 Cookie、SendKey 和个人信息。
- 💡 [分享建议](https://github.com/Yancyxiao/BiliFocus/issues)，告诉我你希望在日报里看到什么。

**让信息等待你，而不是让你追逐信息。**
