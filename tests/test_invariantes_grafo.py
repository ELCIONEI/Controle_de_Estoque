"""
Auditoria de Invariantes Estruturais do Grafo Markt-Plus (Cypher 25 GRAPH TYPE).
Equivalente a test_demo_readiness_offline.py do NorthWind PLUS, validado ao vivo no Neo4j.
"""


def test_empresa_e_colecoes_raiz_existem(db):
    res = db.executar_query("""
        MATCH (e:Empresa {EmpresaID: 'MATRIZ'})
        MATCH (e)-[:TEM_ESTOQUE]->(est:Estoque {EstoqueID: 'MATRIZ'})
        MATCH (est)-[:TEM_PRODUTOS]->(:ProdutoS)
        MATCH (est)-[:TEM_LOTES]->(:LoteS)
        MATCH (e)-[:TEM_CARGOS]->(:CargoS)
        MATCH (e)-[:TEM_DIRETORIO_FUNCIONARIOS]->(:DiretorioFuncionarioS)
        MATCH (e)-[:TEM_FORNECEDORES]->(:FornecedorS)
        MATCH (e)-[:TEM_PEDIDOS_COMPRA]->(:PoS)
        MATCH (e)-[:TEM_VENDAS]->(:VendaS)
        MATCH (e)-[:TEM_CAIXAS]->(:CaixaS)
        MATCH (e)-[:TEM_CLIENTES]->(:ClienteS)
        RETURN e.Nome AS nome
    """)
    assert res and res[0]["nome"] == "Markt-Plus"


def test_nenhum_produto_sem_estado_ou_com_estado_duplicado(db):
    anomalias = db.executar_query("""
        MATCH (p:Produto)
        OPTIONAL MATCH (st)-[]->(p)
        WHERE st:ProdutoDisponiveL OR st:ProdutoEstoqueBaixO OR st:ProdutoEsgotadO OR st:ProdutoDescontinuadO
        WITH p, count(st) AS qtd_estados
        WHERE qtd_estados <> 1
        RETURN p.ProdutoID AS pid, p.NomeProduto AS nome, qtd_estados
    """) or []
    assert anomalias == [], f"Produtos com estados invalidos: {anomalias}"


def test_nenhum_produto_com_estoque_negativo_ou_sem_isotopos(db):
    anomalias = db.executar_query("""
        MATCH (p:Produto)
        OPTIONAL MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        OPTIONAL MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
        OPTIONAL MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
        WITH p, ne, np, nr
        WHERE ne IS NULL OR np IS NULL OR nr IS NULL OR ne.Quantidade < 0 OR np.QuantidadeEmPedido < 0
        RETURN p.ProdutoID AS pid, ne.Quantidade AS est, np.QuantidadeEmPedido AS ped
    """) or []
    assert anomalias == [], f"Produtos com isotopos invalidos ou negativos: {anomalias}"


def test_todos_os_lotes_tem_estado_unico_e_nao_negativo(db):
    anomalias = db.executar_query("""
        MATCH (l:Lote)
        OPTIONAL MATCH (st)-[]->(l)
        WHERE st:LoteAtivO OR st:LoteEmPromocaO OR st:LoteEsgotadO OR st:LoteVencidO
        WITH l, count(st) AS qtd_estados
        WHERE qtd_estados <> 1 OR l.QuantidadeLote < 0 OR l.DataEntrada IS NULL
        RETURN l.LoteID AS lid, l.NumeroLote AS num, l.QuantidadeLote AS qtd, qtd_estados
    """) or []
    assert anomalias == [], f"Lotes com invariantes quebradas: {anomalias}"


def test_todos_os_pos_tem_estado_unico(db):
    anomalias = db.executar_query("""
        MATCH (po:PedidoCompra)
        OPTIONAL MATCH (st)-[]->(po)
        WHERE st:NewPoS OR st:PriorityPoS OR st:ApprovedPoS OR st:SubmittedPoS OR st:RejectedPoS OR st:CancelledPoS OR st:ClosedPoS
        WITH po, count(st) AS qtd_estados
        WHERE qtd_estados <> 1
        RETURN po.PONumber AS po, qtd_estados
    """) or []
    assert anomalias == [], f"POs com estados duplicados ou ausentes: {anomalias}"


def test_nenhum_po_fechado_pago_sem_entrega_fisica_quando_tem_pagamento(db):
    anomalias = db.executar_query("""
        MATCH (po:PedidoCompra)-[:HAS_FINANCE_PAYMENT]->(:Funcionario)
        WHERE NOT EXISTS { (po)-[:HAS_WAREHOUSE_DELIVERY]->(:Funcionario) }
        RETURN po.PONumber AS po
    """) or []
    assert anomalias == [], f"POs pagos sem recebimento fisico: {anomalias}"


def test_faixas_aprovacao_contiguas_nos_cargos(db):
    faixas = db.obter_faixas_aprovacao()
    assert all(k in faixas for k in ("L1", "L2", "L3")), faixas
    l1, l2, l3 = faixas["L1"], faixas["L2"], faixas["L3"]
    assert 0.0 == l1["base"] < l1["limite"] == l2["base"] < l2["limite"] == l3["base"] < l3["limite"]


def test_funcionarios_e_cargos_consistentes(db):
    anomalias = db.executar_query("""
        MATCH (f:Funcionario)
        OPTIONAL MATCH (st)-[]->(f)
        WHERE st:FuncionarioAtivO OR st:FuncionarioDesligadO
        WITH f, count(st) AS qtd_estados
        WHERE qtd_estados <> 1
        RETURN f.Matricula AS mat, qtd_estados
    """) or []
    assert anomalias == [], f"Funcionarios com estado invalido: {anomalias}"


def test_segregacao_pdv_nenhum_supervisor_ou_gerente_realiza_vendas(db):
    anomalias = db.executar_query("""
        MATCH (v:Venda)-[:REALIZADA_POR]->(f:Funcionario)
        MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
        WHERE coalesce(c.PermissaoPDV, false) = false OR coalesce(c.PermissaoLiberacoes, false) = true
        RETURN v.Cupom AS cupom, f.Matricula AS mat, c.NomeCargo AS cargo
    """) or []
    assert anomalias == [], f"Violacao de segregacao PDV (nao-operadores com vendas): {anomalias}"
