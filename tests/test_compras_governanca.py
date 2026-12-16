"""
Testes de Governanca de Compras (Procurement Markt-Plus):
  - 1 PO consolidado por Fornecedor + alerta de desvio (>3x / <1/3)
  - Cascata L1 -> L2 -> L3 (passthrough) + PriorityPoS direto L3
  - Rejeicao e Resubmissao auditavel (HAS_PREVIOUS_PO)
  - Separacao de papeis pos-aprovacao (Comprador -> Recebimento -> Financeiro)
  - Alteracao governada de faixas (:PolicyChange)
"""


def test_ciclo_completo_compras_governanca(client, db):
    created_pos = []
    created_policies = []
    orig_faixas = client.get("/api/compras/faixas").json()["faixas"]
    orig_prod_state = {}

    prods_forn = db.executar_query("""
        MATCH (forn:Fornecedor)-[:FORNECE_PRODUTO]->(p:Produto)
        MATCH (:FornecedorAtivO)-[:IS_FORNECEDOR_ATIVO]->(forn)
        MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
        WITH forn, collect({
            codigo: p.CodigoBarras,
            custo: coalesce(p.CustoUnitario, 10.0),
            estoque: ne.Quantidade,
            em_pedido: np.QuantidadeEmPedido
        }) AS prods
        WHERE size(prods) >= 2
        RETURN forn.FornecedorID AS fid, prods[0..2] AS itens
        LIMIT 1
    """)
    assert prods_forn, "Nenhum fornecedor ativo com >= 2 produtos encontrado."
    fid = prods_forn[0]["fid"]
    p1, p2 = prods_forn[0]["itens"][0], prods_forn[0]["itens"][1]
    for p in (p1, p2):
        orig_prod_state[p["codigo"]] = (p["estoque"], p["em_pedido"])

    try:
        # 1. Recomendacoes consolidadas
        r_rec = client.get("/api/compras/recomendacoes")
        assert r_rec.status_code == 200
        assert isinstance(r_rec.json().get("fornecedores"), list)

        # 2. Criar PO multi-item > L2 com desvio >3x
        l2_lim = orig_faixas["L2"]["limite"]
        custo_alto = max(float(p1["custo"]), 50.0)
        qtd_p1 = int((l2_lim + 2500.0) / custo_alto) + 5
        rec_p1 = max(1, qtd_p1 // 5)
        r_po = client.post("/api/compras/pos", json={
            "fornecedor_id": fid,
            "matricula_criador": "ACO-001",
            "justificativa": "Pytest cascata L1->L2->L3",
            "prioritario": False,
            "itens": [
                {"codigo_barras": p1["codigo"], "quantidade": qtd_p1, "recomendada": rec_p1, "custo_unitario": custo_alto},
                {"codigo_barras": p2["codigo"], "quantidade": 8, "recomendada": 8, "custo_unitario": float(p2["custo"] or 10.0)},
            ],
        })
        assert r_po.status_code == 200, r_po.text
        po_l3 = r_po.json()["po_number"]
        created_pos.append(po_l3)
        assert len(r_po.json()["alertas_desvio"]) >= 1

        # 3. Cascata L1 -> L2 -> L3 rigorosa
        assert client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "aprovar", "matricula_usuario": "COM-001"}).status_code == 400
        assert client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "aprovar", "matricula_usuario": "GER-001"}).status_code == 400

        r_l1 = client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "aprovar", "matricula_usuario": "SUP-001"})
        assert r_l1.status_code == 200 and r_l1.json()["novo_estado"] == "NewPoS" and r_l1.json()["passthrough"] is True

        assert client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "aprovar", "matricula_usuario": "GER-001"}).status_code == 400

        r_l2 = client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "aprovar", "matricula_usuario": "COM-001"})
        assert r_l2.status_code == 200 and r_l2.json()["novo_estado"] == "NewPoS" and r_l2.json()["passthrough"] is True

        r_l3 = client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "aprovar", "matricula_usuario": "GER-001"})
        assert r_l3.status_code == 200 and r_l3.json()["novo_estado"] == "ApprovedPoS"

        # 4. Separacao Gerente de Compras -> Recebimento -> Financeiro
        assert client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "submeter", "matricula_usuario": "ACO-001"}).status_code == 400
        r_sub = client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "submeter", "matricula_usuario": "COM-001"})
        assert r_sub.status_code == 200 and r_sub.json()["novo_estado"] == "SubmittedPoS"

        # Financeiro bloqueado antes da entrega
        assert client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "pagar", "matricula_usuario": "FIN-001"}).status_code == 400

        # Recebimento fisico
        r_rec_po = client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "receber", "matricula_usuario": "REC-001"})
        assert r_rec_po.status_code == 200 and r_rec_po.json()["entregue_estoque"] is True

        # Pagamento pelo Financeiro -> ClosedPoS
        assert client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "pagar", "matricula_usuario": "REC-001"}).status_code == 400
        r_pay = client.post(f"/api/compras/pos/{po_l3}/decidir", json={"acao": "pagar", "matricula_usuario": "FIN-001"})
        assert r_pay.status_code == 200 and r_pay.json()["novo_estado"] == "ClosedPoS"

        # 5. PriorityPoS (L3 direto)
        r_prio = client.post("/api/compras/pos", json={
            "fornecedor_id": fid, "matricula_criador": "ACO-001",
            "justificativa": "Urgencia pytest", "prioritario": True,
            "itens": [{"codigo_barras": p2["codigo"], "quantidade": 4, "recomendada": 4, "custo_unitario": 10.0}],
        })
        po_prio = r_prio.json()["po_number"]
        created_pos.append(po_prio)
        assert client.post(f"/api/compras/pos/{po_prio}/decidir", json={"acao": "aprovar", "matricula_usuario": "SUP-001"}).status_code == 400
        assert client.post(f"/api/compras/pos/{po_prio}/decidir", json={"acao": "aprovar", "matricula_usuario": "COM-001"}).status_code == 400
        r_prio_ok = client.post(f"/api/compras/pos/{po_prio}/decidir", json={"acao": "aprovar", "matricula_usuario": "GER-001"})
        assert r_prio_ok.status_code == 200 and r_prio_ok.json()["novo_estado"] == "ApprovedPoS"

        # 6. Rejeicao + Resubmissao (HAS_PREVIOUS_PO)
        r_rej_po = client.post("/api/compras/pos", json={
            "fornecedor_id": fid, "matricula_criador": "ACO-001",
            "justificativa": "Teste rejeicao pytest", "prioritario": False,
            "itens": [{"codigo_barras": p2["codigo"], "quantidade": 10, "recomendada": 10, "custo_unitario": 10.0}],
        })
        po_rej = r_rej_po.json()["po_number"]
        created_pos.append(po_rej)
        assert client.post(f"/api/compras/pos/{po_rej}/decidir", json={"acao": "rejeitar", "matricula_usuario": "SUP-001", "motivo": "Ajustar"}).status_code == 200

        r_resub = client.post(f"/api/compras/pos/{po_rej}/resubmeter", json={
            "matricula_criador": "ACO-001", "justificativa": "Ajustado",
            "itens": [{"codigo_barras": p2["codigo"], "quantidade": 6, "recomendada": 6, "custo_unitario": 10.0}],
        })
        assert r_resub.status_code == 200 and r_resub.json()["po_anterior"] == po_rej
        created_pos.append(r_resub.json()["po_number"])
        # Segunda resubmissao bloqueada
        assert client.post(f"/api/compras/pos/{po_rej}/resubmeter", json={
            "matricula_criador": "ACO-001", "justificativa": "Dup",
            "itens": [{"codigo_barras": p2["codigo"], "quantidade": 6, "recomendada": 6, "custo_unitario": 10.0}],
        }).status_code == 400

        # 7. PolicyChange governado (somente Gerente Geral, Gerente de Compras e Administrador)
        for mat_bloq in ("ACO-001", "ACO-003", "SUP-001", "FIN-001"):
            assert client.put("/api/compras/faixas", json={"matricula_usuario": mat_bloq, "l1": 6000, "l2": 15000, "l3": 500000, "justificativa": "Bloqueado"}).status_code == 400
        assert client.put("/api/compras/faixas", json={"matricula_usuario": "GER-001", "l1": 15000, "l2": 10000, "l3": 500000, "justificativa": "Inv"}).status_code == 400
        r_pol_com = client.put("/api/compras/faixas", json={"matricula_usuario": "COM-001", "l1": 5500, "l2": 13500, "l3": 550000, "justificativa": "Pytest Gerente de Compras"})
        assert r_pol_com.status_code == 200
        created_policies.append(r_pol_com.json()["policy_change_id"])
        r_pol = client.put("/api/compras/faixas", json={"matricula_usuario": "GER-001", "l1": 6000, "l2": 15000, "l3": 600000, "justificativa": "Pytest Gerente Geral"})
        assert r_pol.status_code == 200
        created_policies.append(r_pol.json()["policy_change_id"])
    finally:
        for po_num in created_pos:
            db.executar_query(
                "MATCH (po:PedidoCompra {PONumber: $po}) OPTIONAL MATCH (l:Lote) WHERE l.LoteID STARTS WITH ('LOT-' + $po + '-') DETACH DELETE l, po",
                {"po": po_num},
            )
        for cod, (est, em_ped) in orig_prod_state.items():
            db.executar_query(
                f"""
                MATCH (p:Produto {{CodigoBarras: $cod}})
                MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
                MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
                MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
                SET ne.Quantidade = toInteger($est), np.QuantidadeEmPedido = toInteger($emp)
                {db._cypher_sincronizar_estado_produto()}
                """,
                {"cod": cod, "est": est, "emp": em_ped},
            )
        db.executar_query(
            """
            MATCH (c:Cargo) WHERE c.NivelAprovacao IN ['L1', 'L2', 'L3']
            SET c.BaseAprovacao = CASE c.NivelAprovacao WHEN 'L1' THEN 0.0 WHEN 'L2' THEN toFloat($l1) WHEN 'L3' THEN toFloat($l2) END,
                c.LimiteAprovacao = CASE c.NivelAprovacao WHEN 'L1' THEN toFloat($l1) WHEN 'L2' THEN toFloat($l2) WHEN 'L3' THEN toFloat($l3) END
            """,
            {"l1": orig_faixas["L1"]["limite"], "l2": orig_faixas["L2"]["limite"], "l3": orig_faixas["L3"]["limite"]},
        )
        for pid in created_policies:
            db.executar_query("MATCH (pc:PolicyChange {PolicyChangeID: $id}) DETACH DELETE pc", {"id": pid})
