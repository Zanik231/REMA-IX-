$ErrorActionPreference = 'Stop'
$ownedParsers = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -match '^python(?:\d+(?:\.\d+)*)?\.exe$' -and
    $_.CommandLine -match '(?:^|\s|[\\/])refresh_cian_screenshots\.py(?:\s|$)'
})
foreach ($parserProcess in $ownedParsers) {
    Stop-Process -Id $parserProcess.ProcessId -Force
    [pscustomobject]@{StoppedParserProcess=$parserProcess.ProcessId} | ConvertTo-Json -Compress
}
