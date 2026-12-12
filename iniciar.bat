@echo off
cd /d "%~dp0"
call .venv\Scripts\activate
if not exist .secret_key python -c "import secrets; open('.secret_key','w').write(secrets.token_urlsafe(48))"
set /p FARMACIA_SECRET_KEY=<.secret_key
set FARMACIA_ENV=development
echo.
echo Sistema de farmacia iniciado. Abre en el navegador: http://127.0.0.1:8000/docs
echo Para apagarlo presiona Ctrl+C
echo.
uvicorn app.main:app --host 127.0.0.1 --port 8000
pause
