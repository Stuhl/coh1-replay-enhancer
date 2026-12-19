# Starts the Replay Enhancer desktop app (the 64-bit overlay/analysis UI).
# The app watches for RelicCOH.exe on its own; start it before or after the game.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = Join-Path $here "app\bin\Release\net8.0-windows\replay_enhancer.exe"

if (-not (Test-Path $exe)) {
    throw "replay_enhancer.exe not built: $exe (run: dotnet build replay_enhancer/app -c Release)"
}
Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe)
Write-Output "Started $exe"
