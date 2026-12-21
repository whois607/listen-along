@echo off
cd /d "%~dp0"
title Listen Along - developer app login
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY set "PY=python"
echo Close the main Listen Along window first if it is open.
%PY% listen_along.py login
echo.
echo Done. Now double-click start.bat
pause
