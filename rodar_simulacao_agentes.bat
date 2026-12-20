@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   Markt-Plus — Simulacao MODO AGENTS (5 loops sem po-criacao)
echo   Regra 'One writer per job': Voce/IA operam Compras na UI!
echo   Banco isolado: marktplus-stress | Ctrl+C para encerrar
echo ============================================================
"%~dp0venv\Scripts\python.exe" tests\markt_plus_stress_test.py --database marktplus-stress --modo agents --loop all --rate 30 --duracao 0 --verificar-invariantes
pause
