@echo off
setlocal
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 exit /b 1
python -m PyInstaller --noconfirm --clean packaging\LocalAIMailAgent.spec
if errorlevel 1 exit /b 1
copy /Y packaging\portable.txt dist\LocalAIMailAgent\portable.txt >nul
copy /Y packaging\clear-data.bat dist\LocalAIMailAgent\clear-data.bat >nul
copy /Y packaging\README-portable.txt dist\LocalAIMailAgent\README.txt >nul
if exist dist\LocalAIMailAgent-portable.zip del /f /q dist\LocalAIMailAgent-portable.zip
powershell -NoProfile -Command "Compress-Archive -Path 'dist\LocalAIMailAgent\*' -DestinationPath 'dist\LocalAIMailAgent-portable.zip' -Force"
echo Готово: dist\LocalAIMailAgent-portable.zip
