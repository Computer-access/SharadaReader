@echo off
rem ======================================================================
rem  Sharada Reader - ONE CLICK: build + test + run
rem ======================================================================
setlocal EnableExtensions
cd /d "%~dp0"
title Sharada Reader - Build, test and run
set "SHARADA_NOPAUSE=1"
call "%~dp0test.cmd"
if errorlevel 1 (
    echo Tests failed - the reader was not started.
    pause
    exit /b 1
)
call "%~dp0run.cmd" %*
echo Sharada Reader started.
timeout /t 3 >nul
endlocal
