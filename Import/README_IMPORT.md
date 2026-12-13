# Dicionário de Dados CSV — Markt-Plus (Padrão Graph-Native)

Conjunto de **16 tabelas CSV normalizadas** (UTF-8 sem BOM, RFC 4180) projetadas para importação direta no **Neo4j** seguindo os 5 princípios Graph-Native do **Markt-Plus**:

1. **Proper Noun Nodes:** entidades guardam apenas sua identidade; dados de endereço, contato, fabricante e cargo são normalizados em nós próprios.
2. **Isótopos para valores mutáveis:** `EstoqueAtual`, `EstoqueEmPedido` e `EstoqueMinimo` em `produtos.csv` alimentam nós separados (`NivelEstoque`, `NivelPedido`, `NivelReposicao`) — mantendo `Produto` somente leitura.
3. **Coleções de Estado (*Lean Nodes*):** colunas de estado (`StatusFornecedor`, `StatusFuncionario`, `StatusVenda`, `StatusPO`, `Descontinuado`, `Status` de cancelamento) existem no CSV apenas para posicionamento inicial do nó na sua Coleção de Estado no grafo (`ProdutoDisponiveL`, `ProdutoEstoqueBaixO`, `ProdutoEsgotadO`, `ProdutoDescontinuadO`, `NewPoS`, `PriorityPoS`, `ApprovedPoS`, `SubmittedPoS`, `RejectedPoS`, `CancelledPoS`, `ClosedPoS`, `VendaConcluidA`, `VendaCanceladA`, `FuncionarioAtivO`, `FuncionarioDesligadO`, etc.).
4. **Never Delete Nodes:** funcionários desligados (`EMP-017`), fornecedores inativos (`FOR-15`), produtos descontinuados (`PRD-059`) e cancelamentos permanecem no histórico para preservar a trilha de auditoria.
5. **Regras como Dados:** limites de aprovação L1/L2/L3 e permissões RBAC vivem em `cargos.csv` (`RolE`), não hardcoded em código Python.

---

## Mapa das 16 Tabelas (`C:\mercado\Import\`)

| Arquivo CSV | Registros | Chave Primária | Equivalente Markt-Plus | Nós / Coleções gerados na carga Neo4j |
|---|---:|---|---|---|
| `setores.csv` | 12 | `SetorID` | `categories.csv` | `(:Setor)`, `(:SetoreS)` |
| `fabricantes.csv` | 22 | `FabricanteID` | *(extensão Markt-Plus)* | `(:Fabricante)`, `(:FabricanteS)` |
| `fornecedores.csv` | 15 | `FornecedorID` (`CNPJ` único) | `suppliers.csv` | `(:Fornecedor)`, `(:Endereco)`, `(:Contato)`, `(:FornecedorAtivO)`, `(:FornecedorInativO)` |
| `produtos.csv` | 60 | `ProdutoID` (`CodigoBarras` único) | `products.csv` | `(:Produto)`, `(:NivelEstoque)`, `(:NivelPedido)`, `(:NivelReposicao)`, `(:ProdutoDisponiveL)`, `(:ProdutoEstoqueBaixO)`, `(:ProdutoEsgotadO)`, `(:ProdutoDescontinuadO)` |
| `lotes_produtos.csv` | 79 | `LoteID` | *(extensão perecíveis)* | `(:Lote)` vinculado a `(:Produto)` via `[:TEM_LOTE]` |
| `cargos.csv` | 11 | `CargoID` | `RolE` (com L1/L2/L3) | `(:Cargo)` com `BaseAprovacao`, `LimiteAprovacao` e flags RBAC |
| `funcionarios.csv` | 17 | `FuncionarioID` (`Matricula`, `CPF` únicos) | `employees.csv` | `(:Funcionario)` + `(:Pessoa)` + `(:Endereco)` + `(:FuncionarioAtivO)` / `(:FuncionarioDesligadO)` |
| `caixas.csv` | 6 | `CaixaID` | `territories.csv` | `(:Caixa)`, `(:CaixaS)` |
| `formas_pagamento.csv` | 6 | `FormaPagamentoID` | *(extensão PDV)* | `(:FormaPagamento)`, `(:FormaPagamentoS)` |
| `transportadoras.csv` | 4 | `TransportadoraID` | `shippers.csv` | `(:Transportadora)`, `(:TransportadoraS)` |
| `clientes.csv` | 20 | `ClienteID` | `customers.csv` | `(:Cliente)` (inclui `CLI-000` Consumidor Final + clientes fidelidade) |
| `vendas.csv` | 150 | `VendaID` (`Cupom` único) | `orders.csv` | `(:Venda)`, `(:VendaConcluidA)`, `(:VendaCanceladA)` |
| `itens_venda.csv` | 515 | `VendaID + ItemSeq` | `order-details.csv` | `(:Venda)-[:CONTEM_ITEM {Quantidade, PrecoUnitario, Desconto, Subtotal}]->(:Produto)` |
| `pedidos_compra.csv` | 17 | `PONumber` | `PurchaseOrder` (v2.3.4) | `(:PedidoCompra)` + Coleções `NewPoS` / `PriorityPoS` / `ApprovedPoS` / `SubmittedPoS` / `RejectedPoS` / `CancelledPoS` / `ClosedPoS` |
| `itens_pedido_compra.csv` | 35 | `PONumber + ItemSeq` | `HAS_PO_ITEM` | `(:PedidoCompra)-[:TEM_ITEM_PO {QuantidadePedida, QuantidadeRecomendada, CustoUnitario, Desconto}]->(:Produto)` |
| `cancelamentos_item.csv` | 8 | `CancelamentoID` | *(auditoria PDV)* | `(:SolicitacaoCancelamento)` + `(:CancelamentoPendentE)` / `(:CancelamentoAprovadO)` / `(:CancelamentoNegadO)` |

---

## Produtos Reais com Fotos Vinculadas (`imagens_produtos/`)

Os 7 produtos já fotografados em `C:\mercado\imagens_produtos\` estão cadastrados como `PRD-001` a `PRD-007` em `produtos.csv`:

- `7891000358764` — Farinha Láctea Nestlé Original (`360g`)
- `7891000412855` — Achocolatado em Pó Nescau (`350g`) — *inicia em Estoque Baixo*
- `7891035285165` — Limpador Multiuso Veja Gold (`500ml`)
- `7891098010476` — Chá Leão Erva-Doce 15 Sachês (`24g`)
- `7891104393067` — Adoçante Líquido Adocyl Sacarina (`200ml`) — *inicia em Estoque Baixo*
- `7898314118664` — Álcool Gel 70% Orbi Química (`500g`)
- `7908324400380` — Detergente Lava-Louças Brisa Neutro (`500ml`)
