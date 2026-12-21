@echo off
setlocal
cd /d "%~dp0"
title Listen Along setup
echo ==========================================
echo   Listen Along setup (Windows)
echo ==========================================
echo.
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY ( python --version >nul 2>nul && set "PY=python" )
if not defined PY (
  echo Python isn't installed. Installing it with winget...
  winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
  echo.
  echo Python installed. Close this window and run setup.bat again.
  pause
  exit /b
)
echo [1/4] Installing spotify_monitor...
%PY% -m pip install --upgrade --quiet spotify_monitor
if errorlevel 1 ( echo pip install failed. & pause & exit /b )

echo.
echo [2/4] Spotify login cookie (lets Listen Along see your friend activity)
if exist ".env" findstr /b "SP_DC_COOKIE=" ".env" >nul 2>nul && ( echo Already saved. & goto cid )
if exist "%ProgramFiles%\Mozilla Firefox\firefox.exe" (
  echo Log in at https://open.spotify.com in Firefox, CLOSE Firefox, then press any key.
  pause >nul
  %PY% -m spotify_monitor --import-browser-cookie --browser firefox --env-file .env
) else (
  echo In Chrome or Edge: open https://open.spotify.com and log in, press F12,
  echo Application, Cookies, https://open.spotify.com, copy the value of sp_dc.
  %PY% -m spotify_monitor --set-sp-dc --env-file .env
)

:cid
echo.
echo [3/4] Your Spotify developer app (see README, step 2)
if exist "config.json" ( echo config.json already exists. & goto login )
set /p CID=Paste your Client ID: 
echo {"client_id": "%CID%"}> config.json

:login
echo.
echo [4/4] Log in to your developer app (a browser window opens: click Agree)
%PY% listen_along.py login
echo.
echo ==========================================
echo   Done. Double-click start.bat to run it.
echo ==========================================
pause
