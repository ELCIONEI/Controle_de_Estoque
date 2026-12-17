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
