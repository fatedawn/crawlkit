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
| `daemon` | 常驻时序采集：按清单 interval 定时抓，排名轨迹落 SQLite |
| `trend -s CODE` | 看某源最近几轮的排名变动（daemon 的时序数据） |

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

### 非 Discourse 站：`kind: json` 与 `kind: dom`

上面那套 `latest / category / search` 只认 Discourse 的 `topic_list` JSON。其余站分两类走：

**`kind: json` —— 站点直接给结构化数据**（热榜、开放 API、内部接口）。一次 GET 出全量，每条约 0.1s，不起浏览器。

```yaml
engine: auto                    # 匿名拿不到就自动升登录态
list_sources:
  - kind: json
    cat: ranking
    url: https://api.bilibili.com/x/web-interface/ranking/v2?rid=0&type=all
    items: data.list            # 列表在哪；也可写多个候选 ["data.realtime", "data.band_list"]
    fields:
      title: title              # 路径
      up: owner.name            # 下钻
      views: stat.view
      bvid: bvid
      link: {path: bvid, template: "https://www.bilibili.com/video/{value}"}
```

字段值的三种写法：路径字符串、`{path, template}`（拼链接）、`{path, fallback}`（主字段缺失时取别的）。

**`kind: dom` —— 没有接口，只能从渲染后的页面抠**。声明行 selector 和字段 selector：

```yaml
list_sources:
  - kind: dom
    cat: trending
    url: /trending?since=daily
    row: "article.Box-row"          # 一行 = 一个元素
    wait: 2                          # 导航后先等多久
    timeout: 20                      # 等 row 命中的上限（轮询，命中即走）
    pages: 3                         # >1 时默认按 ?page=N 翻
    page_param: page                 # 或 page_tpl: "/list/{page}.html"
    fields:
      repo: {sel: "h2 a", attr: href, absolute: true}   # 取属性并补全绝对地址
      name: "h2 a"                                      # 简写：只写 selector 取文本
      desc: "p"
      stars: "a[href$='/stargazers']"
```

三种翻页方式，按站点选：

| `load` | 行为 | 适用 |
|---|---|---|
| 不写 + `pages>1` | 逐页导航到 `?page=N` | Discourse（虚拟滚动，滚到底不加载、也没有下一页按钮） |
| `next` | 点 `next:` 指定的按钮 | B站热门、GitHub 这类有真实分页按钮 |
| `scroll` | 滚到底等新内容，行数不增长即停 | YouTube、电商列表这类无限滚动 |

实测要点（2026-12-14，14 个站点横向测试）：

- **别指望自动识别块**。自动猜「重复兄弟节点」在 Amazon 猜出 `3行×873列` 的脚本垃圾，在 StackOverflow 猜出页脚，在 YouTube 猜出播放器控件。写死 selector 反而一次就对，字段完整度 80–100%。
- **固定 `sleep` 不可靠**。同一个 selector 首次访问要 6 秒才渲染，有缓存 4 秒就够，实测因此整源 0 行。所以 `wait` 只作起步等待，真正等的是 `timeout` 内的轮询。
- **id 取业务主键**（bvid / word / title），其次 URL 末尾数字，最后才用哈希。不能用列表位置当 id —— 榜单换序会让去重完全失效。

**登录态兜底的实际价值**：微博热搜接口匿名 403、知乎 401，配 `engine: auto` 后 crawlkit 会自动升到 bsk，在已登录 Edge 里页面内 fetch 同一个 URL，拿到 52 条。同一份 profile 两条通道都能执行，配置一行不改。

---

## 日常用法：一条命令

```bash
python -m crawlkit brief          # 抓所有源 + 生成每日简报 → reports/每日简报.md
python -m crawlkit digest         # 只重新排版简报，不抓数据
```

`brief` 按 `sources/registry.yaml` 逐个抓，单个源失败不影响其他源。产出的简报是一页能直接读的 Markdown：顶部「今天最值得看的 10 条」跨源混排，下面按来源分组列 Top N。

各源的数值字段名不统一（抖音 `hot`、B站 `views`、GitHub `stars`、L 站 `replies`），由 `crawlkit/digest.py` 的 `SOURCE_STYLE` 表统一，新增源在这里加一行即可。

```bash
python -m crawlkit brief --only douyin_hot,bilibili_ranking   # 只跑几个源
python -m crawlkit brief --per-source 15 --headline 20         # 简报列更多
```

---

## 共享源清单：一份声明，跑两种形态

`crawlkit brief` 回答「现在有什么」——抓一轮、落 topics 表、出 Markdown 报告。
`crawlkit daemon` 回答「这条从第 3 名掉到第 17 名」——按清单里每个源的间隔定时抓，把每轮快照和排名轨迹落 SQLite。两者读同一份 `sources/registry.yaml`，字段声明语法完全相同。

```bash
python -m crawlkit sources list                    # 看清单
python -m crawlkit sources sync                    # 生成 sites/*.yaml（brief/report 侧）
python -m crawlkit sources export -o ../nuwa-pod/registry.json   # （可选）导出给独立 nuwa 服务
python -m crawlkit sources export --fmt sql        # 生成 source 表 upsert 语句
python -m crawlkit daemon --once                   # 只跑一轮时序采集
python -m crawlkit daemon                          # 常驻：按各源 interval 调度
python -m crawlkit trend -s weibo_hot -n 5          # 看最近 5 轮排名变动
```

daemon 的时序库是独立的 `data/ranking.sqlite`（snapshot / item / item_rank 三张表），
跟 report 用的 `data/<site>.sqlite` 分开——语义不同，各存各的。匿名拿不到的登录源
（微博/知乎）在 daemon 里会失败并留痕，由 `brief` 走登录态浏览器兜底，互不干扰。

清单里的字段声明语法和 `kind: json` 完全一致，所以两个执行器的解析结果天然对齐 —— 同一份 `items`/`fields`，crawlkit 用它建 profile，daemon 用通用解析器跑时序。

```yaml
sources:
  - code: bilibili_ranking      # 两边的主键
    name: B站全站排行榜
    url: https://api.bilibili.com/x/web-interface/ranking/v2?rid=0&type=all
    kind: video                 # hotlist | video | article
    interval_s: 600             # nuwa 的调度间隔
    enabled: true
    referer: https://www.bilibili.com/
    items: data.list
    fields:
      title: title
      up: owner.name
      bvid: bvid
      link: {path: bvid, template: "https://www.bilibili.com/video/{value}"}
    key: bvid                   # 去重主键；榜单换序时靠它认人
```

**为什么共享的只有「源怎么声明」这一层**：两种存储语义根本不同。`topics` 是一帖一行、重复抓覆盖，回答「现在有什么」；`snapshot + item_rank` 是每轮一行、留排名轨迹，回答「这条从第 3 名掉到第 17 名」。强行并表要么丢时序、要么丢去重。共享声明层是唯一没有冲突的部分。

**登录源的处理**：清单里 `engine: auto` 的源（微博/知乎）匿名 GET 会 403/401。`brief` 走已登录浏览器页面内 fetch 兜底，`daemon` 只做匿名——它把这当成一次失败记录进快照，不去打扰你的浏览器会话。需要登录的站让 daemon 跑匿名部分，登录的部分交给 brief，两不干扰。

实测：同一份清单，匿名通道抓出抖音 50 条 / B站 100 条，登录态兜底抓出微博 52 条 / 知乎 30 条，daemon 抓到同样的匿名结果。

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
│   ├── cli.py            子命令与参数
│   ├── config.py         profile 加载、路径（可用环境变量外置）
│   ├── engines.py        双通道引擎 + auto 判据
│   ├── collector.py      列表/正文采集、HTML→文本
│   ├── jsonapi.py        kind: json 通用 JSON 通道（路径表达式取字段）
│   ├── generic.py        kind: dom 通用 DOM 通道（selector 翻页/滚动）
│   ├── sources.py        共享源清单（registry.yaml）加载/同步/导出
│   ├── daemon.py         常驻时序采集：按清单 interval 定时抓，落 SQLite
│   ├── registry_parser.py   通用 JSON 解析器（收编自 nuwa-pod，供 daemon 用）
│   ├── digest.py         每日简报：跨源 Top N + 头条混排
│   ├── search.py         检索层：discourse / github / web
│   ├── store.py          SQLite 表（topics / entities / repo_meta / hits）
│   ├── extract.py        规则执行器
│   ├── enrich.py         GitHub 元数据（ungh → API → HTML 三级降级）
│   └── render.py         Markdown 报告
├── sources/registry.yaml 共享源清单（唯一真相，brief + daemon 共用）
├── sites/               站点配置（加站只动这里）
├── tests/               纯函数/存储/规则单测，全部离线
└── docs/                架构、踩坑、交接
```

数据与报告目录可用环境变量重定向，适合把仓库当工具、把数据放别处：

```bash
export CRAWLKIT_SITES=/path/to/my-sites
export CRAWLKIT_DATA=/path/to/my-data
```

---

## Agent 直接调用（MCP）与换机部署

crawlkit 可包成 MCP 服务，任何 Agent 直接调 `crawlkit_*` 工具（brief/digest/trend/daemon/search/run/stats/sites/doctor/sources/export）。

```bash
pip install -e ".[mcp]"               # 装采集器 + MCP
powershell -ExecutionPolicy Bypass -File scripts/register-mcp.ps1   # 注册到 ~/.deva/mcp.json
```

换一台电脑拉下来直接用：见 `docs/DEPLOY.md`（clone → venv → 注册 MCP → 装 Skill）。
Skill 用法说明在项目里是 `docs/SKILL.md`。linux.do 的一手情报见 `docs/LINUXDO-INTEL.md`。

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
