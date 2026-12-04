@echo off
rem ======================================================================
rem  Sharada Reader - TEST : builds (if needed) then runs the C and Python tests
rem ======================================================================
setlocal EnableExtensions
cd /d "%~dp0"
title Sharada Reader - Tests
set "SHARADA_NOPAUSE_SAVED=%SHARADA_NOPAUSE%"
set "SHARADA_NOPAUSE=1"
call "%~dp0build.cmd"
if errorlevel 1 goto :fail

echo.
echo ===== C core tests =====
build\test_native.exe
if errorlevel 1 goto :fail

echo.
echo ===== Python tests =====
".venv\Scripts\python.exe" -m unittest discover -s tests -t . -v
if errorlevel 1 goto :fail

echo.
echo ===== ALL TESTS PASSED =====
set "SHARADA_NOPAUSE=%SHARADA_NOPAUSE_SAVED%"
if not "%SHARADA_NOPAUSE%"=="1" pause
endlocal & exit /b 0

:fail
echo.
echo ===== TESTS FAILED =====
set "SHARADA_NOPAUSE=%SHARADA_NOPAUSE_SAVED%"
if not "%SHARADA_NOPAUSE%"=="1" pause
endlocal & exit /b 1
