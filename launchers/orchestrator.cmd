@echo off
rem Orchestrator launcher for Windows: ork start, stop, status, log, doctor, help ...
rem "ork.cmd" and "orchestrator.cmd" are the same launcher: the short and the full name of the command.
rem Works from the engine folder or from its launchers subfolder.
setlocal
set "ENGINE=%~dp0"
if not exist "%ENGINE%orchestrator\__init__.py" set "ENGINE=%~dp0..\"
set "PYEXE="
rem First the Python that the installation checked (launchers\python-path), then py -3, then python.
set "SAVED="
if exist "%ENGINE%launchers\python-path" set /p SAVED=<"%ENGINE%launchers\python-path"
if defined SAVED if exist "%SAVED%" "%SAVED%" -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set PYEXE="%SAVED%"
if not defined PYEXE where py >nul 2>nul && py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul && set "PYEXE=py -3"
rem "python" can be a shortcut to the Microsoft Store that does not run Python (V31): test it.
set "STOREALIAS="
if not defined PYEXE where python >nul 2>nul && set "STOREALIAS=1"
if not defined PYEXE where python >nul 2>nul && python -c "import sys" >nul 2>nul && set "PYEXE=python"
if defined PYEXE set "STOREALIAS="
if not defined PYEXE goto nopython
%PYEXE% -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>nul
if errorlevel 1 goto oldpython
set "PYTHONPATH=%ENGINE%;%PYTHONPATH%"
rem Output sent to a file or to another program: a character it cannot hold becomes "?" (V47).
if not defined PYTHONIOENCODING set "PYTHONIOENCODING=:replace"
%PYEXE% -m orchestrator ork %*
exit /b %ERRORLEVEL%

:nopython
if defined STOREALIAS echo The "python" command on this computer only opens the Microsoft Store: it is not Python itself. 1>&2
echo Python is not installed. Download it from https://www.python.org/downloads/ and try again. 1>&2
exit /b 1

:oldpython
echo Orchestrator needs Python 3.10 or newer. Download it from https://www.python.org/downloads/ 1>&2
exit /b 1
