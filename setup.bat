@echo off
rem ASCII only, like every .bat here (tests/test_setup.py holds them to it): cmd.exe loses its place in a
rem batch file that has other characters in it. In a new console window it ran the second half of a Chinese
rem echo line of this file as a command. What a person reads is printed by tools\install.py, or typed from
rem the UTF-8 text files next to it.
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
rem First run, from a fresh clone to a panel with data (tools\install.py): a virtual environment in .venv,
rem the pinned dependencies of requirements.txt, then the data (python -m cloudpeak setup: set data, tier
rem lists, MetaTFT and Blitz comps, icons). Safe to run again: the .venv is kept, pip installs only what is
rem missing, the data is refreshed. Arguments are passed on to the last step (e.g. setup.bat --set 19).

if exist ".venv\Scripts\python.exe" goto have_venv
set "PY="
py -3.11 -c "import sys" >nul 2>nul && set "PY=py -3.11"
if not defined PY py -3 -c "import sys; raise SystemExit(sys.version_info < (3, 10))" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys; raise SystemExit(sys.version_info < (3, 10))" >nul 2>nul && set "PY=python"
if not defined PY goto no_python
%PY% tools\install.py %*
goto done

:have_venv
".venv\Scripts\python.exe" tools\install.py %*

:done
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%

:no_python
type tools\no-python.txt
pause
exit /b 1
