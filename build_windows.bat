@echo off
REM Build the installer on your own Windows PC (needs Python 3.11+ and Inno Setup 6 from jrsoftware.org).
cd /d "%~dp0"
if not exist venv py -m venv venv
call venv\Scripts\activate
pip install -r requirements-build.txt || goto :err
for /f "tokens=2 delims==" %%v in ('findstr /b "VERSION" app\version.py') do set V=%%~v
set V=%V: =%
pyinstaller packaging\ppi_attendance.spec --noconfirm || goto :err
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion=%V% packaging\installer.iss || goto :err
echo.
echo Done: dist-installer\PPI-Attendance-Setup-%V%.exe
pause
exit /b 0
:err
echo BUILD FAILED
pause
exit /b 1
