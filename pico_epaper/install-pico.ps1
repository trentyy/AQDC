#requires -Version 7
<#
.SYNOPSIS
  經 USB 備份 Pico W，並安裝 Wi-Fi 電子紙程式。
.DESCRIPTION
  1. 把 Pico 上的所有檔案備份到新的資料夾，逐檔核對 SHA-256（可能含 Wi-Fi 密碼，請妥善保管）。
  2. 從 AQDC 主機讀取圖片服務的位址與金鑰（只放在記憶體，不顯示、不存檔）。
  3. 先寫成暫存檔，核對 SHA-256 後才換掉原檔，main.py 最後換。不會刪除其他檔案。
  Wi-Fi：沿用 Pico 上 epaper_config.json 的設定；加 -Ssid 可設定或更換，密碼以隱藏方式輸入。
.EXAMPLE
  ./install-pico.ps1 -SshHost pi@rpi4-4g -Ssid MyWiFi
#>
param(
    [Parameter(Mandatory)][string]$SshHost,
    [string]$RemoteDir = '/home/pi/Github/AQDC',
    [string]$Ssid,
    [ValidateRange(3, 720)][int]$IntervalMinutes = 30,
    # lightsleep 時 USB 序列埠會沒有回應，之後要經 USB 維護就得重新插拔；USB 供電時建議 off
    [ValidateSet('keep', 'on', 'off')][string]$LightSleep = 'keep',
    [string]$Screens = (Join-Path $PSScriptRoot 'assets/screens.bin'),   # 開機圖與問題畫面（waiting_image.py 產生），沒有就略過
    [string]$Port = 'COM5',
    [string]$BackupDir = (Join-Path $HOME "pico-w-backup-$(Get-Date -Format yyyyMMdd-HHmmss)")
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'pico-serial.ps1')
if (Test-Path -LiteralPath $BackupDir) { throw "備份資料夾已存在，不覆蓋：$BackupDir" }

# ---- 1. 準備設定（還沒動 Pico）----
# 要安裝的檔案：名稱 → 內容；main.py 一定要最後
$files = [ordered]@{}
if (Test-Path -LiteralPath $Screens -PathType Leaf) {
    $files['screens.bin'] = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $Screens).ProviderPath)
} elseif ($PSBoundParameters.ContainsKey('Screens')) { throw "找不到畫面檔：$Screens" }
foreach ($name in 'epd5in65f.py', 'epaper_client.py', 'main.py') {
    $text = Get-Content -Raw -Encoding utf8 (Join-Path $PSScriptRoot "pico/$name")
    $files[$name] = [Text.Encoding]::UTF8.GetBytes($text.Replace("`r", ''))
}
$server = @'
import json
c = json.load(open("setting/AQDC-epaper.json"))
print(json.dumps({"host": c["host"], "port": c.get("port", 8095), "token": c["token"]}))
'@ | ssh -o BatchMode=yes -o ConnectTimeout=10 $SshHost "cd '$RemoteDir' && .venv/bin/python -"
if ($LASTEXITCODE -ne 0) { throw "讀取主機設定失敗（ssh exit $LASTEXITCODE）" }
$new = $server | ConvertFrom-Json -AsHashtable
$new.interval_minutes = $IntervalMinutes
if ($LightSleep -ne 'keep') { $new.light_sleep = $LightSleep -eq 'on' }
if ($Ssid) {
    $new.ssid = $Ssid
    $new.password = Read-Host "Wi-Fi「$Ssid」的密碼" -MaskInput
    if (-not $new.password) { throw '沒有輸入密碼' }
}
$newBase64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(($new | ConvertTo-Json -Compress)))

$sp = Open-RawRepl $Port
try {
    # ---- 2. 備份所有檔案 ----
    $out = Invoke-Pico $sp @'
import os
from ubinascii import b2a_base64, hexlify
from uhashlib import sha256
def walk(d):
    for e in os.ilistdir(d or '/'):
        p = d + '/' + e[0]
        if e[1] == 0x4000:
            walk(p)
        else:
            h = sha256()
            print('F' + b2a_base64(p.encode()).decode().strip())
            with open(p, 'rb') as f:
                while True:
                    b = f.read(768)
                    if not b:
                        break
                    h.update(b)
                    print('D' + b2a_base64(b).decode().strip())
            print('H' + hexlify(h.digest()).decode())
walk('')
print('ALLDONE')
'@ 300
    $lines = @($out -split '\r?\n' | Where-Object { $_ })
    if ($lines[-1] -ne 'ALLDONE') { throw '備份資料不完整，沒有更動 Pico' }
    $count = 0; $path = $null; $ms = $null
    foreach ($l in $lines) {
        $value = $l.Substring(1)
        switch -CaseSensitive ($l[0]) {
            'F' {
                $path = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($value))
                if ($path -notmatch '^(/[\w .+\-]+)+$' -or $path -match '/\.\.?(/|$)') { throw "無法備份的檔名：$path" }
                $ms = [IO.MemoryStream]::new()
            }
            'D' { $b = [Convert]::FromBase64String($value); $ms.Write($b, 0, $b.Length) }
            'H' {
                $target = Join-Path $BackupDir $path.TrimStart('/')
                $null = New-Item -ItemType Directory -Force (Split-Path $target)
                [IO.File]::WriteAllBytes($target, $ms.ToArray())
                if ((Get-FileHash -Algorithm SHA256 -LiteralPath $target).Hash -ne $value) { throw "備份核對失敗：$path" }
                $count++
            }
        }
    }
    Write-Host "已備份並核對 $count 個檔案：$BackupDir"

    # ---- 3. 寫入暫存檔並核對 ----
    foreach ($name in $files.Keys) {
        $bytes = $files[$name]
        $null = Invoke-Pico $sp "from ubinascii import a2b_base64, hexlify`nfrom uhashlib import sha256`nf = open('/$name.new', 'wb')"
        for ($o = 0; $o -lt $bytes.Length; $o += 768) {
            $part = [Convert]::ToBase64String($bytes, $o, [Math]::Min(768, $bytes.Length - $o))
            $null = Invoke-Pico $sp "n = f.write(a2b_base64('$part'))"
        }
        $digest = Invoke-Pico $sp "f.close()`nh = sha256()`nf = open('/$name.new', 'rb')`nwhile True:`n    b = f.read(1024)`n    if not b:`n        break`n    h.update(b)`nf.close()`nprint(hexlify(h.digest()).decode())"
        $expected = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLower()
        if ($digest.Trim() -ne $expected) { throw "寫入核對失敗：$name（原檔沒有更動）" }
    }

    # ---- 4. 合併設定；Wi-Fi 沒有設定就停止，不更換程式 ----
    $result = Invoke-Pico $sp (@'
import json
from ubinascii import a2b_base64
try:
    with open('/epaper_config.json') as f:
        cfg = json.load(f)
except (OSError, ValueError):
    cfg = {}
cfg.update(json.loads(a2b_base64('NEWCONFIG')))
if cfg.get('ssid') and cfg.get('password'):
    with open('/epaper_config.json.new', 'w') as f:
        json.dump(cfg, f)
    with open('/epaper_config.json.new') as f:
        print('CONFIG_OK' if json.load(f) == cfg else 'CONFIG_BAD')
else:
    print('NO_WIFI')
del cfg
'@.Replace('NEWCONFIG', $newBase64))
    switch ($result.Trim()) {
        'CONFIG_OK' { }
        'NO_WIFI' { throw 'Pico 上沒有 Wi-Fi 設定，請加上 -Ssid 再執行一次（原本的程式沒有更動）' }
        default { throw '設定檔核對失敗（原本的程式沒有更動）' }
    }

    # ---- 5. 全部核對完才更換，main.py 最後 ----
    $names = ($files.Keys | ForEach-Object { "'$_'" }) -join ', '
    $out = Invoke-Pico $sp (@'
import os
for n in ('epaper_config.json', NAMES):
    os.rename('/' + n + '.new', '/' + n)
import epaper_client
epaper_client.load_config()
s = os.statvfs('/')
print('files:', sorted(os.listdir('/')))
print('free KB:', s[0] * s[3] // 1024)
'@.Replace('NAMES', $names))
    Write-Host $out.Trim()
    # 完整重開機：soft reset 清不掉 Wi-Fi 晶片的異常狀態
    Restart-Pico $sp
} finally {
    if ($sp.IsOpen) { Close-RawRepl $sp } else { $sp.Dispose() }
}
Write-Host '安裝完成。Pico 已重新啟動，會先顯示開機圖，約 4 分鐘後第一次更新。'
