<#
.SYNOPSIS
    Windows task runner for multi-agent-customer-support (no GNU Make required).

.EXAMPLE
    .\tasks.ps1 check
    .\tasks.ps1 tau2-run --num-tasks 5 --max-concurrency 1
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('help', 'lock', 'install', 'lint', 'format', 'typecheck', 'test', 'test-unit',
        'test-live', 'check', 'tau2-run', 'observability-start', 'observability-smoke')]
    [string]$Task = 'help',

    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ExtraArgs = @()
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Local Phoenix runs isolated through uvx; it is never a project dependency (keep in sync
# with PHOENIX_VERSION in the Makefile).
$PhoenixVersion = '21.0.0'
# Phoenix 21.0.0 imports opentelemetry.sdk._logs.LoggingHandler, removed in opentelemetry-sdk 1.46.
$PhoenixOtelSdk = 'opentelemetry-sdk<1.46'
$PhoenixPython = '3.12'
$PhoenixUrl = 'http://127.0.0.1:6006'

function Invoke-Uv {
    # A simple (non-advanced) function so flags such as -m and --locked pass through via $args.
    & uv @args
    if ($LASTEXITCODE -ne 0) {
        throw "uv $($args -join ' ') failed with exit code $LASTEXITCODE"
    }
}

function Invoke-WithProcessEnv {
    # Sets variables for child processes started by $Body only, then restores them.
    param([hashtable]$Variables, [scriptblock]$Body)
    $previous = @{}
    foreach ($name in $Variables.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $Variables[$name], 'Process')
    }
    try { & $Body }
    finally {
        foreach ($name in $previous.Keys) {
            [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
        }
    }
}

function Start-Phoenix {
    $workingDir = Join-Path $env:LOCALAPPDATA 'support-ops\phoenix'
    New-Item -ItemType Directory -Force -Path $workingDir | Out-Null
    $database = (Join-Path $workingDir 'phoenix.db') -replace '\\', '/'
    $phoenix = @{
        PHOENIX_WORKING_DIR              = $workingDir
        PHOENIX_SQL_DATABASE_URL         = "sqlite:///$database"
        PHOENIX_HOST                     = '127.0.0.1'
        PHOENIX_PORT                     = '6006'
        PHOENIX_ALLOW_EXTERNAL_RESOURCES = 'false'
        PHOENIX_TELEMETRY_ENABLED        = 'false'
        # Trace viewing only: no agent assistant, server-side bash, code sandboxes or MCP server.
        PHOENIX_DISABLE_AGENT_ASSISTANT   = 'true'
        PHOENIX_AGENTS_DISABLE_BASH       = 'true'
        PHOENIX_ALLOWED_SANDBOX_PROVIDERS = 'NONE'
        PHOENIX_ENABLE_MCP_SERVER         = 'false'
    }
    Write-Host "Phoenix $PhoenixVersion at $PhoenixUrl (OTLP/HTTP $PhoenixUrl/v1/traces); Ctrl+C stops it."
    Invoke-WithProcessEnv $phoenix {
        & uvx --python $PhoenixPython --from "arize-phoenix==$PhoenixVersion" --with $PhoenixOtelSdk phoenix serve
    }
}

function Assert-PhoenixRunning {
    try {
        $version = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 -Uri "$PhoenixUrl/arize_phoenix_version").Content.Trim()
    }
    catch {
        throw "Phoenix is not reachable at $PhoenixUrl. Start it with: .\tasks.ps1 observability-start"
    }
    if ($version -ne $PhoenixVersion) {
        throw "Phoenix at $PhoenixUrl reports version $version; expected $PhoenixVersion."
    }
}

function Show-Help {
    @'
Usage: .\tasks.ps1 <task> [args]

  lock        Resolve dependencies and write uv.lock (public PyPI + the tau2 git tag)
  install     Install the locked environment (uv sync --locked)
  lint        ruff check + ruff format --check
  format      ruff format + ruff check --fix
  typecheck   mypy (strict) on src/
  test        pytest -m "not live_llm": unit + offline tau2 integration (no network, no LLM)
  test-unit   Unit tests only
  test-live   PAID live Gemini tests (-m live_llm); needs the Gemini credential; sets
              RUN_LIVE_LLM=1 for the pytest process only
  check       lint + typecheck + test

  tau2-run [tau2 flags]
              PAID: python -m support_ops.tau2 run --domain retail [flags]. The agent and
              tau2's user simulator both call Gemini (AGENT_MODEL, USER_SIM_MODEL). Example:
              .\tasks.ps1 tau2-run --num-tasks 5 --max-concurrency 1

Observability (local Phoenix via uvx; never run by check/test):
  observability-start  Run Phoenix (pinned version) on 127.0.0.1:6006 in the foreground
  observability-smoke  Check that the pinned Phoenix is reachable; then, with
                       TRACING_ENABLED=true in .env, trace a run: .\tasks.ps1 tau2-run --task-ids 0
'@ | Write-Host
}

Push-Location -LiteralPath $PSScriptRoot
try {
    switch ($Task) {
        'help' { Show-Help }
        'lock' { Invoke-Uv lock }
        'install' { Invoke-Uv sync --locked }
        'lint' {
            Invoke-Uv run --locked ruff check .
            Invoke-Uv run --locked ruff format --check .
        }
        'format' {
            Invoke-Uv run --locked ruff format .
            Invoke-Uv run --locked ruff check --fix .
        }
        'typecheck' { Invoke-Uv run --locked mypy }
        'test' { Invoke-Uv run --locked pytest -m 'not live_llm' }
        'test-unit' { Invoke-Uv run --locked pytest tests/unit -m 'not live_llm' }
        'test-live' {
            # Explicit opt-in for this pytest process only; tests/conftest.py skips live_llm otherwise.
            Invoke-WithProcessEnv @{ RUN_LIVE_LLM = '1' } { Invoke-Uv run --locked pytest -m live_llm -rA }
        }
        'check' {
            Invoke-Uv run --locked ruff check .
            Invoke-Uv run --locked ruff format --check .
            Invoke-Uv run --locked mypy
            Invoke-Uv run --locked pytest -m 'not live_llm'
        }
        'tau2-run' { Invoke-Uv run --locked python -m support_ops.tau2 run --domain retail @ExtraArgs }
        'observability-start' { Start-Phoenix }
        'observability-smoke' {
            Assert-PhoenixRunning
            Write-Host "Phoenix $PhoenixVersion is up at $PhoenixUrl. With TRACING_ENABLED=true in .env, trace a run: .\tasks.ps1 tau2-run --task-ids 0"
        }
    }
}
finally {
    Pop-Location
}
