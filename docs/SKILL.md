---
name: crawlkit
description: 多站情报采集（crawlkit）。Agent 要抓热榜、出每日简报、查排名变动、搜关键词、跑常驻时序采集时用；对应 MCP 服务已注册为 crawlkit_ 前缀工具。也适用于让你在命令行直接调 python -m crawlkit。
---

# crawlkit —— 多站情报采集工具

## 它是什么

配置驱动的多站采集器。抓热榜 / 出每日简报 / 查排名变动 / 搜关键词 / 常驻时序，
数据落 SQLite，报告是 Markdown。

## 优先用 MCP（最省 token）

MCP 服务「crawlkit」已全局注册（stdio）。Agent 直接调 `crawlkit_*` 工具即可，
不用记命令行、不用起进程。工具清单：

| 工具 | 干的事 | 何时用 |
|---|---|---|
| `crawlkit_brief` | 抓所有源 + 生成每日简报 | 用户要「今天的简报」「各热榜汇总」 |
| `crawlkit_digest` | 只用库存重新排版简报，不联网 | 只想换排版、不想再抓 |
| `crawlkit_trend` | 某源最近 N 轮排名变动 | 「X 怎么突然上榜/掉榜」 |
| `crawlkit_daemon` | 常驻时序采集（默认 once 单轮） | 要长期盯着榜单爬轨迹 |
| `crawlkit_search` | 检索 discourse / github / web 三种 | 搜关键词找内容 |
| `crawlkit_run` | 对指定站点「抓正文 → 抽实体 → 出报告」一条龙 | 要某个站的完整内容报告 |
| `crawlkit_stats` | 看某站点库里的存量 | 确认抓了多少、有没有数据 |
| `crawlkit_sites` | 列出所有站点 profile 与通道 | 不知道有哪些站时先查这个 |
| `crawlkit_doctor` | 环境自检（不通网、不改库） | 排查为什么抓不到 / 环境问题 |
| `crawlkit_sources` | 共享源清单 list / sync | 查看/同步采集源配置 |
| `crawlkit_export` | 整站导出 JSON | 备份 / 交接 |

## 关键语义（省 token 的操作纪律）

- **一条命令出结果**：`brief` 一条抓完所有源并出简报，不要拆成逐站跑。
- **登录态兜底**：微博/知乎匿名 403/401，靠 `engine: auto` 升到已登录浏览器。
  本机没登录态时这些源会失败并报告——如实告诉用户「该源需要登录态」。
- **daemon 默认 once**：除非用户明确要「后台一直跑」，否则不传 `once=false`（会阻塞）。
- **不在调用前过度调研**：crawlkit 输出已是可直接读的 Markdown/文本，直接引用即可。

## 备选：命令行

MCP 不可用时用项目 venv 的 python 调：

```bash
<repo>/.venv/Scripts/python.exe -m crawlkit brief
<repo>/.venv/Scripts/python.exe -m crawlkit trend -s bilibili_ranking -n 5
```

crawlkit 靠源码目录跑（非 pip 全局），命令行需要在项目根执行或设 `CRAWLKIT_ROOT`。
`CRAWLKIT_SITES` / `CRAWLKIT_DATA` 可把数据外置到别处。

## 数据落点（默认在项目内）

- 报告：`<repo>/reports/`
- 每日简报：`<repo>/reports/每日简报.md`
- 时序库：`<repo>/data/ranking.sqlite`
- 站点数据：`<repo>/data/<site>.sqlite`

## linux.do 专项（已内置）

L 站是这个项目里调试最深的站：
- `sites/linuxdo.yaml`——主力通道（CF 节奏、key/cdk/公益站/域名规则、base64 扫描、关键词搜索兜底）
- `sites/linuxdo-dom.yaml`——DOM 兜底（JSON 被限时用）
- 走 bsk 需本机 Edge 已登录 linux.do。抓取后用 `crawlkit_run -s linuxdo` 或直接抓 `linuxdo-intel`
  技能描述的流程。相关一手情报会归档到本机笔记。

## 实测口径

- 单测 68 项离线全绿；真实抓取验证过 B站 100 / 抖音 50 / 微博 52 / 知乎 30。
- 登录源（微博/知乎）拿不到时如实说明，别当成抓取失败的整体。
