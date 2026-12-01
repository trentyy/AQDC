#requires -Version 7
<#
.SYNOPSIS
  從 Windows 經 USB 更新 Waveshare Pico-ePaper-5.65（600x448、7 色）。
.DESCRIPTION
  請 AQDC 主機用 pico_epaper/render.py 畫圖 → 下載 → 經 USB 傳到 Pico（MicroPython）顯示。
  畫面與 Wi-Fi 圖片服務相同。不寫入 Pico 的 flash。兩次刷新至少間隔 180 秒。
  -FontFile / -NumberFontFile 是這台電腦上的字型檔，會暫時上傳到主機，畫完就刪除；
  不指定就用主機 setting/AQDC-epaper.json 的設定。
.EXAMPLE
  ./show-today.ps1 -SshHost pi@rpi4-4g -PreviewOnly
.EXAMPLE
  ./show-today.ps1 -SshHost pi@rpi4-4g -FontFile D:\fonts\MyFont.ttf -NumberFontFile D:\fonts\Digits.ttf
#>
param(
    [Parameter(Mandatory)][string]$SshHost,
    [string]$RemoteDir = '/home/pi/Github/AQDC',
    [string]$FontFile,              # 中文 / 一般文字
    [string]$NumberFontFile,        # 大數字
    [Nullable[double]]$ModerateRainMm,   # 中雨下限（日雨量）
    [Nullable[double]]$HeavyRainMm,      # 大雨下限
    [string]$Port = 'COM5',
    [string]$Preview = (Join-Path ([IO.Path]::GetTempPath()) 'aqdc-epaper-preview.png'),
    [switch]$PreviewOnly
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'pico-serial.ps1')
$H = 448
$sshOptions = '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10'

# ---- 1. 在主機上畫圖（mktemp 的目錄只有自己能讀，用完刪除）----
$remote = "$(ssh @sshOptions $SshHost 'mktemp -d /tmp/aqdc-epaper.XXXXXXXX')".Trim()
if ($LASTEXITCODE -ne 0 -or $remote -notmatch '^/tmp/aqdc-epaper\.[A-Za-z0-9]{8}$') { throw '無法在主機建立暫存目錄' }
$binFile = [IO.Path]::GetTempFileName()
try {
    $options = "--bin $remote/out.bin"
    foreach ($font in @(@($FontFile, 'font', 'text.font'), @($NumberFontFile, 'number-font', 'number.font'))) {
        if (-not $font[0]) { continue }
        if (-not (Test-Path -LiteralPath $font[0] -PathType Leaf)) { throw "找不到字型檔：$($font[0])" }
        scp -q @sshOptions (Resolve-Path -LiteralPath $font[0]).ProviderPath "${SshHost}:$remote/$($font[2])"
        if ($LASTEXITCODE -ne 0) { throw "上傳字型失敗：$($font[0])" }
        $options += " --$($font[1]) $remote/$($font[2])"
    }
    $inv = [cultureinfo]::InvariantCulture
    if ($null -ne $ModerateRainMm) { $options += " --moderate-rain-mm $($ModerateRainMm.ToString($inv))" }
    if ($null -ne $HeavyRainMm) { $options += " --heavy-rain-mm $($HeavyRainMm.ToString($inv))" }
    ssh @sshOptions $SshHost "cd '$RemoteDir' && .venv/bin/python -m pico_epaper.render $remote/out.png $options"
    if ($LASTEXITCODE -ne 0) { throw "主機畫圖失敗（exit $LASTEXITCODE）" }
    scp -q @sshOptions "${SshHost}:$remote/out.png" $Preview
    if ($LASTEXITCODE -ne 0) { throw '下載預覽圖失敗' }
    scp -q @sshOptions "${SshHost}:$remote/out.bin" $binFile
    if ($LASTEXITCODE -ne 0) { throw '下載圖片失敗' }
    $buf = [IO.File]::ReadAllBytes($binFile)
} finally {
    Remove-Item -LiteralPath $binFile -ErrorAction SilentlyContinue
    ssh @sshOptions $SshHost "rm -rf -- '$remote'"
}
if ($buf.Length -ne 134400) { throw "圖片大小不正確：$($buf.Length)" }
Write-Host "預覽圖：$Preview"
if ($PreviewOnly) { return }

# ---- 2. 經 USB raw REPL 傳送 ----
$sp = Open-RawRepl $Port
$finished = $false
try {
    # 驅動與接收程式接在一起送出，Pico 上不需要先安裝任何檔案
    Send-PicoCode $sp ((Get-Content -Raw -Encoding utf8 (Join-Path $PSScriptRoot 'pico/epd5in65f.py')) +
        (Get-Content -Raw -Encoding utf8 (Join-Path $PSScriptRoot 'epd5in65f_stream.py')))
    $null = Read-Until $sp 'READY\r\n' 10000
    Write-Host '傳送影像…'
    for ($y = 0; $y -lt $H; $y++) {
        $sp.Write([Convert]::ToBase64String($buf, $y * 300, 300))
        $null = Read-Until $sp '\.' 5000
    }
    $sp.Write([Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($buf)).ToLower())
    Write-Host '刷新中（約 30 秒，閃爍是正常現象）…'
    # raw REPL 輸出格式：stdout 0x04 stderr 0x04
    $out = Read-Until $sp '\x04[^\x04]*\x04' 130000
    $finished = $true
    Write-Host ($out -replace '\x04', "`n")
    if ($out -notmatch 'DONE' -or $out -match 'Traceback|BUSY timeout') { throw '面板更新失敗，請看上面的訊息' }
} finally {
    if ($sp.IsOpen -and -not $finished) {
        # 中途失敗：中斷 Pico 程式，等它的 finally 把面板送入 sleep（刷新中最多約 50 秒）
        $sp.Write("$([char]3)")
        try { $null = Read-Until $sp 'SLEEP' 55000 } catch { Write-Host '無法確認面板已進入 sleep' }
    }
    # 停在 REPL，不重新執行 main.py：它一開始就會顯示開機圖，
    # 會蓋掉這次的畫面，也可能違反 180 秒的刷新間隔
    Close-RawRepl $sp -NoRestart
    Write-Host 'Wi-Fi 自動更新已暫停；至少等 3 分鐘再重新插電，就會恢復。'
}
Write-Host '完成'
