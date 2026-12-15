# Changelog

遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [1.4.1] — 2026-12-15

MCP 化与换机部署资产：crawlkit 现在可被任何 Agent 直接调用，也能整体搬到另一台电脑。

### Added

- **`mcp_server.py`**：MCP stdio 服务，包出 11 个 `crawlkit_*` 工具（brief/digest/trend/daemon/search/run/stats/sites/doctor/sources/export）。mcp 2.x（MCPServer）。路径自适应：`CRAWLKIT_ROOT` 或源码根，不写死本机路径。
- **`scripts/register-mcp.ps1` / `scripts/register-mcp.sh`**：一键把 crawlkit MCP 注册进 `~/.deva/mcp.json`（找 python、跳过已有、保留其它服务）。
- **`docs/DEPLOY.md`**：换机部署全流程（clone → venv → `pip install -e ".[mcp]"` → 注册 MCP → 装 Skill → 数据外置）。
- **`docs/SKILL.md`**：可移植版的用法说明（随时机 Agent 用；本机全局技能目录另有一份）。
- **`docs/LINUXDO-INTEL.md`**：linux.do 一手情报沉淀（公益站生态/识别方法/官方额度/开源项目），域名与识别法可长期维护，时效 key 不硬编码。

### Changed

- `pyproject.toml`：version → 1.4.0；`packages.find` 收全新模块（daemon/registry_parser/jsonapi/generic/digest/sources）；`[mcp]` / `[auth]` 可选依赖；Homepage 指向真实仓库。
- 本机 MCP 注册指向 `.venv-ruyijs`（保留 create_mcp 写入的原始正确配置）。

## [1.4.0] — 2026-12-15

合并 nuwa-pod 的常驻采集能力：一个包，两种形态。

### Added

- **`crawlkit daemon`**：常驻时序采集。按 `sources/registry.yaml` 里每个源的 `interval_s` 定时抓，每轮快照 + 排名轨迹落独立的 `data/ranking.sqlite`（`snapshot` / `item` / `item_rank` 三张表）。回答「这条从第 3 名掉到第 17 名」。
- **`crawlkit trend -s CODE -n N`**：展示某源最近 N 轮的排名变动。
- **`crawlkit/daemon.py`**：把原本 nuwa 用 PostgreSQL（psycopg2 + `crawl` schema + fcntl 锁）实现的常驻采集重写成 SQLite，去掉数据库/平台依赖，clone 即可跑。
- **`crawlkit/registry_parser.py`**：收编 nuwa-pod 的通用 JSON 解析器（API 不变），与 `jsonapi.py` 同一套路径语义、供 daemon 使用。
- **测试**：新增 `test_daemon.py`（5 项：解析字段、落库去重、排名轨迹、中文单位数值、清单缺失兜底），共 68 项离线单测。

### Changed

- 共享源清单章节改写：从「两个执行器（crawlkit + nuwa）」变成「一份声明、两种形态（brief 一次性报告 + daemon 常驻时序）」。
- `README` 命令表 / 目录结构同步 `daemon` 与 `registry_parser`。

## [1.3.0] — 2026-12-14

日常用法收敛成两条命令。

### Added

- **`crawlkit brief`**：一条命令跑完「抓所有源 → 生成每日简报」。按清单逐个抓，单源失败不影响其他源。
- **`crawlkit digest`**：只从库里生成简报，不抓数据（改排版时用，不浪费请求）。
- **`crawlkit/digest.py`**：跨源汇总层。按源分组给 Top N，顶部给「今天最值得看的 10 条」跨源混排。各源字段名不统一（抖音 `hot`、B站 `views`、GitHub `stars`、L 站 `replies`）由 `SOURCE_STYLE` 表统一。
- **测试**：新增 `test_digest.py`（5 项），共 63 项离线单测。

### Fixed

- **`sources sync` 生成的 `probe_path` 拼错**：原本写成完整 URL，与 `base_url` 叠加成 `https://weibo.comhttps://weibo.com/...`，导致 `engine: auto` 的探测判据失效、永远走匿名通道然后 403。改为取路径部分。



共享源清单落地：`sources/registry.yaml` 成为 crawlkit 与 nuwa-pod 的唯一真相。

### Added

- **`sources/registry.yaml`**：一份声明描述所有采集源（code / url / interval / items / fields / key），语法与 `kind: json` 一致。
- **`crawlkit sources` 子命令**：`list` 看清单，`sync` 生成 `sites/*.yaml`，`export` 导出给 nuwa（`--fmt json|sql`）。
- **`crawlkit/sources.py`**：清单加载与校验（重复 code、缺 url 直接报错）、转 profile、转 nuwa registry、生成带转义的 upsert SQL。
- **`nuwa-pod/registry_parser.py`**：通用解析器，替代原来每个源一个手写 parser（`p_douyin` / `p_weibo` / `p_toutiao` …）。路径语法与 crawlkit 完全一致，两边解析结果对齐。
- **`nuwa-pod/collector.py`**：`run_one` 先查清单，命中则走通用解析器，未命中回退手写 parser —— 渐进迁移，不用一次性重写。
- **测试**：新增 `test_sources.py`（7 项），共 58 项离线单测。

### 说明

共享的只有「源怎么声明」这一层。存储层不合并：crawlkit 的 `topics` 一帖一行回答「现在有什么」，nuwa 的 `snapshot + item_rank` 每轮一行回答「排名怎么变」。强行合并要么丢时序、要么丢去重。



两条通用通道落地，站点从「只能是 Discourse」扩到「任意站点」。判据来自 14 个站点的横向实测。

### Added

- **`kind: json` 通用接口通道**（`crawlkit/jsonapi.py`）：用路径表达式声明列表位置与字段，一次 GET 出全量，不起浏览器。支持 `data.list` 下钻、`[0]` 下标、多候选 `["a","b"]`、`{path, template}` 拼链接、`{path, fallback}` 兜底、中文单位数值解析（`1.5万` → `15000`）。
- **`kind: dom` 通用 DOM 通道**（`crawlkit/generic.py`）：没有 JSON 接口的站，声明行 selector + 字段 selector，从渲染后的 DOM 取。三种加载方式：`?page=N` 服务端翻页、`next` 点按钮、`scroll` 无限滚动。
- **新增站点**：`douyin-hot`（50 条）、`bilibili-ranking`（100 条）、`weibo-hot`（52 条，匿名 403 自动升登录态）、`github-trending`、`stackoverflow`、`bilibili-popular`、`linuxdo-dom`（150 条）。
- **`_wait_rows()` 轮询等待**：固定 `sleep` 会漏数据（同 selector 首访 6s、有缓存 4s），改成轮询到 selector 命中。
- **测试**：新增 `test_jsonapi.py`（10 项）、`test_generic.py`（9 项），共 51 项离线单测。

### Fixed

- **报告链接对非 Discourse 站拼错**：原来一律拼 `{base}/t/{id}`，DOM/JSON 站会得到打不开的假链接。改为优先用抓到的真实 URL（存在 `slug` 列）。
- **`ignore` 域名列表误伤实体**：按前缀匹配，写 `github.com` 会把 `https://github.com/owner/repo` 整条滤掉，repo 抽取永远 0 命中。
- **JSON 行 id 随位置漂移**：无业务主键时把列表下标掺进哈希，榜单换序后去重完全失效。改为业务主键 → URL → 位置三级降级。



第一个可交付版本。核心是把「登录态 / 非登录态」从两套脚本收敛成一套引擎。

### Added

- **双通道引擎**：`HttpEngine`（匿名，urllib）、`BskEngine`（登录态，驱动已登录 Edge）、`AutoEngine`（先探后升）。通过 `--mode auto|auth|anon` 或 profile 的 `engine` 字段选择。
- **`probe_anon()` 判据**：状态码 / Content-Type / 挑战页特征 / 传输异常四重判断，用于 `auto` 的首次路由。
- **检索层 `search.py`**：三类 provider —— `discourse`（`/search.json`）、`github`（公开 REST，可带 token 提额）、`web`（匿名 DDG / 登录态 Bing）。
- **CLI**：新增 `search`、`doctor`、`export` 三个子命令；`fetch` / `run` 支持 `--mode`。
- **`hits` 表**：检索结果独立存储，主键 `(site, provider, url)`，同一 URL 被不同关键词命中时覆盖更新。
- **`HttpEngine.fetch_many()`**：接口与登录态引擎对齐，避免 `engine: http` 的站点触发 `AttributeError`。
- **`BskEngine.goto()` / `html()` / `evaluate()`**：导航 + 读 DOM 能力，供网页检索的登录态通道使用。
- **`_on_origin()` / `_goto_origin()`**：共享 tab 被导航走后自动回站，修掉「整齐的 404」。
- **项目化**：`pyproject.toml`、`LICENSE`（MIT）、`.gitignore`、GitHub Actions CI、`tests/`（32 项离线单测）、`sites/meta-discourse.yaml`（匿名示例站）。
- **文档**：`README.md`、`docs/ARCHITECTURE.md`、`docs/PITFALLS.md`（18 条）、`docs/HANDOVER.md`。

### Changed

- `extract.py` 的 `ignore` 判定改为**归一化后比较**（剥 scheme、剥 `www.`、去尾斜杠），并对「原始匹配」与「模板产出」各判一次。此前 `ignore: [github.com/sponsors]` 对 `https://github.com/sponsors/x` 完全不生效。
- `BskEngine.evaluate()` 默认重试 4 → 6 次，退避 1.5s + 0.8s/次。
- `BskEngine.refresh()` 挑战页轮询 8 → 16 轮（21 秒）。后台 tab 的计时器节流会让 CF 挑战远超 10 秒。
- `store.py` 的时间戳统一到模块内 `_now()`，消除对未定义 `now_iso` 的引用。

### Fixed

- `HttpEngine` 缺 `ensure()` 导致 `search --mode anon` 抛 `AttributeError`。
- 检索通道分派按 `mode` 三分支（此前只判 `auth` / 非 `auth`，`auto` 落入错误分支）。
- Bing 结果链接未解 `&amp;` 转义，导致解出来的仍是 `ck/a` 跳转壳。
