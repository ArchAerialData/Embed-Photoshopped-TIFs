@echo off
setlocal
if "%~1"=="" (
    call "%~dp0Launch GeoTIFF.cmd"
    exit /b
)
title GeoTIFF Georeference Injector
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\launch.ps1" -Batch %*
set "RESULT=%ERRORLEVEL%"
if /I not "%AUTO_GEO_TIF_NO_PAUSE%"=="1" pause
exit /b %RESULT%
