@echo off
setlocal

call "%~dp0start_gui.cmd"
exit /b %errorlevel%
