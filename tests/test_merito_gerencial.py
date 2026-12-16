"""
Testes da Busca Avancada, Assiduidade (:RegistroPonto) e Premiacoes (:Premiacao):
  - RBAC rigoroso: SOMENTE Administrador e Gerentes (admin, GER-001, COM-001, RH-001) tem acesso!
  - Presets: nunca_faltou, pontual_100, top_vendas, zero_cancelamentos, score
  - Registro de ponto e concessao de premiacao (com limpeza no finally)
"""
import datetime


def test_rbac_estrito_somente_gerentes_acessam_merito(client):
    # Gerentes e Administrador -> 200 e flag merito=True no login
    for mat_ok in ("admin", "GER-001", "COM-001", "RH-001"):
        r_log = client.post("/api/login", json={"matricula": mat_ok, "senha": "123456"})
        assert r_log.status_code == 200 and r_log.json()["permissoes"]["merito"] is True, mat_ok
        r_rk = client.get("/api/merito/ranking", params={"matricula_solicitante": mat_ok})
        assert r_rk.status_code == 200, (mat_ok, r_rk.text)

    # Todos os nao-gerentes (inclusive Supervisor de Caixa!) -> merito=False e 403 na API
    for mat_no in ("SUP-001", "ACO-001", "ACO-003", "EST-001", "REC-001", "FIN-001", "OP-001"):
        r_log = client.post("/api/login", json={"matricula": mat_no, "senha": "123456"})
        assert r_log.status_code == 200 and r_log.json()["permissoes"]["merito"] is False, mat_no
        assert client.get("/api/merito/ranking", params={"matricula_solicitante": mat_no}).status_code == 403
        assert client.get("/api/merito/premiacoes", params={"matricula_solicitante": mat_no}).status_code == 403
        assert client.post("/api/merito/premiar", json={
            "matricula_solicitante": mat_no, "matricula_premiado": "OP-001",
            "categoria": "Assiduidade", "descricao": "Nao autorizado", "valor_bonus": 100.0,
        }).status_code == 403

    # Desligado (OP-004) tambem bloqueado (403)
    assert client.get("/api/merito/ranking", params={"matricula_solicitante": "OP-004"}).status_code == 403


def test_presets_busca_avancada_ponto_e_premiacao(client, db):
    hoje_br = datetime.date.today().strftime("%d/%m/%Y")
    hoje_pid = f"PNT-EST-001-{datetime.date.today().strftime('%Y%m%d')}"
    created_prem_id = None

    try:
        # Preset nunca_faltou: todos retornados tem total_faltas == 0
        r_nf = client.get("/api/merito/ranking", params={"matricula_solicitante": "GER-001", "preset": "nunca_faltou", "dias": 30})
        assert r_nf.status_code == 200
        nf_list = r_nf.json()["ranking"]
        assert len(nf_list) >= 1 and all(x["total_faltas"] == 0 for x in nf_list)
        assert any(x["matricula"] == "EST-001" for x in nf_list)

        # Preset pontual_100: todos retornados tem total_faltas == 0 e atrasos == 0
        r_p100 = client.get("/api/merito/ranking", params={"matricula_solicitante": "GER-001", "preset": "pontual_100", "dias": 30})
        assert r_p100.status_code == 200
        p100 = r_p100.json()["ranking"]
        assert len(p100) >= 1 and all(x["total_faltas"] == 0 and x["atrasos"] == 0 for x in p100)

        # Preset top_vendas: ordenado por faturamento decrescente
        r_tv = client.get("/api/merito/ranking", params={"matricula_solicitante": "GER-001", "preset": "top_vendas", "dias": 0})
        assert r_tv.status_code == 200
        tv = r_tv.json()["ranking"]
        assert len(tv) >= 1
        assert [x["faturamento"] for x in tv] == sorted([x["faturamento"] for x in tv], reverse=True)

        # Registrar falta injustificada hoje para EST-001 -> sai imediatamente de nunca_faltou!
        r_pt = client.post("/api/merito/ponto", json={
            "matricula_solicitante": "RH-001",
            "matricula_alvo": "EST-001",
            "data": hoje_br,
            "tipo": "FaltaInjustificada",
            "observacao": "Teste automatizado pytest",
        })
        assert r_pt.status_code == 200

        r_nf2 = client.get("/api/merito/ranking", params={"matricula_solicitante": "GER-001", "preset": "nunca_faltou", "dias": 30})
        assert not any(x["matricula"] == "EST-001" for x in r_nf2.json()["ranking"])

        # Conceder premiacao para OP-001 -> aparece no mural
        r_pm = client.post("/api/merito/premiar", json={
            "matricula_solicitante": "GER-001",
            "matricula_premiado": "OP-001",
            "categoria": "Assiduidade",
            "descricao": "Pytest premiacao assiduidade",
            "valor_bonus": 400.0,
        })
        assert r_pm.status_code == 200
        created_prem_id = r_pm.json()["id"]

        r_mural = client.get("/api/merito/premiacoes", params={"matricula_solicitante": "GER-001"})
        assert r_mural.status_code == 200
        assert any(p["id"] == created_prem_id for p in r_mural.json()["premiacoes"])
    finally:
        db.executar_query("MATCH (rp:RegistroPonto {PontoID: $pid}) DETACH DELETE rp", {"pid": hoje_pid})
        if created_prem_id:
            db.executar_query("MATCH (pm:Premiacao {PremiacaoID: $id}) DETACH DELETE pm", {"id": created_prem_id})


def test_agente_ia_guarda_read_only_e_perguntas_reais(client):
    from agente_grafo import validar_cypher_somente_leitura

    # Guarda Read-Only deve bloquear qualquer escrita ou DDL
    for ruim in (
        "MATCH (n) DETACH DELETE n",
        "CREATE (p:Produto {ProdutoID: 'X'}) RETURN p",
        "MATCH (p:Produto) SET p.PrecoUnitario = 0 RETURN p",
        "MERGE (x:Setor {SetorID: 'S'}) RETURN x",
        "ALTER CURRENT GRAPH TYPE SET {}",
        "MATCH (p:Produto) CALL apoc.lock.nodes([p]) RETURN p",
        "MATCH (p:Produto) RETURN p; MATCH (n) DELETE n",
    ):
        ok, _ = validar_cypher_somente_leitura(ruim)
        assert ok is False, f"Deveria bloquear escrita: {ruim}"

    ok_good, _ = validar_cypher_somente_leitura("MATCH (p:Produto) RETURN p.NomeProduto LIMIT 5")
    assert ok_good is True

    # RBAC: nao-gerente bloqueado (403)
    assert client.get("/api/merito/ia/status", params={"matricula_solicitante": "SUP-001"}).status_code == 403
    assert client.post("/api/merito/perguntar", json={"matricula_solicitante": "OP-001", "pergunta": "Quem mais vendeu?"}).status_code == 403

    # Gerente -> status 200
    r_st = client.get("/api/merito/ia/status", params={"matricula_solicitante": "GER-001"})
    assert r_st.status_code == 200 and r_st.json()["read_only"] is True

    # Perguntas naturais variadas contra o grafo mercadoplus ao vivo
    perguntas = [
        "Quem nunca faltou e vendeu mais?",
        "Quais funcionários estão aniversariando esse mes?",
        "Quem mais faltou ou teve atrasos?",
        "Quais produtos estão esgotados ou com estoque baixo?",
        "Quais lotes vencem nos próximos 365 dias?",
        "Quais pedidos de compra estão aguardando aprovação?",
        "Qual setor mais faturou?",
        "Qual forma de pagamento mais vendeu?",
        "Qual operador teve mais cancelamentos no PDV?",
        "Quais funcionários já foram premiados?",
        "Me dê um resumo geral da loja",
    ]
    for q in perguntas:
        r = client.post("/api/merito/perguntar", json={"matricula_solicitante": "GER-001", "pergunta": q})
        assert r.status_code == 200, (q, r.text)
        d = r.json()
        assert d["resposta"] and d["cypher"] and isinstance(d["linhas"], list)
        ok_ro, msg_ro = validar_cypher_somente_leitura(d["cypher"])
        assert ok_ro, f"Cypher gerada violou read-only: {msg_ro}"

