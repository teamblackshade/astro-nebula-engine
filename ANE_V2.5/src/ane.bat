@echo off
rem AstroNebulaEngine CLI wrapper.
rem Needs Python 3.14 with the project dependencies.
rem Set ANE_PYTHON to choose the interpreter; otherwise the Python launcher (3.14) or python on PATH is used.

setlocal
set "HERE=%~dp0"
if defined ANE_PYTHON (
  "%ANE_PYTHON%" "%HERE%ane_cli.py" %*
  exit /b %ERRORLEVEL%
)
py -3.14 -c "import sys" >nul 2>nul
if not errorlevel 1 (
  py -3.14 "%HERE%ane_cli.py" %*
  exit /b %ERRORLEVEL%
)
python "%HERE%ane_cli.py" %*
exit /b %ERRORLEVEL%
