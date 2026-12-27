# Packs MyBot: puts MyBot.exe and "runtime" in this folder, and a copy to move to another PC in dist\MyBot.zip (without your data).
# Needed again only after changing launcher.py or the installed libraries. Editing mybot\*.py just needs MyBot reopened.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (Get-Process MyBot -ErrorAction SilentlyContinue) { throw 'MyBot đang mở. Bấm chuột phải vào biểu tượng ở góc đồng hồ, chọn Thoát hẳn, rồi chạy lại.' }
& .venv\Scripts\python.exe -m PyInstaller --noconfirm --log-level WARN --distpath build\out --workpath build\work mybot.spec
if ($LASTEXITCODE) { throw 'Đóng gói lỗi, xem dòng chữ phía trên.' }

if (Test-Path runtime) { Remove-Item runtime -Recurse -Force }
Copy-Item build\out\MyBot\* . -Recurse -Force

$out = 'dist\MyBot'
if (Test-Path dist) { Remove-Item dist -Recurse -Force }
New-Item -ItemType Directory $out, "$out\tools" | Out-Null
Copy-Item build\out\MyBot\*, mybot, templates, README.md $out -Recurse
Copy-Item tools\adb "$out\tools" -Recurse
Get-ChildItem $out -Recurse -Directory -Filter __pycache__ | Where-Object FullName -NotLike '*\runtime\*' | Remove-Item -Recurse -Force
& "$env:SystemRoot\System32\tar.exe" -a -c -f dist\MyBot.zip -C dist MyBot
if ($LASTEXITCODE) { throw 'Không nén được dist\MyBot.zip.' }
Write-Host 'Xong: MyBot.exe trong thư mục này, bản mang sang máy khác là dist\MyBot.zip'
