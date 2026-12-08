@echo off
rem Configure and build BespokeSynth (Release, x64) with VS 2022 and python.org Python 3.12.
rem   scripts\build-bespoke.cmd [path to a BespokeSynth checkout]
rem The checkout defaults to %BESPOKE_SRC%, else a BespokeSynth folder next to this repo.
rem ASIO is built in when Steinberg's ASIO SDK is at %BESPOKE_ASIO_SDK%, else an asiosdk folder next to this repo.
rem Output: <checkout>\build\Source\BespokeSynth_artefacts\Release\BespokeSynth.exe
setlocal
set "SRC=%~1"
if not defined SRC set "SRC=%BESPOKE_SRC%"
if not defined SRC set "SRC=%~dp0..\..\BespokeSynth"
if not exist "%SRC%\Source\ScriptModule_PythonInterface.i" (echo No BespokeSynth checkout at %SRC% & exit /b 1)
findstr /c:"\"save_patch\"" "%SRC%\Source\ScriptModule_PythonInterface.i" >nul || (echo %SRC% lacks the extended scripting API: check out its scripting-api branch & exit /b 1)
set "PYROOT=%LOCALAPPDATA%\Programs\Python\Python312"
set "ASIO=%BESPOKE_ASIO_SDK%"
if not defined ASIO set "ASIO=%~dp0..\..\asiosdk"
for %%i in ("%ASIO%") do set "ASIO=%%~fi"
if exist "%ASIO%\common\asio.h" (echo Building with ASIO from %ASIO%) else (echo No ASIO SDK at %ASIO%: building without ASIO & set "ASIO=")
for /f "usebackq tokens=*" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSDIR=%%i"
if not defined VSDIR (echo Visual Studio with the C++ workload not found & exit /b 1)
call "%VSDIR%\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
cd /d "%SRC%" || exit /b 1
rem Configure every time: it is quick after the first run, and it recovers from a failed one.
cmake -Bbuild -G "Visual Studio 17 2022" -A x64 -DCMAKE_BUILD_TYPE=Release -DBESPOKE_PYTHON_ROOT="%PYROOT%" -DBESPOKE_ASIO_SDK_LOCATION="%ASIO%" || exit /b 1
cmake --build build --config Release --target BespokeSynth --parallel || exit /b 1
echo Built: %CD%\build\Source\BespokeSynth_artefacts\Release\BespokeSynth.exe
