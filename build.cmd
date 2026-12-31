@echo off
rem ======================================================================
rem  Sharada Reader - BUILD
rem  1. finds GCC (MinGW-w64 / MSYS2) and Python
rem  2. creates the .venv virtual environment and installs requirements
rem  3. compiles the C core (build\sharada_native.dll) and its test program
rem  Double-click it, or run "build.cmd native" to compile only the C code.
rem ======================================================================
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
title Sharada Reader - Build
echo.
echo ===== Sharada Reader : build =====

rem ---------- GCC ----------
where gcc >nul 2>nul
if errorlevel 1 (
    for %%D in ("C:\msys64\mingw64\bin" "C:\msys64\ucrt64\bin" "C:\msys64\clang64\bin" "C:\mingw64\bin" "C:\w64devkit\bin" "C:\TDM-GCC-64\bin" "C:\Strawberry\c\bin" "%LOCALAPPDATA%\Programs\w64devkit\bin") do (
        if not defined GCC_DIR if exist "%%~D\gcc.exe" set "GCC_DIR=%%~D"
    )
    if defined GCC_DIR set "PATH=!GCC_DIR!;!PATH!"
)
where gcc >nul 2>nul
if errorlevel 1 (
    echo [ERROR] GCC was not found.
    echo         Install MSYS2 ^(https://www.msys2.org^) and run in the MSYS2 shell:
    echo             pacman -S mingw-w64-x86_64-gcc
    echo         or add your MinGW-w64 "bin" folder to PATH, then run build.cmd again.
    goto :fail
)
for /f "delims=" %%V in ('gcc -dumpversion') do set "GCC_VER=%%V"
for /f "delims=" %%V in ('gcc -dumpmachine') do set "GCC_TARGET=%%V"
echo [ok] GCC !GCC_VER! (!GCC_TARGET!)

rem ---------- compile the C core ----------
if not exist build mkdir build
rem A running Sharada Reader keeps the DLL locked; renaming it is allowed, so move it aside.
del /q build\sharada_native.old*.dll >nul 2>nul
if exist build\sharada_native.dll (
    ren build\sharada_native.dll sharada_native.old%RANDOM%.dll >nul 2>nul
    if exist build\sharada_native.dll (
        echo [ERROR] build\sharada_native.dll is in use. Close Sharada Reader and build again.
        goto :fail
    )
)
set "SRC=native\src\sharada_common.c native\src\sharada_export.c native\src\sharada_rtf.c native\src\sharada_analyze.c native\src\sharada_search.c native\src\sharada_indic.c native\src\sharada_image.c native\src\sharada_secure.c native\src\sharada_braille.c"
set "CFLAGS=-O2 -std=c11 -Wall -Wextra -Wno-unused-parameter -Inative\include -Inative\src"
echo [..] compiling build\sharada_native.dll
gcc %CFLAGS% -shared -o build\sharada_native.dll %SRC% -static -static-libgcc -lcrypt32 -lm
if errorlevel 1 ( echo [ERROR] native library build failed & goto :fail )
echo [..] compiling build\test_native.exe
gcc %CFLAGS% -o build\test_native.exe native\tests\test_native.c %SRC% -static -lcrypt32 -lm
if errorlevel 1 ( echo [ERROR] native test build failed & goto :fail )
echo [ok] C core built

rem ---------- liblouis (braille translation, LGPL) ----------
rem Sharada Reader brings its own liblouis: the official 64-bit release from
rem github.com/liblouis/liblouis, checked with SHA-256, in data\liblouis (it goes into the
rem installer). A copy taken from NVDA or an older release is replaced.
set "LIBLOUIS_VERSION=3.40.0"
set "LIBLOUIS_SHA256=3a72c502598f3eff4692a26421754491818b280f6b8f858ef148baaa1d076bb6"
set "LOUIS_HAVE="
if exist "data\liblouis\liblouis.dll" if exist "data\liblouis\VERSION.txt" set /p LOUIS_HAVE=<"data\liblouis\VERSION.txt"
if not "!LOUIS_HAVE!"=="%LIBLOUIS_VERSION%" (
    echo [..] downloading liblouis %LIBLOUIS_VERSION% from github.com/liblouis
    powershell -NoProfile -ExecutionPolicy Bypass -File "tools\get_liblouis.ps1" -Version %LIBLOUIS_VERSION% -Sha256 %LIBLOUIS_SHA256% -Dest "data\liblouis"
    if errorlevel 1 echo [WARNING] liblouis could not be downloaded ^(see above^).
)
if exist "data\liblouis\liblouis.dll" (
    echo [ok] liblouis in data\liblouis
) else (
    echo [WARNING] liblouis is missing: braille ^(BRF^) export needs data\liblouis.
    echo           Connect to the internet and run build.cmd again.
)

rem ---------- pandoc (File, Convert files; GPL) ----------
rem A pandoc installed on this computer is copied into data\pandoc, which goes into the
rem installer. Without it Sharada Reader offers to download pandoc when a file is converted.
if not exist "data\pandoc\pandoc.exe" (
    set "PANDOC_DIR="
    for /f "delims=" %%P in ('where pandoc 2^>nul') do if not defined PANDOC_DIR set "PANDOC_DIR=%%~dpP"
    for %%D in ("%LOCALAPPDATA%\Pandoc" "%ProgramFiles%\Pandoc") do (
        if not defined PANDOC_DIR if exist "%%~D\pandoc.exe" set "PANDOC_DIR=%%~D\"
    )
    if defined PANDOC_DIR if exist "!PANDOC_DIR!pandoc.exe" (
        echo [..] copying pandoc from !PANDOC_DIR!
        if not exist "data\pandoc" mkdir "data\pandoc"
        copy /y "!PANDOC_DIR!pandoc.exe" "data\pandoc\" >nul
        if exist "!PANDOC_DIR!COPYRIGHT.txt" copy /y "!PANDOC_DIR!COPYRIGHT.txt" "data\pandoc\" >nul
        if exist "!PANDOC_DIR!COPYING.rtf" copy /y "!PANDOC_DIR!COPYING.rtf" "data\pandoc\" >nul
    )
)
if exist "data\pandoc\pandoc.exe" (
    echo [ok] pandoc in data\pandoc
) else (
    echo [note] pandoc not found: Sharada Reader offers to download it when a file is converted.
)

if /i "%~1"=="native" goto :done

rem ---------- Python ----------
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY ( where py >nul 2>nul && set "PY=py -3" )
if not defined PY (
    echo [ERROR] Python 3 was not found. Install it from https://www.python.org ^(64-bit^).
    goto :fail
)
for /f "delims=" %%B in ('!PY! -c "import struct;print(struct.calcsize('P')*8)"') do set "PY_BITS=%%B"
echo !GCC_TARGET! | findstr /i "x86_64" >nul
if errorlevel 1 ( set "GCC_BITS=32" ) else ( set "GCC_BITS=64" )
if not "!PY_BITS!"=="!GCC_BITS!" (
    echo [WARNING] Python is !PY_BITS!-bit but GCC builds !GCC_BITS!-bit code. They must match.
)

if not exist ".venv\Scripts\python.exe" (
    echo [..] creating virtual environment .venv
    !PY! -m venv --system-site-packages .venv
    if errorlevel 1 ( echo [ERROR] could not create .venv & goto :fail )
)
fc /b requirements.txt .venv\requirements.stamp >nul 2>nul
if errorlevel 1 (
    echo [..] installing Python packages ^(first time only, needs internet^)
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
    if errorlevel 1 ( echo [ERROR] pip install failed & goto :fail )
    copy /y requirements.txt .venv\requirements.stamp >nul
)
echo [ok] Python environment ready

rem ---------- NVDA controller client: lets Sharada Reader speak through NVDA ----------
if not exist "lib\nvdaControllerClient64.dll" ".venv\Scripts\python.exe" -c "import accessible_output2,os,shutil;shutil.copy(os.path.join(os.path.dirname(accessible_output2.__file__),'lib','nvdaControllerClient64.dll'),'lib')" >nul 2>nul
if exist "lib\nvdaControllerClient64.dll" (
    echo [ok] NVDA controller client in lib
) else (
    echo [WARNING] lib\nvdaControllerClient64.dll is missing: NVDA will not hear page changes.
)

:done
echo ===== build finished successfully =====
if not "%SHARADA_NOPAUSE%"=="1" pause
endlocal & exit /b 0

:fail
echo ===== build FAILED =====
if not "%SHARADA_NOPAUSE%"=="1" pause
endlocal & exit /b 1
