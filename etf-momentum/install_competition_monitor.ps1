# Register an interactive, least-privilege task for this Windows user.
[CmdletBinding()]
param([datetime]$At = [datetime]::Today.AddHours(7))

$ErrorActionPreference = 'Stop'
$python = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe')).Path
$entry = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '15_monitor_competition.py')).Path
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$name = 'ETF-Momentum-Competition-Close'
$action = New-ScheduledTaskAction -Execute $python -Argument ('"{0}" --notify' -f $entry) -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 30) -ExecutionTimeLimit (New-TimeSpan -Minutes 25)
$existing = Get-ScheduledTask | Where-Object { $_.TaskPath -eq '\' -and $_.TaskName -eq $name }
if ($existing -and ($existing.Actions.Execute -ne $python -or $existing.Actions.Arguments -ne $action.Arguments -or $existing.Principal.UserId -ne $user)) {
    throw 'Another task already owns this name. Registration stopped.'
}
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Get-ScheduledTaskInfo -TaskName $name | Select-Object TaskName, NextRunTime, LastTaskResult
