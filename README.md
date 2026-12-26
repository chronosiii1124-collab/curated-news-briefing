# Muse AI 资讯简报

把过去 24 小时的 AI 动态整理成一份能追到原文的中文简报。你可以只扫一眼快讯，也可以把完整文字留着查，通勤时听几分钟精选。

**[下载 Muse-V5.10-MIT.zip](https://github.com/chronosiii1124-collab/curated-news-briefing/releases/download/v0.5.10-beta.3/Muse-V5.10-MIT.zip)** · [查看 Beta 3 发布说明](https://github.com/chronosiii1124-collab/curated-news-briefing/releases/tag/v0.5.10-beta.3) · [阅读 Skill](curated-news-briefing/SKILL.md) · [MIT 许可证](LICENSE)

这是为 Muse 编写的非官方 Skill。首次使用不需要建来源库、填偏好或开通订阅。

## 第一次试用

下载上面的 ZIP，作为附件发到支持读取压缩包和运行 Python 的 Muse 新对话，附上这句话。

> 请读取附件里的 curated-news-briefing/SKILL.md，确认版本为 0.5.10-beta.3。只用这份附件做一次今天的 AI 快讯，你来选，只看文字。不安装，不改偏好，不建订阅。无法读取附件或执行脚本时请说明。

如果平时想听语音，下一次可以直接说「今天的 AI 资讯，你来选，我想听 10 分钟」。Muse 会保留完整文字，另外挑选适合听的内容。语音需要当前环境支持合成。

## 怎么选

| 想要的结果 | 可以直接说 |
| --- | --- |
| 日常少查一些页面 | 今天的 AI 快讯，只要文字。 |
| 看重要变化和实际用法 | 最近 24 小时的 AI 资讯，你来选，多讲工程实践。 |
| 控制收听时间 | 听 8 分钟精选，重点讲开发工具。 |
| 只看特定主题 | 只查本周 AI 编程工具的官方价格变动，附上原文。 |

**要减少采集量，请说「快讯」或缩小主题。** 缩短语音只改变播出的内容。默认快讯最多逐条尝试 22 个常规候选，另查 2 个官方入口。完整模式对应 62 个候选和 11 个官方入口。还会做社区热度检查和必要的补查，这些数字不代表最终条数或总请求数。

## 为什么这条值得看

- **先看变化。** 把正式开放、价格变化、停服等实质更新和预告分开。热度低但影响大的变化也要查。
- **再看讨论。** 从 Hacker News 和 V2EX 看指定时段的社区反应。只有一个社区在讨论，就标明是哪个社区。热帖里的主张仍要查原文。
- **分清证据。** 官方公告、独立实测、作者自己的实践分开写。只有搜索摘要或聚合转载的线索不进入正文和语音。时间存疑的内容另列。
- **留下缺口。** 登录限制、限流、未读和仅有摘要会分开说明。条目按事件去重，附事实直链。

## 实测边界

一次 24 小时样本中，62 个入队候选全部尝试过，其中 42 个读到正文，8 个只读到摘要，12 个受限。同期检查了 11 个官方入口，11 个社区热帖均记录了处理结果。**12 个受限页面仍然是缺口。** 入队以外的线索没有全部逐条阅读。

以上是 V5.10 的一次联网采集及同批补查结果。Beta 3 使用这批数据离线复核。实际 Token 消耗未知，定时运行、语音和附件投递的稳定性仍需分别验证。

## 本地使用

需要 Python 3.10 或更高版本和系统时区数据。脚本只用 Python 标准库。Muse 负责搜索、读原文、选材和写稿。命令行采集脚本单独运行只会生成候选和核查清单。

解压发布包后，在包含 `curated-news-briefing/` 的目录中运行以下命令。需要本机已有 Muse CLI。

```sh
muse skills validate ./curated-news-briefing
muse skills list --source user
```

确认需要长期安装，且没有同名或旧版 `curated_news_briefing` 冲突后，再运行安装命令。

```sh
muse skills install ./curated-news-briefing --scope user
```

升级前请保留原包和个人配置。需要停用时，先用 `muse skills list --source user` 核对实际 ID，再用 `muse skills disable curated-news-briefing --scope user` 停用该版本。订阅任务需要单独管理。

## 检查与反馈

从本仓库源码目录运行下列离线检查。推荐的 ZIP 包含 Skill、运行脚本和 MIT 许可证，测试在仓库的 [tests](tests) 目录里。

```sh
python3 -B -m unittest discover -s tests
python3 -B curated-news-briefing/scripts/collect.py --list
```

采集会访问公开站点，运行目录可能包含检索结果、笔记和音频。请把它留在本地私有目录。如果发现漏报、错链或热度误判，欢迎[提交问题](https://github.com/chronosiii1124-collab/curated-news-briefing/issues/new)，附上版本、时区、时间范围、公开原文和预期结果即可。请勿上传完整对话、账号信息或原始运行目录。

## 许可证

本项目采用 [MIT 许可证](LICENSE)，允许使用、修改、分发和商用。复制全部或实质性部分时，请保留版权声明和许可声明。推荐下载包已内附 `LICENSE`。
