# crawlkit 部署到另一台电脑（MCP + Skill + CLI 全流程）

目标：把这台机器上跑的 crawlkit（含 MCP 服务、Skill、每日简报、时序采集）完整搬到
另一台电脑。clone 一份、建 venv、注册 MCP，Agent 就能在那边直接调 `crawlkit_*` 工具。

---

## 0. 前提

- Python 3.10+（`python --version` 确认）
- 如果要用「登录态」通道（微博/知乎/linux.do），需要那台机器上有：
  - `bsk` CLI（browser-skill，驱动 Edge）
  - BrowserSkill 扩展，并且 Edge 里已登录对应站点
  纯匿名采集（抖音/B站/GitHub/StackOverflow 等）不需要这些。

## 1. clone + 装依赖

```bash
git clone https://github.com/fatedawn/crawlkit.git
cd crawlkit
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate
pip install -e ".[mcp]"     # PyYAML + mcp（MCP 服务要用的）
```

> `pip install -e .`（不带 `[mcp]`）只装采集器本体；`[mcp]` 额外装 MCP 库。
> 只跑命令行采集可以不装 mcp。

## 2. 验证 CLI

```bash
crawlkit doctor         # 环境自检：bsk / 扩展 / 各站匿名可达性
crawlkit sites          # 列出站点
crawlkit brief --only bilibili_ranking   # 试抓一个匿名源
```

`doctor` 输出会告诉你哪条通道可用。

## 3. 注册 MCP 服务（关键一步）

MCP 是全局能力（`~/.deva/mcp.json`），换机器后必须重新注册一次，让新机器的
`crawlkit_*` 工具可用。提供了脚本，自动填绝对路径：

```bash
# Windows (PowerShell):
powershell -ExecutionPolicy Bypass -File scripts\register-mcp.ps1

# macOS / Linux:
bash scripts/register-mcp.sh
```

脚本做的事：向 `~/.deva/mcp.json` 里的 `mcpServers` 写入一条 `crawlkit`，
`command` 指向 npm/npx 不需要——直接是 `python.exe`，`args` 指向刚才 clone 的
`mcp_server.py`。写之前会打印将要写的内容，确认后才会落盘；已有 `crawlkit`
项时提示跳过。

注册后重启一次会话（或等待后台连接），Agent 就能用 `crawlkit_brief` /
`crawlkit_trend` / `crawlkit_search` 等 11 个工具。

## 4.（可选）装 Skill

Skill 是给 Agent 的「什么时候用」说明书，全局目录 `~/.deva/skills/`：

```bash
# Windows / macOS / Linux 通用（PowerShell 演示）
$dst = "$env:USERPROFILE\.deva\skills\crawlkit"
New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item docs\SKILL.md $dst\SKILL.md
```

复制后技能自动启用，Agent 会知道什么时候该调哪个工具。

## 5. 数据与报告在哪

- 采集的数据：`crawlkit/data/<site>.sqlite`
- 每日简报：`crawlkit/reports/每日简报.md`
- 时序库（daemon）：`crawlkit/data/ranking.sqlite`

默认都落在项目内。想放别处（比如网盘、NAS），用环境变量外置：

```bash
export CRAWLKIT_SITES=/path/to/my-sites
export CRAWLKIT_DATA=/path/to/my-data
```

## 6. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 工具连不上 / 一直没出现在 Agent 里 | MCP 没注册或路径写错 | 重跑 register-mcp，确认 mcp.json 里 `command` 的 python.exe 存在 |
| `brief` 抓微博/知乎全失败 | 那台机器没登录态 | 这些站 `engine: auto` 需要 bsk + 已登录；纯匿名源不受影响 |
| `ModuleNotFoundError: mcp` | 没装 `[mcp]` 依赖 | `pip install -e ".[mcp]"` |
| CI 会跑 3.10/3.12 矩阵 | 多看几次，确认绿再部署 | `gh run list --repo fatedawn/crawlkit` |
