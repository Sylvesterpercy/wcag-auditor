@echo off
echo Starting WCAG Auditor...

:: Start Celery in a new window
start "Celery Worker" cmd /k "cd /d %~dp0 && venv\Scripts\activate && celery -A wcag_auditor worker --loglevel=info --pool=solo"

:: Wait a moment for Celery to initialize
timeout /t 3 /nobreak

:: Start Django in a new window
start "Django Server" cmd /k "cd /d %~dp0 && venv\Scripts\activate && python manage.py runserver"

echo Both servers started.
echo Django: http://127.0.0.1:8000
echo Celery: running in background
