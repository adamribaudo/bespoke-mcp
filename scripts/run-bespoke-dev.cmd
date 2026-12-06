@echo off
rem Start a locally built Bespoke with its own prefs file, so the stock install's settings stay
rem untouched. The dev build has no ASIO (that needs the Steinberg SDK), so userprefs-dev.json
rem (in Documents\BespokeSynth) uses "Windows Audio". Extra arguments (e.g. a .bsk) pass through.
rem The checkout is %BESPOKE_SRC%, else a BespokeSynth folder next to this repo.
setlocal
set "SRC=%BESPOKE_SRC%"
if not defined SRC set "SRC=%~dp0..\..\BespokeSynth"
set "EXE=%SRC%\build\Source\BespokeSynth_artefacts\Release\BespokeSynth.exe"
if not exist "%EXE%" (echo No dev build at %EXE%: run scripts\build-bespoke.cmd first & exit /b 1)
start "" "%EXE%" userprefs-dev.json %*
