"""
Teste de Carga HTTP Concorrente nas rotas FastAPI do Markt-Plus.
Simula multiplos caixas e gerentes acessando o servidor simultaneamente na rede LAN,
medindo taxa de sucesso (100%), throughput (req/s) e latencias p50 / p95 / p99.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import time


ROTAS_LEITURA = [
    "/api/pdv/opcoes",
    "/api/pdv/produto/7891000358764",
    "/api/pdv/buscar?q=Cafe",
    "/api/estoque/produtos",
    "/api/compras/pos",
    "/api/compras/recomendacoes",
    "/api/compras/faixas",
    "/api/rh/funcionarios",
    "/api/fornecedores/listar",
    "/api/vendas/opcoes",
]


def test_carga_http_concorrente_rotas_principais(client):
    total_requests = 60
    workers = 10
    latencias_ms = []
    erros = []

    def executar(idx):
        rota = ROTAS_LEITURA[idx % len(ROTAS_LEITURA)]
        t0 = time.perf_counter()
        resp = client.get(rota)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        return resp.status_code, rota, dt_ms

    t_inicio = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(executar, i) for i in range(total_requests)]
        for f in as_completed(futs):
            status, rota, dt_ms = f.result()
            latencias_ms.append(dt_ms)
            if status != 200:
                erros.append((rota, status))
    duracao_s = time.perf_counter() - t_inicio

    latencias_ms.sort()
    p50 = latencias_ms[int(len(latencias_ms) * 0.50)]
    p95 = latencias_ms[int(len(latencias_ms) * 0.95) - 1]
    p99 = latencias_ms[-1]
    rps = total_requests / max(duracao_s, 0.001)

    print(
        f"\n[CARGA HTTP] {total_requests} reqs ({workers} workers) em {duracao_s:.2f}s | "
        f"{rps:.1f} req/s | p50={p50:.1f}ms p95={p95:.1f}ms p99={p99:.1f}ms | erros={len(erros)}"
    )
    assert erros == [], f"Falhas sob carga HTTP: {erros}"
    assert p95 < 5000.0, f"Latencia p95 muito alta: {p95:.1f}ms"
