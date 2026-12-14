# crawlkit

[![CI](https://github.com/fatedawn/crawlkit/actions/workflows/ci.yml/badge.svg)](https://github.com/fatedawn/crawlkit/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.12-blue)](https://github.com/fatedawn/crawlkit/blob/main/pyproject.toml)
[![License](https://img.shields.io/badge/license-MIT-green)](https://github.com/fatedawn/crawlkit/blob/main/LICENSE)

配置驱动的多站情报采集器。**一套代码，两条通道**：能匿名就绝不启浏览器，被反爬/登录墙拦下才借已登录的真实浏览器。

```bash
python -m crawlkit doctor                                  # 环境自检：现在能走哪条通道
python -m crawlkit run -s meta-discourse --days 7           # 匿名通道，零配置跑通
python -m crawlkit search -s linuxdo -q "免费额度" --save    # 登录态通道，命中直接进采集管道
python -m crawlkit search -q "discourse crawler" --provider github
```

---

## 为什么不是又一个爬虫脚本

写爬虫最烦的从来不是解析，是这三件事反复发生：

1. **同一个站，今天能匿名抓、明天上 Cloudflare 就 403**。脚本要么写死浏览器、要么写死 HTTP，中间没有过渡带。
2. **每加一个站就要改代码**。改着改着就变成一堆一次性脚本，谁也说不清哪个还能跑。
3. **抓回来的东西没法复用**。日志里滚过去就没了，想换个角度重看只能重抓。

crawlkit 的答案是三句话：站点差异全部下沉到 YAML；通道差异收敛到两个引擎 + 一个 `auto` 判据；所有结果落 SQLite，采集、提取、报告三段解耦，可以任意重跑。

---

## 双通道：这是整个项目的核心

| 通道 | 后端 | 代价 | 适用 |
|---|---|---|---|
| `anon` | `HttpEngine`（urllib） | 每条约 0.1s | 公开 API、Discourse 的 `/latest.json`、GitHub REST |
| `auth` | `BskEngine`（驱动已登录 Edge） | 每条约 1.2s | 过 Cloudflare、读登录后才可见的内容、需要真人会话的站 |
| `auto` | 先匿名探一次，失败才升 `auth` | 视结果 | **默认**。绝大多数场景都该用它 |

`auto` 的判据只有一次 8 秒的 GET（`probe_path`，默认 `/latest.json`）：返回 200 JSON 就走匿名，返回挑战页/403/超时就走登录态。判完即定，不会在同一个进程里反复试。

```bash
python -m crawlkit run -s linuxdo --mode anon    # 强制匿名（会被 CF 拦，用于验证判据）
python -m crawlkit run -s linuxdo --mode auth    # 强制登录态
python -m crawlkit run -s linuxdo --mode auto    # 默认
```

**登录态不存凭据。** `data/.bsk_session` 里只有一个 session id，真正的 cookie 始终在浏览器 profile 里，crawlkit 从不读取也从不落盘。

---

## 快速开始

```bash
git clone https://github.com/fatedawn/crawlkit.git && cd crawlkit
python -m venv .venv && . .venv/Scripts/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

> Python 3.12 的 venv 不再自带 setuptools，若 `pip install -e` 报 `Cannot import 'setuptools.build_meta'`，
> 先 `pip install setuptools` 再重试（或让 pip 走默认源，构建隔离会自动装）。

先确认环境：

```bash
python -m crawlkit doctor
```

输出会告诉你：Python / PyYAML 版本、`bsk` 是否在 PATH、浏览器扩展连了几个、每个站点匿名可达性。只有走 `auth` 通道才需要 `bsk` 与已登录的 Edge——匿名通道零依赖。

跑第一个匿名站：

```bash
python -m crawlkit run -s meta-discourse --days 7 --max-topics 20
```

报告落在 `reports/meta-discourse-YYYYmmdd-HHMM.md`。

---

## 命令

| 命令 | 作用 |
|---|---|
| `sites` | 列出所有 profile |
| `doctor` | 环境自检，不写库不改状态 |
| `fetch -s SITE` | 抓正文（列表已在库里时用） |
| `extract -s SITE` | 按规则重算实体，**不联网**，可反复跑 |
| `report -s SITE` | 渲染 Markdown 报告，**不联网** |
| `run -s SITE` | fetch → extract → enrich → report 一条龙 |
| `search -q Q` | 检索：discourse / github / web 三种 provider |
| `stats -s SITE` | 看库里的存量 |
| `export -s SITE -o X.json` | 整站导出 JSON，交接/备份用 |

通用参数：`--days` 时间窗、`--top-posts` 报告列多少帖、`--mode auto|auth|anon` 通道。

### search 的三种 provider

```bash
# Discourse：命中直接落库，接着就能 fetch
python -m crawlkit search -s linuxdo -q "兑换码" --save

# GitHub：匿名可用，10 次/分钟；有 token 就设 GITHUB_TOKEN
python -m crawlkit search -q "discourse crawler" --provider github --limit 20

# 网页：匿名走 DDG（常被 202），登录态走 Bing（真实浏览器导航 + 读 DOM）
python -m crawlkit search -q "cloudflare bypass python" --provider web --mode auth
```

`--save` 会把 discourse 命中的 topic 一并写进 `topics` 表，所以「搜关键词 → 抓正文 → 出报告」是一条连续动作：

```bash
python -m crawlkit search -s linuxdo -q "免费额度" --save
python -m crawlkit run -s linuxdo --days 30
```

---

## 站点配置

新增一个站 = 新增 `sites/<name>.yaml`，不改代码。

```yaml
name: linuxdo
base_url: https://linux.do
engine: auto                 # auto | auth | anon
probe_path: /latest.json     # auto 的判据端点
engine_opts:                 # 按目标引擎传参，拼错会直接报错而不是静默忽略
  scope: ldi
  cf_every: 12
  min_interval: 1.6

list_sources:                # 列表怎么来：latest / category / search
  - kind: latest
    cat: latest
    pages: 24
  - kind: search
    cat: search
    queries: ["免费额度", "兑换码"]

prefilter:                   # 正文抓取前的粗筛，省掉大半无效请求
  keywords: [key, 额度, 兑换, 公益]
  min_replies: 0

detail:                      # 正文怎么取
  url_tpl: /t/{id}.json
  posts: 10
  max_chars: 20000

extract:                     # 实体规则，全是正则
  base64_scan: true
  ignore: [github.com/sponsors]
  rules:
    - kind: key
      pattern: 'sk-[A-Za-z0-9_\-]{24,}'
    - kind: repo
      pattern: 'https?://github\.com/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+)'
      template: '{1}/{2}'
```

`engine_opts` 的键必须是目标引擎认识的名字（见 `engines.py` 的 `_BSK_OPTS` / `_HTTP_OPTS`），写错会在启动时报出来——这是故意的，静默忽略参数比报错难查得多。

---

## 输出

**数据库** `data/<site>.sqlite`，四张表：

- `topics` — 帖子/主题，主键 `(site, id)`
- `entities` — 提取出的 key / 仓库 / 域名，主键 `(site, kind, norm, topic_id)`
- `repo_meta` — 仓库档案（star、最近提交、语言），一个仓库一份
- `hits` — 检索结果，主键 `(site, provider, url)`

**报告** `reports/<site>-YYYYmmdd-HHMM.md`：key 清单（按 2 天窗口标注新旧）、高讨论榜、项目卡、公益站分类。

`extract` 和 `report` 都不联网，改规则后直接重跑即可，不用重新抓。

---

## 目录结构

```
crawlkit/
├── crawlkit/
│   ├── cli.py        子命令与参数
│   ├── config.py     profile 加载、路径（可用环境变量外置）
│   ├── engines.py    双通道引擎 + auto 判据
│   ├── collector.py  列表/正文采集、HTML→文本
│   ├── search.py     检索层：discourse / github / web
│   ├── store.py      SQLite 四张表
│   ├── extract.py    规则执行器
│   ├── enrich.py     GitHub 元数据（ungh → API → HTML 三级降级）
│   └── render.py     Markdown 报告
├── sites/            站点配置（加站只动这里）
├── tests/            纯函数/存储/规则单测，全部离线
└── docs/             架构、踩坑、交接
```

数据与报告目录可用环境变量重定向，适合把仓库当工具、把数据放别处：

```bash
export CRAWLKIT_SITES=/path/to/my-sites
export CRAWLKIT_DATA=/path/to/my-data
```

---

## 已知限制

- **Discourse 的 `/search.json` 不翻页**。`page` 参数无效，同一个查询的第 0 页和第 1 页完全相同。要更多结果就换关键词。
- **匿名 DDG 经常 202**。这不是 bug，是 DDG 的反爬。`--mode auth` 走 Bing 才稳定。
- **GitHub 匿名 10 次/分钟，按出口 IP 共享**。机房 IP 极易耗尽，设 `GITHUB_TOKEN` 或换出口。
- **共享 tab 是双刃剑**。`auth` 通道复用同一个浏览器 tab（省开窗开销），但任何一次导航都会让后续相对路径 fetch 打到别的域——引擎会自动检测并导航回站，代价是一次额外往返。
- **CF 挑战在后台 tab 会被节流**。`--no-focus` 下计时器变慢，挑战可能要 20 秒以上；已把轮询放宽到 16 轮。

---

## License

MIT。见 `LICENSE`。
