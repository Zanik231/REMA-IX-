Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('chrome.exe','msedge.exe','firefox.exe') -and $_.CommandLine -notmatch '--type=' } | ForEach-Object {
    $debugPort = if ($_.CommandLine -match '--remote-debugging-port[= ](\d+)') { $Matches[1] } else { $null }
    [pscustomobject]@{ Browser=$_.Name; SessionId=$_.SessionId; Path=$_.ExecutablePath; DebugPort=$debugPort }
} | ConvertTo-Json
