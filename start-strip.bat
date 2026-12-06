@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
rem The strip window over the game by hand (live opens it by itself while a game is on); the panel must be running.
".venv\Scripts\python.exe" -m cloudpeak strip open
pause
