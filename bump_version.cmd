@echo off
rem ======================================================================
rem  Sharada Reader - RAISE THE VERSION NUMBER
rem  Asks for the new number (like 4.6.0), writes it into
rem  sharadareader\config.py, native\src\sharada_common.c and CHANGELOG.md,
rem  then commits and pushes to main. After that, make a GitHub release
rem  whose tag is v and the same number (v4.6.0).
rem  You can also give the number: bump_version.cmd 4.6.0
rem ======================================================================
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title Sharada Reader - Raise the version
echo.
echo ===== Sharada Reader : raise the version number =====

rem ---------- git and Python ----------
where git >nul 2>nul
if errorlevel 1 (
    echo [ERROR] git was not found. Install Git for Windows, then run bump_version.cmd again.
    goto :fail
)
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY (
    where py >nul 2>nul
    if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
    where python >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo [ERROR] Python was not found. Run build.cmd once, then run bump_version.cmd again.
    goto :fail
)

rem ---------- on main, up to date, nothing half done ----------
for /f "delims=" %%B in ('git rev-parse --abbrev-ref HEAD') do set "BRANCH=%%B"
if /i not "!BRANCH!"=="main" if /i not "!BRANCH!"=="master" (
    echo [ERROR] You are on the branch !BRANCH!. Releases are made from main.
    echo         Type: git checkout main     then run bump_version.cmd again.
    goto :fail
)
git diff --quiet HEAD -- sharadareader\config.py native\src\sharada_common.c CHANGELOG.md
if errorlevel 1 (
    echo [ERROR] config.py, sharada_common.c or CHANGELOG.md has changes that are not committed.
    echo         Commit them or undo them first, then run bump_version.cmd again.
    goto :fail
)
echo [..] getting the latest main from GitHub
git pull --ff-only
if errorlevel 1 (
    echo [ERROR] git pull failed. Check your internet connection, or the messages above.
    goto :fail
)

for /f "delims=" %%V in ('%PY% tools\bump_version.py --current') do set "OLD=%%V"
echo [ok] The current version is !OLD!

rem ---------- the new number ----------
set "NEW=%~1"
if not defined NEW set /p "NEW=Type the new version number, like 4.6.0, and press Enter: "
if not defined NEW (
    echo [ERROR] No number was typed. Nothing was changed.
    goto :fail
)
set "NEW=!NEW: =!"
if /i "!NEW:~0,1!"=="v" set "NEW=!NEW:~1!"

%PY% tools\bump_version.py !NEW!
if errorlevel 1 (
    echo         Nothing was changed.
    goto :fail
)

rem ---------- commit and push ----------
git commit -m "Version !NEW!" -- sharadareader\config.py native\src\sharada_common.c CHANGELOG.md
if errorlevel 1 (
    echo [ERROR] git commit failed. The files are changed but not committed.
    goto :fail
)
git push
if errorlevel 1 (
    echo [ERROR] git push failed. The change is committed on this computer only.
    echo         Type: git push     when the internet works again.
    goto :fail
)

echo.
echo [ok] Version !NEW! is on GitHub.
echo      Next: on GitHub, make a release with the tag v!NEW!
echo      The build then adds SharadaReader-!NEW!-setup.exe to that release.
if not defined SHARADA_NOPAUSE pause
endlocal
exit /b 0

:fail
echo.
if not defined SHARADA_NOPAUSE pause
endlocal
exit /b 1
