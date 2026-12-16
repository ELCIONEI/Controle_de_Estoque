import os
import json
import uuid
import pytest
from fastapi.testclient import TestClient

import web_server
from database import ConexaoNeo4j

client = TestClient(web_server.app)


def test_cancelamentos_sem_duplicidade():
    resp = client.get("/api/vendas/cancelamentos?modo=ultimos_12m")
    assert resp.status_code == 200
    lista = resp.json()["cancelamentos"]
    ids = [c["id"] for c in lista]
    assert len(ids) == len(set(ids)), f"Duplicatas encontradas em cancelamentos: {ids}"
    assert ids.count("CANC-5E82FF") <= 1


def test_filtros_dia_mes_ano_e_kpis_sincronizados():
    # Ano 2026 deve ter vendas; Nov + Dez deve bater com 2026 (dados atuais)
    r_ano = client.get("/api/vendas/opcoes?modo=ano&ano=2026")
    assert r_ano.status_code == 200
    d_ano = r_ano.json()
    assert d_ano["kpis"]["concluidas"] > 0
    assert 2026 in d_ano["anos_disponiveis"]

    r_nov = client.get("/api/vendas/opcoes?modo=mes&mes=11&ano=2026")
    r_dez = client.get("/api/vendas/opcoes?modo=mes&mes=12&ano=2026")
    assert r_nov.status_code == 200 and r_dez.status_code == 200
    assert r_nov.json()["kpis"]["concluidas"] + r_dez.json()["kpis"]["concluidas"] <= d_ano["kpis"]["concluidas"]

    # Lista de vendas em Novembro/2026 so pode conter datas de 2026-11
    h_nov = client.get("/api/vendas/historico?modo=mes&mes=11&ano=2026")
    assert h_nov.status_code == 200
    vendas_nov = h_nov.json()["vendas"]
    assert len(vendas_nov) > 0
    assert all(v["data"].startswith("2026-11-") for v in vendas_nov)

    # Filtro por Dia exato usando a primeira venda de novembro
    dia_exato = vendas_nov[0]["data"][:10]
    h_dia = client.get(f"/api/vendas/historico?modo=dia&data_dia={dia_exato}")
    k_dia = client.get(f"/api/vendas/opcoes?modo=dia&data_dia={dia_exato}")
    assert h_dia.status_code == 200 and k_dia.status_code == 200
    vendas_dia = h_dia.json()["vendas"]
    assert len(vendas_dia) >= 1
    assert all(v["data"].startswith(dia_exato) for v in vendas_dia)
    assert k_dia.json()["kpis"]["concluidas"] + k_dia.json()["kpis"]["canceladas"] == len(vendas_dia)

    # Ano sem vendas retorna zero
    r_vazio = client.get("/api/vendas/opcoes?modo=ano&ano=2020")
    assert r_vazio.status_code == 200
    assert r_vazio.json()["kpis"]["concluidas"] == 0
    assert r_vazio.json()["kpis"]["faturamento"] == 0.0


def test_exportacao_csv_vendas_e_cancelamentos():
    rv = client.get("/api/vendas/exportar-csv?tipo=vendas&modo=mes&mes=12&ano=2026")
    assert rv.status_code == 200
    assert "text/csv" in rv.headers["content-type"]
    txt_v = rv.content.decode("utf-8-sig")
    assert txt_v.startswith("Cupom;DataHora;Operador;")

    rc = client.get("/api/vendas/exportar-csv?tipo=cancelamentos&modo=ultimos_12m")
    assert rc.status_code == 200
    txt_c = rc.content.decode("utf-8-sig")
    assert txt_c.startswith("ID;DataHora;Cupom;")


def test_permissao_retencao_somente_gerente_geral_ou_admin():
    resp = client.post("/api/vendas/retencao/executar", json={"matricula": "OP-001", "simulacao": True})
    assert resp.status_code == 403


def test_expurgo_automatico_12_meses_com_arquivo_morto_e_resumo_mensal():
    db = ConexaoNeo4j()
    tag = uuid.uuid4().hex[:6].upper()
    venda_id = f"VND-TEST-OLD-{tag}"
    cupom = f"CPOLD{tag}"
    canc_id = f"CANC-OLD-{tag}"
    expurgo_id_criado = None
    caminho_arquivo_criado = None

    try:
        # 1. Insere 1 venda e 1 cancelamento com mais de 12 meses (2025-06-15)
        db.executar_query(
            """
            MATCH (vc:VendaConcluidA {Status: 'Concluida'})
            MATCH (op:Funcionario {Matricula: 'OP-001'})
            MATCH (cx:Caixa) WITH vc, op, head(collect(cx)) AS caixa
            MATCH (pg:FormaPagamento) WITH vc, op, caixa, head(collect(pg)) AS forma
            MATCH (cli:Cliente {ClienteID: 'CLI-000'})
            MATCH (p:Produto) WITH vc, op, caixa, forma, cli, head(collect(p)) AS prod
            CREATE (v:Venda {
                VendaID: $vid,
                Cupom: $cupom,
                DataHora: datetime('2025-06-15T10:15:00-03:00'),
                Total: 88.50
            })
            CREATE (vc)-[:IS_VENDA_CONCLUIDA {DataHora: datetime('2025-06-15T10:15:00-03:00')}]->(v)
            CREATE (v)-[:REALIZADA_POR {DataHora: datetime('2025-06-15T10:15:00-03:00')}]->(op)
            CREATE (v)-[:NO_CAIXA]->(caixa)
            CREATE (v)-[:PAGO_COM {Valor: 88.50}]->(forma)
            CREATE (v)-[:VENDA_PARA_CLIENTE]->(cli)
            CREATE (v)-[:CONTEM_ITEM {ItemSeq: 1, Quantidade: 2, PrecoUnitario: 44.25, Desconto: 0.0, Subtotal: 88.50}]->(prod)
            WITH v, op, caixa, prod
            MATCH (ca:CancelamentoAprovadO {Status: 'Aprovado'})
            CREATE (sc:SolicitacaoCancelamento {
                CancelamentoID: $cid,
                ItemSeq: 1,
                TipoAutorizacao: 'Remota',
                Motivo: 'Teste retencao 12m',
                ProdutoNome: prod.NomeProduto,
                OperadorNome: 'Operador Teste',
                AutorizadoPorNome: 'Gerente Teste',
                DataHora: datetime('2025-06-15T10:20:00-03:00')
            })
            CREATE (ca)-[:IS_CANCELAMENTO_APROVADO {DataHora: datetime('2025-06-15T10:20:00-03:00')}]->(sc)
            CREATE (sc)-[:CANCELAMENTO_NA_VENDA]->(v)
            CREATE (sc)-[:CANCELAMENTO_NO_CAIXA]->(caixa)
            CREATE (sc)-[:CANCELAMENTO_DO_PRODUTO]->(prod)
            CREATE (sc)-[:SOLICITADO_POR]->(op)
            """,
            {"vid": venda_id, "cupom": cupom, "cid": canc_id},
        )

        # 2. Simulacao via API (nao pode apagar ainda)
        r_sim = client.post("/api/vendas/retencao/executar", json={"matricula": "GER-001", "simulacao": True})
        assert r_sim.status_code == 200
        sim = r_sim.json()
        assert sim["simulacao"] is True
        assert sim["vendas_elegiveis"] >= 1
        assert sim["cancelamentos_elegiveis"] >= 1
        assert "2025-06" in sim["meses_afetados"]

        # 3. Execucao real via API (Gerente Geral)
        r_exec = client.post("/api/vendas/retencao/executar", json={"matricula": "GER-001", "simulacao": False})
        assert r_exec.status_code == 200
        ex = r_exec.json()
        assert ex["executado"] is True
        assert ex["vendas_removidas"] >= 1
        assert ex["cancelamentos_removidos"] >= 1
        expurgo_id_criado = ex["expurgo_id"]
        caminho_arquivo_criado = ex["caminho_arquivo"]
        assert os.path.isfile(caminho_arquivo_criado)

        # Valida download do JSON via API e conteudo arquivado
        r_dl = client.get(f"/api/vendas/retencao/arquivo/{ex['arquivo_morto']}")
        assert r_dl.status_code == 200
        arq_json = json.loads(r_dl.content.decode("utf-8"))
        assert any(v["venda_id"] == venda_id for v in arq_json["vendas_expurgadas"])
        assert any(c["id"] == canc_id for c in arq_json["cancelamentos_expurgados"])

        # Valida que os nos antigos foram removidos do grafo operacional
        rest = db.executar_query(
            "OPTIONAL MATCH (v:Venda {VendaID: $vid}) OPTIONAL MATCH (sc:SolicitacaoCancelamento {CancelamentoID: $cid}) RETURN v IS NOT NULL AS hv, sc IS NOT NULL AS hc",
            {"vid": venda_id, "cid": canc_id},
        )[0]
        assert rest["hv"] is False and rest["hc"] is False

        # Valida consolidacao em :ResumoMensalPDV e log em :ExpurgoRetencao
        st = client.get("/api/vendas/retencao").json()
        assert any(r["ano_mes"] == "2025-06" and r["faturamento"] >= 88.50 for r in st["resumos_mensais"])
        assert any(h["id"] == expurgo_id_criado for h in st["historico_expurgos"])
    finally:
        # Limpa artefatos sinteticos do teste para manter o banco limpo
        db.executar_query(
            """
            OPTIONAL MATCH (v:Venda {VendaID: $vid}) DETACH DELETE v
            WITH 1 AS _
            OPTIONAL MATCH (sc:SolicitacaoCancelamento {CancelamentoID: $cid}) DETACH DELETE sc
            WITH 1 AS _
            OPTIONAL MATCH (rm:ResumoMensalPDV {AnoMes: '2025-06'}) DETACH DELETE rm
            WITH 1 AS _
            OPTIONAL MATCH (er:ExpurgoRetencao {ExpurgoID: $eid}) DETACH DELETE er
            """,
            {"vid": venda_id, "cid": canc_id, "eid": expurgo_id_criado or "__NONE__"},
        )
        if caminho_arquivo_criado and os.path.isfile(caminho_arquivo_criado):
            os.remove(caminho_arquivo_criado)
        db.fechar()
