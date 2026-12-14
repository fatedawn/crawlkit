# 交接文档

> 交接对象：接手这个仓库的人。目标是你读完这一份就能跑起来、改得动、知道哪里还没做完。
> 日期：2026-12-10

---

## 一、这是什么

`crawlkit` 是一个**配置驱动的多站情报采集器**。核心能力是同一套代码支持两条通道：

- **非登录态（anon）**：纯 HTTP，零依赖，0.1 秒/条。
- **登录态（auth）**：驱动你已登录的真实 Edge，过 Cloudflare、读登录后才可见的内容。
- **auto**：先匿名探一次，拦下来了才升登录态。**默认用这个。**

典型用法是从技术论坛（Discourse 系）批量捞「免费额度 / key / 开源项目」，出带出处的 Markdown 报告；也能当通用检索器用（Discourse / GitHub / 网页）。

代码总量约 2500 行 Python，零第三方依赖（除 PyYAML），单文件最大 521 行。

---

## 二、五分钟跑起来

```bash
git clone https://github.com/fatedawn/crawlkit.git
cd crawlkit
python -m venv .venv && . .venv/Scripts/activate      # Windows
pip install -e ".[dev]"

python -m crawlkit doctor          # ① 先看环境：能走哪条通道
python -m crawlkit sites           # ② 看有哪些站点配置
python -m crawlkit run -s meta-discourse --days 7 --max-topics 20   # ③ 匿名通道，不需要浏览器
```

第 ③ 步产出 `reports/meta-discourse-<时间戳>.md`。

要走登录态，前置三件事（`doctor` 会替你查）：

1. `bsk --version` 能跑（0.6.x）
2. `bsk browsers --json` 里至少一个 Edge，且 `extension_version` 非空
3. 那个 Edge 里**已经登录**了目标站

然后：

```bash
python -m crawlkit search -s linuxdo -q "免费额度" --save --mode auth
```

---

## 三、代码地图

| 文件 | 行数 | 职责 | 改它之前要知道 |
|---|---|---|---|
| `cli.py` | 320 | 子命令、参数、`doctor`/`export` | `_adhoc_profile()` 是「没有 site 也能检索」的关键 |
| `engines.py` | 521 | 双通道引擎、`probe_anon` 判据 | observation 一次性、必须每次 sync；别加缓存 |
| `search.py` | 352 | discourse / github / web 三类 provider | web 的 auth 必须「导航 + 读 DOM」，不能页面内 fetch |
| `collector.py` | 306 | 列表源、正文、HTML→文本 | `html_to_text` 必须先保链接再剥标签 |
| `store.py` | 257 | SQLite 四表 | 主键即去重策略；`COALESCE` 保护空值不覆盖 |
| `render.py` | 448 | Markdown 报告 | 纯函数，不联网，可随意重跑 |
| `enrich.py` | 191 | GitHub 元数据三级降级 | ungh → API → HTML，逐级退 |
| `extract.py` | 132 | 正则规则执行器 | ignore 比较前要归一化 |
| `config.py` | 54 | profile 加载、路径外置 | 支持 `CRAWLKIT_SITES` / `CRAWLKIT_DATA` |
| `sites/*.yaml` | — | 站点配置 | **加站只动这里** |
| `tests/` | 282 | 32 个离线单测 | 不联网、不启浏览器，CI 可跑 |

数据流：`YAML → collector → topics → extract → entities → render → reports`。采集与提取之间只有 `topics` 表这一条缝，所以**改规则不用重抓**。

---

## 四、已验证 / 未验证

诚实说明，别把没跑过的当跑过了。

**已实测通过（2026-12-10）**

- `doctor`：正确识别 PyYAML 6.0.4、bsk 0.6.0、2 个 Edge 实例、linux.do 匿名 403。
- GitHub 检索（anon）：`search -q "discourse crawler" --provider github` 返回 3 条，带 star/语言/最近提交。
- 网页检索（auth）：`--provider web --mode auth` 走 Bing 返回 3 条，`ck/a` 壳已正确解码成真实 URL。
- Discourse 检索（auth）：`search -s linuxdo -q "免费额度"` 返回真实帖子（含 2026-12-08 的新帖）。
- 网页检索（anon）：被 DDG 202 拦，**报错信息明确**并提示升 auth——这是预期行为，不是缺陷。
- 离线链路：`extract -s linuxdo` + `stats` 正常，现有库 200+ 帖、实体分类齐全。
- 单测：32 项全绿。

**未验证 / 有保留**

- `auto` 在 linux.do 上的完整升级链路：本次是通过 `--mode auth` 直接验证的；`auto` 的判据逻辑有单测覆盖，但没在真实 CF 站上跑通整条「匿名 403 → 升 auth → 抓取」。
- 大样本抓取（>500 帖）未重跑；`cf_every=12` 的节奏参数来自历史经验，未在本轮重新标定。
- `enrich` 的 HTML 兜底分支未单独验证（star 抓不到是已知限制）。
- Windows 之外未测。

---

## 五、产物在哪

```
crawlkit/
├── data/                       # gitignore，运行时生成
│   ├── <site>.sqlite           # 四张表
│   └── .bsk_session            # 只有 session id，没有凭据
├── reports/                    # gitignore，Markdown 报告
└── sites/<site>.yaml
```

导出整站数据（交接/备份）：

```bash
python -m crawlkit export -s linuxdo -o linuxdo-export.json
```

---

## 六、已知债务（按优先级）

1. **`auto` 缺真实站回归**。补一个 `test_auto_fallback_live.py`（标 `@pytest.mark.live`，CI 默认跳过），在 linux.do 上跑通整链。
2. **`probe_path` 与 `list_sources` 有重复信息**。现在探针端点和列表源各自写，容易不一致；可让 `probe_path` 缺省时取第一个 `list_sources` 的端点。
3. **`render.py` 448 行偏大**。报告里的「公益站分类」「项目卡」等可以拆成独立 formatter。
4. **没有增量抓取水位**。每次 `run` 都从 `--days` 重新扫；可加 `last_fetched_at` 做增量。
5. **`fetch_many` 的 `inner` 并发数写死 4**。应提到 profile 里可配。
6. **web 检索只解析首页 10 条**，没有翻页。

---

## 七、改代码时的四条纪律

1. **加站不改代码**。如果发现要改 `.py` 才能支持一个新站，那是 YAML schema 不够——先扩 schema。
2. **`engine_opts` 拼错必须报错**。别为了「容错」把未知键吞掉，那会让参数失效变得不可见。
3. **不缓存 observation**。任何「为了快一点」的缓存都会换来随机 `frame changed`。
4. **`extract` / `report` 保持不联网**。这是能反复迭代的前提。

---

## 八、排查顺序（出问题时照这个来）

1. `python -m crawlkit doctor` —— 环境层。
2. `rm data/.bsk_session` —— 脏会话，能解决一半「昨天还好今天全 403」。
3. `--mode anon` 强制匿名 —— 判断到底是站点拦了还是引擎坏了。
4. 看 `[cf]` 前缀的日志 —— 状态码和 body 前 120 字符都在里面。
5. 仍不行再读 `docs/PITFALLS.md`，18 条症状对号入座。
