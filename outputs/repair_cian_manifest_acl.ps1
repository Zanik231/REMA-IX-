$ErrorActionPreference = 'Stop'
$rootPath = 'C:\SharedFiles\REMA\Parser\media\cian'
$repaired = 0
foreach ($bucket in Get-ChildItem -LiteralPath $rootPath -Directory) {
    foreach ($listing in Get-ChildItem -LiteralPath $bucket.FullName -Directory) {
        $manifestPath = Join-Path $listing.FullName 'manifest.json'
        if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) { continue }
        if ((Get-Acl -LiteralPath $manifestPath).AreAccessRulesProtected) {
            & icacls.exe $manifestPath /reset /q | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "Could not repair manifest access: $manifestPath" }
            $repaired++
        }
    }
}
[pscustomobject]@{Repaired=$repaired; Scope=$rootPath; Files='manifest.json only'} | ConvertTo-Json |
    Out-File -LiteralPath 'C:\SharedFiles\REMA\outputs\cian-manifest-acl-repair.json' -Encoding utf8
