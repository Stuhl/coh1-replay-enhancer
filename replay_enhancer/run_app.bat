@echo off
rem Starts the Replay Enhancer desktop app (64-bit overlay/analysis UI).
setlocal
set "HERE=%~dp0"
set "EXE=%HERE%app\bin\Release\net8.0-windows\replay_enhancer.exe"
if not exist "%EXE%" (
    echo replay_enhancer.exe not built: %EXE%
    echo Run: dotnet build replay_enhancer\app -c Release
    pause
    exit /b 1
)
start "" "%EXE%"
