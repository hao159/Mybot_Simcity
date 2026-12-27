# Fetches Google's adb (Android SDK Platform-Tools) into tools\adb. It is not kept in the repository.
$ErrorActionPreference = 'Stop'
$to = Join-Path $PSScriptRoot 'adb'
$tmp = Join-Path ([IO.Path]::GetTempPath()) "platform-tools-$PID"
New-Item -ItemType Directory $tmp, $to -Force | Out-Null
Invoke-WebRequest 'https://dl.google.com/android/repository/platform-tools-latest-windows.zip' -OutFile "$tmp\pt.zip" -UseBasicParsing
Expand-Archive "$tmp\pt.zip" $tmp
foreach ($name in 'adb.exe', 'AdbWinApi.dll', 'AdbWinUsbApi.dll', 'NOTICE.txt') { Copy-Item "$tmp\platform-tools\$name" $to -Force }
Remove-Item $tmp -Recurse -Force
