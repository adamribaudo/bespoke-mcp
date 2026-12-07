@echo off
rem Start the locally built Bespoke with its own prefs file, so an installed Bespoke's settings stay
rem untouched. The dev build has no ASIO (that needs the Steinberg SDK), so userprefs-dev.json
rem (in Documents\BespokeSynth) uses "Windows Audio". Extra arguments (e.g. a .bsk) pass through.
rem
rem Bespoke runs from a copy in <checkout>\build\run, refreshed from the build output on every
rem launch. A build never has to replace the exe of a running Bespoke, so you can rebuild while it's
rem open; close and reopen Bespoke to pick the new build up.
rem The checkout is %BESPOKE_SRC%, else a BespokeSynth folder next to this repo.
setlocal
set "SRC=%BESPOKE_SRC%"
if not defined SRC set "SRC=%~dp0..\..\BespokeSynth"
set "OUT=%SRC%\build\Source\BespokeSynth_artefacts\Release"
set "RUN=%SRC%\build\run"
if exist "%OUT%\BespokeSynth.exe" (
   rem retries: a Bespoke that was just closed can take a few seconds to let go of its files
   robocopy "%OUT%" "%RUN%" /MIR /R:10 /W:1 /NJH /NJS /NFL /NDL /NP >nul
   if errorlevel 8 (echo Couldn't update %RUN%: is the dev build of Bespoke still running? Close it and try again. & pause & exit /b 1)
)
if not exist "%RUN%\BespokeSynth.exe" (echo No dev build: run scripts\build-bespoke.cmd first & pause & exit /b 1)
start "" "%RUN%\BespokeSynth.exe" userprefs-dev.json %*
