@echo off
cd /d "%~dp0"
docker build -t serotyper . || (echo Docker Desktop is not running or the build failed. & pause & exit /b 1)
start "" cmd /c "timeout /t 5 >nul & start http://localhost:8000"
docker run --rm -it -p 127.0.0.1:8000:8000 -v "%cd%\work:/data" serotyper
pause
