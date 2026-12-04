@echo off
rem Removes build output (and the virtual environment with "clean.cmd all").
cd /d "%~dp0"
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
for /d /r %%D in (__pycache__) do if exist "%%D" rmdir /s /q "%%D"
if /i "%~1"=="all" if exist .venv rmdir /s /q .venv
echo Cleaned.
if not "%SHARADA_NOPAUSE%"=="1" pause
