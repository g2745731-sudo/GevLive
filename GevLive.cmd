@echo off
setlocal
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
set "P=%USERPROFILE%\AppData\Local\Programs\Python\Python312\python.exe"
if not exist "%P%" set "P=python.exe"
"%P%" -B -X utf8 "%~dp0app.py" %*
if errorlevel 1 (
 echo.
 echo GevLive stopped with an error. Check README.md.
 if "%~1"=="" pause
 exit /b 1
)
endlocal