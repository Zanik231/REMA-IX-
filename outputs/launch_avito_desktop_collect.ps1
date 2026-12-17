$taskName = 'CodexAvitoDesktopCollect'
$taskAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath cmd.exe -ArgumentList ''/c C:\SharedFiles\REMA\outputs\avito_firefox_collect.cmd'' -WindowStyle Hidden -Wait"'
$taskPrincipal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value) -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $taskName -Action $taskAction -Principal $taskPrincipal -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
