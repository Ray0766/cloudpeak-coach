@echo off
rem ASCII only (see setup.bat): the line for a folder that is not set up yet is typed from tools\no-venv.txt.
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run
type tools\no-venv.txt
pause
exit /b 1
:run
".venv\Scripts\python.exe" -m cloudpeak live
pause
