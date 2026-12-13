<p align="center">
  <img src="web/assets/markt-plus-icon.webp" alt="Markt-Plus" width="96" />
</p>

# Markt-Plus — Sistema de Gestão de Supermercado & PDV (Neo4j Graph-Native)

Sistema web completo de **Ponto de Venda (PDV)**, **Estoque com Lotes Inteligentes (FEFO)**, **Compras Governadas (L1 → L2 → L3)**, **Fornecedores**, **RH** e **Auditoria de Vendas**, desenvolvido com **Python (FastAPI)** no backend, **HTML5/CSS3/JavaScript (Vanilla)** no frontend e banco de dados orientado a grafos **Neo4j** com validação rígida via **Cypher 25 `GRAPH TYPE`**.

---

## Arquitetura Graph-Native (5 Princípios)

O banco `mercadoplus` (carregado a partir de 16 CSVs normalizados em [`Import/`](Import/README_IMPORT.md) e validado por [`schema/MercadoPLUS_GraphType_v1.cypher`](schema/MercadoPLUS_GraphType_v1.cypher)) segue 5 princípios Graph-Native:

1. **Proper Noun Nodes:** Entidades guardam apenas identidade; contatos, endereços, fabricantes, cargos, lotes e promoções vivem em nós próprios.
2. **Isótopos para Valores Mutáveis:** `NivelEstoque`, `NivelPedido` e `NivelReposicao` são isolados do nó `Produto` e atualizados com trava concorrente `apoc.lock.nodes`.
3. **Coleções de Estado (*Lean Nodes*):** Ciclo de vida representado por nós de estado explícitos em vez de flags soltas — para Produtos (`ProdutoDisponiveL`, `ProdutoEstoqueBaixO`, `ProdutoEsgotadO`, `ProdutoDescontinuadO`), Lotes (`LoteAtivO`, `LoteEmPromocaO`, `LoteEsgotadO`, `LoteVencidO`), Pedidos de Compra (`NewPoS`, `PriorityPoS`, `ApprovedPoS`, `SubmittedPoS`, `RejectedPoS`, `CancelledPoS`, `ClosedPoS`), Vendas, Funcionários, Fornecedores, Caixas e Cancelamentos.
4. **Never Delete Nodes:** Produtos descontinuados, funcionários desligados, vendas/POs cancelados, lotes esgotados e promoções encerradas permanecem no grafo para auditoria completa.
5. **Regras como Dados:** Permissões RBAC e limites financeiros de aprovação `L1 / L2 / L3` vivem nos nós `:Cargo` no grafo e qualquer alteração gera um nó imutável `:PolicyChange`.

```mermaid
flowchart LR
  Fornecedor -->|"FORNECE_PRODUTO"| Produto
  Produto -->|"TEM_NIVEL_ESTOQUE / PEDIDO / REPOSICAO"| Isotopos["Isótopos (APOC Lock)"]
  Produto -->|"TEM_LOTE"| Lote
  PedidoCompra -->|"GEROU_LOTE"| Lote
  Lote -->|"TEVE_PROMOCAO"| PromocaoLote
  Venda -->|"BAIXOU_DO_LOTE (FEFO)"| Lote
  Cargo -->|"CARGO_ATIVO / ANTERIOR"| Funcionario
  PolicyChange -->|"CHANGED_ROLE"| Cargo
```

---

## Principais Módulos e Funcionalidades

### 🛒 Frente de Caixa — PDV Pro (`web/pdv.html`)
* **Hero Card do Último Item Bipado:** Foto real do produto, peso/volume, setor, **Lote FEFO + Validade** e selo **`🏷️ PROMOÇÃO (De/Por)`** aplicado automaticamente quando o lote FEFO estiver em `:LoteEmPromocaO`.
* **Operação de Caixa Real:** Multiplicador `Qtd*EAN` (ex.: `5*7891000358764`), busca rápida por nome (`F2`), vínculo de **Cliente Fidelidade** (`F8`), seleção de **Caixa (`Caixa 01` a `Caixa 06`)**, 6 formas de pagamento visuais, **calculadora de troco no Dinheiro**, **QR Code PIX** dinâmico, simulação **TEF** e **Cupom Não-Fiscal imprimível**.
* **Controles de Segurança e Governança de Caixa:**
  * **Cancelamento Remoto com Destaque Visual:** Ao solicitar cancelamento à Central (`F4`), a linha do item fica **destacada em vermelho pulsante** com selo `⏳ CANCELAMENTO PENDENTE`, bloqueando a finalização da venda até decisão da Central.
  * **Bloqueio de Fechamento:** Não permite fechar o caixa com itens bipados no cupom.
  * **Cartão Magnético / Crachá ou Senha do Gerente/Supervisor:** Exigidos para **fechar o caixa** e para **lançar quantidades acima do limite** (`PDV_LIMITE_QTD_SEM_GERENTE`, padrão `10` unidades).

### 📦 Gestão de Estoque & Lotes Inteligentes (`web/estoque.html`)
* **Cadastro Normalizado:** Identidade (`:Produto`), relacionamentos obrigatórios (`:Setor`, `:Fabricante`, `:Fornecedor`), isótopos de estoque e **Lote Inicial** (Nº do Lote, Fabricação, Validade, Preço de Compra e Preço de Venda).
* **Multi-Lote FEFO & Promoções (`:PromocaoLote`):**
  * Adição de novos lotes na ficha do produto somando automaticamente ao `NivelEstoque`.
  * Controle de promoções por lote (**Colocar / Encerrar Promoção**) com registro de **tempo total em promoção** (somando múltiplos períodos), **tempo de permanência no estoque até o esgotamento** (`DataEntrada → DataEsgotamento`) e **lucro/margem real realizada** por lote via `[:BAIXOU_DO_LOTE]`.

### 📋 Setor de Compras & Pedidos de Compra Governados (`web/compras.html`)
* **Reposição Consolidada (`1 PO / Fornecedor`):** Agrupa produtos abaixo do estoque mínimo por fornecedor e sinaliza automaticamente desvios **`> 3×` ou `< 1/3`** da quantidade recomendada.
* **Cascata Real `L1 → L2 → L3` (*passthrough*) + `PriorityPoS`:** Pedidos acima da faixa exigem vistos sequenciais (`HAS_L1_PO_APPROVAL` → `HAS_L2_PO_APPROVAL` → `HAS_L3_PO_APPROVAL`); pedidos prioritários exigem aprovação direta em `L3`.
* **Resubmissão Auditável (`HAS_PREVIOUS_PO`):** Pedidos rejeitados podem ser ajustados e resubmetidos criando um novo PO vinculado ao anterior sem apagar o histórico.
* **Separação de Papéis Pós-Aprovação:** `Comprador` submete (`HAS_BUYER_PO_APPROVAL`) → `Conferente de Recebimento` confere a entrega física informando **Nº do Lote, Fabricação, Validade e Preço de Venda reais** (`HAS_WAREHOUSE_DELIVERY` + `GEROU_LOTE`) → `Financeiro` paga e encerra (`HAS_FINANCE_PAYMENT` → `ClosedPoS`).
* **Política de Faixas (`:PolicyChange`):** Alteração governada e contígua (`0 < L1 < L2 < L3`) restrita a `Administrador` / `Gerente Geral`, com auditoria imutável.

### 👥 RH, Segurança (LGPD), Fornecedores e Auditoria de Vendas
* **RBAC em 11 Cargos** com histórico temporal (`CARGO_ATIVO` / `CARGO_ANTERIOR`), desligamento *Never Delete* (`FuncionarioDesligadO`) e reativação.
* **LGPD:** Senhas com **PBKDF2-HMAC-SHA256** + *salt*; **CPF** validado matematicamente, cifrado com **Fernet** (revelação sob demanda) e indexado por **SHA-256** único.
* **Fornecedores (`web/fornecedores.html`):** Cadastro normalizado com `:Contato`, `:Endereco`, setor e status ativo/inativo.
* **Auditoria de Vendas (`web/vendas.html`):** Consulta por cupom, caixa, forma de pagamento, cancelamento de venda (*Never Delete*) e histórico de cancelamentos de item do PDV.

---

## Tecnologias Utilizadas

* **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic
* **Banco de Dados:** Neo4j 2026+ Enterprise / Desktop (Cypher 25, `GRAPH TYPE`, APOC Core)
* **Segurança:** `cryptography` (Fernet), `hashlib` (PBKDF2-HMAC-SHA256 / SHA-256), `python-dotenv`
* **Frontend:** HTML5, CSS3, JavaScript (Vanilla), middleware `no-cache` para atualização imediata em rede
* **Extras:** `qrcode` + `Pillow` (QR Code PIX em Base64)

---

## Capturas de Tela do Sistema

### Modelo no Neo4j
![Grafo Neo4j Markt-Plus](docs/banco-ne4j.png)

### Autenticação e Menu Principal
| Tela de Login | Painel Principal |
| :---: | :---: |
| ![Tela de Login](docs/tela-login.png) | ![Painel Principal](docs/tela-menu.png) |

### Estoque e Pesquisa de Produtos
| Controle de Estoque | Pesquisa / Ficha Normalizada |
| :---: | :---: |
| ![Controle de Estoque](docs/controle-estoque.png) | ![Pesquisa de Produtos](docs/tela-pesquisa.png) |

### Recursos Humanos (RH)
| Painel de RH | Registro de Funcionários |
| :---: | :---: |
| ![Painel de RH](docs/tela-RH.png) | ![Registro de Funcionários](docs/registro-funcionarios.png) |

### Auditoria e Histórico de Vendas
| Tela de Auditoria | Detalhamento de Vendas |
| :---: | :---: |
| ![Tela de Auditoria](docs/tela-auditoria.png) | ![Auditoria de Vendas](docs/auditoria-vendas.png) |

---

## Contas de Demonstração (Base `mercadoplus`)

> Senha padrão de todas as contas de demonstração: **`123456`**

| Matrícula | Cargo | Alçada PO | Papel principal nos testes |
| :--- | :--- | :---: | :--- |
| `admin` / `GER-001` | Administrador / Gerente Geral | **L3** | Acesso total, aprovação final L3, `PriorityPoS`, `:PolicyChange` |
| `COM-001` | Gerente de Compras | **L2** | Visto/aprovação L2, gestão de fornecedores e compras |
| `RH-001` | Gerente de RH | **L1** | Gestão de funcionários/CPF, visto L1 |
| `SUP-001` / `SUP-002` | Supervisor de Caixa | **L1** | Visto L1, Central de Liberações, cartão/senha no PDV |
| `ACO-001` / `ACO-002` | Assistente de Compras | — | Criar PO consolidado e resubmeter PO rejeitado |
| `BUY-001` | Comprador | — | Submeter PO aprovado ao fornecedor |
| `REC-001` | Conferente de Recebimento | — | Recebimento físico com Lote/Validade reais |
| `FIN-001` | Financeiro | — | Pagamento e fechamento de PO após entrega física |
| `EST-001` / `EST-002` | Estoquista | — | Cadastro de produtos, multi-lotes e promoções de lote |
| `OP-001` a `OP-003` | Operador de Caixa | — | Acesso direto à Frente de Caixa (**PDV**) |
| `OP-004` | *(Desligado)* | — | Teste de bloqueio de login e reativação no RH |

---

## Como Executar

### 1. Clonar o repositório e criar o ambiente virtual
```powershell
git clone https://github.com/ELCIONEI/Controle_de_Estoque.git
cd Controle_de_Estoque
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Configurar variáveis de ambiente
Copie `.env.example` para `.env`, preencha sua conexão Neo4j (`NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`, `NEO4J_DATABASE=mercadoplus`) e gere a chave Fernet:
```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 3. Carregar o banco Graph-Native + `GRAPH TYPE` Cypher 25
Copie os 16 arquivos `.csv` de `Import/` para a pasta `import/` da sua instância no Neo4j Desktop (com plugin **APOC Core** habilitado) e execute:
```powershell
python schema/carregar_mercado_plus.py --database mercadoplus
```

### 4. Iniciar o servidor web (Local ou em Rede LAN)
```powershell
# Local:
uvicorn web_server:app --reload

# Em rede local (acessível por outras máquinas na porta 8000):
uvicorn web_server:app --host 0.0.0.0 --port 8000 --reload
```
Acesse em `http://127.0.0.1:8000` (ou `http://<SEU_IP_LOCAL>:8000` nas demais máquinas da rede).

---

## Licença

Este projeto está licenciado sob a licença [MIT](LICENSE).
