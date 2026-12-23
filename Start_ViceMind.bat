@echo off
title ViceMind (Local Ollama + XTTS-v2 + VISE Bridge)

REM Stop any previous ViceMind instance listening on port 8787
powershell -NoProfile -Command "$c = Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue; if ($c) { Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue }"
timeout /t 1 /nobreak >nul

REM Launch ViceMind (headless, dashboard available at http://127.0.0.1:8787)
cd /d "%~dp0engine"
python -u app.py
pause
