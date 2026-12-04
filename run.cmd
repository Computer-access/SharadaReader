@echo off
rem ======================================================================
rem  Sharada Reader - RUN : builds once if needed, then starts the reader.
rem  You can drop a document onto this file to open it.
rem ======================================================================
setlocal EnableExtensions
cd /d "%~dp0"
if not exist "build\sharada_native.dll" goto :build
if not exist ".venv\Scripts\pythonw.exe" goto :build
goto :run

:build
set "SHARADA_NOPAUSE=1"
call "%~dp0build.cmd"
if errorlevel 1 ( pause & exit /b 1 )

:run
start "Sharada Reader" ".venv\Scripts\pythonw.exe" -m sharadareader %*
endlocal
