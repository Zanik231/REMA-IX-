param([switch]$Preview,[switch]$Install)
$ErrorActionPreference='Stop'
$root = $PSScriptRoot
$framework = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319"
$work = Join-Path $env:LOCALAPPDATA 'REMA\Build'
$null=New-Item -ItemType Directory -Force -Path $work
$dotnet = "$env:ProgramFiles\dotnet\dotnet.exe"
$compiler = Get-ChildItem -LiteralPath "$env:ProgramFiles\dotnet\sdk" -Directory |
    Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' } |
    Sort-Object { [Version]$_.Name } -Descending | Select-Object -First 1
if(!$compiler){ throw 'Build requires .NET SDK 8 or later' }
$csc = Join-Path $compiler.FullName 'Roslyn\bincore\csc.dll'
$refs = foreach ($dll in @('mscorlib','System','System.Core','System.Xml','System.Xaml','System.ServiceProcess','System.Web.Extensions','WPF\PresentationFramework','WPF\PresentationCore','WPF\WindowsBase')) {"/r:$framework\$dll.dll"}
$src = foreach ($file in @('App.cs','Pages.cs','Ui.cs','Data.cs','Server.cs','ServicePage.cs','Statistics.cs')) {Join-Path $root $file}
$options=@('/noconfig','/nostdlib+','/nologo','/langversion:10.0','/codepage:65001','/deterministic+','/optimize+')
Push-Location -LiteralPath $work
try {
    & $dotnet $csc @options @refs @src "$root\Verify.cs" /target:exe /out:Verify.exe
    if($LASTEXITCODE){throw 'Test compilation failed'}
    if($Preview){ & "$work\Verify.exe" $work preview }else{ & "$work\Verify.exe" $work }
    if($LASTEXITCODE){throw 'UI tests failed'}
    & $dotnet $csc @options @refs @src "$root\Program.cs" /target:winexe /win32icon:app.ico '/out:REMA Parser.exe'
    if($LASTEXITCODE){throw 'Build failed'}
    $output=Join-Path (Split-Path -Parent $root) 'REMA Parser.exe'
    Copy-Item -LiteralPath "$work\REMA Parser.exe" -Destination $output -Force
    if($Install){
        $local=Join-Path $env:LOCALAPPDATA 'REMA\Parser'
        $null=New-Item -ItemType Directory -Force -Path $local
        $exe=Join-Path $local 'REMA Parser.exe'
        Copy-Item -LiteralPath "$work\REMA Parser.exe" -Destination $exe -Force
        $desktop=[Environment]::GetFolderPath('DesktopDirectory')
        $link=Join-Path $desktop 'REMA Parser.lnk'
        $shell=New-Object -ComObject WScript.Shell
        $shortcut=$shell.CreateShortcut($link)
        if((Test-Path -LiteralPath $link) -and $shortcut.TargetPath -ne $exe){throw 'Another desktop shortcut uses this name'}
        $shortcut.TargetPath=$exe
        $shortcut.WorkingDirectory=$local
        $shortcut.IconLocation="$exe,0"
        $shortcut.Save()
        Write-Output $link
    }
    Write-Output $output
} finally {Pop-Location}
