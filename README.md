# Sistema de Gestão de Mercado & PDV com Neo4j

Sistema web completo de **Ponto de Venda (PDV)** e **Gestão Administrativa** para supermercados, desenvolvido com **Python (FastAPI)** no backend, **HTML/CSS/JavaScript** no frontend e banco de dados orientado a grafos **Neo4j**.

## Principais Funcionalidades

* **PDV (Ponto de Venda):** Leitura por código de barras, baixa automática de estoque, geração dinâmica de **QR Code PIX** e fluxo de **cancelamento remoto** em tempo real com aprovação gerencial.
* **Controle de Acesso por Cargo (RBAC):** Permissões segmentadas para *Administrador*, *Gerente*, *RH*, *Estoque* e *Operador de Caixa*.
* **Segurança e Privacidade (LGPD):**
  * Senhas protegidas com hash **PBKDF2-HMAC-SHA256** e *salt* aleatório.
  * **CPF** validado matematicamente, armazenado com criptografia simétrica **Fernet** (para exibição sob demanda) e **hash SHA-256** com *constraint* de unicidade no Neo4j.
* **Gestão de Estoque e Compras:** Cadastro e edição de produtos com upload de imagem, alertas de estoque mínimo e controle de reposição.
* **Fornecedores e Histórico de Vendas:** Diretório de fornecedores por setor e auditoria detalhada de vendas por cupom e operador.

## Tecnologias Utilizadas

* **Backend:** Python, FastAPI, Uvicorn, Pydantic
* **Banco de Dados:** Neo4j (Cypher)
* **Segurança:** `cryptography` (Fernet), `hashlib` (PBKDF2 / SHA-256), `python-dotenv`
* **Frontend:** HTML5, CSS3, JavaScript (Vanilla)
* **Extras:** `qrcode` + `Pillow` (geração de QR Code PIX em Base64)

## Modelagem em Grafos (Neo4j)

O banco modela as entidades e seus relacionamentos nativos (`ATUA_COMO`, `TRABALHA_NA`, `TEM_SETOR`, `CONTEM_PRODUTO`, `REALIZADA_POR`, `CONTEM_ITEM`, `FORNECE_PARA`).

### Esquema Completo do Banco
![Esquema Completo](docs/grafo_esquema_completo.png)

### Grafos de Funcionários e Vendas
| Funcionários e Cargos | Histórico de Vendas |
| :---: | :---: |
| ![Grafo Funcionários](docs/grafo_funcionarios.png) | ![Grafo Vendas](docs/grafo_vendas.png) |

## Capturas de Tela do Sistema

### Autenticação e Painel Principal
| Tela de Login | Painel Principal |
| :---: | :---: |
| ![Tela de Login](docs/tela_login.png) | ![Painel Principal](docs/painel_principal.png) |

### Operação de Caixa (PDV)
| Acesso ao PDV | Painel do PDV |
| :---: | :---: |
| ![Acesso ao PDV](docs/acesso_pdv.png) | ![Painel do PDV](docs/painel_pdv.png) |

| QR Code PIX Integrado | Cancelamento Remoto |
| :---: | :---: |
| ![QR Code PIX](docs/qrcode_pix.png) | ![Cancelamento Remoto](docs/cancelamento_remoto.png) |

### Estoque, Compras e Fornecedores
| Cadastro de Produtos | Localizar / Editar Produto |
| :---: | :---: |
| ![Cadastro de Produtos](docs/cadastro_produtos.png) | ![Localizar Produto](docs/localizar_produto.png) |

| Controle de Reposição | Registro de Fornecedores |
| :---: | :---: |
| ![Controle de Reposição](docs/controle_reposicao.png) | ![Fornecedores](docs/registro_fornecedores.png) |

### Auditoria e Histórico de Vendas
| Histórico de Vendas | Auditoria de Cupom |
| :---: | :---: |
| ![Histórico de Vendas](docs/historico_vendas.png) | ![Auditoria de Vendas](docs/auditoria_vendas.png) |

## Como Executar Localmente

1. **Clone o repositório:**

    git clone https://github.com/SEU-USUARIO/sistema-pdv-mercado-neo4j.git
    cd sistema-pdv-mercado-neo4j

2. **Crie e ative o ambiente virtual:**

    python -m venv venv
    venv\Scripts\activate

3. **Instale as dependências:**

    pip install -r requirements.txt

4. **Configure as variáveis de ambiente:**
   * Copie o arquivo `.env.example` para `.env` e preencha os dados da sua instância Neo4j.
   * Para gerar a `CHAVE_CRIPTOGRAFIA`, rode no terminal:

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

5. **Inicialize o banco (cria a constraint de CPF e o usuário `admin` / senha `123456`):**

    python database.py

6. **Inicie o servidor web:**

    uvicorn web_server:app --reload

   Acesse no navegador: `http://127.0.0.1:8000`

## Licença

Este projeto está licenciado sob a licença [MIT](LICENSE).
