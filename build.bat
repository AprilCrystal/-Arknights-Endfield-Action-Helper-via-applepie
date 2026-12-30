@echo off
setlocal
set "sdk_dir=%~1"
if not defined sdk_dir set "sdk_dir=%~dp0..\ApplepieManager\sdk"
if not "%~2"=="" (
    echo Usage: build.bat [path-to-ApplepieManager-sdk]
    exit /b 2
)
for %%I in ("%sdk_dir%") do set "sdk_dir=%%~fI"
if not exist "%sdk_dir%\applepie_client.h" (
    echo [ERROR] ApplepieManager SDK headers not found in "%sdk_dir%".
    exit /b 1
)

if /i "%VSCMD_ARG_TGT_ARCH%"=="x64" goto compile
if defined VSCMD_ARG_TGT_ARCH (
    echo [ERROR] Open a fresh PowerShell or an x64 Developer Command Prompt.
    exit /b 1
)
set "vswhere=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%vswhere%" goto no_compiler
for /f "usebackq delims=" %%I in (`"%vswhere%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "vs_install=%%I"
if not defined vs_install goto no_compiler
call "%vs_install%\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 goto no_compiler

:compile
where cl >nul 2>nul
if errorlevel 1 goto no_compiler
if not exist "%~dp0bin" mkdir "%~dp0bin" || exit /b 1
if not exist "%~dp0captures" mkdir "%~dp0captures" || exit /b 1
set "trace_dir=%~dp0captures"
set "trace_dir=%trace_dir:\=/%"
cl /nologo /utf-8 /O2 /MT /LD /EHsc /std:c++17 /W4 /WX /external:I"%sdk_dir%" /external:W0 ^
    /D"ACTIONMOD_CAPTURE_DIR=L\"%trace_dir%\"" ^
    "%~dp0ModMain.cpp" /Fo"%~dp0bin\ModMain.obj" /Fe"%~dp0bin\ActionModProbe.dll" ^
    /link user32.lib /MACHINE:X64 /INCREMENTAL:NO
if errorlevel 1 exit /b 1
echo [OK] "%~dp0bin\ActionModProbe.dll"
exit /b 0

:no_compiler
echo [ERROR] MSVC x64 is unavailable. Open an x64 Developer Command Prompt.
exit /b 1
