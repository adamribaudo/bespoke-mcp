@echo off
rem Start an extra Bespoke with no audio device, its bridge on its own port, alongside any other.
rem   scripts\run-bespoke-headless.cmd <bridge port> [patch.bsk]
rem An MCP server reaches it with BESPOKE_MCP_BRIDGE_PORT set to the same port.
rem
rem It loads the patch, else "mcp headless.bsk" in Documents\BespokeSynth\savestate: a patch whose
rem script module runs mcp_bridge.py, so the bridge starts as the patch opens. It uses its own prefs,
rem userprefs-headless.json (made from userprefs-dev.json, with both audio devices "none" and the
rem device type Windows Audio, so it never touches an ASIO driver another Bespoke is using), and runs
rem from its own copy of the build, <checkout>\build\run-headless, so it never holds files that the
rem dev launcher or a build needs. No audio device means nothing plays and MIDI input is ignored:
rem it is for building and editing patches. Needs a build that can run without an audio device.
setlocal
if "%~1"=="" (echo Usage: %~nx0 ^<bridge port^> [patch.bsk] & exit /b 1)
set "BESPOKE_MCP_BRIDGE_PORT=%~1"
set "PATCH=%~2"
set "DATA=%USERPROFILE%\Documents\BespokeSynth"
if not defined PATCH set "PATCH=%DATA%\savestate\mcp headless.bsk"
if not exist "%PATCH%" (echo No patch at %PATCH%: save one with a script module running mcp_bridge.py & exit /b 1)
set "SRC=%BESPOKE_SRC%"
if not defined SRC set "SRC=%~dp0..\..\BespokeSynth"
set "OUT=%SRC%\build\Source\BespokeSynth_artefacts\Release"
set "RUN=%SRC%\build\run-headless"
if exist "%OUT%\BespokeSynth.exe" (
   robocopy "%OUT%" "%RUN%" /MIR /R:2 /W:1 /NJH /NJS /NFL /NDL /NP >nul
   if errorlevel 8 echo Another headless Bespoke is using %RUN%: starting the copy that is there.
)
if not exist "%RUN%\BespokeSynth.exe" (echo No build: run scripts\build-bespoke.cmd first & exit /b 1)
set "PREFS=%DATA%\userprefs-headless.json"
if not exist "%PREFS%" powershell -NoProfile -Command ^
   "$p = Get-Content -Raw '%DATA%\userprefs-dev.json' | ConvertFrom-Json;" ^
   "$p.devicetype = 'Windows Audio'; $p.audio_output_device = 'none'; $p.audio_input_device = 'none';" ^
   "[IO.File]::WriteAllText('%PREFS%', ($p | ConvertTo-Json -Depth 10))" || exit /b 1
start "" /min "%RUN%\BespokeSynth.exe" "%PREFS%" "%PATCH%"
echo Started Bespoke with its bridge on port %BESPOKE_MCP_BRIDGE_PORT% (window minimized).
