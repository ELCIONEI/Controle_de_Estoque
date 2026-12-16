param(
    [string]$Database = "marktplus-stress",
    [int]$Duracao = 30,
    [double]$Rate = 60,
    [switch]$RecriarBanco
)

$ErrorActionPreference = "Stop"
$Py = "C:\mercado\venv\Scripts\python.exe"

Write-Host "=====================================================" -ForegroundColor Cyan
Write-Host "  Markt-Plus — Stress Test Concorrente (6 Loops)" -ForegroundColor Cyan
Write-Host "  Database: $Database | Duracao: ${Duracao}s | Rate: ${Rate}/min" -ForegroundColor Cyan
Write-Host "=====================================================" -ForegroundColor Cyan

if ($RecriarBanco) {
    Write-Host "`n[1/2] Criando/recarregando database isolado '$Database'..." -ForegroundColor Yellow
    & $Py C:\mercado\schema\carregar_mercado_plus.py --database $Database
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

Write-Host "`n[2/2] Disparando os 6 loops concorrentes + auditoria de invariantes..." -ForegroundColor Green
& $Py C:\mercado\tests\markt_plus_stress_test.py --database $Database --loop all --rate $Rate --duracao $Duracao --verificar-invariantes
exit $LASTEXITCODE
