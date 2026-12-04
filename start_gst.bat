@echo off
setlocal
chcp 65001 >nul
title GST Smart Attendance - Launcher

cd /d "%~dp0"

echo ============================================================
echo   GST SMART ATTENDANCE - KHOI DONG HE THONG
echo ============================================================
echo.

:: 1. Kiem tra moi truong ao Python (.venv)
if not exist ".venv\Scripts\uvicorn.exe" (
    echo [LOI] Khong tim thay ".venv\Scripts\uvicorn.exe".
    echo Vui long tao .venv va cai thu vien truoc khi chay.
    pause
    exit /b 1
)

if not exist ".env" (
    echo [CANH BAO] Chua thay file ".env". Dang tao tu ".env.example"...
    if exist ".env.example" copy ".env.example" ".env" >nul
)

:: 2. Kiem tra va khoi dong PostgreSQL (cong 5432 hoac dich vu postgresql-x64-18)
netstat -ano | findstr /r /c:":5432 .*LISTENING" >nul 2>&1
if not errorlevel 1 goto :pg_ok

set "PG_SERVICE=postgresql-x64-18"
sc query "%PG_SERVICE%" | findstr /i "RUNNING" >nul 2>&1
if not errorlevel 1 goto :pg_ok

echo [INFO] PostgreSQL %PG_SERVICE% chua chay. Dang thu khoi dong...
net start "%PG_SERVICE%" >nul 2>&1
sc query "%PG_SERVICE%" | findstr /i "RUNNING" >nul 2>&1
if not errorlevel 1 goto :pg_ok

echo [INFO] Can quyen Administrator de bat dich vu %PG_SERVICE% - hay chon Yes tren UAC...
powershell -NoProfile -Command "Start-Process cmd -ArgumentList '/c net start %PG_SERVICE%' -Verb RunAs -Wait" >nul 2>&1
sc query "%PG_SERVICE%" | findstr /i "RUNNING" >nul 2>&1
if not errorlevel 1 goto :pg_ok

echo [INFO] Dang khoi dong PostgreSQL truc tiep (khong can Windows Service)...
if exist "C:\Program Files\PostgreSQL\18\bin\postgres.exe" (
    start "GST PostgreSQL 18" /min "C:\Program Files\PostgreSQL\18\bin\postgres.exe" -D "C:\Program Files\PostgreSQL\18\data"
    ping -n 4 127.0.0.1 >nul
)
netstat -ano | findstr /r /c:":5432 .*LISTENING" >nul 2>&1
if errorlevel 1 (
    echo [LOI] Khong the bat PostgreSQL cong 5432. Vui long kiem tra lai thu muc data PostgreSQL.
    pause
    exit /b 1
)

:pg_ok
echo [OK] PostgreSQL - %PG_SERVICE% dang hoat dong.

:: 3. Tim va khoi dong ngrok neu chua chay o cong 4040
set "NGROK_BIN="
if exist "%APPDATA%\npm\node_modules\ngrok\bin\ngrok.exe" (
    set "NGROK_BIN=%APPDATA%\npm\node_modules\ngrok\bin\ngrok.exe"
) else (
    for /f "delims=" %%i in ('where ngrok.exe 2^>nul') do (
        if not defined NGROK_BIN set "NGROK_BIN=%%i"
    )
)
if not defined NGROK_BIN if exist "%APPDATA%\npm\ngrok.cmd" (
    set "NGROK_BIN=%APPDATA%\npm\ngrok.cmd"
)

netstat -ano | findstr /r /c:":4040 .*LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo [OK] Ngrok tunnel da hoat dong o cong 4040.
    goto :sync_ngrok
)

if defined NGROK_BIN (
    echo [INFO] Dang mo ngrok tunnel cong 8000...
    start "GST Ngrok Tunnel 8000" /min "%NGROK_BIN%" http 8000
    ping -n 4 127.0.0.1 >nul
) else (
    echo [CANH BAO] Khong tim thay ngrok. Bo qua buoc mo tunnel Zalo Bot.
)

:sync_ngrok
:: Dong bo URL ngrok vao .env va setWebhook neu URL thay doi
".venv\Scripts\python.exe" -c "import json, re, urllib.request, app.core.config as cfg, app.services.zalo_client as zc; q = chr(34); data = json.loads(urllib.request.urlopen('http://127.0.0.1:4040/api/tunnels', timeout=2).read()); url = next((t['public_url'] for t in data.get('tunnels', []) if t.get('public_url', '').startswith('https://')), ''); print('[OK] Ngrok URL:', url) if url else None; env = open('.env', encoding='utf-8').read(); cur = re.search('WEB_PORTAL_BASE_URL=' + q + '([^' + q + ']*)' + q, env); changed = bool(url and (not cur or cur.group(1) != url)); open('.env', 'w', encoding='utf-8').write(re.sub('WEB_PORTAL_BASE_URL=' + q + '[^' + q + ']*' + q, f'WEB_PORTAL_BASE_URL={q}{url}{q}', env)) if changed else None; changed and cfg.settings.zalo_bot_token and zc.set_zalo_bot_webhook(bot_token=cfg.settings.zalo_bot_token, webhook_url=f'{url}/api/v1/zalo/webhook', secret_token=cfg.settings.zalo_bot_secret_token)" 2>nul

:: 4. Kiem tra cong 8000 va chay FastAPI Uvicorn
netstat -ano | findstr /r /c:":8000 .*LISTENING" >nul 2>&1
if not errorlevel 1 (
    echo [OK] Backend da chay san tai http://127.0.0.1:8000
    start "" "http://127.0.0.1:8000/"
    echo.
    pause
    exit /b 0
)

echo.
echo [INFO] Dang khoi dong FastAPI Backend - Uvicorn tai cong 8000...
echo   - Web Portal HR / NV / Quan ly: http://127.0.0.1:8000/
echo   - Kiosk Cong Cham cong AI:      http://127.0.0.1:8000/kiosk
echo   - API Docs Swagger:             http://127.0.0.1:8000/docs
echo.
echo Nhan Ctrl+C trong cua so nay de dung server.
echo.

:: Tu dong mo trinh duyet sau 2 giay
start /b cmd /c "ping -n 3 127.0.0.1 >nul & start http://127.0.0.1:8000/"

".venv\Scripts\uvicorn.exe" app.main:app --host 0.0.0.0 --port 8000

echo.
echo Server da dung.
pause
