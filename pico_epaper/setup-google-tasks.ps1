#requires -Version 7
<#
.SYNOPSIS
  授權 AQDC 主機以唯讀方式讀取 Google Tasks。
.DESCRIPTION
  用這台電腦的瀏覽器登入 Google，登入結果經 SSH 通道送到主機。
  授權資料只存在主機的 setting/google-tasks.json（權限 600），不會存在這台電腦。
  事前準備見 README「Google Tasks」。
.EXAMPLE
  ./setup-google-tasks.ps1 -SshHost pi@rpi4-4g -ClientJson $HOME\Downloads\client_secret_xxx.json
#>
param(
    [Parameter(Mandatory)][string]$SshHost,
    [Parameter(Mandatory)][string]$ClientJson,
    [string]$RemoteDir = '/home/pi/Github/AQDC',
    [ValidateRange(1024, 65535)][int]$CallbackPort = 8765
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$json = Get-Content -Raw -Encoding utf8 -LiteralPath $ClientJson
try { $client = ($json | ConvertFrom-Json).installed } catch { $client = $null }
if (-not $client.client_id -or -not $client.client_secret) {
    throw '這不是「電腦版應用程式」(Desktop app) 的 OAuth 用戶端 JSON'
}

Write-Host '正在連線到主機，接著會開啟瀏覽器。請在 5 分鐘內完成登入與授權。'
$json | ssh -o BatchMode=yes -o ConnectTimeout=10 -o ExitOnForwardFailure=yes `
    -L "127.0.0.1:${CallbackPort}:127.0.0.1:${CallbackPort}" $SshHost `
    "cd '$RemoteDir' && PYTHONIOENCODING=utf-8 .venv/bin/python -u -m pico_epaper.gtasks_auth --port $CallbackPort" |
    ForEach-Object {
        if ($_ -cmatch '^OPEN (https://accounts\.google\.com/\S+)$') {
            Start-Process $Matches[1]
            Write-Host "瀏覽器沒有開啟的話，請手動開啟這個網址：`n$($Matches[1])"
        } else { Write-Host $_ }
    }
if ($LASTEXITCODE -ne 0) { throw "沒有完成設定（exit $LASTEXITCODE），請看上面的訊息" }
Write-Host "完成，10 分鐘內會更新到圖片。`n請刪除下載的 OAuth 用戶端檔案：$ClientJson"
