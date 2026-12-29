@echo off
setlocal
cd /d "%~dp0"
echo Закройте Local AI Mail Agent перед очисткой.
"%~dp0LocalAIMailAgent.exe" --clear-data
if exist "%~dp0data" rd /s /q "%~dp0data"
echo Данные агента очищены. Письма в почтовых ящиках не удалялись.
pause
