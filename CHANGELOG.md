# Changelog

遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## [1.0.0] — 2026-12-10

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
