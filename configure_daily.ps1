[CmdletBinding(SupportsShouldProcess)]
param(
    [string]$TaskName = 'Bili Special Follow Daily',
    [string]$PythonPath = 'python'
)

$ErrorActionPreference = 'Stop'
$task = Get-ScheduledTask -TaskPath '\' -TaskName $TaskName
$scriptPath = Join-Path $PSScriptRoot 'bili_special_follow.py'
$batchPath = Join-Path $PSScriptRoot 'run_daily.bat'
$arguments = '-B "{0}" --yesterday --no-save --strict-push' -f $scriptPath

# 仅更新本目录对应的日报任务，保留原触发时间和运行账户。
$old = $task.Actions[0]
$batchMatch = $old.Execute.Trim('"') -eq $batchPath -and !$old.Arguments
$cmdMatch = (Split-Path $old.Execute -Leaf) -eq 'cmd.exe' -and $old.Arguments -eq ('/d /c ""{0}""' -f $batchPath)
if ($task.Actions.Count -ne 1 -or !($batchMatch -or $cmdMatch -or $old.Arguments -eq $arguments)) {
    throw 'Task action does not match this Bili Focus directory.'
}
if ($task.State -eq 'Running') { throw 'Task is running.' }

# 在配置时解析解释器绝对路径，定时执行时无需依赖环境变量。
$python = (Get-Command $PythonPath -CommandType Application | Select-Object -First 1).Source
& $python -B $scriptPath --help | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Python validation failed.' }
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $PSScriptRoot
$settings = $task.Settings
$settings.RestartInterval = 'PT10M'
$settings.RestartCount = 3
if ($PSCmdlet.ShouldProcess($TaskName, "Pin $python and retry 3 times at 10-minute intervals")) {
    Set-ScheduledTask -TaskPath '\' -TaskName $TaskName -Action $action -Settings $settings | Out-Null
    $saved = Get-ScheduledTask -TaskPath '\' -TaskName $TaskName
    if ($saved.Actions[0].Execute -ne $python -or $saved.Actions[0].Arguments -ne $arguments -or
        $saved.Settings.RestartCount -ne 3 -or $saved.Settings.RestartInterval -ne 'PT10M') {
        throw 'Task verification failed.'
    }
    Write-Output "OK: $TaskName ($python)"
}
