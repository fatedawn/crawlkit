#!/usr/bin/env bash
# register-mcp.sh — 把 crawlkit MCP 服务注册进 ~/.deva/mcp.json (macOS / Linux)
# 用法:  bash scripts/register-mcp.sh [--force]
set -euo pipefail

FORCE=0
[ "${1:-}" = "--force" ] && FORCE=1

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${CRAWLKIT_ROOT:-$(cd "$HERE/.." && pwd)}"
SERVER_PY="$ROOT/mcp_server.py"
[ -f "$SERVER_PY" ] || { echo "找不到 mcp_server.py: $SERVER_PY" >&2; exit 1; }

# 找 python（.venv 优先）
PY=""
for c in "$ROOT/.venv/bin/python" "$ROOT/.venv/Scripts/python.exe" "$(command -v python3 || command -v python || true)"; do
  if [ -n "$c" ] && [ -x "$c" ]; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "找不到 python (先 python3 -m venv .venv)" >&2; exit 1; }

MCP=~/.deva/mcp.json
mkdir -p ~/.deva

# 用 python 改 JSON（比 sed 稳）, 保留已有服务
python3 - "$PY" "$ROOT" "$SERVER_PY" "$MCP" "$FORCE" <<'PYEOF'
import json, os, sys
py, root, server, path, force = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] == "1"
cfg = {"mcpServers": {}}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        try: cfg = json.load(f)
        except Exception: cfg = {"mcpServers": {}}
    cfg.setdefault("mcpServers", {})
if "crawlkit" in cfg["mcpServers"] and not force:
    print("mcp.json 里已有 crawlkit, 跳过 (要覆盖加 --force)")
    sys.exit(0)
cfg["mcpServers"]["crawlkit"] = {
    "name": "crawlkit",
    "description": "多站情报采集 (crawlkit): 抓热榜/每日简报/排名变动/搜索/常驻时序, 11 个 crawlkit_* 工具",
    "transport": "stdio",
    "command": py,
    "args": [server],
    "env": {"CRAWLKIT_ROOT": root, "CRAWLKIT_PY": py, "PYTHONIOENCODING": "utf-8",
            "NO_PROXY": "127.0.0.1,localhost"},
}
with open(path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
print("已写入 %s" % path)
print("  python    = %s" % py)
print("  server.py = %s" % server)
PYEOF
