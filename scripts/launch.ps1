param(
    [switch] $CheckOnly,
    [switch] $Batch,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]] $Files
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$initialLocation = (Get-Location).Path
Set-Location -LiteralPath $root
$runtime = Join-Path $env:LOCALAPPDATA 'ArchAerial\GeoTIFF'
$prefix = Join-Path $runtime 'env'
$managed = Join-Path $prefix 'python.exe'
$env:PYTHONDONTWRITEBYTECODE = '1'
$probeArgs = @()
if ($Batch) { $probeArgs += '--batch' }

foreach ($file in @('scripts\check_runtime.py', 'scripts\environment.yml', 'geotiff\inject_georeference.py',
                     'gui\__main__.py', 'gui\assets\aallc-circle.png', 'inject_georeference.py')) {
    if (!(Test-Path -LiteralPath (Join-Path $root $file) -PathType Leaf)) {
        throw "Missing $file. Extract the entire project folder before launching."
    }
}

function Test-GeoRuntime([string] $Executable) {
    if (!$Executable -or !(Test-Path -LiteralPath $Executable -PathType Leaf)) { return $false }
    $ErrorActionPreference = 'Continue'
    try {
        & $Executable -B "$PSScriptRoot\check_runtime.py" @probeArgs 2>$null | Out-Null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

function Install-GeoRuntime {
    $ProgressPreference = 'SilentlyContinue'
    New-Item -Force -ItemType Directory -Path $runtime | Out-Null
    $tool = Join-Path $runtime 'micromamba.exe'
    $hash = 'F8B4284BD4EB1134122EAF93B3EA6C7BE567E596DE5829E1A6F478E34E41974A'
    if (!(Test-Path -LiteralPath $tool) -or (Get-FileHash -LiteralPath $tool).Hash -ne $hash) {
        $download = "$tool.$PID.tmp"
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-0/micromamba-win-64.exe' -OutFile $download
            if ((Get-FileHash -LiteralPath $download).Hash -ne $hash) {
                throw 'Installer checksum mismatch.'
            }
            Move-Item -LiteralPath $download -Destination $tool -Force
        } finally {
            if (Test-Path -LiteralPath $download) { Remove-Item -LiteralPath $download }
        }
    }
    $env:MAMBA_ROOT_PREFIX = Join-Path $runtime 'mamba'
    $action = @('create')
    if (Test-Path -LiteralPath "$prefix\conda-meta\history") {
        $action = @('install', '--force-reinstall')
    }
    & $tool @action --no-rc -y -p $prefix -f "$PSScriptRoot\environment.yml"
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check network access to conda-forge and relaunch.' }
}

function Enable-GeoRuntime {
    $env:PYTHONNOUSERSITE = '1'
    $env:PYTHONHOME = $null
    $env:PYTHONPATH = $null
    $env:QT_PLUGIN_PATH = $null
    $env:QT_QPA_PLATFORM_PLUGIN_PATH = $null
    $env:PROJ_LIB = $null
    $env:GDAL_DRIVER_PATH = $null
    $env:PATH = "$prefix;$prefix\Library\bin;$prefix\Scripts;$env:PATH"
    $env:PROJ_DATA = "$prefix\Library\share\proj"
    $env:GDAL_DATA = "$prefix\Library\share\gdal"
}

function Initialize-GeoRuntime {
    Enable-GeoRuntime
    # Concurrent launches share the same private installation.
    $lock = New-Object System.Threading.Mutex($false, 'Local\ArchAerial.GeoTIFF.Setup')
    $acquired = $false
    try {
        try {
            $acquired = $lock.WaitOne([TimeSpan]::FromMinutes(15))
        } catch [System.Threading.AbandonedMutexException] {
            $acquired = $true
        }
        if (!$acquired) { throw 'Setup is still running in another window. Retry after it completes.' }
        if (Test-GeoRuntime $managed) { return }
        Write-Host 'Setting up private Python, GDAL, NumPy and PySide6. The first download can take several minutes...'
        Install-GeoRuntime
        & $managed -B "$PSScriptRoot\check_runtime.py" @probeArgs
        if ($LASTEXITCODE -ne 0) { throw 'Installed environment failed the runtime check. See the error above.' }
    } finally {
        if ($acquired) { $lock.ReleaseMutex() }
        $lock.Dispose()
    }
}

Write-Host 'Checking GeoTIFF dependencies...'
$python = $null
$arcgis = "$env:ProgramFiles\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"
$candidates = @("$root\.venv\Scripts\python.exe")
if ($Batch) { $candidates += $arcgis }
$candidates += Get-Command python.exe -All -ErrorAction SilentlyContinue |
    Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -ExpandProperty Source
if (!$Batch) { $candidates += $arcgis }
foreach ($candidate in $candidates) {
    if (Test-GeoRuntime $candidate) {
        $python = $candidate
        break
    }
}
if (!$python) {
    Initialize-GeoRuntime
    $python = $managed
}
Write-Host "Ready: $python"
if ($CheckOnly) { exit 0 }
Set-Location -LiteralPath $initialLocation
if ($Batch) {
    & $python -B "$root\inject_georeference.py" @Files
    exit $LASTEXITCODE
}
$pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
if (!$Files -and (Test-Path -LiteralPath $pythonw)) {
    Start-Process -FilePath $pythonw -ArgumentList '-B -m gui' -WorkingDirectory $root
} else {
    Set-Location -LiteralPath $root
    $Files = foreach ($file in $Files) {
        if ([IO.Path]::IsPathRooted($file)) { $file } else { Join-Path $initialLocation $file }
    }
    & $python -B -m gui @Files
    exit $LASTEXITCODE
}
