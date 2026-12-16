"""
Testes de Lotes Inteligentes, Promocoes (:PromocaoLote), FEFO no PDV e Rastreabilidade Financeira.
"""
import time


def test_ciclo_lote_inteligente_promocao_e_fefo(client, db):
    test_ean = "7899990009876"
    created_cupons = []
    created_pos = []

    try:
        # 1. Fornecedor obrigatorio
        r_bad = client.post("/api/estoque/cadastrar", data={
            "codigo_barras": test_ean, "nome": "Leite Fermentado Pytest", "preco": "10.00",
            "quantidade": "5", "validade": "15/01/2027", "setor": "Laticinios", "fornecedor_id": "",
        })
        assert r_bad.status_code == 400

        # 2. Cadastro com lote inicial + auditoria de autoria (EST-001)
        r_ok = client.post("/api/estoque/cadastrar", data={
            "codigo_barras": test_ean, "nome": "Leite Fermentado Pytest", "preco": "20.00",
            "custo_unitario": "12.00", "quantidade": "4", "estoque_minimo": "3",
            "validade": "15/01/2027", "data_fabricacao": "01/12/2026",
            "numero_lote": "PY-L01", "setor": "Laticinios", "fornecedor_id": "FOR-01",
            "matricula_usuario": "EST-001",
        })
        assert r_ok.status_code == 200, r_ok.text

        # 3. Segundo lote com precos proprios, validade posterior e autoria (EST-002)
        r_l2 = client.post(f"/api/estoque/produto/{test_ean}/lotes", json={
            "numero_lote": "PY-L02", "quantidade": 8,
            "data_fabricacao": "10/12/2026", "data_validade": "20/05/2027",
            "preco_compra": 13.00, "preco_venda": 22.00,
            "matricula_usuario": "EST-002",
        })
        assert r_l2.status_code == 200 and r_l2.json()["novo_estoque"] == 12

        ficha = client.get(f"/api/estoque/produto/{test_ean}").json()
        l1 = [l for l in ficha["lotes"] if l["numero_lote"] == "PY-L01"][0]
        l2 = [l for l in ficha["lotes"] if l["numero_lote"] == "PY-L02"][0]
        assert l1["cadastrado_por_matricula"] == "EST-001" and bool(l1["cadastrado_por"])
        assert l2["cadastrado_por_matricula"] == "EST-002" and bool(l2["cadastrado_por"])

        # 4. Iniciar promocao no Lote 1 -> PDV aplica automaticamente
        r_p1 = client.post(f"/api/estoque/lote/{l1['lote_id']}/promocao/iniciar", json={
            "preco_promocional": 15.00, "motivo": "Teste FEFO promo",
        })
        assert r_p1.status_code == 200

        pdv = client.get(f"/api/pdv/produto/{test_ean}").json()
        assert pdv["em_promocao"] is True and pdv["preco"] == 15.0 and pdv["lote_fefo"] == "PY-L01"

        time.sleep(1.05)

        # 5. Venda de 6 un.: esgota PY-L01 (4 un. a R$15) e baixa 2 un. de PY-L02 (a R$22)
        r_v = client.post("/api/pdv/finalizar", json={
            "matricula_operador": "OP-001", "forma_pagamento": "PIX", "total": 104.00,
            "num_caixa": "Caixa 01", "cliente_id": "CLI-000",
            "itens": [{"codigo_barras": test_ean, "nome": "Leite Fermentado Pytest", "preco": 15.00, "quantidade": 6}],
        })
        assert r_v.status_code == 200
        created_cupons.append(r_v.json()["cupom"])

        ficha2 = client.get(f"/api/estoque/produto/{test_ean}").json()
        l1_f = [l for l in ficha2["lotes"] if l["numero_lote"] == "PY-L01"][0]
        l2_f = [l for l in ficha2["lotes"] if l["numero_lote"] == "PY-L02"][0]

        assert l1_f["quantidade"] == 0 and l1_f["estado_grafo"] == "LoteEsgotadO"
        assert bool(l1_f["data_esgotamento"])
        assert l1_f["em_promocao"] is False and l1_f["tempo_promocao_texto"] != "Nunca entrou"
        assert l1_f["receita_realizada"] == 60.0 and l1_f["lucro_realizado"] == 12.0
        assert l2_f["quantidade"] == 6 and l2_f["receita_realizada"] == 44.0 and l2_f["lucro_realizado"] == 18.0

        # PDV agora aponta automaticamente para PY-L02 a R$ 22,00
        pdv2 = client.get(f"/api/pdv/produto/{test_ean}").json()
        assert pdv2["lote_fefo"] == "PY-L02" and pdv2["preco"] == 22.0 and pdv2["em_promocao"] is False

        # 6. Recebimento de PO gera (:PedidoCompra)-[:GEROU_LOTE]->(:Lote)
        r_po = client.post("/api/compras/pos", json={
            "fornecedor_id": "FOR-01", "matricula_criador": "ACO-001",
            "justificativa": "Pytest GEROU_LOTE", "prioritario": False,
            "itens": [{"codigo_barras": test_ean, "quantidade": 5, "recomendada": 5, "custo_unitario": 11.50}],
        })
        po_num = r_po.json()["po_number"]
        created_pos.append(po_num)
        assert client.post(f"/api/compras/pos/{po_num}/decidir", json={"acao": "aprovar", "matricula_usuario": "SUP-001"}).status_code == 200
        assert client.post(f"/api/compras/pos/{po_num}/decidir", json={"acao": "submeter", "matricula_usuario": "COM-001"}).status_code == 200
        assert client.post(f"/api/compras/pos/{po_num}/decidir", json={
            "acao": "receber", "matricula_usuario": "REC-001",
            "lotes": [{"codigo_barras": test_ean, "numero_lote": "PY-PO-REAL", "data_fabricacao": "05/12/2026", "data_validade": "30/09/2027", "preco_venda": 21.00}],
        }).status_code == 200

        ficha3 = client.get(f"/api/estoque/produto/{test_ean}").json()
        l_po = [l for l in ficha3["lotes"] if l["numero_lote"] == "PY-PO-REAL"]
        assert len(l_po) == 1 and l_po[0]["po_origem"] == po_num and l_po[0]["preco_compra"] == 11.5 and l_po[0]["preco_venda"] == 21.0
        assert l_po[0]["cadastrado_por_matricula"] == "REC-001" and bool(l_po[0]["cadastrado_por"])
    finally:
        for cp in created_cupons:
            db.executar_query("MATCH (v:Venda {Cupom: $cp}) DETACH DELETE v", {"cp": cp})
        for po_num in created_pos:
            db.executar_query("MATCH (po:PedidoCompra {PONumber: $po}) DETACH DELETE po", {"po": po_num})
        db.executar_query(
            """
            MATCH (p:Produto {CodigoBarras: $ean})
            OPTIONAL MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
            OPTIONAL MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
            OPTIONAL MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
            OPTIONAL MATCH (p)-[:TEM_LOTE]->(l:Lote)
            OPTIONAL MATCH (l)-[:TEVE_PROMOCAO]->(pr:PromocaoLote)
            DETACH DELETE pr, l, ne, np, nr, p
            """,
            {"ean": test_ean},
        )
