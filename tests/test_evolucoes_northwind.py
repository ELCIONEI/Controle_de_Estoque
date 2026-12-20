import subprocess
import sys
import pathlib
from fastapi.testclient import TestClient

import web_server

ROOT = pathlib.Path(__file__).resolve().parent.parent
client = TestClient(web_server.app)


def test_ruptura_e_demanda_real_pdv():
    resp = client.get("/api/compras/ruptura-demanda?dias=30&cobertura_extra=7")
    assert resp.status_code == 200
    d = resp.json()
    assert d["dias_janela"] == 30
    assert d["dias_cobertura_extra"] == 7
    assert set(d["resumo"].keys()) == {"CRITICO", "ALERTA", "SEGURO"}
    assert len(d["produtos"]) > 0
    # Produtos criticos devem vir antes dos seguros
    ordem = {"CRITICO": 0, "ALERTA": 1, "SEGURO": 2}
    riscos = [ordem[p["risco"]] for p in d["produtos"]]
    assert riscos == sorted(riscos)
    for g in d["grupos_fornecedor"]:
        assert g["fornecedor_id"]
        assert g["total_estimado"] > 0
        assert len(g["itens"]) > 0


def test_motor_recomendacao_cross_sell_e_fefo_pdv():
    # Carrinho vazio
    r0 = client.get("/api/pdv/recomendacoes?codigos=&cliente_id=CLI-000&limite=4")
    assert r0.status_code == 200
    recs0 = r0.json()["recomendacoes"]
    assert 1 <= len(recs0) <= 4
    assert all(x["estoque"] > 0 and x["preco"] > 0 and x["motivo"] for x in recs0)

    # Com item no carrinho, nunca deve recomendar o proprio item ja bipado
    ean_base = recs0[0]["codigo"]
    r1 = client.get(f"/api/pdv/recomendacoes?codigos={ean_base}&cliente_id=CLI-001&limite=4")
    assert r1.status_code == 200
    recs1 = r1.json()["recomendacoes"]
    assert len(recs1) >= 1
    assert all(x["codigo"] != ean_base for x in recs1)


def test_loop_aprendizado_templates_ia_read_only_e_reutilizacao():
    # Bloqueia nao-gerente
    r_403 = client.post(
        "/api/merito/ia/aprovar-template",
        json={"matricula_solicitante": "OP-001", "pergunta": "teste", "cypher": "MATCH (p:Produto) RETURN count(p) AS total"},
    )
    assert r_403.status_code == 403

    # Bloqueia escrita na trava Read-Only
    r_400 = client.post(
        "/api/merito/ia/aprovar-template",
        json={"matricula_solicitante": "GER-001", "pergunta": "apagar tudo", "cypher": "MATCH (p:Produto) DETACH DELETE p"},
    )
    assert r_400.status_code == 400

    pergunta_teste = "Quantos setores ativos existem cadastrados no supermercado Markt-Plus agora?"
    cypher_teste = "MATCH (:SetoreS)-[:TEM_SETOR]->(s:Setor) RETURN count(s) AS Total_Setores"
    tid = None
    try:
        r_ok = client.post(
            "/api/merito/ia/aprovar-template",
            json={"matricula_solicitante": "GER-001", "pergunta": pergunta_teste, "cypher": cypher_teste},
        )
        assert r_ok.status_code == 200
        tid = r_ok.json()["template"]["id"]

        # Nova pergunta equivalente deve acertar o Template Aprendido instantaneamente!
        r_ask = client.post(
            "/api/merito/perguntar",
            json={"matricula_solicitante": "GER-001", "pergunta": pergunta_teste, "historico": []},
        )
        assert r_ask.status_code == 200
        ans = r_ask.json()
        assert ans["modo"] == "template_aprendido"
        assert ans["template_aprendido_id"] == tid
        assert ans["total_linhas"] == 1
        assert ans["linhas"][0]["Total_Setores"] > 0

        # Confirma incremento de usos na listagem
        r_list = client.get("/api/merito/ia/templates-aprendidos?matricula_solicitante=GER-001")
        assert r_list.status_code == 200
        alvo = next(t for t in r_list.json()["templates"] if t["id"] == tid)
        assert alvo["usos"] >= 1
    finally:
        if tid:
            client.delete(f"/api/merito/ia/templates-aprendidos/{tid}?matricula_solicitante=GER-001")


def test_stress_harness_modo_agents_bloqueia_po_criacao():
    res = subprocess.run(
        [sys.executable, str(ROOT / "tests" / "markt_plus_stress_test.py"), "--modo", "agents", "--loop", "po-criacao", "--duracao", "1"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert res.returncode == 2
    assert "One writer per job" in (res.stdout + res.stderr)
