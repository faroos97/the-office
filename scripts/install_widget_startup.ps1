<#
Open the second brain widget when you sign in to Windows.

    powershell -ExecutionPolicy Bypass -File scripts\install_widget_startup.ps1
    powershell -ExecutionPolicy Bypass -File scripts\install_widget_startup.ps1 -Remove

Creates one scheduled task, SecondBrainWidget, for the current user only and without
administrator rights. It is separate from the task that runs the server, and it starts the
widget only: the floor manager starts when you click its button. The widget itself refuses
to open twice. Remove it with -Remove; a widget that is already open stays open.
#>
param([switch]$Remove, [int]$DelaySeconds = 10)
$ErrorActionPreference = 'Stop'
$name = 'SecondBrainWidget'
if ($Remove) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "Removed: $name no longer starts with Windows."
    } else { Write-Host "Nothing to remove." }
    exit 0
}
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $python)) {
    throw "Missing $python. Run: python -m venv .venv; .venv\Scripts\pip install -r requirements-widget.txt"
}
$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $python -Argument 'widget.py' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$trigger.Delay = "PT${DelaySeconds}S"
$who = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$how = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $who `
    -Settings $how -Force | Out-Null
Write-Host "Installed: $name opens the widget $DelaySeconds seconds after you sign in."
