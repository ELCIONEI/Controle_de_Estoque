@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Markt-Plus ERP & PDV (Neo4j Graph-Native) — Servidor Web
echo ============================================================
echo.
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /i "IPv4"') do echo   Acesso em rede LAN: http:%%a:8000
echo   Acesso local:       http://127.0.0.1:8000
echo.
"%~dp0venv\Scripts\python.exe" -m uvicorn web_server:app --host 0.0.0.0 --port 8000 --reload
pause
