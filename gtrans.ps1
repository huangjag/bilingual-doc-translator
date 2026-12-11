#!/usr/bin/env pwsh
# gtrans.ps1 -- 用仓库自带的 .venv 调用 gtrans.py，免去手动拼解释器路径。
# 用法： & 'E:\GitHub\bilingual-doc-translator\gtrans.ps1' -t zh -f a.txt -o a.zh.txt
$ErrorActionPreference = 'Stop'

$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    $python = 'python'
}

& $python (Join-Path $root 'gtrans.py') @args
exit $LASTEXITCODE
