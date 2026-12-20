<p align="center">
  <img src="web/assets/markt-plus-icon.webp" alt="Markt-Plus" width="96" />
</p>

# Markt-Plus — Sistema de Gestão de Supermercado & PDV (Neo4j Graph-Native)

Sistema web completo de **Ponto de Venda (PDV)**, **Estoque com Lotes Inteligentes (FEFO)**, **Compras Governadas (L1 → L2 → L3)**, **Fornecedores**, **RH com Ponto Eletrônico (4 Batidas) & LGPD**, **Auditoria Temporal com Retenção de 12 Meses**, **Mérito Gerencial** e **Assistente de IA sobre o Grafo (Text-to-Cypher)**, desenvolvido com **Python (FastAPI)** no backend, **HTML5/CSS3/JavaScript (Vanilla)** no frontend e banco de dados orientado a grafos **Neo4j** com validação rígida via **Cypher 25 `GRAPH TYPE`**.

---

## Mentoria, Referência Arquitetural & Agradecimentos

> **Agradecimento Especial ao Grande Mestre [Marcos Pinedo](https://www.linkedin.com/in/marcospinedo/)**
>
> Este projeto foi concebido e evoluído sob a **tutoria e mentoria de Marcos Pinedo**, referência internacional em arquitetura **Graph-Native** para aplicações de negócio (*Line-of-Business Applications on Labeled Property Graphs*).
>
> Toda a espinha dorsal conceitual do **Markt-Plus** — *Proper Noun Nodes*, *Isótopos para Valores Mutáveis*, *Coleções de Estado (Lean Nodes)*, *Never Delete Nodes*, *Regras como Dados*, governança de `PolicyChange`, agente de IA somente leitura sobre o esquema `GRAPH TYPE` e o *harness* de testes de carga concorrente com `apoc.lock.nodes` — tem como **referência direta o projeto [NorthWind PLUS](https://github.com/Flyer-Boy/NewApproach)** e o artigo seminal **[A Labeled Property Graph (LPG) Masterpiece](https://marcospinedo.substack.com/p/a-labeled-property-graph-lpg-masterpiece)**, ambos de autoria de **Marcos Pinedo**.

### Leituras e Referências do Mentor
* Repositório de referência: **[NorthWind PLUS (`Flyer-Boy/NewApproach`)](https://github.com/Flyer-Boy/NewApproach)**
* Artigo base: **[A Labeled Property Graph (LPG) Masterpiece](https://marcospinedo.substack.com/p/a-labeled-property-graph-lpg-masterpiece)** (Substack)
* Conceito original: **[A new approach to application development using Cypher/GQL (Graphs)](https://medium.com/@marcospinedo/a-new-approach-to-application-development-using-cypher-gql-graphs-7d191e0c55d3)** (Medium)
* Perfil do autor e mentor: **[Marcos Pinedo — LinkedIn](https://www.linkedin.com/in/marcospinedo/)**

---

## Arquitetura Graph-Native (5 Princípios)

O banco `mercadoplus` (carregado a partir de 16 CSVs normalizados em [`Import/`](Import/README_IMPORT.md) e validado por [`schema/MercadoPLUS_GraphType_v1.cypher`](schema/MercadoPLUS_GraphType_v1.cypher)) aplica os 5 princípios Graph-Native consolidados no **NorthWind PLUS**:

1. **Proper Noun Nodes:** Entidades guardam apenas identidade; contatos, endereços, dependentes, fabricantes, cargos, lotes e promoções vivem em nós próprios.
2. **Isótopos para Valores Mutáveis:** `NivelEstoque`, `NivelPedido` e `NivelReposicao` são isolados do nó `Produto` e atualizados com trava concorrente `apoc.lock.nodes`.
3. **Coleções de Estado (*Lean Nodes*):** Ciclo de vida representado por nós de estado explícitos (*PascalCase* com última letra maiúscula) em vez de flags soltas — para Produtos (`ProdutoDisponiveL`, `ProdutoEstoqueBaixO`, `ProdutoEsgotadO`, `ProdutoDescontinuadO`), Lotes (`LoteAtivO`, `LoteEmPromocaO`, `LoteEsgotadO`, `LoteVencidO`), Pedidos de Compra (`NewPoS`, `PriorityPoS`, `ApprovedPoS`, `SubmittedPoS`, `RejectedPoS`, `CancelledPoS`, `ClosedPoS`), Vendas, Funcionários, Fornecedores, Caixas e Cancelamentos.
4. **Never Delete Nodes & Retenção Governada:** Produtos descontinuados, funcionários desligados, vendas/POs cancelados, lotes esgotados e promoções encerradas permanecem rastreáveis no grafo. Na camada operacional de PDVs, a política de **Retenção de 12 Meses** arquiva automaticamente registros antigos em JSON fiscal, consolida resumos mensais imutáveis (`:ResumoMensalPDV`) e registra o log (`:ExpurgoRetencao`) antes de limpar o detalhe operacional.
5. **Regras como Dados:** Permissões RBAC (por `:Cargo` com sobrescrita individual opcional em `:Funcionario`) e limites financeiros de aprovação `L1 / L2 / L3` vivem no grafo, e qualquer mudança de alçada gera um nó imutável `:PolicyChange`.

```mermaid
flowchart LR
  Fornecedor -->|"FORNECE_PRODUTO"| Produto
  Produto -->|"TEM_NIVEL_ESTOQUE / PEDIDO / REPOSICAO"| Isotopos["Isótopos (APOC Lock)"]
  Produto -->|"TEM_LOTE"| Lote
  Lote -->|"LOTE_CADASTRADO_POR"| Funcionario
  PedidoCompra -->|"GEROU_LOTE"| Lote
  Lote -->|"TEVE_PROMOCAO"| PromocaoLote
  Venda -->|"BAIXOU_DO_LOTE (FEFO)"| Lote
  Cargo -->|"CARGO_ATIVO / ANTERIOR"| Funcionario
  Funcionario -->|"REGISTROU_PONTO"| RegistroPonto
  Premiacao -->|"PREMIOU_FUNCIONARIO"| Funcionario
  PolicyChange -->|"CHANGED_ROLE"| Cargo
  Empresa -->|"TEM_RESUMO_MENSAL_PDV"| ResumoMensalPDV
```

---

## Principais Módulos e Funcionalidades

### 🛒 Frente de Caixa — PDV Pro (`web/pdv.html`)
* **Segregação de Funções:** Apenas usuários com perfil **`Operador de Caixa`** (`PermissaoPDV = true`) podem registrar vendas; supervisores e gerentes atuam em liberações, auditoria e gestão de equipe.
* **Hero Card do Último Item Bipado:** Foto real do produto, peso/volume, setor, **Lote FEFO + Validade** e selo **`🏷️ PROMOÇÃO (De/Por)`** aplicado automaticamente quando o lote FEFO estiver em `:LoteEmPromocaO`.
* **Clube Markt-Plus (Fidelidade `F8`) & Recomendação Cross-Sell / FEFO:** Busca normalizada por CPF/CNPJ, **cadastro rápido inline** no caixa, desconto automático por nível (`Ouro 8%`, `Prata 5%`, `Bronze 3%`) e painel em tempo real **✨ Sugestões do Grafo** combinando co-ocorrência em cestas, afinidade do cliente Clube e giro de lotes FEFO em promoção.
* **Operação de Caixa Completa:** Multiplicador `Qtd*EAN`, busca por nome (`F2`), seleção de Caixa (`Caixa 01` a `Caixa 06`), 6 formas de pagamento, calculadora de troco, **QR Code PIX** dinâmico, simulação TEF e **Cupom Não-Fiscal imprimível**.
* **Controles de Segurança:** Cancelamento remoto (`F4`) com destaque visual pulsante (`⏳ CANCELAMENTO PENDENTE`), bloqueio de fechamento de caixa com itens bipados e exigência de **Cartão Magnético / Crachá ou Senha de Gerente/Supervisor** para fechar o caixa ou lançar quantidades acima do limite (`PDV_LIMITE_QTD_SEM_GERENTE`).

### 📦 Gestão de Estoque & Lotes Inteligentes (`web/estoque.html`)
* **Cadastro Normalizado:** Identidade (`:Produto`), relacionamentos obrigatórios (`:Setor`, `:Fabricante`, `:Fornecedor`), isótopos de estoque e **Lote Inicial** (Nº do Lote, Fabricação, Validade, Preço de Compra e Preço de Venda) com **auditoria de autoria (`LOTE_CADASTRADO_POR`)**.
* **Multi-Lote FEFO & Promoções (`:PromocaoLote`):** Adição de novos lotes, controle de promoções por lote com cálculo de **tempo total em promoção**, **tempo de permanência no estoque até esgotamento** e **lucro/margem real realizada** por lote via `[:BAIXOU_DO_LOTE]`.

### 📋 Setor de Compras & Pedidos Governados (`web/compras.html`)
* **Reposição Consolidada (`1 PO / Fornecedor`) & Alerta de Ruptura por Demanda Real:** Agrupa produtos abaixo do mínimo por fornecedor (sinalizando desvios `> 3×` ou `< 1/3`) e calcula **velocidade real de vendas/dia no PDV × prazo de entrega do fornecedor**, gerando **`PriorityPoS`** direto quando há risco de ruptura antes da entrega.
* **Cascata Real `L1 → L2 → L3` (*passthrough*) + `PriorityPoS`:** Pedidos acima da faixa exigem vistos sequenciais (`HAS_L1_PO_APPROVAL` → `HAS_L2_PO_APPROVAL` → `HAS_L3_PO_APPROVAL`); pedidos prioritários exigem aprovação direta em `L3`.
* **Resubmissão Auditável (`HAS_PREVIOUS_PO`):** POs rejeitados podem ser ajustados e reenviados sem perder o histórico.
* **Fluxo Pós-Aprovação:** `Gerente de Compras` submete o PO aprovado ao fornecedor (`HAS_BUYER_PO_APPROVAL`) → `Conferente de Recebimento` confere a entrega informando **Lote, Fabricação, Validade e Preço de Venda reais** (`HAS_WAREHOUSE_DELIVERY` + `GEROU_LOTE`) → `Financeiro` paga e encerra (`HAS_FINANCE_PAYMENT` → `ClosedPoS`).
* **Política de Faixas (`:PolicyChange`) & Simulador What-If (`Read-Only`):** Alteração governada e contígua (`0 < L1 < L2 < L3`) restrita a **Gerente Geral**, **Gerente de Compras** e **Administrador**, com ensaio **What-If em cópia somente leitura** antes da confirmação.

### 🏆 Busca Avançada, Mérito & Assistente IA do Grafo (`web/merito.html` · `agente_grafo.py`)
* **Assistente IA do Grafo (Text-to-Cypher Read-Only + Loop de Aprendizado):** Perguntas em português livre respondidas **exclusivamente com dados reais do grafo `mercadoplus`** usando **Google Gemini** com schema `GRAPH TYPE` + `kb/semantics.json`, **memória conversacional multi-turno** e botão **⭐ Aprovar como Template** para transformar consultas validadas em templates determinísticos instantâneos.
* **Ranking de Desempenho & Pontualidade:** Filtros por período, setor, cargo, pontualidade, zero faltas e vendas; **Supervisores** são pontuados pela performance da equipe subordinada (`REPORTA_PARA`) e liberações no PDV (`DECIDIDO_POR`).
* **Premiados do Ano (`:Premiacao`) & Espelho de Ponto:** Registro auditável de premiações gerenciais e consulta de banco de horas (4 batidas) dos últimos 30 dias.

### ⏱️ Relógio de Ponto Eletrônico — 4 Batidas (`web/index.html`)
* **Totem na Tela de Login + Barra de Jornada no Painel:** Registro cronológico das 4 batidas diárias (**Entrada → Saída Intervalo → Retorno Intervalo → Saída**) por matrícula/senha ou crachá magnético, com **tolerância CLT de 10 minutos**, aviso em saída antecipada e cálculo automático de **Carga Contratual** e **Banco de Horas mensal**.

### 📊 Auditoria de Vendas, Cancelamentos & Retenção 12 Meses (`web/vendas.html`)
* **Filtros Temporais Unificados:** Auditoria por **Dia**, **Mês/Ano**, **Ano**, **Intervalo (De/Até)** e **Últimos 12 meses**, sincronizando os 5 KPIs, o Histórico de Vendas e a Auditoria de Cancelamentos.
* **Exportação CSV:** Download imediato em UTF-8 (`;`) compatível com Excel para o período filtrado.
* **Retenção Automática de 12 Meses:** Rotina automática na inicialização do servidor e a cada 24h que exporta registros operacionais de PDV com mais de 12 meses para arquivo morto JSON (`arquivos_expurgados_pdv/`), consolida o mês em **`:ResumoMensalPDV`**, grava o log em **`:ExpurgoRetencao`** e remove os nós antigos do grafo operacional — com painel de simulação/execução restrito a Gerente Geral e Administrador.

### 👥 RH, Permissões Individuais, LGPD & Fornecedores (`web/rh.html` · `web/fornecedores.html`)
* **RBAC em 10 Cargos + Permissões Individuais por Funcionário:** Permissões herdadas de `:Cargo` com possibilidade de liberar ou restringir módulos individualmente no nó `:Funcionario` (`coalesce(f, c)`), além de histórico temporal (`CARGO_ATIVO` / `CARGO_ANTERIOR`) e desligamento *Never Delete*.
* **Perfil Completo & Dependentes:** Dados pessoais (`Gênero`, `Estado Civil`, `Naturalidade`, `Data de Nascimento`), carga horária contratual e cadastro de dependentes (`(:Pessoa)-[:TEM_DEPENDENTE]->(:Dependente)`).
* **LGPD:** Senhas com **PBKDF2-HMAC-SHA256** + *salt*; **CPF** validado matematicamente, cifrado com **Fernet** e indexado por **SHA-256** único.

---

## Tecnologias Utilizadas

* **Backend:** Python 3.11+, FastAPI, Uvicorn, Pydantic
* **Banco de Dados:** Neo4j 2026+ Enterprise / Desktop (Cypher 25, `GRAPH TYPE`, APOC Core)
* **IA sobre o Grafo:** Google Gemini API (Text-to-Cypher *Read-Only* orientado pelo `GRAPH TYPE`)
* **Segurança:** `cryptography` (Fernet), `hashlib` (PBKDF2-HMAC-SHA256 / SHA-256), `python-dotenv`
* **Testes & Carga:** `pytest`, `httpx` / `TestClient` e harness concorrente [`tests/markt_plus_stress_test.py`](tests/markt_plus_stress_test.py)
* **Frontend:** HTML5, CSS3, JavaScript (Vanilla), middleware `no-cache`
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
| `admin` *(dev)* / `GER-001` | Administrador *(técnico)* / Gerente Geral | **L3** | Acesso total, aprovação final L3, `PriorityPoS`, `:PolicyChange`, Retenção 12M |
| `COM-001` | Gerente de Compras | **L2** | Visto/aprovação L2, submissão de PO aprovado, gestão de fornecedores e `:PolicyChange` |
| `RH-001` | Gerente de RH | **L1** | Gestão de funcionários, dependentes, permissões individuais, CPF (LGPD) e visto L1 |
| `SUP-001` / `SUP-002` | Supervisor de Caixa | **L1** | Visto L1, Central de Liberações, cartão/senha no PDV e mérito de liderança |
| `ACO-001` a `ACO-003` | Assistente de Compras | — | Criar PO consolidado e resubmeter PO rejeitado |
| `REC-001` | Conferente de Recebimento | — | Recebimento físico com Lote/Validade reais |
| `FIN-001` | Financeiro | — | Pagamento e fechamento de PO após entrega física |
| `EST-001` / `EST-002` | Estoquista | — | Cadastro de produtos, multi-lotes (`LOTE_CADASTRADO_POR`) e promoções de lote |
| `OP-001` a `OP-003` | Operador de Caixa | — | Acesso exclusivo à Frente de Caixa (**PDV**) e Clube Markt-Plus |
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
Copie `.env.example` para `.env`, preencha sua conexão Neo4j (`NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`, `NEO4J_DATABASE=mercadoplus`), opcionalmente sua `GEMINI_API_KEY` para o Assistente IA do Grafo, e gere a chave Fernet:
```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 3. Carregar o banco Graph-Native + `GRAPH TYPE` Cypher 25
Copie os 16 arquivos `.csv` de `Import/` para a pasta `import/` da sua instância no Neo4j Desktop (com plugin **APOC Core** habilitado) e execute:
```powershell
python schema/carregar_mercado_plus.py --database mercadoplus
```

### 4. Executar os testes automatizados (`pytest`), *Structural Scans*, Readiness Check e teste de carga
```powershell
# Readiness Check (saude das invariantes e pipeline por estado):
python tests/readiness_check.py

# Structural Scans 100% offline (sincronia GRAPH TYPE + RDF/OWL + semantics.json + templates):
pytest tests/test_estrutura_modelo.py -v

# Suíte funcional e de governança completa:
pytest tests/ -v

# Teste de carga concorrente (inspirado no harness do NorthWind PLUS):
python tests/markt_plus_stress_test.py --help
```

### 5. Iniciar o servidor web ou simulação em 1 clique (Windows `.bat` ou terminal)
* **Lançadores de 1 clique na raiz:** `rodar_sistema.bat` (Web/LAN), `rodar_readiness.bat` (Invariantes), `rodar_simulacao_full.bat` (6 loops concorrentes) e `rodar_simulacao_agentes.bat` (modo `agents` — 5 loops sem `po-criacao`, regra *One writer per job*).

```powershell
# Local:
uvicorn web_server:app --reload

# Em rede local (acessível por outras máquinas na porta 8000):
uvicorn web_server:app --host 0.0.0.0 --port 8000 --reload
```
Acesse em `http://127.0.0.1:8000` (ou `http://<SEU_IP_LOCAL>:8000` nas demais máquinas da rede).

---

## Licença e Direitos Autorais

* **Markt-Plus (este repositório):** Código original de **Elcionei Fernandes de França**, licenciado sob a licença **[MIT](LICENSE)**.
* **Projeto de Referência — NorthWind PLUS:** O projeto **[NorthWind PLUS (`Flyer-Boy/NewApproach`)](https://github.com/Flyer-Boy/NewApproach)** e os artigos associados são de autoria e propriedade intelectual exclusiva de **Marcos Pinedo**. O repositório original do NorthWind PLUS não declara uma licença open-source permissiva explícita (*todos os direitos reservados ao autor*). O **Markt-Plus** é uma implementação independente desenvolvida para o domínio de supermercado/PDV inspirada nos princípios arquiteturais Graph-Native ensinados por Marcos Pinedo, **sem redistribuir código-fonte do NorthWind PLUS** e respeitando integralmente os direitos autorais da obra de referência.
