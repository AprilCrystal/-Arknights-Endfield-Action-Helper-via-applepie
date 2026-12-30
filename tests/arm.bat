@echo off
setlocal
cd /d "%~dp0.."
if /i "%VSCMD_ARG_TGT_ARCH%"=="x64" goto test
for /f "tokens=*" %%i in ('"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath') do call "%%i\VC\Auxiliary\Build\vcvars64.bat" >nul
:test
if /i "%~1"=="--prepared" goto compile
python tests\replay.py %*
if errorlevel 1 exit /b 1
:compile
cl /nologo /utf-8 /O2 /MT /EHsc /std:c++17 /W4 /WX tests\channel.cpp /Fo:bin\channel.obj /Fe:bin\channel.exe
if errorlevel 1 exit /b 1
cl /nologo /utf-8 /O2 /MT /EHsc /std:c++17 /W4 /WX ArmPreview.cpp /Fo:bin\ArmPreview.obj /Fe:bin\ArmPreview.exe
if errorlevel 1 exit /b 1
if exist bin\stream-replay.txt for %%i in (bin\stream-replay.txt) do if %%~zi GTR 0 (
    cl /nologo /utf-8 /O2 /MT /EHsc /std:c++17 /W4 /WX tests\large.cpp /Fo:bin\large.obj /Fe:bin\large.exe
    if errorlevel 1 exit /b 1
    bin\large.exe
    if errorlevel 1 exit /b 1
    cl /nologo /utf-8 /O2 /MT /EHsc /std:c++17 /W4 /WX tests\large_stream.cpp /Fo:bin\large_stream.obj /Fe:bin\large_stream.exe
    if errorlevel 1 exit /b 1
    bin\large_stream.exe
    if errorlevel 1 exit /b 1
)
cl /nologo /utf-8 /O2 /MT /EHsc /std:c++17 /W4 /WX tests\arm.cpp /Fo:bin\arm.obj /Fe:bin\arm.exe
if errorlevel 1 exit /b 1
if /i "%~1"=="--prepared" if exist bin\live-poses.txt goto live
bin\arm.exe
exit /b %errorlevel%
:live
bin\arm.exe bin\replay.txt bin\live-poses.txt
exit /b %errorlevel%
