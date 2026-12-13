@echo off
rem AstroNebulaEngine CLI wrapper.
rem Pins the interpreter: the project needs Python 3.14 (cv2 lives there).
rem The default "python" on PATH is 3.12 and has no cv2.

setlocal
set "HERE=%~dp0"
set "PY=C:\Python314\python.exe"

if not exist "%PY%" (
  echo [ane] Python 3.14 not found at %PY%
  echo [ane] Edit this file and set PY to your 3.14 interpreter.
  exit /b 1
)

"%PY%" "%HERE%ane_cli.py" %*
exit /b %ERRORLEVEL%
