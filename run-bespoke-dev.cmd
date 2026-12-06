@echo off
rem Start the locally built Bespoke with its own prefs file, so the stock install's settings stay
rem untouched. The dev build has no ASIO (that needs the Steinberg SDK), so userprefs-dev.json
rem (in Documents\BespokeSynth) uses "Windows Audio". Extra arguments (e.g. a .bsk) pass through.
start "" "%~dp0..\build\Source\BespokeSynth_artefacts\Release\BespokeSynth.exe" userprefs-dev.json %*
