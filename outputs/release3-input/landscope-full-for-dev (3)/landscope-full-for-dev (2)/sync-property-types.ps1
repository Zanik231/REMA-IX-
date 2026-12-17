param(
    [string]$Destination = (Join-Path $PSScriptRoot 'frontend')
)

$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'Parser/rema_parser/property_types.json'
if (-not (Test-Path -LiteralPath $source)) { throw "Справочник не найден: $source" }
$entries = Get-Content -LiteralPath $source -Raw -Encoding UTF8 | ConvertFrom-Json
$required = @('nonresidential', 'office', 'retail', 'warehouse', 'industrial', 'business', 'building')
foreach ($key in $required) {
    if (-not ($entries | Where-Object { $_.key -eq $key -and $_.name -and $null -ne $_.aliases })) {
        throw "В справочнике отсутствует категория: $key"
    }
}
$dataDir = Join-Path $Destination 'data'
New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
Copy-Item -LiteralPath $source -Destination (Join-Path $dataDir 'property_types.json') -Force
Write-Host "Справочник категорий опубликован: $dataDir"
