# Launch the port, send keys, then report its windows (including error dialog text).
# Usage: powershell -File gametest.ps1 -Keys "{ENTER}","{ENTER}" -Wait 40
param([string[]]$Keys = @(), [int]$Wait = 30, [int]$StartDelay = 6, [int]$KeyDelay = 3)
Add-Type @"
using System; using System.Text; using System.Runtime.InteropServices; using System.Collections.Generic;
public class GameWin { public delegate bool EP(IntPtr h, IntPtr l);
[DllImport("user32.dll")] public static extern bool EnumWindows(EP cb, IntPtr l);
[DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr p, EP cb, IntPtr l);
[DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
public static List<string> Get(uint pid){ var r=new List<string>(); EnumWindows((h,l)=>{ uint p; GetWindowThreadProcessId(h,out p); if(p==pid && IsWindowVisible(h)){ var s=new StringBuilder(1024); GetWindowText(h,s,1024); r.Add("TOP: "+s.ToString()); EnumChildWindows(h,(c,l2)=>{ var t=new StringBuilder(1024); GetWindowText(c,t,1024); if(t.Length>0) r.Add("  child: "+t.ToString()); return true;}, IntPtr.Zero);} return true;}, IntPtr.Zero); return r; } }
"@
$p = Start-Process -FilePath "C:\nvgt\nvgt.exe" -ArgumentList "manamon1.nvgt" -WorkingDirectory "E:\manamon1-nvgt\game" -PassThru
Start-Sleep -Seconds $StartDelay
$ws = New-Object -ComObject WScript.Shell
foreach ($k in $Keys) {
    $null = $ws.AppActivate($p.Id)
    Start-Sleep -Milliseconds 300
    $ws.SendKeys($k)
    Start-Sleep -Seconds $KeyDelay
}
Start-Sleep -Seconds $Wait
"alive: " + (-not $p.HasExited) + "  responding: " + $p.Responding
[GameWin]::Get([uint32]$p.Id)
Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
