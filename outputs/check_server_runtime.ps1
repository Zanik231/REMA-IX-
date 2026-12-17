$ErrorActionPreference = 'Continue'
$report = [ordered]@{}
$report.CheckedAt = (Get-Date).ToString('s')
$report.DockerCommand = @(Get-Command docker,dockerd,containerd,wsl -ErrorAction SilentlyContinue | Select-Object Name,Source)
$report.Services = @(Get-CimInstance Win32_Service | Where-Object { $_.Name -match 'docker|container|postgres|caddy|nginx|landscope|wsl|lxss|vmcompute' -or $_.DisplayName -match 'docker|container|postgres|caddy|nginx|landscope' } | Select-Object Name,DisplayName,State,StartMode)
$report.Processes = @(Get-Process | Where-Object { $_.ProcessName -match 'docker|container|postgres|caddy|nginx|python|uvicorn|node|wsl|vmmem' } | Select-Object Id,ProcessName,Path)
$report.Listeners = @(Get-NetTCPConnection -State Listen | Where-Object LocalPort -In 80,443,8000,8080,5432,2375,2376 | ForEach-Object { [pscustomobject]@{Address=$_.LocalAddress; Port=$_.LocalPort; Process=(Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName; Pid=$_.OwningProcess} })
$knownPaths = @('C:\Program Files\Docker','C:\ProgramData\Docker','C:\ProgramData\DockerDesktop','C:\docker','C:\tools\docker','C:\Program Files\containerd')
$report.DockerPaths = @($knownPaths | ForEach-Object { [pscustomobject]@{Path=$_; Exists=(Test-Path -LiteralPath $_)} })
$report.HostFolders = @(Get-ChildItem C:\ -Directory -ErrorAction SilentlyContinue | Select-Object Name)
$report.VirtualMachines = @(if (Get-Command Get-VM -ErrorAction SilentlyContinue) { Get-VM -ErrorAction SilentlyContinue | Select-Object Name,State,Status })
$report.VmNetwork = @(if (Get-Command Get-VMNetworkAdapter -ErrorAction SilentlyContinue) { Get-VMNetworkAdapter -VMName 'LandScope-Docker' -ErrorAction SilentlyContinue | Select-Object VMName,SwitchName,IPAddresses,MacAddress })
$report.HyperVFiles = @(Get-ChildItem 'C:\HyperV' -File -Recurse -ErrorAction SilentlyContinue | Where-Object Extension -In '.ps1','.cmd','.bat','.txt','.md','.json','.yaml','.yml' | Select-Object FullName)
$report.SshFiles = @(Get-ChildItem "$env:USERPROFILE\.ssh" -File -ErrorAction SilentlyContinue | Select-Object Name)
$report.HyperVRoot = @(Get-ChildItem 'C:\HyperV' -Force -ErrorAction SilentlyContinue | Select-Object Name,Mode)
$report.Nat = @(Get-NetNat -ErrorAction SilentlyContinue | Select-Object Name,InternalIPInterfaceAddressPrefix,Active)
$report.NatMappings = @(Get-NetNatStaticMapping -ErrorAction SilentlyContinue | Select-Object ExternalIPAddress,ExternalPort,InternalIPAddress,InternalPort,Protocol)
$report.CaddyProcess = @(Get-CimInstance Win32_Process -Filter "Name='caddy_windows_amd64.exe'" | Select-Object ProcessId,CommandLine)
$report.KnownSshHosts = @(Get-Content "$env:USERPROFILE\.ssh\known_hosts" -ErrorAction SilentlyContinue | ForEach-Object { ($_ -split ' ')[0] } | Select-Object -Unique)
$report.CaddyRouting = @(Get-Content 'C:\HyperV\Caddyfile' -ErrorAction SilentlyContinue | Where-Object { $_ -match 'reverse_proxy|file_server|root |172\.28|handle|respond|https?://' })
$report.VmIsoNames = @(Get-ChildItem 'C:\HyperV\ISO' -ErrorAction SilentlyContinue | Select-Object Name)
$report.VmKeyComment = ((Get-Content 'C:\HyperV\landscope_vm_key.pub' -ErrorAction SilentlyContinue) -split ' ' | Select-Object -Skip 2) -join ' '
$report.DockerEnvironmentVariableNames = @(Get-ChildItem Env: | Where-Object Name -Match 'DOCKER|CONTAINER' | Select-Object -ExpandProperty Name)
$report | ConvertTo-Json -Depth 5 | Out-File -LiteralPath 'C:\SharedFiles\REMA\outputs\server-runtime-check.json' -Encoding utf8
