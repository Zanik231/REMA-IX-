param([switch]$Check)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$qwenServer = $null
$qwenRoot = Split-Path -Parent $PSScriptRoot
$qwenModel = $env:REMA_OLLAMA_MODEL
$qwenEndpoint = 'http://127.0.0.1:11434'

try {
    $qwenExe = $env:REMA_OLLAMA_EXE
    if (-not $qwenExe) {
        $qwenCommand = Get-Command ollama.exe -ErrorAction SilentlyContinue
        if ($qwenCommand) { $qwenExe = $qwenCommand.Source }
    }
    if (-not $qwenExe) {
        foreach ($qwenCandidate in @(
            "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe",
            "$env:ProgramFiles\Ollama\ollama.exe"
        )) {
            if (Test-Path -LiteralPath $qwenCandidate -PathType Leaf) {
                $qwenExe = $qwenCandidate
                break
            }
        }
    }
    Write-Host "Модель: $qwenModel"
    Write-Host "API для парсера: $qwenEndpoint"
    Write-Host "Vulkan=$env:OLLAMA_VULKAN; устройство=$env:GGML_VK_VISIBLE_DEVICES; контекст=$env:OLLAMA_CONTEXT_LENGTH"
    Write-Host "Параллельных запросов=$env:OLLAMA_NUM_PARALLEL; моделей=$env:OLLAMA_MAX_LOADED_MODELS; резерв VRAM=512 МиБ"
    Write-Host "Flash Attention=$env:OLLAMA_FLASH_ATTENTION; KV=$env:OLLAMA_KV_CACHE_TYPE; keep_alive=$env:OLLAMA_KEEP_ALIVE"
    if ($env:OLLAMA_MODELS) { Write-Host "Каталог моделей: $env:OLLAMA_MODELS" }
    if (-not $qwenExe -or -not (Test-Path -LiteralPath $qwenExe -PathType Leaf)) {
        throw 'Ollama не найден. Установите Ollama или задайте полный путь REMA_OLLAMA_EXE в config\rema_config.bat.'
    }
    Write-Host "Ollama: $qwenExe"
    if ($Check) {
        Write-Host 'Проверка настроек завершена. Сервер, загрузка модели и парсер не запускались.'
        exit 0
    }
    if (-not $qwenModel) { throw 'Не задана REMA_OLLAMA_MODEL.' }
    $qwenPortTest = [System.Net.Sockets.TcpClient]::new()
    try {
        $qwenConnect = $qwenPortTest.ConnectAsync('127.0.0.1', 11434)
        try { [void]$qwenConnect.Wait(700) } catch { }
        if ($qwenPortTest.Connected) {
            throw 'Порт 11434 уже занят. Завершите работающий Ollama, включая значок в трее, и повторите запуск BAT: существующий сервер не получит новые Vulkan-параметры.'
        }
    } finally { $qwenPortTest.Dispose() }
    $qwenLogFolder = Join-Path $qwenRoot 'logs'
    [void](New-Item -ItemType Directory -Path $qwenLogFolder -Force)
    $qwenStamp = Get-Date -Format 'yyyy-MM-dd_HH-mm-ss-fff'
    $qwenOut = Join-Path $qwenLogFolder "qwen_vulkan_$qwenStamp.stdout.log"
    $qwenErr = Join-Path $qwenLogFolder "qwen_vulkan_$qwenStamp.log"
    Write-Host "Запускаю Ollama через Vulkan. Журнал: $qwenErr"
    $qwenServer = Start-Process -FilePath $qwenExe -ArgumentList 'serve' -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $qwenOut -RedirectStandardError $qwenErr
    $qwenReady = $false
    $qwenDeadline = [DateTime]::UtcNow.AddSeconds(60)
    while ([DateTime]::UtcNow -lt $qwenDeadline) {
        if ($qwenServer.HasExited) { throw "Ollama завершился при запуске. Причина в журнале $qwenErr" }
        try {
            $null = Invoke-RestMethod "$qwenEndpoint/api/version" -TimeoutSec 2
            $qwenReady = $true
            break
        } catch { Start-Sleep -Milliseconds 500 }
    }
    if (-not $qwenReady) { throw "API Ollama не запустился за 60 секунд. Журнал: $qwenErr" }
    & $qwenExe --version
    $qwenTags = Invoke-RestMethod "$qwenEndpoint/api/tags" -TimeoutSec 10
    if (-not @($qwenTags.models | Where-Object { $_.name -eq $qwenModel -or $_.name -eq "${qwenModel}:latest" }).Count) {
        Write-Host "Модель $qwenModel отсутствует. Скачиваю через ollama pull..."
        & $qwenExe pull $qwenModel
        if ($LASTEXITCODE -ne 0) { throw 'Не удалось скачать модель. Проверьте доступ к интернету и журнал Ollama.' }
    }
    Write-Host 'Загружаю модель в память. Первый запуск может занять несколько минут...'
    $qwenBody = @{
        model = $qwenModel; stream = $false; keep_alive = '30m'
        options = @{ num_ctx = 4096 }
    } | ConvertTo-Json -Depth 3
    $null = Invoke-RestMethod "$qwenEndpoint/api/generate" -Method Post -ContentType 'application/json' `
        -Body ([System.Text.Encoding]::UTF8.GetBytes($qwenBody)) -TimeoutSec 600
    $qwenStatus = Invoke-RestMethod "$qwenEndpoint/api/ps" -TimeoutSec 10
    $qwenLoaded = @($qwenStatus.models | Where-Object { $_.name -eq $qwenModel -or $_.name -eq "${qwenModel}:latest" })
    if (-not $qwenLoaded.Count -or [long]$qwenLoaded[0].size_vram -le 0) {
        throw "Модель не загружена на GPU. Проверьте драйвер AMD и Vulkan в журнале $qwenErr"
    }
    $qwenGpuLines = @(Get-Content -LiteralPath $qwenErr | Select-String -Pattern 'library=Vulkan|backend=Vulkan|name=Vulkan[0-9]')
    if (-not $qwenGpuLines.Count) {
        throw "Модель использует GPU, но Vulkan не подтверждён журналом. Проверьте $qwenErr"
    }
    $qwenGpuLines | Select-Object -Last 2 | ForEach-Object { Write-Host $_.Line }
    & $qwenExe ps
    Write-Host ''
    Write-Host 'Qwen готов. Можно запускать rema.bat или collect_ru09_cian.bat в другом окне.'
    Write-Host 'Оставьте это окно открытым. Ctrl+C остановит этот экземпляр Ollama.'
    while (-not $qwenServer.HasExited) { Start-Sleep -Seconds 1 }
    if ($qwenServer.ExitCode -ne 0) { throw "Ollama завершился с кодом $($qwenServer.ExitCode). Журнал: $qwenErr" }
} catch {
    Write-Host "Ошибка: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
} finally {
    if ($qwenServer -and -not $qwenServer.HasExited) {
        & "$env:SystemRoot\System32\taskkill.exe" /PID $qwenServer.Id /T /F > $null 2>&1
    }
}
