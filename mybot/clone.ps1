# Presses "Instance", "Clone Instance", "Create" in BlueStacks Multi Instance Manager and waits for the copy.
# Uses UI Automation and window messages, so the mouse and the active window are left alone.
param([string]$Manager, [int]$Seconds)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @'
using System; using System.Runtime.InteropServices;
public class Native {
  [StructLayout(LayoutKind.Sequential)] public struct Rect { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out Rect r);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
'@
[void][Native]::SetProcessDPIAware()
$any = [Windows.Automation.Condition]::TrueCondition
function Get-Main {
  $p = Get-Process HD-MultiInstanceManager -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $p) { return $null }
  $same = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::ProcessIdProperty, $p.Id)
  [Windows.Automation.AutomationElement]::RootElement.FindFirst('Children', $same)
}
function Get-Part([string]$Type, [string]$Name) {
  $main = Get-Main
  if ($main) { foreach ($e in $main.FindAll('Descendants', $any)) {
    if ($e.Current.ControlType.ProgrammaticName -eq "ControlType.$Type" -and (-not $Name -or $e.Current.Name -eq $Name)) { return $e } } }
}
function Wait-Part([string]$Type, [string]$Name, [int]$Secs) {
  $end = (Get-Date).AddSeconds($Secs)
  while ((Get-Date) -lt $end) { $e = Get-Part $Type $Name; if ($e) { return $e }; Start-Sleep -Milliseconds 500 }
  throw "no $Type '$Name'"
}
function Push($e) { $e.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke() }
try {
  Start-Process $Manager
  Push (Wait-Part 'Button' 'Instance' 40)
  $create = $null
  for ($i = 0; $i -lt 6 -and -not $create; $i++) {
    Start-Sleep 2
    $popup = Get-Part 'Window' ''
    if ($popup -and -not (Get-Part 'Button' 'Create')) {   # the second row, "Clone Instance", has no accessible button
      $h = [IntPtr]$popup.Current.NativeWindowHandle; $r = New-Object Native+Rect
      [void][Native]::GetClientRect($h, [ref]$r)
      $at = [IntPtr](([int]($r.B * 0.775) -shl 16) -bor [int]($r.R * 0.47))
      foreach ($m in @(0x200, 0), @(0x201, 1), @(0x202, 0)) { [void][Native]::PostMessage($h, $m[0], [IntPtr]$m[1], $at); Start-Sleep -Milliseconds 120 }
      Start-Sleep 1
    }
    $create = Get-Part 'Button' 'Create'
  }
  if (-not $create) { throw 'the clone window did not open' }
  if (-not $create.Current.IsEnabled) { throw 'Create is disabled' }
  Push $create
  [void](Wait-Part 'ProgressBar' '' 20)
  $end = (Get-Date).AddSeconds($Seconds)
  while (Get-Part 'ProgressBar' '') {
    if ((Get-Date) -gt $end) { throw 'the copy takes too long' }
    'progress'; Start-Sleep 3
  }
  Start-Sleep 3
  'done'; $code = 0
} catch { "$_"; $code = 1 }
if ($code -eq 0) { Get-Process HD-MultiInstanceManager -ErrorAction SilentlyContinue | ForEach-Object { [void]$_.CloseMainWindow() }; Start-Sleep 3 }
exit $code
