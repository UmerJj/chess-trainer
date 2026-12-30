@echo off
title Chess Trainer
cd /d "%~dp0"
python -c "import aiohttp" 2>nul
if errorlevel 1 (
  echo Chess Trainer needs Python 3.11 or newer with the aiohttp package.
  echo To add aiohttp, run this in this folder:
  echo     python -m pip install -r requirements.txt
  pause
  exit /b 1
)
python app.py
if errorlevel 1 pause
