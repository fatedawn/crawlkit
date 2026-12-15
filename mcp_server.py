# -*- coding: utf-8 -*-
"""crawlkit MCP 服务 —— 把 crawlkit 的采集命令包成 Agent 可直接调用的工具。

服务形态：stdio MCP server（mcp 2.x / FastMCP），由全局 mcp.json 以子进程方式拉起。

实现的思路：所有工具都通过 `subprocess` 调用 `python -m crawlkit <子命令> ...`，
cwd 固定为 crawlkit 项目根。原因是 crawlkit 不是安装进 venv 的包，而是靠 sys.path
跑源码（pip show 为空、工作目录内 import 可见）；MCP 是全局能力、调用方工作目录
不可控，所以必须显式定位到项目根再跑，绝不依赖调用方的 CWD。

每个工具收参数是 Agent 视角的（site/only/limit 等），返回是文本 / Markdown，
Agent 可以直接读、直接引用给用户。

项目根定位顺序：
    1. 环境变量 CRAWLKIT_ROOT
    2. 本文件所在目录的上一级（即 crawlkit/ 项目根）
py 定位顺序：
    1. 环境变量 CRAWLKIT_PY
    2. 与 mcp_server.py 同级的 venv：
       ..\\..\\.venv-ruyijs\\Scripts\\python.exe（xiaomajiang 工作区的 venv）
    3. sys.executable
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

# ---------------------------------------------------------------- 定位
_HERE = Path(__file__).resolve().parent
_default_root = _HERE.parent  # crawlkit project root（clone 下来就是这个布局）
ROOT = Path(os.environ.get("CRAWLKIT_ROOT") or _default_root)

# 解释器：优先 CRAWLKIT_PY；否则优先项目内 venv（.venv）再退回当前 python。
# 不再写死某台机器的 venv 路径 —— 换机器 clone 后自建 .venv 即可。
_venv_py = ROOT / ".venv" / "Scripts" / "python.exe"
if not _venv_py.exists():
    _venv_py = ROOT / ".venv" / "bin" / "python"
PY = (os.environ.get("CRAWLKIT_PY")
      or (str(_venv_py) if _venv_py.exists() else sys.executable))

WAIT = 600  # 采集类命令可能跑较久（抓多个源），单次超时放宽


def _run(*args: str, timeout: int = WAIT) -> str:
    """在 crawlkit 项目根调 `python -m crawlkit <args>`，返回 stdout+stderr 文本。

    所有 crawlkit 子命令都是「stdout 出结果」的 CLI，这里不过滤、不解析，
    原样把输出还给 Agent 最省 token（Agent 自己判断要不要再加工）。
    """
    cmd = [str(PY), "-m", "crawlkit", *args]
    try:
        p = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return f"（crawlkit 调用超时 >{timeout}s）命令: {' '.join(cmd[:4])} ..."
    tail = (p.stdout or "") + (p.stderr or "")
    if p.returncode != 0:
        return f"（退出码 {p.returncode}）\n" + tail[:4000]
    return tail.strip() if tail.strip() else f"（无输出）命令: {' '.join(cmd)}"


mcp = MCPServer(
    "crawlkit",
    instructions=(
        "crawlkit：配置驱动的多站情报采集器。数据落 SQLite，报告是 Markdown。"
        "通过它抓热榜、出每日简报、查排名变动、搜关键词。"
        "所有工具都在 crawlkit 项目根执行（python -m crawlkit）。"))


@mcp.tool()
def crawlkit_sites() -> str:
    """列出 crawled 的所有站点 profile 与通道（auto/auth/anon）。"""
    return _run("sites")


@mcp.tool()
def crawlkit_doctor() -> str:
    """环境自检：Python/PyYAML、bsk 可达性、各站匿名可达性。不写库不改状态。"""
    return _run("doctor")


@mcp.tool()
def crawlkit_stats(site: str) -> str:
    """看某个站点库里有多少存量（topics / entities / hits）。site=profile 名。

    Args:
        site: 站点 profile 名（crawlkit sites 可查），如 linuxdo / weibo-hot。
    """
    return _run("stats", "-s", site)


@mcp.tool()
def crawlkit_brief(only: str | None = None,
                   per_source: int = 8,
                   headline: int = 10,
                   max_topics: int | None = None) -> str:
    """抓所有源 + 生成每日简报（一条命令）。报告同时落盘 reports/每日简报.md。

    Args:
        only: 逗号分隔的源 code（如 "douyin_hot,bilibili_ranking"）；不填抓全部。
        per_source: 简报里每个源列多少条（默认 8）。
        headline: 顶部跨源头条多少条（默认 10）。
        max_topics: 每个源最多抓多少条（默认不限）。
    """
    args = ["brief", "--per-source", str(per_source), "--headline", str(headline)]
    if only:
        args += ["--only", only]
    if max_topics:
        args += ["--max-topics", str(max_topics)]
    return _run(*args)


@mcp.tool()
def crawlkit_digest(per_source: int = 8, headline: int = 10) -> str:
    """只用库里已有的数据重新排版每日简报，不联网。改排版时用。

    Args:
        per_source: 每个源列多少条（默认 8）。
        headline: 头条多少条（默认 10）。
    """
    return _run("digest", "--per-source", str(per_source), "--headline", str(headline))


@mcp.tool()
def crawlkit_trend(site: str, limit: int = 5) -> str:
    """看某个源最近 N 轮的排名变动（daemon 的时序数据）。

    Args:
        site: 源 code（registry 里的 code，如 bilibili_ranking / douyin_hot）。
        limit: 看最近几轮（默认 5）。
    """
    return _run("trend", "-s", site, "-n", str(limit))


@mcp.tool()
def crawlkit_daemon(only: str | None = None, once: bool = True, interval_one: int = 0) -> str:
    """常驻时序采集：按清单 interval 定时抓热榜，排名轨迹落 SQLite。

    Args:
        only: 逗号分隔的源 code；不填抓全部匿名可达源。
        once: 只跑一轮（默认 True）。设 False 则常驻——注意会阻塞到 Ctrl-C。
        interval_one: 常驻时每轮间隔秒（默认 0=按 registry 各源 interval_s）。
    """
    args = ["daemon"]
    if once:
        args.append("--once")
    if only:
        args += ["--only", only]
    if not once and interval_one:
        # 当前 daemon 按各源 interval 调度；interval_one 仅作占位，不传给 CLI
        pass
    return _run(*args)


@mcp.tool()
def crawlkit_search(query: str, site: str | None = None,
                    provider: str | None = None, limit: int = 20) -> str:
    """检索：discourse / github / web 三种 provider，命中可落库再抓正文。

    Args:
        query: 检索词（必填）。
        site: 站点 profile 名；discourse 检索必填（如 linuxdo）。
        provider: discourse / github / web（默认按 profile 推断）。
        limit: 最多返回多少条（默认 20）。
    """
    args = ["search", "-q", query, "--limit", str(limit)]
    if site:
        args += ["-s", site]
    if provider:
        args += ["--provider", provider]
    return _run(*args)


@mcp.tool()
def crawlkit_run(site: str, days: int | None = None,
                 max_topics: int | None = None, mode: str | None = None) -> str:
    """对指定站点跑「抓列表+正文 → 抽实体 → 出报告」一条龙。

    Args:
        site: 站点 profile 名（必填）。
        days: 时间窗（最近 N 天，默认不限）。
        max_topics: 最多抓多少条正文。
        mode: auto / auth / anon（默认取 profile 的 engine）。
    """
    args = ["run", "-s", site]
    if days:
        args += ["--days", str(days)]
    if max_topics:
        args += ["--max-topics", str(max_topics)]
    if mode:
        args += ["--mode", mode]
    return _run(*args)


@mcp.tool()
def crawlkit_sources(action: str, only: str | None = None, dry_run: bool = False) -> str:
    """共享源清单操作：list（看清单）/ sync（同步生成 sites yaml）。

    Args:
        action: list 或 sync。
        only: 逗号分隔的 code 子集（sync 用）。
        dry_run: sync 时只打印将写哪些文件。
    """
    args = ["sources", action]
    if action in ("list", "sync"):
        if only:
            args += ["--only"] + [x.strip() for x in only.split(",")]
        if dry_run:
            args += ["--dry-run"]
    return _run(*args)


@mcp.tool()
def crawlkit_export(site: str, out: str | None = None) -> str:
    """把整站数据导出 JSON（交接 / 备份）。

    Args:
        site: 站点 profile 名。
        out: 输出 JSON 绝对路径；不填则打印到 stdout（可能很长）。
    """
    args = ["export", "-s", site]
    if out:
        args += ["-o", out]
    return _run(*args)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
