@echo off
rem Orchestrator installation for Windows: double-click this file.
rem It looks for Python 3.10 or newer and starts install.py. If Python is missing,
rem it explains what to do, offers winget (after asking) and opens the official download page.
setlocal
cd /d "%~dp0"
set "URL=https://www.python.org/downloads/"
set "PYEXE="
rem "python" can be a shortcut to the Microsoft Store that does not run Python: test each one.
where py >nul 2>nul && py -3 -c "import sys" >nul 2>nul && set "PYEXE=py -3"
if not defined PYEXE where python >nul 2>nul && python -c "import sys" >nul 2>nul && set "PYEXE=python"
if not defined PYEXE goto nopython
%PYEXE% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if errorlevel 1 goto oldpython
%PYEXE% "%~dp0install.py" %*
set "CODE=%ERRORLEVEL%"
goto finish

:oldpython
echo.
echo Orchestrator needs Python 3.10 or newer. The Python on this computer is too old.
goto offer

:nopython
echo.
echo Python is not installed. Orchestrator needs Python 3.10 or newer.

:offer
set "CODE=1"
where winget >nul 2>nul || goto page
echo.
echo Python can be installed now with: winget install Python.Python.3.12
rem Only an explicit y or yes runs winget. No answer (end of input) means no; anything else asks again.
:ask
set "ANSWER="
set /p "ANSWER=Install Python 3.12 now? [y/n] "
if not defined ANSWER goto page
set "ANSWER=%ANSWER:"=%"
if /i "%ANSWER%"=="n" goto page
if /i "%ANSWER%"=="no" goto page
if /i "%ANSWER%"=="y" goto winget
if /i "%ANSWER%"=="yes" goto winget
echo Please type y (yes) or n (no).
goto ask

:winget
winget install Python.Python.3.12
if errorlevel 1 goto page
echo.
echo Python is installed. Close this window and double-click install.cmd again.
goto finish

:page
echo.
echo 1. The download page opens now: %URL%
echo 2. Download and install the latest Python for Windows.
echo    Tick "Add python.exe to PATH" in the first screen of the installer.
echo 3. Double-click install.cmd again.
start "" "%URL%"

:finish
echo.
pause
exit /b %CODE%
