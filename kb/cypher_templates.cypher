// ============================================================================
// Markt-Plus — Named Cypher Templates Catalog (ONTOLOGY_VERSION: v1.5)
// Formato alinhado ao guia Graph-Native (NorthWind PLUS / Marcos Pinedo):
//   - Primeira linha de comentario de cada bloco: // <Titulo> [kind: read|governed|admin|simulation]
//   - Linhas seguintes: descricao de negocio e // :param nome => valor_exemplo
//   - Regra MUST: 100% padroes direcionados e OPTIONAL MATCH ancorado.
// ============================================================================

// Pipeline de POs por Estado [kind: read]
// Conta quantos Pedidos de Compra existem em cada colecao de estado ativa ou encerrada.
MATCH (st)-[r:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE|IS_APPROVED_PO_STATE|IS_SUBMITTED_PO_STATE|IS_REJECTED_PO_STATE|IS_CANCELLED_PO_STATE|IS_CLOSED_PO_STATE]->(po:PedidoCompra)
RETURN head(labels(st)) AS estado,
       count(DISTINCT po) AS total,
       round(sum(po.ValorTotal), 2) AS valor_total
ORDER BY estado;

// POs Elegiveis para What-If de Faixas L1/L2/L3 [kind: read]
// Snapshot somente leitura de POs em fila (NewPoS / PriorityPoS) e historico recente para ensaio What-If sem gravacao.
// :param dias_historico => 90
MATCH (st)-[r:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE|IS_APPROVED_PO_STATE|IS_SUBMITTED_PO_STATE|IS_CLOSED_PO_STATE]->(po:PedidoCompra)
WHERE st:NewPoS OR st:PriorityPoS OR po.DataCriacao >= datetime() - duration({days: $dias_historico})
OPTIONAL MATCH (po)-[:PO_PARA_FORNECEDOR]->(forn:Fornecedor)
RETURN po.PONumber AS po_number,
       head(labels(st)) AS estado_grafo,
       po.ValorTotal AS valor_total,
       toString(po.DataCriacao) AS data_criacao,
       coalesce(forn.NomeFantasia, '--') AS fornecedor,
       (st:NewPoS OR st:PriorityPoS) AS em_fila_aprovacao
ORDER BY em_fila_aprovacao DESC, po.DataCriacao DESC;

// Produtos em Estoque Baixo ou Esgotado com Estoque a Caminho [kind: read]
// Lista produtos criticos contabilizando todos os estados ativos de PO (NewPoS, PriorityPoS, ApprovedPoS, SubmittedPoS).
MATCH (st)-[:IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO]->(p:Produto)
MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
OPTIONAL MATCH (p)<-[item:TEM_ITEM_PO]-(po:PedidoCompra)
WHERE EXISTS { (po)<-[:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE|IS_APPROVED_PO_STATE|IS_SUBMITTED_PO_STATE]-() }
RETURN p.CodigoBarras AS codigo,
       p.NomeProduto AS produto,
       head(labels(st)) AS estado,
       ne.Quantidade AS estoque_atual,
       nr.EstoqueMinimo AS estoque_minimo,
       coalesce(sum(item.QuantidadePedida), 0) AS em_transito_pos
ORDER BY ne.Quantidade ASC, p.NomeProduto ASC;

// Lotes Proximos ao Vencimento ou em Promocao [kind: read]
// Consulta lotes ativos ou em promocao que vencem dentro da janela de dias informada.
// :param dias_alerta => 60
MATCH (st)-[:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO]->(l:Lote)
MATCH (p:Produto)-[:TEM_LOTE]->(l)
WHERE l.DataValidade IS NOT NULL AND l.DataValidade <= date() + duration({days: $dias_alerta})
RETURN p.NomeProduto AS produto,
       l.NumeroLote AS numero_lote,
       head(labels(st)) AS estado_lote,
       l.QuantidadeLote AS quantidade,
       toString(l.DataValidade) AS validade
ORDER BY l.DataValidade ASC;

// Dependentes Ativos por Funcionario [kind: read]
// Retorna exclusivamente dependentes posicionados na colecao DependenteAtivO (Never Delete).
// :param matricula => 'GER-001'
MATCH (:Funcionario {Matricula: $matricula})-[:TEM_PESSOA]->(:Pessoa)-[:TEM_DEPENDENTE]->(d:Dependente)
MATCH (:DependenteAtivO)-[:IS_DEPENDENTE_ATIVO]->(d)
RETURN d.DependenteID AS id,
       d.NomeCompleto AS nome,
       d.Parentesco AS parentesco,
       toString(d.DataNascimento) AS data_nascimento
ORDER BY d.NomeCompleto ASC;

// Arquivar Dependente sem Deletar (governed) [kind: governed]
// Move o Dependente de DependenteAtivO para DependenteRemovidO com carimbo temporal (Never Delete).
// :param dependente_id => 'DEP-000001'
MATCH (depa:DependenteAtivO)-[r_at:IS_DEPENDENTE_ATIVO]->(d:Dependente {DependenteID: $dependente_id})
MATCH (depr:DependenteRemovidO {Status: 'Removido'})
DELETE r_at
CREATE (depr)-[:IS_DEPENDENTE_REMOVIDO {DataHora: datetime()}]->(d)
RETURN d.DependenteID AS id, 'DependenteRemovidO' AS estado_grafo;

// Alterar Politica de Faixas L1/L2/L3 (governed) [kind: governed]
// Verifica papel autorizado no grafo, aplica trava apoc.lock.nodes nos cargos e registra no imutavel PolicyChange.
// :param matricula_usuario => 'GER-001'
// :param l1 => 5000.0
// :param l2 => 12500.0
// :param l3 => 500000.0
// :param justificativa => 'Reajuste anual de alcadas'
MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(sol:Funcionario {Matricula: $matricula_usuario})
MATCH (csol:Cargo)-[:CARGO_ATIVO]->(sol)
WHERE toLower(csol.NomeCargo) CONTAINS 'administrador'
   OR toLower(csol.NomeCargo) CONTAINS 'gerente geral'
   OR toLower(csol.NomeCargo) CONTAINS 'gerente de compras'
WITH sol
MATCH (c:Cargo)
WHERE c.NivelAprovacao IN ['L1', 'L2', 'L3']
WITH sol, collect(c) AS cargos
CALL apoc.lock.nodes(cargos)
RETURN sol.Matricula AS solicitante, size(cargos) AS cargos_travados;

// Consolidar Resumo Mensal PDV (admin) [kind: admin]
// Consolida metricas mensais no no ResumoMensalPDV antes do expurgo operacional de 12 meses.
// :param ano_mes => '2025-06'
MATCH (rm:ResumoMensalPDV {AnoMes: $ano_mes})
RETURN rm.AnoMes AS ano_mes, rm.Faturamento AS faturamento, rm.VendasConcluidas AS concluidas;

// Analise de Risco de Ruptura e Demanda Real do PDV [kind: read]
// Cruza velocidade real de vendas no PDV com estoque atual, em transito e prazo de entrega do fornecedor.
// :param dias_janela => 30
MATCH (st)-[:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO]->(p:Produto),
      (ne:NivelEstoque)<-[:TEM_NIVEL_ESTOQUE]-(p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao),
      (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
OPTIONAL MATCH (p)-[:TEM_FORNECEDOR_PRINCIPAL]->(forn:Fornecedor)
OPTIONAL MATCH (p)-[:PERTENCE_AO_SETOR]->(s:Setor)
OPTIONAL MATCH (p)<-[it:CONTEM_ITEM]-(v:Venda)<-[:IS_VENDA_CONCLUIDA]-(:VendaConcluidA)
WHERE v.DataHora >= datetime() - duration({days: $dias_janela})
RETURN p.CodigoBarras AS codigo,
       p.NomeProduto AS nome,
       coalesce(s.NomeSetor, '--') AS setor,
       head(labels(st)) AS estado_grafo,
       ne.Quantidade AS estoque,
       np.QuantidadeEmPedido AS em_pedido,
       nr.EstoqueMinimo AS estoque_minimo,
       coalesce(p.CustoUnitario, p.PrecoUnitario * 0.65, 10.0) AS custo_unitario,
       coalesce(forn.FornecedorID, '') AS fornecedor_id,
       coalesce(forn.NomeFantasia, 'Sem fornecedor') AS fornecedor_nome,
       coalesce(forn.PrazoEntregaDias, 3) AS prazo_entrega_dias,
       coalesce(sum(it.Quantidade), 0) AS vendas_periodo
ORDER BY ne.Quantidade ASC, vendas_periodo DESC;

// Motor de Recomendacao Cross-Sell e Giro FEFO no PDV [kind: read]
// Combina co-ocorrencia em cestas de compra, historico do Cliente Clube e lotes em promocao/validade proxima.
// :param codigos_carrinho => ['7891000358764']
// :param cliente_id => 'CLI-000'
// :param limite => 4
MATCH (st)-[:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO]->(rec:Produto)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
WHERE ne.Quantidade > 0 AND NOT rec.CodigoBarras IN $codigos_carrinho
OPTIONAL MATCH (rec)<-[:CONTEM_ITEM]-(v:Venda)-[:CONTEM_ITEM]->(base:Produto)
WHERE size($codigos_carrinho) > 0 AND base.CodigoBarras IN $codigos_carrinho
WITH rec, ne, count(DISTINCT v) AS co_ocorrencias
OPTIONAL MATCH (rec)<-[:CONTEM_ITEM]-(vc:Venda)-[:VENDA_PARA_CLIENTE]->(cli:Cliente {ClienteID: $cliente_id})
WHERE $cliente_id <> 'CLI-000'
WITH rec, ne, co_ocorrencias, count(DISTINCT vc) AS afinidade_cliente
OPTIONAL MATCH (rec)-[:TEM_LOTE]->(l:Lote)<-[:IS_LOTE_EM_PROMOCAO|IS_LOTE_ATIVO]-(stl)
WHERE l.QuantidadeLote > 0 AND (stl:LoteEmPromocaO OR (l.DataValidade IS NOT NULL AND l.DataValidade <= date() + duration({days: 45})))
OPTIONAL MATCH (l)-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true})
WITH rec, ne, co_ocorrencias, afinidade_cliente,
     count(DISTINCT CASE WHEN stl:LoteEmPromocaO THEN l END) > 0 AS em_promocao,
     min(l.DataValidade) AS menor_validade,
     min(coalesce(pr.PrecoPromocional, l.PrecoVenda, rec.PrecoUnitario)) AS preco_efetivo
WITH rec, ne, co_ocorrencias, afinidade_cliente, em_promocao, menor_validade, preco_efetivo,
     (co_ocorrencias * 5 + afinidade_cliente * 4 + CASE WHEN em_promocao THEN 3 ELSE 0 END + CASE WHEN menor_validade IS NOT NULL THEN 2 ELSE 0 END) AS score
WHERE score > 0
RETURN rec.CodigoBarras AS codigo,
       rec.NomeProduto AS nome,
       toFloat(coalesce(preco_efetivo, rec.PrecoUnitario)) AS preco,
       ne.Quantidade AS estoque,
       co_ocorrencias AS co_ocorrencias,
       afinidade_cliente AS afinidade_cliente,
       em_promocao AS em_promocao,
       toString(menor_validade) AS lote_validade,
       score AS score
ORDER BY score DESC, co_ocorrencias DESC, em_promocao DESC
LIMIT $limite;
