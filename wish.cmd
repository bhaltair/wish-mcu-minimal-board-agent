@echo off
rem Windows 薄包装：wish.cmd "需求" --eprj3 out\board --react 2
python "%~dp0wish.py" %*
exit /b %ERRORLEVEL%
