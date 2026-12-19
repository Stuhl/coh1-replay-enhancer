# Deploys the built Replay Enhancer shim (dsound.dll) into the game directory.
# Close Company of Heroes first: the game holds dsound.dll open while running.
param(
    [string]$GameDir = "e:\SteamLibrary\steamapps\common\Company of Heroes Relaunch"
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$built = Join-Path $here "shim\build-msvc\Release\dsound.dll"
$target = Join-Path $GameDir "dsound.dll"

if (-not (Test-Path $built)) {
    throw "Shim not built: $built (run cmake --build replay_enhancer/shim/build-msvc --config Release)"
}
if (Get-Process RelicCOH -ErrorAction SilentlyContinue) {
    throw "RelicCOH.exe is running. Close the game before deploying dsound.dll."
}
if (-not (Test-Path (Join-Path $GameDir "dsound.dll.original"))) {
    Write-Warning "dsound.dll.original not found; make sure you have a backup of the original DLL."
}
Copy-Item $built $target -Force
Write-Output "Deployed $built -> $target"
