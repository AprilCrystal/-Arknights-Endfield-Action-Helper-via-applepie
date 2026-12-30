@echo off
setlocal
cd /d "%~dp0"
if /i "%VSCMD_ARG_TGT_ARCH%"=="x64" goto test
for /f "tokens=*" %%i in ('"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath') do call "%%i\VC\Auxiliary\Build\vcvars64.bat" >nul
:test
if /i "%~1"=="--existing" goto host
call build.bat
if errorlevel 1 exit /b 1
:host
set "ap=..\ApplepieManager"
python tests\replay.py
if errorlevel 1 exit /b 1
cl /nologo /utf-8 /O2 /MT /EHsc /std:c++17 /W4 /WX /external:I"%ap%\sdk" /external:W0 /c tests\offline.cpp /Fo:bin\offline.obj
if errorlevel 1 exit /b 1
cl /nologo /utf-8 /O2 /MT /EHsc /std:c++17 /W3 /I"%ap%\deps\minhook_lib\include" ^
    bin\offline.obj %ap%\src\hub_core.cpp %ap%\src\hub_shared.cpp %ap%\src\hub_runtime.cpp ^
    %ap%\src\hub_pointers.cpp %ap%\src\hub_windows.cpp %ap%\src\hub_lifecycle.cpp %ap%\src\hub_config.cpp ^
    %ap%\deps\minhook_lib\lib\libMinHook.x64.lib user32.lib comctl32.lib ^
    /Fo"bin\\" /Fe:bin\offline.exe /link /INCREMENTAL:NO /LTCG
if errorlevel 1 exit /b 1
bin\offline.exe
if errorlevel 1 exit /b 1
python tests\drive_view.py
if errorlevel 1 exit /b 1
call tests\arm.bat --prepared
if errorlevel 1 exit /b 1
python -B tests\rig_lengths.py
if errorlevel 1 exit /b 1
python -B tests\stream_wave.py --mirrored
if errorlevel 1 exit /b 1
if exist tests\test_report.py python -m unittest discover -s tests
if errorlevel 1 exit /b 1
exit /b 0
