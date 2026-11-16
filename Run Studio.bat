@echo off
rem Playa Court Studio launcher. Double-click to start; close this window to stop.
rem Uses the Google Sheet when private\config.toml and private\secrets\client_secret.json are
rem here, and local sample data (private\data\) when they are not.
setlocal
cd /d "%~dp0"
title Playa Court Studio
if exist "private\config.toml" if exist "private\secrets\client_secret.json" goto google

echo.
echo  Google files not found, so the Studio is starting in LOCAL mode on sample cards.
echo  To work on the real sheet, copy these from your other machine and start again:
echo    private\config.toml
echo    private\secrets\
echo.
call "tools\studio.bat" --local %*
goto done

:google
call "tools\studio.bat" %*

:done
endlocal
