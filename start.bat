@echo off
cd /d "%~dp0"
title Listen Along (keep this window open)
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY set "PY=python"
%PY% listen_along.py
pause
