@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Markt-Plus — Readiness Check (Pre-Demo / Invariantes)
echo ============================================================
"%~dp0venv\Scripts\python.exe" tests\readiness_check.py
echo.
pause
