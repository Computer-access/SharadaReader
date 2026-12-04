@echo off
rem ======================================================================
rem  Sharada Reader - SIGN : signs the files given on the command line with
rem  Windows signtool (Authenticode, SHA-256, RFC 3161 time stamp).
rem    sign.cmd dist\SharadaReader\SharadaReader.exe dist\SharadaReader-3.0.0-setup.exe
rem  The certificate comes from ONE of these environment variables:
rem    SHARADA_SIGN_PFX=<file.pfx>  and  SHARADA_SIGN_PASSWORD=<password>
rem    SHARADA_SIGN_THUMBPRINT=<SHA-1 thumbprint of a certificate in the store>
rem  Optional: SHARADA_SIGN_TIMESTAMP (default http://timestamp.digicert.com)
rem  Without a certificate nothing is signed (exit code 0). installer.cmd calls
rem  this file. For free signing of open-source releases see docs\CODE_SIGNING.md.
rem ======================================================================
setlocal EnableExtensions EnableDelayedExpansion
if "%~1"=="" ( echo usage: sign.cmd file [file ...] & exit /b 2 )
rem The shared variables of all programs (CODESIGN_PFX / CODESIGN_PASSWORD / CODESIGN_SHA1 /
rem CODESIGN_TIMESTAMP) are used when the SHARADA_ ones are not set.
if not defined SHARADA_SIGN_PFX if defined CODESIGN_PFX set "SHARADA_SIGN_PFX=!CODESIGN_PFX!"
if not defined SHARADA_SIGN_PASSWORD if defined CODESIGN_PASSWORD set "SHARADA_SIGN_PASSWORD=!CODESIGN_PASSWORD!"
if not defined SHARADA_SIGN_THUMBPRINT if defined CODESIGN_SHA1 set "SHARADA_SIGN_THUMBPRINT=!CODESIGN_SHA1!"
if not defined SHARADA_SIGN_TIMESTAMP if defined CODESIGN_TIMESTAMP set "SHARADA_SIGN_TIMESTAMP=!CODESIGN_TIMESTAMP!"
if not defined SHARADA_SIGN_PFX if not defined SHARADA_SIGN_THUMBPRINT (
    echo [..] no signing certificate set ^(see docs\CODE_SIGNING.md^) - files left unsigned
    exit /b 0
)
set "SIGNTOOL="
for /f "delims=" %%S in ('where signtool 2^>nul') do if not defined SIGNTOOL set "SIGNTOOL=%%S"
if not defined SIGNTOOL (
    for /f "delims=" %%S in ('dir /b /s "%ProgramFiles(x86)%\Windows Kits\10\bin\*signtool.exe" 2^>nul ^| findstr /i "\\x64\\"') do set "SIGNTOOL=%%S"
)
if not defined SIGNTOOL (
    echo [ERROR] signtool.exe was not found. Install the Windows SDK ^(Signing Tools^).
    exit /b 1
)
if not defined SHARADA_SIGN_TIMESTAMP set "SHARADA_SIGN_TIMESTAMP=http://timestamp.digicert.com"
if defined SHARADA_SIGN_PFX (
    set "CERT=/f "!SHARADA_SIGN_PFX!" /p "!SHARADA_SIGN_PASSWORD!""
) else (
    set "CERT=/sha1 !SHARADA_SIGN_THUMBPRINT!"
)
for %%F in (%*) do (
    "!SIGNTOOL!" sign !CERT! /fd SHA256 /tr "%SHARADA_SIGN_TIMESTAMP%" /td SHA256 /d "Sharada Reader" "%%~F"
    if errorlevel 1 ( echo [ERROR] signing %%~F failed & exit /b 1 )
    echo [ok] signed %%~F
)
endlocal & exit /b 0
