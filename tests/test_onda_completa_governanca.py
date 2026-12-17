import uuid
from fastapi.testclient import TestClient

import web_server
from database import ConexaoNeo4j

client = TestClient(web_server.app)


def test_dependente_never_delete_arquiva_em_dependente_removido():
    db = ConexaoNeo4j()
    tag = uuid.uuid4().hex[:6].upper()
    nome_dep = f"Filho Teste NeverDelete {tag}"
    dep_id = None
    try:
        r_add = client.post(
            "/api/rh/funcionario/GER-001/dependentes",
            json={"nome": nome_dep, "parentesco": "Filho", "data_nascimento": "10/05/2020", "genero": "Masculino"},
        )
        assert r_add.status_code == 200
        dep_id = r_add.json()["dependente"]["id"]

        # Deve aparecer na listagem ativa
        ativos_1 = db.listar_dependentes_funcionario("GER-001")
        assert any(d["id"] == dep_id for d in ativos_1)

        # Ao remover, sai da lista ativa mas o no continua no grafo em DependenteRemovidO!
        r_del = client.delete(f"/api/rh/dependentes/{dep_id}")
        assert r_del.status_code == 200

        ativos_2 = db.listar_dependentes_funcionario("GER-001")
        assert not any(d["id"] == dep_id for d in ativos_2)

        check = db.executar_query(
            """
            MATCH (depr:DependenteRemovidO)-[r:IS_DEPENDENTE_REMOVIDO]->(d:Dependente {DependenteID: $did})
            RETURN d.NomeCompleto AS nome, r.DataHora IS NOT NULL AS tem_data
            """,
            {"did": dep_id},
        )
        assert len(check) == 1 and check[0]["nome"] == nome_dep and check[0]["tem_data"] is True
    finally:
        if dep_id:
            db.executar_query("MATCH (d:Dependente {DependenteID: $did}) DETACH DELETE d", {"did": dep_id})
        db.fechar()


def test_what_if_faixas_somente_leitura_sem_gravar_no_grafo():
    antes = client.get("/api/compras/faixas").json()
    qtd_pol_antes = len(antes["historico"])
    l1_antes = antes["faixas"]["L1"]["limite"]

    # Ensaia faixas bem mais baixas para forcar mudanca de alcada em POs da amostra
    r_wi = client.post(
        "/api/compras/faixas/what-if",
        json={"l1": 300.0, "l2": 800.0, "l3": 2000.0, "dias_historico": 365},
    )
    assert r_wi.status_code == 200
    wi = r_wi.json()
    assert wi["somente_leitura"] is True
    assert wi["total_pos_analisados"] > 0
    assert len(wi["premissas"]) >= 2

    # Garante ZERO gravacao no grafo vivo
    depois = client.get("/api/compras/faixas").json()
    assert len(depois["historico"]) == qtd_pol_antes
    assert depois["faixas"]["L1"]["limite"] == l1_antes


def test_what_if_rejeita_faixas_nao_contiguas():
    r = client.post("/api/compras/faixas/what-if", json={"l1": 10000.0, "l2": 5000.0, "l3": 50000.0})
    assert r.status_code == 400


def test_endpoints_governanca_templates_e_readiness():
    rt = client.get("/api/governanca/templates")
    assert rt.status_code == 200
    dt = rt.json()
    assert dt["ontology_version"] == "v1.5"
    assert len(dt["templates"]) >= 8

    rr = client.get("/api/governanca/readiness")
    assert rr.status_code == 200
    dr = rr.json()
    assert dr["ontology_version"] == "v1.5"
    assert dr["saudavel"] is True
