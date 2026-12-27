# Replaces MyBot's files with a freshly unpacked version and opens it again. Started by update.py; "data" is never touched.
param([string]$App, [string]$Fresh, [int]$WaitFor, [int]$Port, [switch]$Tray)
$ErrorActionPreference = 'Stop'
$folder = Join-Path $App 'data\update'
$old = Join-Path $folder 'old'
$log = Join-Path $folder 'update.log'
$names = 'MyBot.exe', 'runtime', 'mybot', 'templates', 'tools', 'README.md'
function Write-Step($text) { "$(Get-Date -Format s) $text" | Out-File -LiteralPath $log -Append -Encoding utf8 }
function Move-Patiently($from, $to) {  # antivirus may hold a new file for a moment
    for ($n = 1; ; $n++) {
        try { Move-Item -LiteralPath $from -Destination $to; return } catch { if ($n -ge 20) { throw }; Start-Sleep -Milliseconds 500 }
    }
}
$moved = @(); $placed = @()
try {
    Wait-Process -Id $WaitFor -Timeout 60 -ErrorAction SilentlyContinue
    if (Get-Process -Id $WaitFor -ErrorAction SilentlyContinue) { throw 'MyBot did not close' }
    Get-Process adb -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith("$App\", 'OrdinalIgnoreCase') } | Stop-Process -Force
    if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Recurse -Force }
    New-Item -ItemType Directory $old | Out-Null
    foreach ($name in $names) {
        $here = Join-Path $App $name
        if (Test-Path -LiteralPath $here) { Move-Patiently $here (Join-Path $old $name); $moved += $name }
        $new = Join-Path $Fresh $name
        if (Test-Path -LiteralPath $new) { Move-Patiently $new $here; $placed += $name }
    }
    Remove-Item -LiteralPath (Split-Path $Fresh) -Recurse -Force -ErrorAction SilentlyContinue
    Write-Step 'updated'
} catch {
    Write-Step "failed, putting the old version back: $_"
    foreach ($name in $placed) { Remove-Item -LiteralPath (Join-Path $App $name) -Recurse -Force -ErrorAction SilentlyContinue }
    foreach ($name in $moved) { Move-Item -LiteralPath (Join-Path $old $name) -Destination (Join-Path $App $name) -ErrorAction SilentlyContinue }
}
$options = @('--port', "$Port"); if ($Tray) { $options += '--tray' }
Start-Process -FilePath (Join-Path $App 'MyBot.exe') -ArgumentList $options -WorkingDirectory $App
