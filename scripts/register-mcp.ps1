# register-mcp.ps1 - register the crawlkit MCP server into ~/.deva/mcp.json
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\register-mcp.ps1 [-Force]
# Finds python.exe and the crawlkit project root on THIS machine, then writes a
# "crawlkit" entry into ~/.deva/mcp.json. Skips if already present (unless -Force).

param(
    [switch]$Force
)

$ErrorActionPreference = "Stop"

# 1) locate project root: env var, else parent of this script (expected crawlkit/scripts/)
$Root = $env:CRAWLKIT_ROOT
if (-not $Root) { $Root = (Split-Path (Split-Path $MyInvocation.MyCommand.Path -Parent) -Parent) }
$Root = [System.IO.Path]::GetFullPath($Root)
$ServerPy = Join-Path $Root "mcp_server.py"
if (-not (Test-Path $ServerPy)) {
    Write-Error "Cannot find mcp_server.py: $ServerPy`nRun inside the crawlpkit repo (clone root), or set CRAWLKIT_ROOT."
    exit 1
}

# 2) locate python: CRAWLKIT_PY explicit > project venv variants > PATH python
#    (only trust PATH python if it can import crawlkit's core dep, PyYAML)
$Python = ""
$venvCands = @(
    "$env:CRAWLKIT_PY",
    (Join-Path $Root ".venv-ruyijs\Scripts\python.exe"),
    (Join-Path $Root ".venv\Scripts\python.exe"),
    (Join-Path $Root ".venv\bin\python")
)
foreach ($cand in $venvCands) {
    if ($cand -and (Test-Path $cand)) { $Python = $cand; break }
}
if (-not $Python) {
    $pathPy = (Get-Command python -ErrorAction SilentlyContinue).Source
    if ($pathPy) {
        try {
            $hasYaml = & $pathPy -c "import yaml; print(1)" 2>$null
            if ($hasYaml -eq "1") { $Python = $pathPy }
        } catch { }
    }
}
if (-not $Python) {
    Write-Error "Cannot find a python with crawlkit deps. Create a venv under the repo: python -m venv .venv; .venv\Scripts\pip install -e `".[mcp]`""
    exit 1
}

# 3) read / create mcp.json
$McpPath = Join-Path $env:USERPROFILE ".deva\mcp.json"
$Config = @{ mcpServers = @{} }
if (Test-Path $McpPath) {
    $raw = Get-Content $McpPath -Raw | ConvertFrom-Json
    if ($raw.mcpServers) {
        foreach ($p in $raw.mcpServers.PSObject.Properties) {
            $Config.mcpServers[$p.Name] = $p.Value
        }
    }
}
if ($Config.mcpServers.ContainsKey("crawlkit") -and -not $Force) {
    Write-Host "mcp.json already has a crawlkit entry; skipping (pass -Force to overwrite)."
    exit 0
}

$entry = @{
    name        = "crawlkit"
    description = "crawlkit multi-site crawler: hotlists/daily digest/ranking trend/search/daemon, 11 crawlkit_* tools"
    transport   = "stdio"
    command     = $Python
    args        = @($ServerPy)
    env         = @{
        CRAWLKIT_ROOT    = $Root
        CRAWLKIT_PY      = $Python
        PYTHONIOENCODING = "utf-8"
        NO_PROXY         = "127.0.0.1,localhost"
    }
}
$Config.mcpServers["crawlkit"] = $entry

# 4) write back (UTF-8, keep other servers)
$Json = $Config | ConvertTo-Json -Depth 10
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($McpPath, $Json, $Utf8NoBom)

Write-Host "Wrote $McpPath"
Write-Host "  python    = $Python"
Write-Host "  server.py = $ServerPy"
Write-Host "After a session restart, agents can call the 11 crawlkit_* tools."
