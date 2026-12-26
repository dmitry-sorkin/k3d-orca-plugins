<#
.SYNOPSIS
Build the K3D collection wheel and update a local OrcaSlicer installation.

.PARAMETER PluginsRoot
OrcaSlicer's plugin directory. Defaults to the current user's OrcaSlicer
profile. A separate profile directory can be supplied for testing.
#>
[CmdletBinding()]
param(
    [string] $PluginsRoot = (Join-Path $env:APPDATA 'OrcaSlicer\orca_plugins')
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot

# Serialize the build as well as the swap so two local runs cannot replace
# each other's wheel while it is being read.
$installLock = [System.Threading.Mutex]::new($false, 'Local\K3DKalibratorsInstall')
$lockAcquired = $false
try {
    $lockAcquired = $installLock.WaitOne([TimeSpan]::FromSeconds(15))
    if (-not $lockAcquired) { throw 'Another K3D build and install is still running.' }

    Push-Location -LiteralPath $projectRoot
    try {
        $wheelPath = & uv run --frozen python -B tools/build_wheel.py plugins/k3d-kalibrators --out build/wheels/k3d-kalibrators
        if ($LASTEXITCODE -ne 0) { throw "Wheel build failed with exit code $LASTEXITCODE." }
        $wheel = Get-Item -LiteralPath $wheelPath
    } finally {
        Pop-Location
    }

    $pluginRoot = (Get-Item -LiteralPath $PluginsRoot).FullName
    $pluginPath = Join-Path $pluginRoot 'k3d_kalibrators'
    [System.IO.Directory]::CreateDirectory($pluginPath) | Out-Null
    $pluginDirectory = Get-Item -LiteralPath $pluginPath -Force
    if ($pluginDirectory.FullName -ne $pluginPath -or ($pluginDirectory.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Unexpected plugin directory: $pluginPath"
    }

    $destination = Join-Path $pluginPath $wheel.Name
    $wheelHash = (Get-FileHash -LiteralPath $wheel.FullName).Hash
    $previousWheels = @(Get-ChildItem -LiteralPath $pluginPath -File -Filter 'k3d_kalibrators-*.whl')
    $matchesCurrentBuild = $previousWheels.Count -eq 1 -and $previousWheels[0].Name -eq $wheel.Name -and (
        (Get-FileHash -LiteralPath $destination).Hash -eq $wheelHash
    )

    # A loaded plugin can still read its extracted resources. When Orca
    # is open, let its own "Delete cache and reload" action replace them.
    $orcaRunning = [bool](Get-Process -Name 'orca-slicer' -ErrorAction SilentlyContinue)
    $cachePath = Join-Path $pluginPath '__whl_extracted__'
    $oldEntries = @()
    if (-not $matchesCurrentBuild) { $oldEntries += $previousWheels }
    if (-not $orcaRunning -and (Test-Path -LiteralPath $cachePath)) {
        $extraction = Get-Item -LiteralPath $cachePath -Force
        if (-not $extraction.PSIsContainer -or (Resolve-Path -LiteralPath $cachePath).ProviderPath -ne $cachePath) {
            throw "Unexpected wheel extraction: $cachePath"
        }
        $oldEntries += $extraction
    }

    foreach ($entry in $oldEntries) {
        if ($entry.FullName -ne (Join-Path $pluginPath $entry.Name) -or
            ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Unexpected path in the plugin directory: $($entry.FullName)"
        }
    }

    $transactionId = [guid]::NewGuid().ToString('N')
    $stagedWheel = Join-Path $pluginPath ".$($wheel.Name).$transactionId.tmp"
    $backup = $null
    if ($oldEntries.Count) {
        $tempRoot = (Resolve-Path -LiteralPath $env:TEMP).ProviderPath
        $backup = Join-Path $tempRoot "k3d-kalibrators-backup-$transactionId"
        New-Item -ItemType Directory -Path $backup | Out-Null
        if ((Resolve-Path -LiteralPath $backup).ProviderPath -ne $backup) { throw "Unexpected backup path: $backup" }
    }

    $moved = @()
    $published = $false
    try {
        if (-not $matchesCurrentBuild) {
            Copy-Item -LiteralPath $wheel.FullName -Destination $stagedWheel
            if ((Get-FileHash -LiteralPath $stagedWheel).Hash -ne $wheelHash) { throw 'Staged wheel checksum mismatch.' }
        }
        foreach ($entry in $oldEntries) {
            Move-Item -LiteralPath $entry.FullName -Destination (Join-Path $backup $entry.Name)
            $moved += $entry
        }
        if (-not $matchesCurrentBuild) {
            Move-Item -LiteralPath $stagedWheel -Destination $destination
            $published = $true
        }
        if ((Get-FileHash -LiteralPath $destination).Hash -ne $wheelHash) { throw 'Installed wheel checksum mismatch.' }
    } catch {
        if ($published) { Move-Item -LiteralPath $destination -Destination $stagedWheel }
        foreach ($entry in $moved) {
            Move-Item -LiteralPath (Join-Path $backup $entry.Name) -Destination $entry.FullName
        }
        throw
    } finally {
        if (Test-Path -LiteralPath $stagedWheel -PathType Leaf) { Remove-Item -LiteralPath $stagedWheel }
    }

    Write-Output "Verified wheel: $destination"
    if ($backup) { Write-Output "Backup: $backup" }
    if ($orcaRunning) {
        Write-Output 'OrcaSlicer is open. When ready, right-click k3d-kalibrators in Plugins and choose Delete cache and reload.'
    }
} finally {
    if ($lockAcquired) { $installLock.ReleaseMutex() }
    $installLock.Dispose()
}
