// ============================================================================
// Markt-Plus — ONTOLOGY_VERSION: v1.5 — Graph-Native Data Model Import
// Referencia arquitetural: NorthWind PLUS (Marcos Pinedo)
// ============================================================================
// Principios aplicados:
//   1. Proper Noun Nodes (identidade pura em cada entidade)
//   2. Isotopos para valores mutaveis (NivelEstoque, NivelPedido, NivelReposicao)
//   3. Lean Nodes / Collections (Estado = Posicao no Grafo)
//   4. Never Delete Nodes (historico preservado em arestas e colecoes; excecao
//      documentada: politica de retencao 12 meses dos PDVs com arquivo morto JSON)
//   5. Regras como Dados (limites L1/L2/L3 e RBAC nos nos Cargo)
// ============================================================================

// 0. Limpeza inicial (executar em database dedicado, ex.: mercadoplus)
MATCH (n) DETACH DELETE n;
CALL apoc.schema.assert({}, {});

// 1. Nos Raiz e Colecoes de Dominio / Estado (Supersets -> Subsets)
CREATE (emp:Empresa {EmpresaID: "MATRIZ", Nome: "Markt-Plus"})
CREATE (est:Estoque {EstoqueID: "MATRIZ", Nome: "Estoque Central"})
CREATE (emp)-[:TEM_ESTOQUE]->(est)

CREATE (sets:SetoreS {Name: "SetoreS"})
CREATE (fabs:FabricanteS {Name: "FabricanteS"})
CREATE (trps:TransportadoraS {Name: "TransportadoraS"})
CREATE (clis:ClienteS {Name: "ClienteS"})
CREATE (pgs:FormaPagamentoS {Name: "FormaPagamentoS"})
CREATE (crgs:CargoS {Name: "CargoS"})

CREATE (emp)-[:TEM_SETORES]->(sets)
CREATE (emp)-[:TEM_FABRICANTES]->(fabs)
CREATE (emp)-[:TEM_TRANSPORTADORAS]->(trps)
CREATE (emp)-[:TEM_CLIENTES]->(clis)
CREATE (emp)-[:TEM_FORMAS_PAGAMENTO]->(pgs)
CREATE (emp)-[:TEM_CARGOS]->(crgs)

// Colecoes de Estado: Produtos
CREATE (prds:ProdutoS {Name: "ProdutoS"})
CREATE (pdisp:ProdutoDisponiveL {Status: "Disponivel"})
CREATE (pbaix:ProdutoEstoqueBaixO {Status: "EstoqueBaixo"})
CREATE (pesg:ProdutoEsgotadO {Status: "Esgotado"})
CREATE (pdesc:ProdutoDescontinuadO {Status: "Descontinuado"})
CREATE (est)-[:TEM_PRODUTOS]->(prds)
CREATE (prds)-[:TEM_ESTADO_DISPONIVEL]->(pdisp)
CREATE (prds)-[:TEM_ESTADO_ESTOQUE_BAIXO]->(pbaix)
CREATE (prds)-[:TEM_ESTADO_ESGOTADO]->(pesg)
CREATE (prds)-[:TEM_ESTADO_DESCONTINUADO]->(pdesc)

// Colecoes de Estado: Lotes Inteligentes (FEFO & Promocoes)
CREATE (ls:LoteS {Name: "LoteS"})
CREATE (la:LoteAtivO {Status: "Ativo"})
CREATE (lp:LoteEmPromocaO {Status: "EmPromocao"})
CREATE (le:LoteEsgotadO {Status: "Esgotado"})
CREATE (lv:LoteVencidO {Status: "Vencido"})
CREATE (est)-[:TEM_LOTES]->(ls)
CREATE (ls)-[:TEM_ESTADO_LOTE_ATIVO]->(la)
CREATE (ls)-[:TEM_ESTADO_LOTE_PROMOCAO]->(lp)
CREATE (ls)-[:TEM_ESTADO_LOTE_ESGOTADO]->(le)
CREATE (ls)-[:TEM_ESTADO_LOTE_VENCIDO]->(lv)

// Colecoes de Estado: Funcionarios (RH)
CREATE (dfun:DiretorioFuncionarioS {Name: "DiretorioFuncionarioS"})
CREATE (fati:FuncionarioAtivO {Status: "Ativo"})
CREATE (fdes:FuncionarioDesligadO {Status: "Desligado"})
CREATE (emp)-[:TEM_DIRETORIO_FUNCIONARIOS]->(dfun)
CREATE (dfun)-[:HAS_FUNCIONARIO_ATIVO_STATE]->(fati)
CREATE (dfun)-[:HAS_FUNCIONARIO_DESLIGADO_STATE]->(fdes)

// Colecoes de Estado: Dependentes (RH — Never Delete)
CREATE (deps:DependenteS {Name: "DependenteS"})
CREATE (depa:DependenteAtivO {Status: "Ativo"})
CREATE (depr:DependenteRemovidO {Status: "Removido"})
CREATE (emp)-[:TEM_DEPENDENTES]->(deps)
CREATE (deps)-[:HAS_DEPENDENTE_ATIVO_STATE]->(depa)
CREATE (deps)-[:HAS_DEPENDENTE_REMOVIDO_STATE]->(depr)

// Colecoes de Estado: Fornecedores
CREATE (forns:FornecedorS {Name: "FornecedorS"})
CREATE (forna:FornecedorAtivO {Status: "Ativo"})
CREATE (forni:FornecedorInativO {Status: "Inativo"})
CREATE (emp)-[:TEM_FORNECEDORES]->(forns)
CREATE (forns)-[:HAS_FORNECEDOR_ATIVO_STATE]->(forna)
CREATE (forns)-[:HAS_FORNECEDOR_INATIVO_STATE]->(forni)

// Colecoes de Estado: Caixas (PDV)
CREATE (cxs:CaixaS {Name: "CaixaS"})
CREATE (cxa:CaixaAtivO {Status: "Ativo"})
CREATE (cxm:CaixaManutencaO {Status: "Manutencao"})
CREATE (emp)-[:TEM_CAIXAS]->(cxs)
CREATE (cxs)-[:HAS_CAIXA_ATIVO_STATE]->(cxa)
CREATE (cxs)-[:HAS_CAIXA_MANUTENCAO_STATE]->(cxm)

// Colecoes de Estado: Vendas
CREATE (vnds:VendaS {Name: "VendaS"})
CREATE (vndc:VendaConcluidA {Status: "Concluida"})
CREATE (vndx:VendaCanceladA {Status: "Cancelada"})
CREATE (emp)-[:TEM_VENDAS]->(vnds)
CREATE (vnds)-[:TEM_ESTADO_CONCLUIDA]->(vndc)
CREATE (vnds)-[:TEM_ESTADO_CANCELADA]->(vndx)

// Colecoes de Estado: Cancelamentos de Item (PDV)
CREATE (cancs:CancelamentoS {Name: "CancelamentoS"})
CREATE (cancp:CancelamentoPendentE {Status: "Pendente"})
CREATE (canca:CancelamentoAprovadO {Status: "Aprovado"})
CREATE (cancn:CancelamentoNegadO {Status: "Negado"})
CREATE (emp)-[:TEM_CANCELAMENTOS]->(cancs)
CREATE (cancs)-[:TEM_ESTADO_PENDENTE]->(cancp)
CREATE (cancs)-[:TEM_ESTADO_APROVADO]->(canca)
CREATE (cancs)-[:TEM_ESTADO_NEGADO]->(cancn)

// Colecoes de Estado: Pedidos de Compra (Ciclo Procurement Markt-Plus)
CREATE (pos:PoS {Name: "PoS"})
CREATE (npo:NewPoS {Name: "NewPoS"})
CREATE (ppo:PriorityPoS {Name: "PriorityPoS"})
CREATE (apo:ApprovedPoS {Name: "ApprovedPoS"})
CREATE (spo:SubmittedPoS {Name: "SubmittedPoS"})
CREATE (rpo:RejectedPoS {Name: "RejectedPoS"})
CREATE (xpo:CancelledPoS {Name: "CancelledPoS"})
CREATE (cpo:ClosedPoS {Name: "ClosedPoS"})
CREATE (emp)-[:TEM_PEDIDOS_COMPRA]->(pos)
CREATE (pos)-[:HAS_NEW_PO_STATE]->(npo)
CREATE (pos)-[:HAS_PRIORITY_PO_STATE]->(ppo)
CREATE (pos)-[:HAS_APPROVED_PO_STATE]->(apo)
CREATE (pos)-[:HAS_SUBMITTED_PO_STATE]->(spo)
CREATE (pos)-[:HAS_REJECTED_PO_STATE]->(rpo)
CREATE (pos)-[:HAS_CANCELLED_PO_STATE]->(xpo)
CREATE (pos)-[:HAS_CLOSED_PO_STATE]->(cpo);

// 2. Importar Setores
LOAD CSV WITH HEADERS FROM "file:///setores.csv" AS row
MATCH (sets:SetoreS {Name: "SetoreS"}), (est:Estoque {EstoqueID: "MATRIZ"})
CREATE (s:Setor {
    SetorID: row.SetorID,
    NomeSetor: row.NomeSetor,
    Descricao: row.Descricao,
    Corredor: row.Corredor,
    ControlaTemperatura: (row.ControlaTemperatura = "true")
})
CREATE (sets)-[:TEM_SETOR]->(s)
CREATE (est)-[:CONTROLA_SETOR]->(s);

// 3. Importar Fabricantes
LOAD CSV WITH HEADERS FROM "file:///fabricantes.csv" AS row
MATCH (fabs:FabricanteS {Name: "FabricanteS"})
CREATE (f:Fabricante {
    FabricanteID: row.FabricanteID,
    NomeFabricante: row.NomeFabricante,
    PaisOrigem: row.PaisOrigem,
    Site: row.Site
})
CREATE (fabs)-[:TEM_FABRICANTE]->(f);

// 4. Importar Fornecedores (normalizando Endereco, Contato e Estado Ativo/Inativo)
LOAD CSV WITH HEADERS FROM "file:///fornecedores.csv" AS row
MATCH (s:Setor {SetorID: row.SetorPrincipalID})
MATCH (fa:FornecedorAtivO {Status: "Ativo"}), (fi:FornecedorInativO {Status: "Inativo"})
CREATE (f:Fornecedor {
    FornecedorID: row.FornecedorID,
    CNPJ: row.CNPJ,
    RazaoSocial: row.RazaoSocial,
    NomeFantasia: row.NomeFantasia,
    Site: row.Site,
    PrazoEntregaDias: toInteger(row.PrazoEntregaDias)
})
CREATE (c:Contato {
    ContatoID: "CNT-" + row.FornecedorID,
    Nome: row.ContatoNome,
    Cargo: row.ContatoCargo,
    Telefone: row.Telefone,
    Email: row.Email
})
CREATE (e:Endereco {
    EnderecoID: "END-" + row.FornecedorID,
    Logradouro: row.Endereco,
    Cidade: row.Cidade,
    UF: row.UF,
    CEP: row.CEP
})
CREATE (f)-[:TEM_CONTATO]->(c)
CREATE (f)-[:TEM_ENDERECO_FORNECEDOR]->(e)
CREATE (f)-[:FORNECE_PARA]->(s)
FOREACH (_ IN CASE WHEN row.StatusFornecedor = "Ativo" THEN [1] ELSE [] END |
    CREATE (fa)-[:IS_FORNECEDOR_ATIVO {Desde: datetime()}]->(f)
)
FOREACH (_ IN CASE WHEN row.StatusFornecedor <> "Ativo" THEN [1] ELSE [] END |
    CREATE (fi)-[:IS_FORNECEDOR_INATIVO {Desde: datetime()}]->(f)
);

// 5. Importar Produtos + Isotopos (NivelEstoque, NivelPedido, NivelReposicao) + Colecoes de Estado
LOAD CSV WITH HEADERS FROM "file:///produtos.csv" AS row
MATCH (s:Setor {SetorID: row.SetorID})
MATCH (fab:Fabricante {FabricanteID: row.FabricanteID})
MATCH (forn:Fornecedor {FornecedorID: row.FornecedorPrincipalID})
MATCH (pdisp:ProdutoDisponiveL {Status: "Disponivel"})
MATCH (pbaix:ProdutoEstoqueBaixO {Status: "EstoqueBaixo"})
MATCH (pesg:ProdutoEsgotadO {Status: "Esgotado"})
MATCH (pdesc:ProdutoDescontinuadO {Status: "Descontinuado"})
CREATE (p:Produto {
    ProdutoID: row.ProdutoID,
    CodigoBarras: row.CodigoBarras,
    NomeProduto: row.NomeProduto,
    PesoVolume: row.PesoVolume,
    PrecoUnitario: toFloat(row.PrecoUnitario),
    CustoUnitario: toFloat(row.CustoUnitario),
    CaminhoImagem: row.CaminhoImagem
})
CREATE (ne:NivelEstoque {
    ProdutoID: row.ProdutoID,
    Quantidade: toInteger(row.EstoqueAtual),
    UltimaAtualizacao: datetime()
})
CREATE (np:NivelPedido {
    ProdutoID: row.ProdutoID,
    QuantidadeEmPedido: toInteger(row.EstoqueEmPedido),
    UltimaAtualizacao: datetime()
})
CREATE (nr:NivelReposicao {
    ProdutoID: row.ProdutoID,
    EstoqueMinimo: toInteger(row.EstoqueMinimo),
    UltimaAtualizacao: datetime()
})
CREATE (s)-[:CONTEM_PRODUTO]->(p)
CREATE (p)-[:PERTENCE_AO_SETOR]->(s)
CREATE (p)-[:FABRICADO_POR]->(fab)
CREATE (forn)-[:FORNECE_PRODUTO]->(p)
CREATE (p)-[:TEM_FORNECEDOR_PRINCIPAL]->(forn)
CREATE (p)-[:TEM_NIVEL_ESTOQUE]->(ne)
CREATE (p)-[:TEM_NIVEL_PEDIDO]->(np)
CREATE (p)-[:TEM_NIVEL_REPOSICAO]->(nr)
FOREACH (_ IN CASE WHEN toInteger(row.Descontinuado) = 1 THEN [1] ELSE [] END |
    CREATE (pdesc)-[:IS_PRODUTO_DESCONTINUADO {Desde: datetime()}]->(p)
)
FOREACH (_ IN CASE WHEN toInteger(row.Descontinuado) = 0 AND toInteger(row.EstoqueAtual) = 0 THEN [1] ELSE [] END |
    CREATE (pesg)-[:IS_PRODUTO_ESGOTADO {Desde: datetime()}]->(p)
)
FOREACH (_ IN CASE WHEN toInteger(row.Descontinuado) = 0 AND toInteger(row.EstoqueAtual) > 0 AND toInteger(row.EstoqueAtual) <= toInteger(row.EstoqueMinimo) THEN [1] ELSE [] END |
    CREATE (pbaix)-[:IS_PRODUTO_ESTOQUE_BAIXO {Desde: datetime()}]->(p)
)
FOREACH (_ IN CASE WHEN toInteger(row.Descontinuado) = 0 AND toInteger(row.EstoqueAtual) > toInteger(row.EstoqueMinimo) THEN [1] ELSE [] END |
    CREATE (pdisp)-[:IS_PRODUTO_DISPONIVEL {Desde: datetime()}]->(p)
);

// 6. Importar Lotes de Produtos (validade, precos e ciclo de vida separados da identidade do Produto)
LOAD CSV WITH HEADERS FROM "file:///lotes_produtos.csv" AS row
MATCH (p:Produto {ProdutoID: row.ProdutoID})
MATCH (la:LoteAtivO {Status: "Ativo"}), (le:LoteEsgotadO {Status: "Esgotado"}), (lv:LoteVencidO {Status: "Vencido"})
WITH p, row, la, le, lv,
     toInteger(row.QuantidadeLote) AS qtd,
     date(row.DataFabricacao) AS dt_fab,
     date(row.DataValidade) AS dt_val
WITH p, row, la, le, lv, qtd, dt_fab, dt_val,
     CASE
         WHEN qtd <= 0 THEN "Esgotado"
         WHEN dt_val < date() THEN "Vencido"
         ELSE "Ativo"
     END AS st_lote
CREATE (l:Lote {
    LoteID: row.LoteID,
    NumeroLote: row.NumeroLote,
    DataFabricacao: dt_fab,
    DataValidade: dt_val,
    DataEntrada: datetime({date: dt_fab, hour: 8, minute: 0, timezone: "America/Sao_Paulo"}),
    DataEsgotamento: CASE WHEN st_lote = "Esgotado" THEN datetime() ELSE null END,
    QuantidadeInicial: qtd,
    QuantidadeLote: qtd,
    PrecoCompra: toFloat(coalesce(p.CustoUnitario, p.PrecoUnitario * 0.65)),
    PrecoVenda: toFloat(p.PrecoUnitario),
    StatusLote: st_lote
})
CREATE (p)-[:TEM_LOTE]->(l)
FOREACH (_ IN CASE WHEN st_lote = "Ativo" THEN [1] ELSE [] END |
    CREATE (la)-[:IS_LOTE_ATIVO {Desde: l.DataEntrada}]->(l)
)
FOREACH (_ IN CASE WHEN st_lote = "Esgotado" THEN [1] ELSE [] END |
    CREATE (le)-[:IS_LOTE_ESGOTADO {Desde: datetime()}]->(l)
)
FOREACH (_ IN CASE WHEN st_lote = "Vencido" THEN [1] ELSE [] END |
    CREATE (lv)-[:IS_LOTE_VENCIDO {Desde: datetime()}]->(l)
);

// 7. Importar Cargos (Regras RBAC e Faixas de Aprovacao L1/L2/L3 como dados)
LOAD CSV WITH HEADERS FROM "file:///cargos.csv" AS row
MATCH (crgs:CargoS {Name: "CargoS"})
CREATE (c:Cargo {
    CargoID: row.CargoID,
    NomeCargo: row.NomeCargo,
    Descricao: row.Descricao,
    NivelAprovacao: row.NivelAprovacao,
    PermissaoEstoque: (row.PermissaoEstoque = "true"),
    PermissaoCompras: (row.PermissaoCompras = "true"),
    PermissaoRH: (row.PermissaoRH = "true"),
    PermissaoFornecedores: (row.PermissaoFornecedores = "true"),
    PermissaoVendas: (row.PermissaoVendas = "true"),
    PermissaoLiberacoes: (row.PermissaoLiberacoes = "true"),
    PermissaoPDV: (row.PermissaoPDV = "true"),
    PermissaoBuscaAvancada: (row.PermissaoBuscaAvancada = "true")
})
SET c.BaseAprovacao = CASE WHEN row.BaseAprovacao <> "" THEN toFloat(row.BaseAprovacao) ELSE null END,
    c.LimiteAprovacao = CASE WHEN row.LimiteAprovacao <> "" THEN toFloat(row.LimiteAprovacao) ELSE null END
CREATE (crgs)-[:TEM_CARGO]->(c);

// 8. Importar Funcionarios + Pessoas + Enderecos + Estado Ativo/Desligado
//    (Nota: SenhaHash, CPFHash e CPFCriptografado sao gravados em seguida pelo carregador Python)
LOAD CSV WITH HEADERS FROM "file:///funcionarios.csv" AS row
MATCH (emp:Empresa {EmpresaID: "MATRIZ"})
MATCH (c:Cargo {CargoID: row.CargoID})
MATCH (fati:FuncionarioAtivO {Status: "Ativo"}), (fdes:FuncionarioDesligadO {Status: "Desligado"})
CREATE (f:Funcionario {
    FuncionarioID: row.FuncionarioID,
    Matricula: row.Matricula,
    Email: row.Email,
    Telefone: row.Telefone,
    DataAdmissao: date(row.DataAdmissao),
    SenhaHash: ""
})
CREATE (pes:Pessoa {
    PessoaID: "PES-" + row.FuncionarioID,
    PrimeiroNome: row.PrimeiroNome,
    Sobrenome: row.Sobrenome,
    NomeCompleto: row.NomeCompleto,
    DataNascimento: date(row.DataNascimento),
    CPFHash: "",
    CPFCriptografado: ""
})
CREATE (end:Endereco {
    EnderecoID: "END-" + row.FuncionarioID,
    Bairro: row.Bairro,
    Cidade: row.Cidade,
    UF: row.UF
})
CREATE (f)-[:TEM_PESSOA]->(pes)
CREATE (pes)-[:TEM_ENDERECO_PESSOA]->(end)
CREATE (f)-[:TRABALHA_NA {Desde: date(row.DataAdmissao)}]->(emp)
FOREACH (_ IN CASE WHEN row.StatusFuncionario = "Ativo" THEN [1] ELSE [] END |
    CREATE (fati)-[:IS_FUNCIONARIO_ATIVO {Desde: date(row.DataAdmissao)}]->(f)
    CREATE (c)-[:CARGO_ATIVO {Desde: date(row.DataAdmissao)}]->(f)
)
FOREACH (_ IN CASE WHEN row.StatusFuncionario <> "Ativo" THEN [1] ELSE [] END |
    CREATE (fdes)-[:IS_FUNCIONARIO_DESLIGADO {Desde: date("2026-11-30")}]->(f)
    CREATE (c)-[:CARGO_ANTERIOR {Desde: date(row.DataAdmissao), Ate: date("2026-11-30")}]->(f)
);

// 8b. Hierarquia de supervisao (REPORTA_PARA)
LOAD CSV WITH HEADERS FROM "file:///funcionarios.csv" AS row
WITH row WHERE row.ReportaParaID <> ""
MATCH (f:Funcionario {FuncionarioID: row.FuncionarioID})
MATCH (sup:Funcionario {FuncionarioID: row.ReportaParaID})
CREATE (f)-[:REPORTA_PARA]->(sup);

// 8c. Autoria inicial dos Lotes importados (LOTE_CADASTRADO_POR)
MATCH (f1:Funcionario {Matricula: "EST-001"}),
      (f2:Funcionario {Matricula: "EST-002"}),
      (f3:Funcionario {Matricula: "REC-001"})
WITH [f1, f2, f3] AS equipe
MATCH (l:Lote)
WHERE NOT EXISTS { (l)-[:LOTE_CADASTRADO_POR]->(:Funcionario) }
WITH equipe, l
ORDER BY l.LoteID ASC
WITH equipe, collect(l) AS lotes
UNWIND range(0, size(lotes) - 1) AS idx
WITH lotes[idx] AS l, equipe[idx % size(equipe)] AS resp
CREATE (l)-[:LOTE_CADASTRADO_POR {DataHora: coalesce(l.DataEntrada, datetime())}]->(resp);

// 9. Importar Caixas (PDVs)
LOAD CSV WITH HEADERS FROM "file:///caixas.csv" AS row
MATCH (cxa:CaixaAtivO {Status: "Ativo"}), (cxm:CaixaManutencaO {Status: "Manutencao"})
CREATE (cx:Caixa {
    CaixaID: row.CaixaID,
    NomeCaixa: row.NomeCaixa,
    TipoCaixa: row.TipoCaixa,
    Localizacao: row.Localizacao
})
FOREACH (_ IN CASE WHEN row.Status = "Ativo" THEN [1] ELSE [] END |
    CREATE (cxa)-[:IS_CAIXA_ATIVO]->(cx)
)
FOREACH (_ IN CASE WHEN row.Status <> "Ativo" THEN [1] ELSE [] END |
    CREATE (cxm)-[:IS_CAIXA_MANUTENCAO]->(cx)
);

// 10. Importar Formas de Pagamento
LOAD CSV WITH HEADERS FROM "file:///formas_pagamento.csv" AS row
MATCH (pgs:FormaPagamentoS {Name: "FormaPagamentoS"})
CREATE (pg:FormaPagamento {
    FormaPagamentoID: row.FormaPagamentoID,
    NomeFormaPagamento: row.NomeFormaPagamento,
    Tipo: row.Tipo,
    TaxaPercentual: toFloat(row.TaxaPercentual),
    PrazoLiquidacaoDias: toInteger(row.PrazoLiquidacaoDias),
    AceitaTroco: (row.AceitaTroco = "true")
})
CREATE (pgs)-[:TEM_FORMA_PAGAMENTO]->(pg);

// 11. Importar Transportadoras
LOAD CSV WITH HEADERS FROM "file:///transportadoras.csv" AS row
MATCH (trps:TransportadoraS {Name: "TransportadoraS"})
CREATE (t:Transportadora {
    TransportadoraID: row.TransportadoraID,
    RazaoSocial: row.RazaoSocial,
    NomeFantasia: row.NomeFantasia,
    CNPJ: row.CNPJ,
    Telefone: row.Telefone,
    Email: row.Email
})
CREATE (trps)-[:TEM_TRANSPORTADORA]->(t);

// 12. Importar Clientes
LOAD CSV WITH HEADERS FROM "file:///clientes.csv" AS row
MATCH (clis:ClienteS {Name: "ClienteS"})
CREATE (c:Cliente {
    ClienteID: row.ClienteID,
    NomeCliente: row.NomeCliente,
    TipoCliente: row.TipoCliente,
    Documento: row.Documento,
    NivelFidelidade: row.NivelFidelidade,
    Telefone: row.Telefone,
    Email: row.Email,
    DataCadastro: date(row.DataCadastro)
})
CREATE (e:Endereco {
    EnderecoID: "END-" + row.ClienteID,
    Bairro: row.Bairro,
    Cidade: row.Cidade,
    UF: row.UF
})
CREATE (clis)-[:TEM_CLIENTE]->(c)
CREATE (c)-[:TEM_ENDERECO_CLIENTE]->(e);

// 13. Importar Vendas (com ZONED DATETIME, Caixa, FormaPagamento, Operador, Cliente e Colecao de Estado)
LOAD CSV WITH HEADERS FROM "file:///vendas.csv" AS row
MATCH (cli:Cliente {ClienteID: row.ClienteID})
MATCH (op:Funcionario {FuncionarioID: row.FuncionarioID})
MATCH (cx:Caixa {CaixaID: row.CaixaID})
MATCH (pg:FormaPagamento {FormaPagamentoID: row.FormaPagamentoID})
MATCH (vndc:VendaConcluidA {Status: "Concluida"}), (vndx:VendaCanceladA {Status: "Cancelada"})
CREATE (v:Venda {
    VendaID: row.VendaID,
    Cupom: row.Cupom,
    DataHora: datetime(row.DataHora),
    Total: toFloat(row.Total)
})
CREATE (v)-[:REALIZADA_POR {DataHora: datetime(row.DataHora)}]->(op)
CREATE (v)-[:NO_CAIXA]->(cx)
CREATE (v)-[:PAGO_COM {Valor: toFloat(row.Total)}]->(pg)
CREATE (v)-[:VENDA_PARA_CLIENTE]->(cli)
FOREACH (_ IN CASE WHEN row.StatusVenda = "Concluida" THEN [1] ELSE [] END |
    CREATE (vndc)-[:IS_VENDA_CONCLUIDA {DataHora: datetime(row.DataHora)}]->(v)
)
FOREACH (_ IN CASE WHEN row.StatusVenda <> "Concluida" THEN [1] ELSE [] END |
    CREATE (vndx)-[:IS_VENDA_CANCELADA {DataHora: datetime(row.DataHora)}]->(v)
);

// 14. Importar Itens de Venda
LOAD CSV WITH HEADERS FROM "file:///itens_venda.csv" AS row
MATCH (v:Venda {VendaID: row.VendaID})
MATCH (p:Produto {ProdutoID: row.ProdutoID})
CREATE (v)-[:CONTEM_ITEM {
    ItemSeq: toInteger(row.ItemSeq),
    Quantidade: toInteger(row.Quantidade),
    PrecoUnitario: toFloat(row.PrecoUnitario),
    Desconto: toFloat(row.Desconto),
    Subtotal: toFloat(row.Subtotal)
}]->(p);

// 15. Importar Pedidos de Compra (Ciclo completo Markt-Plus)
LOAD CSV WITH HEADERS FROM "file:///pedidos_compra.csv" AS row
MATCH (forn:Fornecedor {FornecedorID: row.FornecedorID})
MATCH (trp:Transportadora {TransportadoraID: row.TransportadoraID})
MATCH (criador:Funcionario {FuncionarioID: row.CriadoPorID})
MATCH (npo:NewPoS {Name: "NewPoS"}), (ppo:PriorityPoS {Name: "PriorityPoS"}),
      (apo:ApprovedPoS {Name: "ApprovedPoS"}), (spo:SubmittedPoS {Name: "SubmittedPoS"}),
      (rpo:RejectedPoS {Name: "RejectedPoS"}), (xpo:CancelledPoS {Name: "CancelledPoS"}),
      (cpo:ClosedPoS {Name: "ClosedPoS"})
OPTIONAL MATCH (aprov:Funcionario {FuncionarioID: row.AprovadoOuRejeitadoPorID})
CREATE (po:PedidoCompra {
    PONumber: row.PONumber,
    DataCriacao: datetime(row.DataCriacao),
    ValorTotal: toFloat(row.ValorTotal),
    Origem: row.Origem,
    Justificativa: row.Justificativa
})
CREATE (po)-[:PO_CRIADO_POR {DataHora: datetime(row.DataCriacao), Origem: row.Origem, Justificativa: row.Justificativa}]->(criador)
CREATE (po)-[:PO_PARA_FORNECEDOR]->(forn)
CREATE (po)-[:PO_TRANSPORTADORA]->(trp)
FOREACH (_ IN CASE WHEN row.StatusPO = "Novo" THEN [1] ELSE [] END |
    CREATE (npo)-[:IS_NEW_PO_STATE {DataHora: datetime(row.DataCriacao)}]->(po)
)
FOREACH (_ IN CASE WHEN row.StatusPO = "Prioritario" THEN [1] ELSE [] END |
    CREATE (ppo)-[:IS_PRIORITY_PO_STATE {DataHora: datetime(row.DataCriacao)}]->(po)
)
FOREACH (_ IN CASE WHEN row.StatusPO = "Aprovado" THEN [1] ELSE [] END |
    CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime(row.DataCriacao)}]->(po)
)
FOREACH (_ IN CASE WHEN row.StatusPO = "Submetido" THEN [1] ELSE [] END |
    CREATE (spo)-[:IS_SUBMITTED_PO_STATE {DataHora: datetime(row.DataCriacao)}]->(po)
)
FOREACH (_ IN CASE WHEN row.StatusPO = "Rejeitado" THEN [1] ELSE [] END |
    CREATE (rpo)-[:IS_REJECTED_PO_STATE {DataHora: datetime(row.DataCriacao)}]->(po)
)
FOREACH (_ IN CASE WHEN row.StatusPO = "Cancelado" THEN [1] ELSE [] END |
    CREATE (xpo)-[:IS_CANCELLED_PO_STATE {DataHora: datetime(row.DataCriacao)}]->(po)
)
FOREACH (_ IN CASE WHEN row.StatusPO = "Fechado" THEN [1] ELSE [] END |
    CREATE (cpo)-[:IS_CLOSED_PO_STATE {DataHora: datetime(row.DataCriacao)}]->(po)
)
FOREACH (_ IN CASE WHEN aprov IS NOT NULL AND row.StatusPO IN ["Aprovado", "Submetido", "Fechado"] THEN [1] ELSE [] END |
    CREATE (po)-[:PO_APROVADO_POR {DataHora: datetime(row.DataCriacao), Nivel: row.NivelAprovacao, Origem: row.Origem}]->(aprov)
)
FOREACH (_ IN CASE WHEN aprov IS NOT NULL AND row.StatusPO = "Rejeitado" THEN [1] ELSE [] END |
    CREATE (po)-[:PO_REJEITADO_POR {DataHora: datetime(row.DataCriacao), Nivel: row.NivelAprovacao, Motivo: row.Justificativa}]->(aprov)
)
FOREACH (_ IN CASE WHEN aprov IS NOT NULL AND row.StatusPO = "Cancelado" THEN [1] ELSE [] END |
    CREATE (po)-[:PO_CANCELADO_POR {DataHora: datetime(row.DataCriacao), Motivo: row.Justificativa}]->(aprov)
);

// 16. Importar Itens de Pedido de Compra
LOAD CSV WITH HEADERS FROM "file:///itens_pedido_compra.csv" AS row
MATCH (po:PedidoCompra {PONumber: row.PONumber})
MATCH (p:Produto {ProdutoID: row.ProdutoID})
CREATE (po)-[:TEM_ITEM_PO {
    ItemSeq: toInteger(row.ItemSeq),
    QuantidadePedida: toInteger(row.QuantidadePedida),
    QuantidadeRecomendada: toInteger(row.QuantidadeRecomendada),
    CustoUnitario: toFloat(row.CustoUnitario),
    Desconto: toFloat(row.Desconto),
    Subtotal: toFloat(row.Subtotal)
}]->(p);

// 17. Importar Cancelamentos de Item no PDV (Auditoria no Grafo)
LOAD CSV WITH HEADERS FROM "file:///cancelamentos_item.csv" AS row
MATCH (v:Venda {VendaID: row.VendaID})
MATCH (cx:Caixa {CaixaID: row.CaixaID})
MATCH (p:Produto {ProdutoID: row.ProdutoID})
MATCH (op:Funcionario {FuncionarioID: row.OperadorID})
MATCH (cp:CancelamentoPendentE {Status: "Pendente"}),
      (ca:CancelamentoAprovadO {Status: "Aprovado"}),
      (cn:CancelamentoNegadO {Status: "Negado"})
OPTIONAL MATCH (ger:Funcionario {FuncionarioID: row.GerenteAutorizadorID})
CREATE (sc:SolicitacaoCancelamento {
    CancelamentoID: row.CancelamentoID,
    ItemSeq: toInteger(row.ItemSeq),
    TipoAutorizacao: row.TipoAutorizacao,
    Motivo: row.Motivo,
    DataHora: datetime(row.DataHora)
})
CREATE (sc)-[:CANCELAMENTO_NA_VENDA]->(v)
CREATE (sc)-[:CANCELAMENTO_NO_CAIXA]->(cx)
CREATE (sc)-[:CANCELAMENTO_DO_PRODUTO]->(p)
CREATE (sc)-[:SOLICITADO_POR]->(op)
FOREACH (_ IN CASE WHEN ger IS NOT NULL THEN [1] ELSE [] END |
    CREATE (sc)-[:DECIDIDO_POR {DataHora: datetime(row.DataHora), Decisao: row.Status}]->(ger)
)
FOREACH (_ IN CASE WHEN row.Status = "Pendente" THEN [1] ELSE [] END |
    CREATE (cp)-[:IS_CANCELAMENTO_PENDENTE {DataHora: datetime(row.DataHora)}]->(sc)
)
FOREACH (_ IN CASE WHEN row.Status = "Aprovado" THEN [1] ELSE [] END |
    CREATE (ca)-[:IS_CANCELAMENTO_APROVADO {DataHora: datetime(row.DataHora)}]->(sc)
)
FOREACH (_ IN CASE WHEN row.Status = "Negado" THEN [1] ELSE [] END |
    CREATE (cn)-[:IS_CANCELAMENTO_NEGADO {DataHora: datetime(row.DataHora)}]->(sc)
);

// 18. Constraints de Unicidade e Indices de Performance
CREATE CONSTRAINT setor_id_unico IF NOT EXISTS FOR (s:Setor) REQUIRE s.SetorID IS UNIQUE;
CREATE CONSTRAINT setor_nome_unico IF NOT EXISTS FOR (s:Setor) REQUIRE s.NomeSetor IS UNIQUE;
CREATE CONSTRAINT fabricante_id_unico IF NOT EXISTS FOR (f:Fabricante) REQUIRE f.FabricanteID IS UNIQUE;
CREATE CONSTRAINT fabricante_nome_unico IF NOT EXISTS FOR (f:Fabricante) REQUIRE f.NomeFabricante IS UNIQUE;
CREATE CONSTRAINT fornecedor_id_unico IF NOT EXISTS FOR (f:Fornecedor) REQUIRE f.FornecedorID IS UNIQUE;
CREATE CONSTRAINT fornecedor_cnpj_unico IF NOT EXISTS FOR (f:Fornecedor) REQUIRE f.CNPJ IS UNIQUE;
CREATE CONSTRAINT produto_id_unico IF NOT EXISTS FOR (p:Produto) REQUIRE p.ProdutoID IS UNIQUE;
CREATE CONSTRAINT produto_ean_unico IF NOT EXISTS FOR (p:Produto) REQUIRE p.CodigoBarras IS UNIQUE;
CREATE CONSTRAINT lote_id_unico IF NOT EXISTS FOR (l:Lote) REQUIRE l.LoteID IS UNIQUE;
CREATE CONSTRAINT cargo_id_unico IF NOT EXISTS FOR (c:Cargo) REQUIRE c.CargoID IS UNIQUE;
CREATE CONSTRAINT cargo_nome_unico IF NOT EXISTS FOR (c:Cargo) REQUIRE c.NomeCargo IS UNIQUE;
CREATE CONSTRAINT funcionario_id_unico IF NOT EXISTS FOR (f:Funcionario) REQUIRE f.FuncionarioID IS UNIQUE;
CREATE CONSTRAINT funcionario_matricula_unico IF NOT EXISTS FOR (f:Funcionario) REQUIRE f.Matricula IS UNIQUE;
CREATE CONSTRAINT pessoa_id_unico IF NOT EXISTS FOR (p:Pessoa) REQUIRE p.PessoaID IS UNIQUE;
CREATE CONSTRAINT caixa_id_unico IF NOT EXISTS FOR (c:Caixa) REQUIRE c.CaixaID IS UNIQUE;
CREATE CONSTRAINT caixa_nome_unico IF NOT EXISTS FOR (c:Caixa) REQUIRE c.NomeCaixa IS UNIQUE;
CREATE CONSTRAINT pagamento_id_unico IF NOT EXISTS FOR (p:FormaPagamento) REQUIRE p.FormaPagamentoID IS UNIQUE;
CREATE CONSTRAINT pagamento_nome_unico IF NOT EXISTS FOR (p:FormaPagamento) REQUIRE p.NomeFormaPagamento IS UNIQUE;
CREATE CONSTRAINT transportadora_id_unico IF NOT EXISTS FOR (t:Transportadora) REQUIRE t.TransportadoraID IS UNIQUE;
CREATE CONSTRAINT cliente_id_unico IF NOT EXISTS FOR (c:Cliente) REQUIRE c.ClienteID IS UNIQUE;
CREATE CONSTRAINT venda_id_unico IF NOT EXISTS FOR (v:Venda) REQUIRE v.VendaID IS UNIQUE;
CREATE CONSTRAINT venda_cupom_unico IF NOT EXISTS FOR (v:Venda) REQUIRE v.Cupom IS UNIQUE;
CREATE CONSTRAINT po_number_unico IF NOT EXISTS FOR (po:PedidoCompra) REQUIRE po.PONumber IS UNIQUE;
CREATE CONSTRAINT cancelamento_id_unico IF NOT EXISTS FOR (sc:SolicitacaoCancelamento) REQUIRE sc.CancelamentoID IS UNIQUE;
CREATE INDEX produto_nome_idx IF NOT EXISTS FOR (p:Produto) ON (p.NomeProduto);
CREATE INDEX venda_data_idx IF NOT EXISTS FOR (v:Venda) ON (v.DataHora);
