# Lets the paired phone reach phone.py over your own tailnet: HTTPS, tailnet only, never
# Funnel, and no port open on the local network. Shows what it would do; nothing changes
# without -Apply.
#   powershell -File scripts\serve_phone.ps1           what would change
#   powershell -File scripts\serve_phone.ps1 -Apply    add this one port
#   powershell -File scripts\serve_phone.ps1 -Undo     remove this one port
# Every other port of `tailscale serve` is compared before and after, and must not move.
param([int]$Https = 8445, [int]$Port = 8795, [switch]$Apply, [switch]$Undo)
$ErrorActionPreference = 'Stop'
$ts = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
if (-not (Test-Path $ts)) { $ts = 'tailscale' }

function Read-Serve {
    $raw = (& $ts serve status --json) -join "`n"
    if ($LASTEXITCODE -ne 0) { throw 'tailscale serve status failed. Is Tailscale running?' }
    if (-not $raw.Trim()) { $raw = '{}' }
    $raw | ConvertFrom-Json
}
# One line per thing served: "port | address | target"
function Get-Lines($cfg) {
    $out = @()
    if ($cfg.Web) {
        foreach ($w in $cfg.Web.PSObject.Properties) {
            foreach ($h in $w.Value.Handlers.PSObject.Properties) {
                $out += '{0} | {1}{2} | {3}' -f $w.Name.Split(':')[-1], $w.Name, $h.Name, ($h.Value | ConvertTo-Json -Compress)
            }
        }
    }
    if ($cfg.TCP) { foreach ($t in $cfg.TCP.PSObject.Properties) { $out += '{0} | tcp | {1}' -f $t.Name, ($t.Value | ConvertTo-Json -Compress) } }
    if ($cfg.AllowFunnel) { foreach ($f in $cfg.AllowFunnel.PSObject.Properties) { $out += '{0} | FUNNEL | {1}' -f $f.Name.Split(':')[-1], $f.Value } }
    @($out | Sort-Object)
}
function Get-Others($lines) { (@($lines | Where-Object { $_ -notmatch "^$Https \|" })) -join "`n" }

$before = Get-Lines (Read-Serve)
$mine = @($before | Where-Object { $_ -match "^$Https \|" })
$target = "http://127.0.0.1:$Port"
Write-Host "Served now:"; $before | ForEach-Object { Write-Host "  $_" }
if ($mine -and -not ($mine -match [regex]::Escape("127.0.0.1:$Port"))) {
    throw "Port $Https already serves something else. Choose another one with -Https."
}
if ($Undo) { $do = @('serve', "--https=$Https", 'off') } else { $do = @('serve', '--bg', "--https=$Https", $target) }
if ($Undo -and -not $mine) { Write-Host "Nothing to remove on $Https."; exit 0 }
if (-not ($Apply -or $Undo)) { Write-Host "`nWould run: tailscale $($do -join ' ')`nNothing was changed. Run again with -Apply."; exit 0 }

& $ts @do | Out-Null
if ($LASTEXITCODE -ne 0) { throw "tailscale $($do -join ' ') failed." }
$after = Get-Lines (Read-Serve)
if ((Get-Others $before) -ne (Get-Others $after)) { throw 'Another served port changed. Compare with the list above.' }
if (@($after | Where-Object { $_ -match "^$Https \| FUNNEL" })) { throw "Funnel is on for $Https. Turn it off." }
Write-Host "`nDone. Served now:"; $after | ForEach-Object { Write-Host "  $_" }
