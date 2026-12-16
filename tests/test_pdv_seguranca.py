"""
Testes do PDV Pro e Controles de Seguranca:
  - Opcoes (Caixas, Clientes, limite_qtd_sem_gerente), busca F2 e no-cache
  - Autorizacao por Senha e Cartao Magnetico (Gerente/Supervisor vs Operador/Desligado)
  - Fluxo de cancelamento remoto em tempo real no grafo
"""


def test_headers_no_cache_paginas_web(client):
    for path in ("/", "/web/pdv.html", "/web/estoque.html", "/web/compras.html", "/web/js/pdv.js"):
        r = client.get(path)
        assert r.status_code == 200
        assert "no-cache" in r.headers.get("cache-control", "").lower()


def test_opcoes_e_busca_pdv(client):
    r_op = client.get("/api/pdv/opcoes")
    assert r_op.status_code == 200
    d = r_op.json()
    assert len(d["caixas"]) >= 1
    assert len(d["clientes"]) >= 2
    assert d["limite_qtd_sem_gerente"] >= 1

    r_b = client.get("/api/pdv/buscar", params={"q": "Farinha"})
    assert r_b.status_code == 200
    assert len(r_b.json()["produtos"]) >= 1


def test_autorizacao_gerente_senha_e_cartao_magnetico(client):
    # Validos
    r1 = client.post("/api/pdv/validar-gerente", json={"senha": "123456"})
    assert r1.status_code == 200 and r1.json()["metodo"] == "senha"

    r2 = client.post("/api/pdv/validar-gerente", json={"cartao_magnetico": "SUP-001"})
    assert r2.status_code == 200 and r2.json()["matricula_gerente"] == "SUP-001" and r2.json()["metodo"] == "cartao_magnetico"

    r3 = client.post("/api/pdv/validar-gerente", json={"cartao_magnetico": ";GER-001?"})
    assert r3.status_code == 200 and r3.json()["matricula_gerente"] == "GER-001"

    # Invalidos / sem permissao / desligado
    assert client.post("/api/pdv/validar-gerente", json={"cartao_magnetico": "OP-001"}).status_code == 403
    assert client.post("/api/pdv/validar-gerente", json={"cartao_magnetico": "EST-001"}).status_code == 403
    assert client.post("/api/pdv/validar-gerente", json={"cartao_magnetico": "OP-004"}).status_code == 403
    assert client.post("/api/pdv/validar-gerente", json={"senha": "errada"}).status_code == 403


def test_cancelamento_remoto_pdv(client, db):
    req_id = None
    try:
        r_sol = client.post("/api/cancelamento/solicitar", json={
            "caixa": "Caixa 01 - Opr: OP-001", "item_seq": 3,
            "produto": "Produto Teste Cancelamento", "matricula_operador": "OP-001", "nome_operador": "Amanda Souza",
        })
        assert r_sol.status_code == 200
        req_id = r_sol.json()["id"]

        r_pend = client.get("/api/cancelamento/pendentes")
        assert any(s["id"] == req_id for s in r_pend.json()["solicitacoes"])

        r_resp = client.post(f"/api/cancelamento/responder/{req_id}", json={"status": "APROVADO", "autorizado_por": "SUP-001"})
        assert r_resp.status_code == 200

        r_st = client.get(f"/api/cancelamento/status/{req_id}")
        assert r_st.status_code == 200 and r_st.json()["solicitacao"]["status"] == "APROVADO"
    finally:
        if req_id:
            db.executar_query("MATCH (sc:SolicitacaoCancelamento {CancelamentoID: $id}) DETACH DELETE sc", {"id": req_id})


def test_segregacao_funcoes_somente_operador_vende_no_pdv(client):
    payload_base = {
        "forma_pagamento": "PIX",
        "total": 10.0,
        "num_caixa": "Caixa 01",
        "cliente_id": "CLI-000",
        "itens": [{"codigo_barras": "7891000358764", "nome": "Produto Teste", "preco": 10.0, "quantidade": 1}],
    }
    # Supervisor, Gerente e Admin NAO podem registrar vendas no PDV (403 Segregacao de Funcoes)
    for mat_bloqueada in ("SUP-001", "GER-001", "admin", "EST-001", "OP-004"):
        r = client.post("/api/pdv/finalizar", json={**payload_base, "matricula_operador": mat_bloqueada})
        assert r.status_code == 403, f"Esperado 403 para {mat_bloqueada}, veio {r.status_code}: {r.text}"

    # Verifica tambem que SUP-001 recebe score de lideranca no Merito mesmo com 0 vendas proprias
    r_m = client.get("/api/merito/ranking", params={"matricula_solicitante": "GER-001", "dias": 30, "busca": "SUP-001"})
    assert r_m.status_code == 200
    sup = r_m.json()["ranking"][0]
    assert sup["qtd_vendas"] == 0
    assert sup["equipe_tamanho"] >= 2 and sup["equipe_faturamento"] > 0
    assert "👥 Líder de Equipe" in sup["badges"]


def test_cliente_clube_cadastro_rapido_e_desconto_venda(client, db):
    cpf_valido = "52998224725"
    cli_id = None
    cupom = None
    ean_teste = "7899990005544"
    try:
        # 1. CPF invalido rejeitado (400)
        r_bad = client.post("/api/pdv/clientes", json={"nome": "Teste Invalido", "documento": "11122233344"})
        assert r_bad.status_code == 400

        # 2. Cadastro rapido no Clube (Ouro 8%)
        r_ok = client.post("/api/pdv/clientes", json={
            "nome": "Cliente Clube Pytest", "documento": cpf_valido,
            "nivel_fidelidade": "Ouro", "desconto_pct": 8.0, "telefone": "(61) 99999-1111",
        })
        assert r_ok.status_code == 200, r_ok.text
        cli = r_ok.json()["cliente"]
        cli_id = cli["id"]
        assert cli["fidelidade"] == "Ouro" and cli["desconto_pct"] == 8.0

        # 3. Duplicidade bloqueada (409)
        r_dup = client.post("/api/pdv/clientes", json={"nome": "Duplicado", "documento": "529.982.247-25"})
        assert r_dup.status_code == 409

        # 4. Produto isolado + venda como OP-001 com desconto do Clube gravado no Neo4j
        r_prod = client.post("/api/estoque/cadastrar", data={
            "codigo_barras": ean_teste, "nome": "Cafe Clube Pytest", "preco": "50.00",
            "custo_unitario": "30.00", "quantidade": "5", "estoque_minimo": "2",
            "validade": "30/12/2027", "setor": "Mercearia", "fornecedor_id": "FOR-01", "matricula_usuario": "EST-001",
        })
        assert r_prod.status_code == 200

        # 2 un * R$ 50 = R$ 100 -> desconto 8% = R$ 8,00 -> total R$ 92,00
        r_v = client.post("/api/pdv/finalizar", json={
            "matricula_operador": "OP-001", "forma_pagamento": "PIX", "total": 92.00,
            "num_caixa": "Caixa 01", "cliente_id": cli_id,
            "itens": [{"codigo_barras": ean_teste, "nome": "Cafe Clube Pytest", "preco": 50.00, "quantidade": 2, "desconto": 8.00}],
        })
        assert r_v.status_code == 200, r_v.text
        cupom = r_v.json()["cupom"]

        aud = db.executar_query(
            """
            MATCH (v:Venda {Cupom: $cp})-[:VENDA_PARA_CLIENTE]->(c:Cliente {ClienteID: $cid})
            MATCH (v)-[it:CONTEM_ITEM]->(:Produto {CodigoBarras: $ean})
            RETURN v.Total AS total, it.Desconto AS desc, it.Subtotal AS sub, c.DescontoPercentual AS pct
            """,
            {"cp": cupom, "cid": cli_id, "ean": ean_teste},
        )
        assert len(aud) == 1
        assert aud[0]["total"] == 92.0 and aud[0]["desc"] == 8.0 and aud[0]["sub"] == 92.0 and aud[0]["pct"] == 8.0
    finally:
        if cupom:
            db.executar_query("MATCH (v:Venda {Cupom: $cp}) DETACH DELETE v", {"cp": cupom})
        if cli_id:
            db.executar_query("MATCH (c:Cliente {ClienteID: $cid}) DETACH DELETE c", {"cid": cli_id})
        db.executar_query(
            """
            MATCH (p:Produto {CodigoBarras: $ean})
            OPTIONAL MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
            OPTIONAL MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
            OPTIONAL MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
            OPTIONAL MATCH (p)-[:TEM_LOTE]->(l:Lote)
            DETACH DELETE l, ne, np, nr, p
            """,
            {"ean": ean_teste},
        )
