@echo off
rem ======================================================================
rem  Sharada Reader - INSTALLER : build, test, make SharadaReader.exe, make the setup
rem  Result: dist\SharadaReader-<version>-setup.exe
rem    installer.cmd          build + all tests + installer
rem    installer.cmd notest   skip the tests (faster)
rem  Needs NSIS 3 (https://nsis.sourceforge.io  or  winget install NSIS.NSIS).
rem  PyInstaller is installed into .venv automatically when missing.
rem  Tesseract and OCR languages are not put into the setup: users download
rem  them inside Sharada Reader (OCR menu, OCR settings), which keeps the setup small.
rem ======================================================================
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title Sharada Reader - Build installer
set "SHARADA_NOPAUSE_SAVED=%SHARADA_NOPAUSE%"
set "SHARADA_NOPAUSE=1"
set "PY=.venv\Scripts\python.exe"

rem ---------- 1. build and test ----------
if /i "%~1"=="notest" (
    call "%~dp0build.cmd"
) else (
    call "%~dp0test.cmd"
)
if errorlevel 1 ( echo [ERROR] build or tests failed - no installer made. & goto :fail )

echo.
echo ===== Sharada Reader : installer =====

rem ---------- 2. NSIS ----------
set "MAKENSIS="
for /f "delims=" %%M in ('where makensis 2^>nul') do if not defined MAKENSIS set "MAKENSIS=%%M"
for %%D in ("%ProgramFiles(x86)%\NSIS" "%ProgramFiles%\NSIS" "%LOCALAPPDATA%\Programs\NSIS" "C:\msys64\mingw64\bin") do (
    if not defined MAKENSIS if exist "%%~D\makensis.exe" set "MAKENSIS=%%~D\makensis.exe"
)
if not defined MAKENSIS (
    echo [ERROR] NSIS was not found. Install NSIS 3 from https://nsis.sourceforge.io
    echo         or run:  winget install NSIS.NSIS   then run installer.cmd again.
    goto :fail
)
echo [ok] NSIS: !MAKENSIS!

rem ---------- 3. PyInstaller ----------
"%PY%" -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo [..] installing PyInstaller into .venv ^(needs internet^)
    "%PY%" -m pip install --disable-pip-version-check -q pyinstaller
    if errorlevel 1 ( echo [ERROR] could not install PyInstaller & goto :fail )
)

rem ---------- 4. icon, version, SharadaReader.exe ----------
"%PY%" installer\prepare.py
if errorlevel 1 goto :fail
call build\version.cmd
echo [..] making SharadaReader.exe ^(PyInstaller, about a minute^)
if exist dist\SharadaReader rmdir /s /q dist\SharadaReader
"%PY%" -m PyInstaller --noconfirm --clean --log-level ERROR --distpath dist --workpath build\pyinstaller installer\sharadareader.spec
if errorlevel 1 ( echo [ERROR] PyInstaller failed & goto :fail )
if not exist dist\SharadaReader\SharadaReader.exe ( echo [ERROR] dist\SharadaReader\SharadaReader.exe missing & goto :fail )
echo [ok] dist\SharadaReader\SharadaReader.exe
call "%~dp0sign.cmd" dist\SharadaReader\SharadaReader.exe
if errorlevel 1 goto :fail

if not exist data\liblouis\liblouis.dll (
    echo [ERROR] data\liblouis is missing: the setup must contain the braille translator.
    echo         Run build.cmd while connected to the internet ^(it downloads liblouis^).
    goto :fail
)

rem ---------- 5. setup.exe ----------
echo [..] making the setup with NSIS
"!MAKENSIS!" /V2 /DVERSION=%SHARADA_VERSION% installer\sharadareader.nsi
if errorlevel 1 ( echo [ERROR] NSIS failed & goto :fail )
echo [ok] dist\SharadaReader-%SHARADA_VERSION%-setup.exe
call "%~dp0sign.cmd" dist\SharadaReader-%SHARADA_VERSION%-setup.exe
if errorlevel 1 goto :fail
echo ===== installer finished successfully =====
set "SHARADA_NOPAUSE=%SHARADA_NOPAUSE_SAVED%"
if not "%SHARADA_NOPAUSE%"=="1" pause
endlocal & exit /b 0

:fail
echo ===== installer FAILED =====
set "SHARADA_NOPAUSE=%SHARADA_NOPAUSE_SAVED%"
if not "%SHARADA_NOPAUSE%"=="1" pause
endlocal & exit /b 1
