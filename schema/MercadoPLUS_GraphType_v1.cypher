// ============================================================================
// GRAPH TYPE schema for Markt-Plus — ONTOLOGY_VERSION: v1.5 (Cypher 25 / Neo4j 2026+)
// Modelado nos principios Graph-Native (referencia arquitetural: NorthWind PLUS / Marcos Pinedo)
//
// CHANGELOG:
//   v1.0 — Base Graph-Native (Produtos, Isotopos, Lotes FEFO, Compras L1/L2/L3, RH, PDV)
//   v1.1 — Auditoria de autoria em lotes (LOTE_CADASTRADO_POR) e segregacao PDV
//   v1.2 — Ponto Eletronico 4 Batidas (:RegistroPonto) e Premiacoes (:Premiacao)
//   v1.3 — Perfil pessoal RH, Dependentes (:Dependente) e permissoes individuais
//   v1.4 — Politica de Retencao 12 Meses dos PDVs (:ResumoMensalPDV, :ExpurgoRetencao)
//   v1.5 — Never Delete em Dependentes (:DependenteS / :DependenteAtivO / :DependenteRemovidO),
//          Ontologia RDF/TTL, kb/semantics.json, catalogo de templates e What-If L1/L2/L3.
//
// ISOTOPOS & EXCECOES DOCUMENTADAS (Regra 4 & Regra 5 do guia Graph-Native):
//   1. Isotopos mutaveis em lugar:
//      - NivelEstoque.Quantidade (lock via apoc.lock.nodes)
//      - NivelPedido.QuantidadeEmPedido (lock via apoc.lock.nodes)
//      - NivelReposicao.EstoqueMinimo (lock via apoc.lock.nodes)
//   2. Excecoes operacionais mutaveis declaradas:
//      - Lote.QuantidadeLote e Lote.DataEsgotamento (atualizados sob apoc.lock.nodes na baixa FEFO)
//      - RegistroPonto (acumulacao diaria das 4 batidas cronologicas no mesmo dia)
//   3. Excecao explicita de negocio ao Never Delete (decisao do usuario):
//      - Expurgo automatico de retencao 12 meses de :Venda e :SolicitacaoCancelamento:
//        antes da remocao operacional, grava arquivo morto JSON fiscal, consolida
//        :ResumoMensalPDV e registra auditoria imutavel em :ExpurgoRetencao.
//   4. Propriedades de compatibilidade/legado mantidas opcionais (estado canonico vive nas colecoes):
//      - Lote.StatusLote (estado canonico: LoteAtivO / LoteEmPromocaO / LoteEsgotadO / LoteVencidO)
//      - SolicitacaoCancelamento.AutorizadoPorNome (decisor canonico: aresta DECIDIDO_POR)
// ============================================================================

ALTER CURRENT GRAPH TYPE SET {};

ALTER CURRENT GRAPH TYPE SET {

// ------- Entidades Principais (Proper Noun Nodes) -------

(emp:Empresa => {
    EmpresaID :: STRING NOT NULL,
    Nome :: STRING NOT NULL
}) REQUIRE (emp.EmpresaID) IS KEY,

(est:Estoque => {
    EstoqueID :: STRING NOT NULL,
    Nome :: STRING NOT NULL
}) REQUIRE (est.EstoqueID) IS KEY,

(s:Setor => {
    SetorID :: STRING NOT NULL,
    NomeSetor :: STRING NOT NULL,
    Descricao :: STRING,
    Corredor :: STRING,
    ControlaTemperatura :: BOOLEAN
}) REQUIRE (s.SetorID) IS KEY,

(fab:Fabricante => {
    FabricanteID :: STRING NOT NULL,
    NomeFabricante :: STRING NOT NULL,
    PaisOrigem :: STRING,
    Site :: STRING
}) REQUIRE (fab.FabricanteID) IS KEY,

(forn:Fornecedor => {
    FornecedorID :: STRING NOT NULL,
    CNPJ :: STRING NOT NULL,
    RazaoSocial :: STRING,
    NomeFantasia :: STRING NOT NULL,
    Site :: STRING,
    PrazoEntregaDias :: INTEGER
}) REQUIRE (forn.FornecedorID) IS KEY,

(cnt:Contato => {
    ContatoID :: STRING NOT NULL,
    Nome :: STRING,
    Cargo :: STRING,
    Telefone :: STRING,
    Email :: STRING
}) REQUIRE (cnt.ContatoID) IS KEY,

(end:Endereco => {
    EnderecoID :: STRING NOT NULL,
    Logradouro :: STRING,
    Bairro :: STRING,
    Cidade :: STRING,
    UF :: STRING,
    CEP :: STRING
}) REQUIRE (end.EnderecoID) IS KEY,

(p:Produto => {
    ProdutoID :: STRING NOT NULL,
    CodigoBarras :: STRING NOT NULL,
    NomeProduto :: STRING NOT NULL,
    PesoVolume :: STRING,
    PrecoUnitario :: FLOAT NOT NULL,
    CustoUnitario :: FLOAT,
    CaminhoImagem :: STRING
}) REQUIRE (p.ProdutoID) IS KEY,

(l:Lote => {
    LoteID :: STRING NOT NULL,
    NumeroLote :: STRING NOT NULL,
    DataFabricacao :: DATE,
    DataValidade :: DATE,
    DataEntrada :: ZONED DATETIME,
    DataEsgotamento :: ZONED DATETIME,
    QuantidadeInicial :: INTEGER,
    QuantidadeLote :: INTEGER NOT NULL,
    PrecoCompra :: FLOAT,
    PrecoVenda :: FLOAT,
    StatusLote :: STRING NOT NULL
}) REQUIRE (l.LoteID) IS KEY,

(pr:PromocaoLote => {
    PromocaoID :: STRING NOT NULL,
    PrecoPromocional :: FLOAT NOT NULL,
    PrecoAnterior :: FLOAT NOT NULL,
    DataInicio :: ZONED DATETIME NOT NULL,
    DataFim :: ZONED DATETIME,
    Motivo :: STRING,
    Ativa :: BOOLEAN NOT NULL
}) REQUIRE (pr.PromocaoID) IS KEY,

// ------- Isotopos (Valores Mutaveis Isolados) -------

(ne:NivelEstoque => {
    ProdutoID :: STRING NOT NULL,
    Quantidade :: INTEGER NOT NULL,
    UltimaAtualizacao :: ZONED DATETIME NOT NULL
}) REQUIRE (ne.ProdutoID) IS KEY,

(np:NivelPedido => {
    ProdutoID :: STRING NOT NULL,
    QuantidadeEmPedido :: INTEGER NOT NULL,
    UltimaAtualizacao :: ZONED DATETIME NOT NULL
}) REQUIRE (np.ProdutoID) IS KEY,

(nr:NivelReposicao => {
    ProdutoID :: STRING NOT NULL,
    EstoqueMinimo :: INTEGER NOT NULL,
    UltimaAtualizacao :: ZONED DATETIME NOT NULL
}) REQUIRE (nr.ProdutoID) IS KEY,

// ------- RH, Pessoas e Governanca -------

(c:Cargo => {
    CargoID :: STRING NOT NULL,
    NomeCargo :: STRING NOT NULL,
    Descricao :: STRING,
    NivelAprovacao :: STRING,
    BaseAprovacao :: FLOAT,
    LimiteAprovacao :: FLOAT,
    PermissaoEstoque :: BOOLEAN,
    PermissaoCompras :: BOOLEAN,
    PermissaoRH :: BOOLEAN,
    PermissaoFornecedores :: BOOLEAN,
    PermissaoVendas :: BOOLEAN,
    PermissaoLiberacoes :: BOOLEAN,
    PermissaoPDV :: BOOLEAN,
    PermissaoBuscaAvancada :: BOOLEAN
}) REQUIRE (c.CargoID) IS KEY,

(pes:Pessoa => {
    PessoaID :: STRING NOT NULL,
    PrimeiroNome :: STRING,
    Sobrenome :: STRING,
    NomeCompleto :: STRING NOT NULL,
    DataNascimento :: DATE,
    Genero :: STRING,
    EstadoCivil :: STRING,
    Naturalidade :: STRING,
    CPFHash :: STRING,
    CPFCriptografado :: STRING
}) REQUIRE (pes.PessoaID) IS KEY,

(dep:Dependente => {
    DependenteID :: STRING NOT NULL,
    NomeCompleto :: STRING NOT NULL,
    Parentesco :: STRING NOT NULL,
    DataNascimento :: DATE,
    Genero :: STRING
}) REQUIRE (dep.DependenteID) IS KEY,

(f:Funcionario => {
    FuncionarioID :: STRING NOT NULL,
    Matricula :: STRING NOT NULL,
    Email :: STRING,
    Telefone :: STRING,
    DataAdmissao :: DATE,
    SenhaHash :: STRING NOT NULL,
    CargaHorariaDiariaMin :: INTEGER,
    HorarioEntradaPrevisto :: STRING,
    PermissaoEstoque :: BOOLEAN,
    PermissaoCompras :: BOOLEAN,
    PermissaoRH :: BOOLEAN,
    PermissaoFornecedores :: BOOLEAN,
    PermissaoVendas :: BOOLEAN,
    PermissaoLiberacoes :: BOOLEAN,
    PermissaoBuscaAvancada :: BOOLEAN
}) REQUIRE (f.FuncionarioID) IS KEY,

// ------- PDV, Vendas e Logistica -------

(cx:Caixa => {
    CaixaID :: STRING NOT NULL,
    NomeCaixa :: STRING NOT NULL,
    TipoCaixa :: STRING,
    Localizacao :: STRING
}) REQUIRE (cx.CaixaID) IS KEY,

(pg:FormaPagamento => {
    FormaPagamentoID :: STRING NOT NULL,
    NomeFormaPagamento :: STRING NOT NULL,
    Tipo :: STRING,
    TaxaPercentual :: FLOAT,
    PrazoLiquidacaoDias :: INTEGER,
    AceitaTroco :: BOOLEAN
}) REQUIRE (pg.FormaPagamentoID) IS KEY,

(t:Transportadora => {
    TransportadoraID :: STRING NOT NULL,
    RazaoSocial :: STRING NOT NULL,
    NomeFantasia :: STRING NOT NULL,
    CNPJ :: STRING,
    Telefone :: STRING,
    Email :: STRING
}) REQUIRE (t.TransportadoraID) IS KEY,

(cli:Cliente => {
    ClienteID :: STRING NOT NULL,
    NomeCliente :: STRING NOT NULL,
    TipoCliente :: STRING,
    Documento :: STRING,
    NivelFidelidade :: STRING,
    DescontoPercentual :: FLOAT,
    Telefone :: STRING,
    Email :: STRING,
    DataCadastro :: DATE
}) REQUIRE (cli.ClienteID) IS KEY,

(v:Venda => {
    VendaID :: STRING NOT NULL,
    Cupom :: STRING NOT NULL,
    DataHora :: ZONED DATETIME NOT NULL,
    Total :: FLOAT NOT NULL
}) REQUIRE (v.VendaID) IS KEY,

(po:PedidoCompra => {
    PONumber :: STRING NOT NULL,
    DataCriacao :: ZONED DATETIME NOT NULL,
    ValorTotal :: FLOAT NOT NULL,
    Origem :: STRING NOT NULL,
    Justificativa :: STRING
}) REQUIRE (po.PONumber) IS KEY,

(sc:SolicitacaoCancelamento => {
    CancelamentoID :: STRING NOT NULL,
    ItemSeq :: INTEGER NOT NULL,
    TipoAutorizacao :: STRING NOT NULL,
    Motivo :: STRING,
    ProdutoNome :: STRING,
    OperadorNome :: STRING,
    AutorizadoPorNome :: STRING,
    DataHora :: ZONED DATETIME NOT NULL
}) REQUIRE (sc.CancelamentoID) IS KEY,

(pc:PolicyChange => {
    PolicyChangeID :: STRING NOT NULL,
    DataHora :: ZONED DATETIME NOT NULL,
    Justificativa :: STRING NOT NULL,
    L1Antes :: FLOAT NOT NULL,
    L1Depois :: FLOAT NOT NULL,
    L2Antes :: FLOAT NOT NULL,
    L2Depois :: FLOAT NOT NULL,
    L3Antes :: FLOAT NOT NULL,
    L3Depois :: FLOAT NOT NULL
}) REQUIRE (pc.PolicyChangeID) IS KEY,

(rp:RegistroPonto => {
    PontoID :: STRING NOT NULL,
    Data :: DATE NOT NULL,
    Tipo :: STRING NOT NULL,
    MinutosAtraso :: INTEGER NOT NULL,
    Observacao :: STRING,
    HoraEntrada :: ZONED DATETIME,
    HoraSaidaIntervalo :: ZONED DATETIME,
    HoraRetornoIntervalo :: ZONED DATETIME,
    HoraSaida :: ZONED DATETIME,
    MinutosTrabalhados :: INTEGER,
    MinutosIntervalo :: INTEGER,
    CargaPrevistaMin :: INTEGER,
    SaldoMinutos :: INTEGER,
    StatusJornada :: STRING
}) REQUIRE (rp.PontoID) IS KEY,

(pm:Premiacao => {
    PremiacaoID :: STRING NOT NULL,
    DataHora :: ZONED DATETIME NOT NULL,
    Categoria :: STRING NOT NULL,
    Descricao :: STRING NOT NULL,
    ValorBonus :: FLOAT
}) REQUIRE (pm.PremiacaoID) IS KEY,

(rm:ResumoMensalPDV => {
    AnoMes :: STRING NOT NULL,
    Ano :: INTEGER NOT NULL,
    Mes :: INTEGER NOT NULL,
    VendasConcluidas :: INTEGER NOT NULL,
    VendasCanceladas :: INTEGER NOT NULL,
    Faturamento :: FLOAT NOT NULL,
    TicketMedio :: FLOAT NOT NULL,
    CancelamentosItem :: INTEGER NOT NULL,
    ArquivoMorto :: STRING,
    ConsolidadoEm :: ZONED DATETIME NOT NULL
}) REQUIRE (rm.AnoMes) IS KEY,

(er:ExpurgoRetencao => {
    ExpurgoID :: STRING NOT NULL,
    DataHora :: ZONED DATETIME NOT NULL,
    RetencaoMeses :: INTEGER NOT NULL,
    DataCorte :: ZONED DATETIME NOT NULL,
    VendasRemovidas :: INTEGER NOT NULL,
    CancelamentosRemovidos :: INTEGER NOT NULL,
    MesesConsolidados :: INTEGER NOT NULL,
    Origem :: STRING NOT NULL,
    Responsavel :: STRING NOT NULL,
    ArquivoMorto :: STRING
}) REQUIRE (er.ExpurgoID) IS KEY,

// ------- Colecoes de Dominio e Estado (Lean Nodes) -------

(sets:SetoreS => { Name :: STRING NOT NULL }) REQUIRE (sets.Name) IS KEY,
(fabs:FabricanteS => { Name :: STRING NOT NULL }) REQUIRE (fabs.Name) IS KEY,
(trps:TransportadoraS => { Name :: STRING NOT NULL }) REQUIRE (trps.Name) IS KEY,
(clis:ClienteS => { Name :: STRING NOT NULL }) REQUIRE (clis.Name) IS KEY,
(pgs:FormaPagamentoS => { Name :: STRING NOT NULL }) REQUIRE (pgs.Name) IS KEY,
(crgs:CargoS => { Name :: STRING NOT NULL }) REQUIRE (crgs.Name) IS KEY,

(prds:ProdutoS => { Name :: STRING NOT NULL }) REQUIRE (prds.Name) IS KEY,
(pdisp:ProdutoDisponiveL => { Status :: STRING NOT NULL }) REQUIRE (pdisp.Status) IS KEY,
(pbaix:ProdutoEstoqueBaixO => { Status :: STRING NOT NULL }) REQUIRE (pbaix.Status) IS KEY,
(pesg:ProdutoEsgotadO => { Status :: STRING NOT NULL }) REQUIRE (pesg.Status) IS KEY,
(pdesc:ProdutoDescontinuadO => { Status :: STRING NOT NULL }) REQUIRE (pdesc.Status) IS KEY,

(ls:LoteS => { Name :: STRING NOT NULL }) REQUIRE (ls.Name) IS KEY,
(la:LoteAtivO => { Status :: STRING NOT NULL }) REQUIRE (la.Status) IS KEY,
(lp:LoteEmPromocaO => { Status :: STRING NOT NULL }) REQUIRE (lp.Status) IS KEY,
(le:LoteEsgotadO => { Status :: STRING NOT NULL }) REQUIRE (le.Status) IS KEY,
(lv:LoteVencidO => { Status :: STRING NOT NULL }) REQUIRE (lv.Status) IS KEY,

(dfun:DiretorioFuncionarioS => { Name :: STRING NOT NULL }) REQUIRE (dfun.Name) IS KEY,
(fati:FuncionarioAtivO => { Status :: STRING NOT NULL }) REQUIRE (fati.Status) IS KEY,
(fdes:FuncionarioDesligadO => { Status :: STRING NOT NULL }) REQUIRE (fdes.Status) IS KEY,

(deps:DependenteS => { Name :: STRING NOT NULL }) REQUIRE (deps.Name) IS KEY,
(depa:DependenteAtivO => { Status :: STRING NOT NULL }) REQUIRE (depa.Status) IS KEY,
(depr:DependenteRemovidO => { Status :: STRING NOT NULL }) REQUIRE (depr.Status) IS KEY,

(forns:FornecedorS => { Name :: STRING NOT NULL }) REQUIRE (forns.Name) IS KEY,
(forna:FornecedorAtivO => { Status :: STRING NOT NULL }) REQUIRE (forna.Status) IS KEY,
(forni:FornecedorInativO => { Status :: STRING NOT NULL }) REQUIRE (forni.Status) IS KEY,

(cxs:CaixaS => { Name :: STRING NOT NULL }) REQUIRE (cxs.Name) IS KEY,
(cxa:CaixaAtivO => { Status :: STRING NOT NULL }) REQUIRE (cxa.Status) IS KEY,
(cxm:CaixaManutencaO => { Status :: STRING NOT NULL }) REQUIRE (cxm.Status) IS KEY,

(vnds:VendaS => { Name :: STRING NOT NULL }) REQUIRE (vnds.Name) IS KEY,
(vndc:VendaConcluidA => { Status :: STRING NOT NULL }) REQUIRE (vndc.Status) IS KEY,
(vndx:VendaCanceladA => { Status :: STRING NOT NULL }) REQUIRE (vndx.Status) IS KEY,

(cancs:CancelamentoS => { Name :: STRING NOT NULL }) REQUIRE (cancs.Name) IS KEY,
(cancp:CancelamentoPendentE => { Status :: STRING NOT NULL }) REQUIRE (cancp.Status) IS KEY,
(canca:CancelamentoAprovadO => { Status :: STRING NOT NULL }) REQUIRE (canca.Status) IS KEY,
(cancn:CancelamentoNegadO => { Status :: STRING NOT NULL }) REQUIRE (cancn.Status) IS KEY,

(pos:PoS => { Name :: STRING NOT NULL }) REQUIRE (pos.Name) IS KEY,
(npo:NewPoS => { Name :: STRING NOT NULL }) REQUIRE (npo.Name) IS KEY,
(ppo:PriorityPoS => { Name :: STRING NOT NULL }) REQUIRE (ppo.Name) IS KEY,
(apo:ApprovedPoS => { Name :: STRING NOT NULL }) REQUIRE (apo.Name) IS KEY,
(spo:SubmittedPoS => { Name :: STRING NOT NULL }) REQUIRE (spo.Name) IS KEY,
(rpo:RejectedPoS => { Name :: STRING NOT NULL }) REQUIRE (rpo.Name) IS KEY,
(xpo:CancelledPoS => { Name :: STRING NOT NULL }) REQUIRE (xpo.Name) IS KEY,
(cpo:ClosedPoS => { Name :: STRING NOT NULL }) REQUIRE (cpo.Name) IS KEY,

// ------- Relacionamentos -------

// Estrutura da Empresa e Colecoes
(:Empresa)-[:TEM_ESTOQUE => {}]->(:Estoque),
(:Empresa)-[:TEM_SETORES => {}]->(:SetoreS),
(:Empresa)-[:TEM_FABRICANTES => {}]->(:FabricanteS),
(:Empresa)-[:TEM_TRANSPORTADORAS => {}]->(:TransportadoraS),
(:Empresa)-[:TEM_CLIENTES => {}]->(:ClienteS),
(:Empresa)-[:TEM_FORMAS_PAGAMENTO => {}]->(:FormaPagamentoS),
(:Empresa)-[:TEM_CARGOS => {}]->(:CargoS),
(:Empresa)-[:TEM_DIRETORIO_FUNCIONARIOS => {}]->(:DiretorioFuncionarioS),
(:Empresa)-[:TEM_DEPENDENTES => {}]->(:DependenteS),
(:Empresa)-[:TEM_FORNECEDORES => {}]->(:FornecedorS),
(:Empresa)-[:TEM_CAIXAS => {}]->(:CaixaS),
(:Empresa)-[:TEM_VENDAS => {}]->(:VendaS),
(:Empresa)-[:TEM_CANCELAMENTOS => {}]->(:CancelamentoS),
(:Empresa)-[:TEM_PEDIDOS_COMPRA => {}]->(:PoS),

// Catalogo, Estoque e Isotopos
(:Estoque)-[:CONTROLA_SETOR => {}]->(:Setor),
(:Estoque)-[:TEM_PRODUTOS => {}]->(:ProdutoS),
(:SetoreS)-[:TEM_SETOR => {}]->(:Setor),
(:FabricanteS)-[:TEM_FABRICANTE => {}]->(:Fabricante),
(:ProdutoS)-[:TEM_ESTADO_DISPONIVEL => {}]->(:ProdutoDisponiveL),
(:ProdutoS)-[:TEM_ESTADO_ESTOQUE_BAIXO => {}]->(:ProdutoEstoqueBaixO),
(:ProdutoS)-[:TEM_ESTADO_ESGOTADO => {}]->(:ProdutoEsgotadO),
(:ProdutoS)-[:TEM_ESTADO_DESCONTINUADO => {}]->(:ProdutoDescontinuadO),
(:ProdutoDisponiveL)-[:IS_PRODUTO_DISPONIVEL => {Desde :: ZONED DATETIME NOT NULL}]->(:Produto),
(:ProdutoEstoqueBaixO)-[:IS_PRODUTO_ESTOQUE_BAIXO => {Desde :: ZONED DATETIME NOT NULL}]->(:Produto),
(:ProdutoEsgotadO)-[:IS_PRODUTO_ESGOTADO => {Desde :: ZONED DATETIME NOT NULL}]->(:Produto),
(:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO => {Desde :: ZONED DATETIME NOT NULL}]->(:Produto),
(:Setor)-[:CONTEM_PRODUTO => {}]->(:Produto),
(:Produto)-[:PERTENCE_AO_SETOR => {}]->(:Setor),
(:Produto)-[:FABRICADO_POR => {}]->(:Fabricante),
(:Produto)-[:TEM_FORNECEDOR_PRINCIPAL => {}]->(:Fornecedor),
(:Fornecedor)-[:FORNECE_PRODUTO => {}]->(:Produto),
(:Produto)-[:TEM_NIVEL_ESTOQUE => {}]->(:NivelEstoque),
(:Produto)-[:TEM_NIVEL_PEDIDO => {}]->(:NivelPedido),
(:Produto)-[:TEM_NIVEL_REPOSICAO => {}]->(:NivelReposicao),
(:Produto)-[:TEM_LOTE => {}]->(:Lote),
(:Estoque)-[:TEM_LOTES => {}]->(:LoteS),
(:LoteS)-[:TEM_ESTADO_LOTE_ATIVO => {}]->(:LoteAtivO),
(:LoteS)-[:TEM_ESTADO_LOTE_PROMOCAO => {}]->(:LoteEmPromocaO),
(:LoteS)-[:TEM_ESTADO_LOTE_ESGOTADO => {}]->(:LoteEsgotadO),
(:LoteS)-[:TEM_ESTADO_LOTE_VENCIDO => {}]->(:LoteVencidO),
(:LoteAtivO)-[:IS_LOTE_ATIVO => {Desde :: ZONED DATETIME NOT NULL}]->(:Lote),
(:LoteEmPromocaO)-[:IS_LOTE_EM_PROMOCAO => {Desde :: ZONED DATETIME NOT NULL}]->(:Lote),
(:LoteEsgotadO)-[:IS_LOTE_ESGOTADO => {Desde :: ZONED DATETIME NOT NULL}]->(:Lote),
(:LoteVencidO)-[:IS_LOTE_VENCIDO => {Desde :: ZONED DATETIME NOT NULL}]->(:Lote),
(:Lote)-[:TEVE_PROMOCAO => {}]->(:PromocaoLote),
(:Lote)-[:LOTE_CADASTRADO_POR => {DataHora :: ZONED DATETIME NOT NULL}]->(:Funcionario),
(:PedidoCompra)-[:GEROU_LOTE => {}]->(:Lote),
(:Venda)-[:BAIXOU_DO_LOTE => {Quantidade :: INTEGER NOT NULL, PrecoVendaPraticado :: FLOAT NOT NULL, EmPromocao :: BOOLEAN NOT NULL}]->(:Lote),

// Fornecedores
(:FornecedorS)-[:HAS_FORNECEDOR_ATIVO_STATE => {}]->(:FornecedorAtivO),
(:FornecedorS)-[:HAS_FORNECEDOR_INATIVO_STATE => {}]->(:FornecedorInativO),
(:FornecedorAtivO)-[:IS_FORNECEDOR_ATIVO => {Desde :: ZONED DATETIME NOT NULL}]->(:Fornecedor),
(:FornecedorInativO)-[:IS_FORNECEDOR_INATIVO => {Desde :: ZONED DATETIME NOT NULL}]->(:Fornecedor),
(:Fornecedor)-[:TEM_CONTATO => {}]->(:Contato),
(:Fornecedor)-[:TEM_ENDERECO_FORNECEDOR => {}]->(:Endereco),
(:Fornecedor)-[:FORNECE_PARA => {}]->(:Setor),

// RH e Governanca
(:DiretorioFuncionarioS)-[:HAS_FUNCIONARIO_ATIVO_STATE => {}]->(:FuncionarioAtivO),
(:DiretorioFuncionarioS)-[:HAS_FUNCIONARIO_DESLIGADO_STATE => {}]->(:FuncionarioDesligadO),
(:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO => {Desde :: DATE}]->(:Funcionario),
(:FuncionarioDesligadO)-[:IS_FUNCIONARIO_DESLIGADO => {Desde :: DATE}]->(:Funcionario),
(:CargoS)-[:TEM_CARGO => {}]->(:Cargo),
(:Cargo)-[:CARGO_ATIVO => {Desde :: DATE}]->(:Funcionario),
(:Cargo)-[:CARGO_ANTERIOR => {Desde :: DATE, Ate :: DATE}]->(:Funcionario),
(:Funcionario)-[:TEM_PESSOA => {}]->(:Pessoa),
(:Pessoa)-[:TEM_ENDERECO_PESSOA => {}]->(:Endereco),
(:Pessoa)-[:TEM_DEPENDENTE => {}]->(:Dependente),
(:DependenteS)-[:HAS_DEPENDENTE_ATIVO_STATE => {}]->(:DependenteAtivO),
(:DependenteS)-[:HAS_DEPENDENTE_REMOVIDO_STATE => {}]->(:DependenteRemovidO),
(:DependenteAtivO)-[:IS_DEPENDENTE_ATIVO => {Desde :: ZONED DATETIME NOT NULL}]->(:Dependente),
(:DependenteRemovidO)-[:IS_DEPENDENTE_REMOVIDO => {DataHora :: ZONED DATETIME NOT NULL}]->(:Dependente),
(:Funcionario)-[:TRABALHA_NA => {Desde :: DATE}]->(:Empresa),
(:Funcionario)-[:REPORTA_PARA => {}]->(:Funcionario),

// Caixas, Pagamentos, Clientes e Vendas
(:CaixaS)-[:HAS_CAIXA_ATIVO_STATE => {}]->(:CaixaAtivO),
(:CaixaS)-[:HAS_CAIXA_MANUTENCAO_STATE => {}]->(:CaixaManutencaO),
(:CaixaAtivO)-[:IS_CAIXA_ATIVO => {}]->(:Caixa),
(:CaixaManutencaO)-[:IS_CAIXA_MANUTENCAO => {}]->(:Caixa),
(:FormaPagamentoS)-[:TEM_FORMA_PAGAMENTO => {}]->(:FormaPagamento),
(:TransportadoraS)-[:TEM_TRANSPORTADORA => {}]->(:Transportadora),
(:ClienteS)-[:TEM_CLIENTE => {}]->(:Cliente),
(:Cliente)-[:TEM_ENDERECO_CLIENTE => {}]->(:Endereco),
(:VendaS)-[:TEM_ESTADO_CONCLUIDA => {}]->(:VendaConcluidA),
(:VendaS)-[:TEM_ESTADO_CANCELADA => {}]->(:VendaCanceladA),
(:VendaConcluidA)-[:IS_VENDA_CONCLUIDA => {DataHora :: ZONED DATETIME NOT NULL}]->(:Venda),
(:VendaCanceladA)-[:IS_VENDA_CANCELADA => {DataHora :: ZONED DATETIME NOT NULL}]->(:Venda),
(:Venda)-[:REALIZADA_POR => {DataHora :: ZONED DATETIME NOT NULL}]->(:Funcionario),
(:Venda)-[:NO_CAIXA => {}]->(:Caixa),
(:Venda)-[:PAGO_COM => {Valor :: FLOAT NOT NULL}]->(:FormaPagamento),
(:Venda)-[:VENDA_PARA_CLIENTE => {}]->(:Cliente),
(:Venda)-[:CONTEM_ITEM => {ItemSeq :: INTEGER NOT NULL, Quantidade :: INTEGER NOT NULL, PrecoUnitario :: FLOAT NOT NULL, Desconto :: FLOAT, Subtotal :: FLOAT}]->(:Produto),

// Pedidos de Compra (Procurement)
(:PoS)-[:HAS_NEW_PO_STATE => {}]->(:NewPoS),
(:PoS)-[:HAS_PRIORITY_PO_STATE => {}]->(:PriorityPoS),
(:PoS)-[:HAS_APPROVED_PO_STATE => {}]->(:ApprovedPoS),
(:PoS)-[:HAS_SUBMITTED_PO_STATE => {}]->(:SubmittedPoS),
(:PoS)-[:HAS_REJECTED_PO_STATE => {}]->(:RejectedPoS),
(:PoS)-[:HAS_CANCELLED_PO_STATE => {}]->(:CancelledPoS),
(:PoS)-[:HAS_CLOSED_PO_STATE => {}]->(:ClosedPoS),
(:NewPoS)-[:IS_NEW_PO_STATE => {DataHora :: ZONED DATETIME NOT NULL}]->(:PedidoCompra),
(:PriorityPoS)-[:IS_PRIORITY_PO_STATE => {DataHora :: ZONED DATETIME NOT NULL}]->(:PedidoCompra),
(:ApprovedPoS)-[:IS_APPROVED_PO_STATE => {DataHora :: ZONED DATETIME NOT NULL}]->(:PedidoCompra),
(:SubmittedPoS)-[:IS_SUBMITTED_PO_STATE => {DataHora :: ZONED DATETIME NOT NULL}]->(:PedidoCompra),
(:RejectedPoS)-[:IS_REJECTED_PO_STATE => {DataHora :: ZONED DATETIME NOT NULL}]->(:PedidoCompra),
(:CancelledPoS)-[:IS_CANCELLED_PO_STATE => {DataHora :: ZONED DATETIME NOT NULL}]->(:PedidoCompra),
(:ClosedPoS)-[:IS_CLOSED_PO_STATE => {DataHora :: ZONED DATETIME NOT NULL}]->(:PedidoCompra),
(:PedidoCompra)-[:PO_CRIADO_POR => {DataHora :: ZONED DATETIME NOT NULL, Origem :: STRING NOT NULL, Justificativa :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:PO_PARA_FORNECEDOR => {}]->(:Fornecedor),
(:PedidoCompra)-[:PO_TRANSPORTADORA => {}]->(:Transportadora),
(:PedidoCompra)-[:PO_APROVADO_POR => {DataHora :: ZONED DATETIME NOT NULL, Nivel :: STRING, Origem :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:PO_REJEITADO_POR => {DataHora :: ZONED DATETIME NOT NULL, Nivel :: STRING, Motivo :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:PO_CANCELADO_POR => {DataHora :: ZONED DATETIME NOT NULL, Motivo :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:HAS_L1_PO_APPROVAL => {DataHora :: ZONED DATETIME NOT NULL, Comentario :: STRING, Origem :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:HAS_L1_PO_REJECTION => {DataHora :: ZONED DATETIME NOT NULL, Comentario :: STRING, Origem :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:HAS_L2_PO_APPROVAL => {DataHora :: ZONED DATETIME NOT NULL, Comentario :: STRING, Origem :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:HAS_L2_PO_REJECTION => {DataHora :: ZONED DATETIME NOT NULL, Comentario :: STRING, Origem :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:HAS_L3_PO_APPROVAL => {DataHora :: ZONED DATETIME NOT NULL, Comentario :: STRING, Origem :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:HAS_L3_PO_REJECTION => {DataHora :: ZONED DATETIME NOT NULL, Comentario :: STRING, Origem :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:HAS_PREVIOUS_PO => {DataHora :: ZONED DATETIME NOT NULL, Origem :: STRING, Justificativa :: STRING}]->(:PedidoCompra),
(:PedidoCompra)-[:HAS_BUYER_PO_APPROVAL => {DataHora :: ZONED DATETIME NOT NULL, Comentario :: STRING, Origem :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:HAS_WAREHOUSE_DELIVERY => {DataHora :: ZONED DATETIME NOT NULL, Comentario :: STRING, Origem :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:HAS_FINANCE_PAYMENT => {DataHora :: ZONED DATETIME NOT NULL, Comentario :: STRING, Origem :: STRING}]->(:Funcionario),
(:PedidoCompra)-[:TEM_ITEM_PO => {ItemSeq :: INTEGER NOT NULL, QuantidadePedida :: INTEGER NOT NULL, QuantidadeRecomendada :: INTEGER, CustoUnitario :: FLOAT NOT NULL, Desconto :: FLOAT, Subtotal :: FLOAT}]->(:Produto),

// Governanca de Politica de Aprovacao (PolicyChange)
(:PolicyChange)-[:REQUESTED_BY => {}]->(:Funcionario),
(:PolicyChange)-[:CHANGED_ROLE => {}]->(:Cargo),

// Assiduidade (Ponto) e Premiacoes Gerenciais (BI & Merito)
(:Funcionario)-[:REGISTROU_PONTO => {}]->(:RegistroPonto),
(:Premiacao)-[:PREMIOU_FUNCIONARIO => {}]->(:Funcionario),
(:Premiacao)-[:PREMIADO_POR => {}]->(:Funcionario),

// Cancelamentos de Item no PDV
(:CancelamentoS)-[:TEM_ESTADO_PENDENTE => {}]->(:CancelamentoPendentE),
(:CancelamentoS)-[:TEM_ESTADO_APROVADO => {}]->(:CancelamentoAprovadO),
(:CancelamentoS)-[:TEM_ESTADO_NEGADO => {}]->(:CancelamentoNegadO),
(:CancelamentoPendentE)-[:IS_CANCELAMENTO_PENDENTE => {DataHora :: ZONED DATETIME NOT NULL}]->(:SolicitacaoCancelamento),
(:CancelamentoAprovadO)-[:IS_CANCELAMENTO_APROVADO => {DataHora :: ZONED DATETIME NOT NULL}]->(:SolicitacaoCancelamento),
(:CancelamentoNegadO)-[:IS_CANCELAMENTO_NEGADO => {DataHora :: ZONED DATETIME NOT NULL}]->(:SolicitacaoCancelamento),
(:SolicitacaoCancelamento)-[:CANCELAMENTO_NA_VENDA => {}]->(:Venda),
(:SolicitacaoCancelamento)-[:CANCELAMENTO_NO_CAIXA => {}]->(:Caixa),
(:SolicitacaoCancelamento)-[:CANCELAMENTO_DO_PRODUTO => {}]->(:Produto),
(:SolicitacaoCancelamento)-[:SOLICITADO_POR => {}]->(:Funcionario),
(:SolicitacaoCancelamento)-[:DECIDIDO_POR => {DataHora :: ZONED DATETIME NOT NULL, Decisao :: STRING NOT NULL}]->(:Funcionario),

// Politica de Retencao 12 Meses e Arquivo Morto dos PDVs
(:Empresa)-[:TEM_RESUMO_MENSAL_PDV => {}]->(:ResumoMensalPDV),
(:Empresa)-[:REGISTROU_EXPURGO_RETENCAO => {}]->(:ExpurgoRetencao),
(:ExpurgoRetencao)-[:EXPURGO_EXECUTADO_POR => {}]->(:Funcionario)

};
