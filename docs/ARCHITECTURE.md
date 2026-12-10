# 架构

## 一句话

站点差异下沉到 YAML，通道差异收敛到引擎，数据全部落 SQLite，采集/提取/报告三段解耦。

## 数据流

```
sites/*.yaml
     │
     ├─ list_sources ──> collector.collect() ──> topics 表
     │                        │  prefilter 粗筛
     │                        └─ detail 正文
     │
     ├─ extract.rules ──> extract.extract_all() ──> entities 表
     │                                              │
     │                        enrich.enrich_repos() ─┴─> repo_meta 表
     │
     └─ report ──────────> render.render() ──> reports/*.md

search（旁路）
     ├─ discourse ──> /search.json ──> hits 表 + topics 表（--save）
     ├─ github    ──> api.github.com/search ──> hits 表
     └─ web       ──> DDG(anon) / Bing(auth) ──> hits 表
```

关键点：**采集只写 `topics`，提取只读 `topics` 写 `entities`**。所以改一次规则不需要重新抓，重跑 `extract` 即可。这条分界线是整个项目能反复迭代的原因。

## 双通道引擎

`engines.py` 三个类：

- `HttpEngine` — urllib，带最小间隔与重试。`fetch_json(path)` / `fetch_many(paths)`。
- `BskEngine` — 把 `bsk` CLI 当成浏览器 RPC，在真实 Edge 的页面里执行 `fetch`，cookie/指纹/CF clearance 全都是浏览器自己的。
- `AutoEngine` — 只在 `ensure()` 时做一次判断：`probe_anon()` 通了就长期委托给 `HttpEngine`，否则委托给 `BskEngine`。判断结果缓存在实例上，一次进程只探一次。

三者接口一致：`ensure() / fetch_json() / fetch_many() / refresh()`。登录态额外有 `goto() / html() / evaluate()`。`collector.py` 只依赖 `fetch_many`，因此对通道无感。

`probe_anon()` 的判据（四个都算「不能匿名」）：

1. HTTP 状态非 200
2. Content-Type 不是 JSON
3. body 里出现 `Just a moment` / `cf-challenge` / `Enable JavaScript`
4. 超时或传输层异常

判据刻意保守：**误判成 auth 只是慢一点，误判成 anon 会拿到一屏挑战页 HTML 然后解析出零条结果**——后者难查得多。

## BskEngine 的三个硬约束

1. **`navigate` / `evaluate` 都必须带 `cooperate sync` 出来的 `context_id` + `observation_id`**，否则 `permission_denied` / `observation_required`。
2. **observation 一次性**。页面 frame 一变就失效，所以不能缓存，每次动作前重 sync。
3. **同一个 tab 上并发没有意义**。bsk 是排他的，所以并发能力做在**页面内**：`fetch_many()` 把 N 个 URL 塞进一个 `Promise.all` 里，一次 evaluate 全取回来。这是唯一能把 17 秒/条压到 1.2 秒/条的办法。

## 检索层

`search.py` 三类 provider，与「通道」正交：

| provider | anon | auth |
|---|---|---|
| discourse | 公开站 `/search.json` | 过 CF / 读登录可见 |
| github | 公开 REST（10 次/分） | 同接口 + token 提额 |
| web | DDG html 端点 | 导航到 Bing 读 DOM |

`RunSearch` 返回统一结构 `{provider, query, count, elapsed_ms, mode, hits[], topics[]}`，`--save` 时 hits 进 `hits` 表、discourse 的 topics 进 `topics` 表。

**为什么 web 的 auth 是「导航」而不是「页面内 fetch」**：同源策略。在 A 站页面里 fetch B 站一定 CORS 失败，换哪个搜索引擎都一样。只有导航过去读自己的 DOM 才拿得到。

## 提取层

`extract.py` 只做三件事：编译规则、扫正文、写 entities。

- 图片先剔除：`html_to_text` 会把 `<img>` 变成 `[img:URL]`，不剔会把图床域名当实体统计。
- base64 二次扫描是可选开关：只对「解码后仍是可打印 UTF-8」的候选套用同一批规则。
- `ignore` 对「原始匹配」和「模板产出」各判一次，并且比较前剥掉 scheme 与 `www.`——否则 `github.com/sponsors` 这种条目对 `https://github.com/sponsors/x` 完全不生效。

## 存储层

四张表，主键的设计就是去重策略：

- `topics (site, id)` — 列表元数据和正文可以分两次 upsert，`COALESCE` 保证后写的空字段不覆盖先写的有值字段。
- `entities (site, kind, norm, topic_id)` — 同一帖里同一实体只留一条。
- `repo_meta (site, repo)` — 一个仓库一份档案，跟「被多少帖提到」解耦。
- `hits (site, provider, url)` — 检索结果；同一 URL 被不同关键词命中时覆盖更新而非重复插入。

`export()` 一次导出四表，交接和备份用这个。
