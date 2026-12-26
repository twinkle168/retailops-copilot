param(
    [int]$Port = 8001,
    [string]$Source = "",
    [switch]$RebuildData
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $projectRoot

if (-not (Test-Path -LiteralPath ".\data\retail.db") -or $RebuildData) {
    if (-not $Source) {
        $candidates = @(
            ".\data\raw\Online Retail.xlsx",
            ".\data\raw\Online Retail.csv",
            "..\outputs\Online Retail(1).xlsx"
        )
        $Source = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    }
    if (-not $Source) {
        throw "未找到数据库或原始数据。请把 UCI Online Retail xlsx 放到 data\raw\，或使用 -Source 指定路径。"
    }
    python -X utf8 .\scripts\build_db.py --source $Source
}

Write-Host "RetailOps Copilot 工具后端启动中：http://127.0.0.1:$Port" -ForegroundColor Green
Write-Host "Swagger：http://127.0.0.1:$Port/docs" -ForegroundColor Cyan
Write-Host "OpenAPI 工具规范：http://127.0.0.1:$Port/openapi-tools.json" -ForegroundColor Cyan
python -m uvicorn retailops.api:app --host 127.0.0.1 --port $Port

