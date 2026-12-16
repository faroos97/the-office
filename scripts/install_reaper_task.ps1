# Registers NexaWebDev-OfficeReaper: every 10 minutes, hidden, closes finished agents
# started by `agent.py new` (see reaper.py). Remove: Unregister-ScheduledTask NexaWebDev-OfficeReaper
$vbs = 'C:\Users\faroo\Documents\PORTFOLIO\system\run_hidden.vbs'
$ps1 = Join-Path $PSScriptRoot 'run_reaper.ps1'
$action = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument "`"$vbs`" `"$ps1`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 10)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'NexaWebDev-OfficeReaper' -Action $action -Trigger $trigger `
    -Settings $settings -Force | Out-Null
