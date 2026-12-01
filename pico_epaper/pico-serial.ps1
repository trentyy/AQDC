#requires -Version 7
# MicroPython raw REPL 共用函式，由 show-today.ps1 / install-pico.ps1 以 dot-source 載入

function Read-Until($sp, [string]$pattern, [int]$timeoutMs) {
    $sw = [Diagnostics.Stopwatch]::StartNew(); $acc = ''
    while ($sw.ElapsedMilliseconds -lt $timeoutMs) {
        $acc += $sp.ReadExisting()
        if ($acc -match $pattern) { return $acc }
        Start-Sleep -Milliseconds 2
    }
    throw "等待 '$pattern' 逾時，收到：$acc"
}

function Open-RawRepl([string]$Port, [int]$timeoutSec = 40) {
    # 有些程式收到 Ctrl-C 會重開機（USB 會斷線），只有開機載入時才中斷得了，
    # 所以 USB 一重新出現就立刻送 Ctrl-C，看到 >>> 才進入 raw REPL
    $sw = [Diagnostics.Stopwatch]::StartNew(); $lastError = ''; $told = $false
    while ($sw.Elapsed.TotalSeconds -lt $timeoutSec) {
        $sp = [IO.Ports.SerialPort]::new($Port, 115200)
        $sp.DtrEnable = $true; $sp.WriteTimeout = 1000; $sp.ReadBufferSize = 1MB
        try {
            $sp.Open()
            $sp.Write("$([char]2)")   # 如果還停在 raw REPL，先離開
            $seen = ''
            for ($n = 0; $n -lt 60 -and $seen -notmatch '>>> '; $n++) {
                $sp.Write("$([char]3)"); Start-Sleep -Milliseconds 25
                $seen += $sp.ReadExisting()
            }
            if ($seen -notmatch '>>> ') { throw '沒有出現 >>> 提示' }
            Start-Sleep -Milliseconds 100; $null = $sp.ReadExisting()
            $sp.Write("$([char]1)")
            $null = Read-Until $sp 'raw REPL; CTRL-B to exit\r\n>' 2000
            return $sp
        } catch {
            $lastError = $_.Exception.Message
            $sp.Dispose()
            if (-not $told) { Write-Host '等待 Pico 可以連線…'; $told = $true }
            Start-Sleep -Milliseconds 30
        }
    }
    throw "無法在 $Port 進入 MicroPython raw REPL（請關閉 Thonny 等占用序列埠的程式）。最後的錯誤：$lastError"
}

# 只送出程式碼並開始執行，不等待結果
function Send-PicoCode($sp, [string]$code) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($code.Replace("`r", ''))
    for ($o = 0; $o -lt $bytes.Length; $o += 128) {
        $sp.Write($bytes, $o, [Math]::Min(128, $bytes.Length - $o)); Start-Sleep -Milliseconds 10
    }
    $sp.Write("$([char]4)")
}

# 執行程式碼並回傳 stdout；Pico 端有例外就拋出。錯誤訊息不會包含送出的程式碼
function Invoke-Pico($sp, [string]$code, [int]$timeoutSec = 30) {
    Send-PicoCode $sp $code
    # raw REPL 輸出格式：OK stdout 0x04 stderr 0x04 >
    $sb = [Text.StringBuilder]::new(); $eot = 0; $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($eot -lt 2) {
        if ($sw.Elapsed.TotalSeconds -gt $timeoutSec) { throw 'Pico 執行逾時' }
        $s = $sp.ReadExisting()
        if ($s) { $null = $sb.Append($s); $eot += $s.Split([char]4).Count - 1 } else { Start-Sleep -Milliseconds 2 }
    }
    $parts = $sb.ToString().Split([char]4)
    if ($parts[1].Trim()) { throw "Pico 錯誤：$($parts[1].Trim())" }
    return $parts[0] -replace '^>?OK', ''
}

# 離開 raw REPL；預設會 soft reset 讓 Pico 重新執行 main.py，-NoRestart 則停在 REPL
function Close-RawRepl($sp, [switch]$NoRestart) {
    if ($sp.IsOpen) {
        $sp.Write("$([char]2)"); Start-Sleep -Milliseconds 200
        if (-not $NoRestart) { $sp.Write("$([char]4)"); Start-Sleep -Milliseconds 500 }
    }
    $sp.Dispose()
}

# 完整重開機（USB 會短暫斷線），並關閉序列埠
function Restart-Pico($sp) {
    try { Send-PicoCode $sp "import machine`nmachine.reset()"; Start-Sleep -Milliseconds 300 } catch { Write-Verbose "$_" }
    $sp.Dispose()
}
