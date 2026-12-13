import os
import re
import unicodedata
import datetime
import uuid
import hashlib
import secrets
from neo4j import GraphDatabase
from dotenv import load_dotenv
from cryptography.fernet import Fernet

load_dotenv()


def _sem_acento(texto: str) -> str:
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).strip()


def _normalizar_nome_setor(setor: str) -> str:
    s = _sem_acento(setor)
    mapa = {
        "frutas e verduras (hortifruti)": "Hortifruti",
        "hortifruti": "Hortifruti",
        "laticinios": "Laticinios",
        "acougue": "Acougue",
        "mercearia": "Mercearia",
        "bebidas": "Bebidas",
        "limpeza": "Limpeza",
        "higiene pessoal": "Higiene Pessoal",
        "frios": "Frios",
        "padaria": "Padaria",
        "peixaria": "Peixaria",
        "papelaria": "Papelaria",
        "produtos diversos": "Produtos Diversos",
    }
    return mapa.get(s.lower(), s)


def _normalizar_forma_pagamento(forma: str) -> str:
    f = _sem_acento(forma)
    mapa = {
        "dinheiro": "Dinheiro",
        "pix": "PIX",
        "cartao de debito": "Cartao de Debito",
        "cartao de credito": "Cartao de Credito",
        "vale alimentacao": "Vale Alimentacao",
        "vale refeicao": "Vale Refeicao",
    }
    return mapa.get(f.lower(), f)


def _parse_data_validade(valor: str):
    """Aceita DD/MM/AAAA ou AAAA-MM-DD e retorna ISO AAAA-MM-DD (ou None)."""
    v = (valor or "").strip()
    if not v:
        return None
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", v)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m2 = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", v)
    if m2:
        return v
    return None


def _formatar_data_br(valor) -> str:
    if not valor:
        return ""
    s = str(valor)
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    return s


def _formatar_datahora(valor) -> str:
    if not valor:
        return ""
    s = str(valor)
    m = re.match(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})", s)
    if m:
        return f"{m.group(1)} {m.group(2)}"
    return s


def _formatar_duracao_segundos(segundos) -> str:
    seg = int(max(0, round(float(segundos or 0))))
    if seg < 60:
        return f"{seg}s"
    mins = seg // 60
    if mins < 60:
        return f"{mins} min"
    horas = mins // 60
    rem_m = mins % 60
    if horas < 24:
        return f"{horas}h {rem_m}m" if rem_m else f"{horas}h"
    dias = horas // 24
    rem_h = horas % 24
    return f"{dias}d {rem_h}h" if rem_h else f"{dias}d"


class ConexaoNeo4j:
    """
    Camada de acesso ao Neo4j normalizada no padrao Graph-Native (Markt-Plus v1.0):
      - Proper Noun Nodes: Produto, Fabricante, Fornecedor, Contato, Funcionario, Pessoa, Cargo, Caixa, FormaPagamento, Venda
      - Isotopos mutaveis: NivelEstoque, NivelPedido, NivelReposicao
      - Colecoes de Estado: ProdutoDisponiveL / ProdutoEstoqueBaixO / ProdutoEsgotadO / ProdutoDescontinuadO,
                            FuncionarioAtivO / FuncionarioDesligadO, VendaConcluidA / VendaCanceladA,
                            CancelamentoPendentE / CancelamentoAprovadO / CancelamentoNegadO, PoS
      - Never Delete Nodes: desligamento e mudanca de cargo preservam historico completo
    """

    def __init__(self):
        uri = os.getenv("NEO4J_URI")
        user = os.getenv("NEO4J_USER")
        password = os.getenv("NEO4J_PASSWORD")
        self.database = os.getenv("NEO4J_DATABASE", "mercadoplus")

        chave = os.getenv("CHAVE_CRIPTOGRAFIA")
        self.fernet = Fernet(chave.encode()) if chave else None

        try:
            self.driver = GraphDatabase.driver(
                uri,
                auth=(user, password),
                notifications_min_severity="OFF",
            )
            self.driver.verify_connectivity()
            print(f"!!! Banco de Dados NEO4J Conectado (database='{self.database}') !!!")
        except Exception as e:
            print(f"Erro ao conectar ao Neo4j: {e}")
            self.driver = None

    def fechar(self):
        if self.driver:
            self.driver.close()

    def executar_query(self, query, parametros=None):
        """Executa uma query Cypher no database configurado e retorna os registros."""
        if not self.driver:
            return None
        with self.driver.session(database=self.database) as session:
            try:
                resultado = session.run(query, parametros or {})
                return [registro.data() for registro in resultado]
            except Exception as e:
                print(f"Erro na query: {e}")
                return None

    # ==========================================
    # SEGURANCA (HASH DE SENHA E CRIPTOGRAFIA CPF)
    # ==========================================

    def limpar_cpf(self, cpf):
        return "".join(filter(str.isdigit, str(cpf)))

    def validar_cpf(self, cpf):
        cpf = self.limpar_cpf(cpf)
        if len(cpf) != 11 or cpf == cpf[0] * 11:
            return False
        for i in range(9, 11):
            soma = sum(int(cpf[num]) * ((i + 1) - num) for num in range(0, i))
            digito = ((soma * 10) % 11) % 10
            if digito != int(cpf[i]):
                return False
        return True

    def gerar_hash_cpf(self, cpf):
        cpf_limpo = self.limpar_cpf(cpf)
        return hashlib.sha256(cpf_limpo.encode()).hexdigest()

    def criptografar_cpf(self, cpf):
        if not self.fernet:
            raise ValueError("CHAVE_CRIPTOGRAFIA nao configurada no .env")
        cpf_limpo = self.limpar_cpf(cpf)
        return self.fernet.encrypt(cpf_limpo.encode()).decode()

    def descriptografar_cpf(self, cpf_criptografado):
        if not self.fernet or not cpf_criptografado:
            return None
        try:
            cpf_limpo = self.fernet.decrypt(cpf_criptografado.encode()).decode()
            return f"{cpf_limpo[:3]}.{cpf_limpo[3:6]}.{cpf_limpo[6:9]}-{cpf_limpo[9:]}"
        except Exception:
            return None

    def gerar_hash_senha(self, senha):
        salt = secrets.token_hex(16)
        hash_bytes = hashlib.pbkdf2_hmac("sha256", senha.encode(), salt.encode(), 100_000)
        return f"{salt}${hash_bytes.hex()}"

    def verificar_senha(self, senha_digitada, senha_salva):
        if not senha_salva:
            return False
        if "$" not in senha_salva:
            return senha_digitada == senha_salva
        salt, hash_original = senha_salva.split("$", 1)
        hash_novo = hashlib.pbkdf2_hmac("sha256", senha_digitada.encode(), salt.encode(), 100_000).hex()
        return secrets.compare_digest(hash_novo, hash_original)

    # ==========================================
    # SETUP INICIAL (IDEMPOTENTE)
    # ==========================================

    def setup_inicial(self):
        """Garante colecoes basicas, constraint de CPF e usuario admin ativo."""
        self.executar_query(
            "CREATE CONSTRAINT pessoa_cpf_unico IF NOT EXISTS FOR (p:Pessoa) REQUIRE p.CPFHash IS UNIQUE"
        )
        senha_admin_hash = self.gerar_hash_senha("123456")
        query_setup = """
        MERGE (emp:Empresa {EmpresaID: 'MATRIZ'})
        ON CREATE SET emp.Nome = 'Markt-Plus'
        MERGE (est:Estoque {EstoqueID: 'MATRIZ'})
        ON CREATE SET est.Nome = 'Estoque Central'
        MERGE (emp)-[:TEM_ESTOQUE]->(est)

        MERGE (crgs:CargoS {Name: 'CargoS'})
        MERGE (emp)-[:TEM_CARGOS]->(crgs)
        MERGE (c:Cargo {NomeCargo: 'Administrador'})
        ON CREATE SET
            c.CargoID = 'CRG-01',
            c.Descricao = 'Acesso global ao sistema',
            c.NivelAprovacao = 'L3',
            c.BaseAprovacao = 12500.0,
            c.LimiteAprovacao = 500000.0,
            c.PermissaoEstoque = true,
            c.PermissaoCompras = true,
            c.PermissaoRH = true,
            c.PermissaoFornecedores = true,
            c.PermissaoVendas = true,
            c.PermissaoLiberacoes = true,
            c.PermissaoPDV = true
        MERGE (crgs)-[:TEM_CARGO]->(c)

        MERGE (dfun:DiretorioFuncionarioS {Name: 'DiretorioFuncionarioS'})
        MERGE (fati:FuncionarioAtivO {Status: 'Ativo'})
        MERGE (fdes:FuncionarioDesligadO {Status: 'Desligado'})
        MERGE (emp)-[:TEM_DIRETORIO_FUNCIONARIOS]->(dfun)
        MERGE (dfun)-[:HAS_FUNCIONARIO_ATIVO_STATE]->(fati)
        MERGE (dfun)-[:HAS_FUNCIONARIO_DESLIGADO_STATE]->(fdes)

        MERGE (f:Funcionario {Matricula: 'admin'})
        ON CREATE SET
            f.FuncionarioID = 'EMP-001',
            f.Email = 'admin@markt-plus.com.br',
            f.DataAdmissao = date(),
            f.SenhaHash = $senha_hash
        WITH f, c, fati, emp
        OPTIONAL MATCH (f)-[:TEM_PESSOA]->(pes_ex:Pessoa)
        FOREACH (_ IN CASE WHEN pes_ex IS NULL THEN [1] ELSE [] END |
            CREATE (pes:Pessoa {
                PessoaID: 'PES-EMP-001',
                PrimeiroNome: 'Administrador',
                Sobrenome: 'do Sistema',
                NomeCompleto: 'Administrador do Sistema'
            })
            CREATE (f)-[:TEM_PESSOA]->(pes)
        )
        MERGE (fati)-[:IS_FUNCIONARIO_ATIVO {Desde: coalesce(f.DataAdmissao, date())}]->(f)
        MERGE (c)-[:CARGO_ATIVO {Desde: coalesce(f.DataAdmissao, date())}]->(f)
        MERGE (f)-[:TRABALHA_NA {Desde: coalesce(f.DataAdmissao, date())}]->(emp)
        """
        self.executar_query(query_setup, {"senha_hash": senha_admin_hash})

    # ==========================================
    # MODULO DE RH E USUARIOS (Never Delete Nodes)
    # ==========================================

    def buscar_funcionario_por_cpf(self, cpf):
        """Verifica se ja existe alguma pessoa/funcionario cadastrado com este CPF."""
        cpf_hash = self.gerar_hash_cpf(cpf)
        query = """
        MATCH (f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa {CPFHash: $cpf_hash})
        OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
        OPTIONAL MATCH (c_ant:Cargo)-[:CARGO_ANTERIOR]->(f)
        RETURN f.Matricula AS matricula,
               pes.NomeCompleto AS nome,
               coalesce(c.NomeCargo, c_ant.NomeCargo, 'Desligado') AS cargo
        LIMIT 1
        """
        resultado = self.executar_query(query, {"cpf_hash": cpf_hash})
        return resultado[0] if resultado else None

    def cadastrar_funcionario(
        self,
        matricula,
        nome,
        senha,
        cargo,
        cpf=None,
        matricula_antiga=None,
        email="",
        telefone="",
        supervisor_id="",
    ):
        """
        Cria um novo Funcionario + Pessoa (com CPF unico e senha PBKDF2) ou atualiza dados.
        Ao trocar de cargo, arquiva CARGO_ATIVO -> CARGO_ANTERIOR (Never Delete Nodes).
        """
        termo_busca = matricula_antiga if matricula_antiga else matricula
        senha_hash = self.gerar_hash_senha(senha) if senha else None
        cpf_hash = self.gerar_hash_cpf(cpf) if cpf else None
        cpf_cript = self.criptografar_cpf(cpf) if cpf else None

        partes = nome.strip().split(" ", 1)
        primeiro = partes[0]
        sobrenome = partes[1] if len(partes) > 1 else ""
        novo_fid = f"EMP-{str(uuid.uuid4())[:6].upper()}"
        novo_pid = f"PES-{novo_fid}"
        novo_cid = f"CRG-{str(uuid.uuid4())[:6].upper()}"

        cargo_lower = _sem_acento(cargo).lower()
        eh_admin = "administrador" in cargo_lower
        eh_gerente = "gerente" in cargo_lower or eh_admin
        eh_rh = ("gerente" in cargo_lower and "rh" in cargo_lower) or eh_admin
        eh_estoque = "estoqu" in cargo_lower or eh_admin
        eh_pdv = "operador" in cargo_lower or "supervisor" in cargo_lower or eh_admin
        eh_lib = eh_gerente or "supervisor" in cargo_lower

        query = """
        MATCH (emp:Empresa {EmpresaID: 'MATRIZ'})
        MATCH (fati:FuncionarioAtivO {Status: 'Ativo'})
        MATCH (crgs:CargoS {Name: 'CargoS'})

        MERGE (c:Cargo {NomeCargo: $cargo})
        ON CREATE SET
            c.CargoID = $novo_cid,
            c.Descricao = $cargo,
            c.NivelAprovacao = 'Nenhum',
            c.PermissaoEstoque = $perm_estoque,
            c.PermissaoCompras = $perm_rh,
            c.PermissaoRH = $perm_rh,
            c.PermissaoFornecedores = $perm_rh,
            c.PermissaoVendas = $perm_gerente,
            c.PermissaoLiberacoes = $perm_lib,
            c.PermissaoPDV = $perm_pdv
        MERGE (crgs)-[:TEM_CARGO]->(c)

        MERGE (f:Funcionario {Matricula: $termo_busca})
        ON CREATE SET
            f.FuncionarioID = $novo_fid,
            f.Matricula = $matricula,
            f.Email = CASE WHEN $email <> '' THEN $email ELSE toLower(replace($matricula, ' ', '')) + '@markt-plus.com.br' END,
            f.Telefone = $telefone,
            f.DataAdmissao = date(),
            f.SenhaHash = coalesce($senha_hash, '')
        ON MATCH SET
            f.Matricula = $matricula,
            f.Email = CASE WHEN $email <> '' THEN $email ELSE f.Email END,
            f.Telefone = CASE WHEN $telefone <> '' THEN $telefone ELSE f.Telefone END,
            f.SenhaHash = CASE WHEN $senha_hash IS NOT NULL THEN $senha_hash ELSE f.SenhaHash END

        WITH f, c, emp, fati
        OPTIONAL MATCH (f)-[:TEM_PESSOA]->(pes_ex:Pessoa)
        FOREACH (_ IN CASE WHEN pes_ex IS NULL THEN [1] ELSE [] END |
            CREATE (pes_new:Pessoa {
                PessoaID: $novo_pid,
                PrimeiroNome: $primeiro,
                Sobrenome: $sobrenome,
                NomeCompleto: $nome,
                CPFHash: $cpf_hash,
                CPFCriptografado: $cpf_cript
            })
            CREATE (f)-[:TEM_PESSOA]->(pes_new)
        )
        FOREACH (_ IN CASE WHEN pes_ex IS NOT NULL THEN [1] ELSE [] END |
            SET pes_ex.PrimeiroNome = $primeiro,
                pes_ex.Sobrenome = $sobrenome,
                pes_ex.NomeCompleto = $nome
        )

        WITH f, c, emp, fati
        OPTIONAL MATCH (fdes:FuncionarioDesligadO)-[r_des:IS_FUNCIONARIO_DESLIGADO]->(f)
        DELETE r_des
        WITH f, c, emp, fati
        OPTIONAL MATCH (fati)-[r_at:IS_FUNCIONARIO_ATIVO]->(f)
        FOREACH (_ IN CASE WHEN r_at IS NULL THEN [1] ELSE [] END |
            CREATE (fati)-[:IS_FUNCIONARIO_ATIVO {Desde: date()}]->(f)
        )
        WITH f, c, emp
        OPTIONAL MATCH (f)-[r_tr:TRABALHA_NA]->(emp)
        FOREACH (_ IN CASE WHEN r_tr IS NULL THEN [1] ELSE [] END |
            CREATE (f)-[:TRABALHA_NA {Desde: date()}]->(emp)
        )

        WITH f, c
        OPTIONAL MATCH (c_ant:Cargo)-[r_ant:CARGO_ATIVO]->(f)
        WHERE c_ant <> c
        FOREACH (_ IN CASE WHEN r_ant IS NOT NULL THEN [1] ELSE [] END |
            CREATE (c_ant)-[:CARGO_ANTERIOR {Desde: coalesce(r_ant.Desde, date()), Ate: date()}]->(f)
            DELETE r_ant
        )
        WITH f, c
        OPTIONAL MATCH (c)-[r_cur:CARGO_ATIVO]->(f)
        FOREACH (_ IN CASE WHEN r_cur IS NULL THEN [1] ELSE [] END |
            CREATE (c)-[:CARGO_ATIVO {Desde: date()}]->(f)
        )

        WITH f
        OPTIONAL MATCH (sup:Funcionario {FuncionarioID: $supervisor_id})
        WHERE sup <> f
        WITH f, sup
        OPTIONAL MATCH (f)-[r_sup:REPORTA_PARA]->(:Funcionario)
        WHERE $supervisor_id <> '' OR sup IS NOT NULL
        DELETE r_sup
        FOREACH (_ IN CASE WHEN sup IS NOT NULL THEN [1] ELSE [] END |
            CREATE (f)-[:REPORTA_PARA]->(sup)
        )
        RETURN f.Matricula AS matricula
        """
        return self.executar_query(query, {
            "termo_busca": termo_busca,
            "matricula": matricula,
            "nome": nome.strip(),
            "primeiro": primeiro,
            "sobrenome": sobrenome,
            "senha_hash": senha_hash,
            "cargo": cargo.strip(),
            "cpf_hash": cpf_hash,
            "cpf_cript": cpf_cript,
            "email": (email or "").strip(),
            "telefone": (telefone or "").strip(),
            "supervisor_id": (supervisor_id or "").strip(),
            "novo_fid": novo_fid,
            "novo_pid": novo_pid,
            "novo_cid": novo_cid,
            "perm_estoque": eh_estoque,
            "perm_rh": eh_rh,
            "perm_gerente": eh_gerente,
            "perm_lib": eh_lib,
            "perm_pdv": eh_pdv,
        })

    def resetar_senha_funcionario(self, matricula, nova_senha):
        nova_senha_hash = self.gerar_hash_senha(nova_senha)
        query = """
        MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario {Matricula: $matricula})
        SET f.SenhaHash = $senha_hash
        RETURN f.Matricula AS matricula
        """
        return self.executar_query(query, {"matricula": matricula, "senha_hash": nova_senha_hash})

    def buscar_funcionario(self, matricula):
        """Busca funcionario ATIVO pela matricula, trazendo dados de Pessoa e permissoes do Cargo."""
        query = """
        MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario {Matricula: $matricula})-[:TEM_PESSOA]->(pes:Pessoa)
        OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
        RETURN f.Matricula AS matricula,
               pes.NomeCompleto AS nome,
               f.SenhaHash AS senha,
               coalesce(c.NomeCargo, '') AS cargo,
               pes.CPFCriptografado AS cpf_criptografado,
               c.PermissaoEstoque AS perm_estoque,
               c.PermissaoCompras AS perm_compras,
               c.PermissaoRH AS perm_rh,
               c.PermissaoFornecedores AS perm_fornecedores,
               c.PermissaoVendas AS perm_vendas,
               c.PermissaoLiberacoes AS perm_liberacoes,
               c.PermissaoPDV AS perm_pdv
        """
        resultado = self.executar_query(query, {"matricula": matricula})
        return resultado[0] if resultado else None

    def excluir_funcionario(self, matricula):
        """
        Never Delete Nodes: desliga o funcionario movendo-o de FuncionarioAtivO -> FuncionarioDesligadO
        e arquivando CARGO_ATIVO -> CARGO_ANTERIOR, preservando todo o historico de vendas e POs.
        """
        query = """
        MATCH (fati:FuncionarioAtivO)-[r_at:IS_FUNCIONARIO_ATIVO]->(f:Funcionario {Matricula: $matricula})
        MATCH (fdes:FuncionarioDesligadO {Status: 'Desligado'})
        DELETE r_at
        CREATE (fdes)-[:IS_FUNCIONARIO_DESLIGADO {Desde: date()}]->(f)
        WITH f
        OPTIONAL MATCH (c:Cargo)-[rc:CARGO_ATIVO]->(f)
        FOREACH (_ IN CASE WHEN rc IS NOT NULL THEN [1] ELSE [] END |
            CREATE (c)-[:CARGO_ANTERIOR {Desde: coalesce(rc.Desde, date()), Ate: date()}]->(f)
            DELETE rc
        )
        RETURN f.Matricula AS matricula
        """
        res = self.executar_query(query, {"matricula": matricula})
        return bool(res)

    def validar_autorizacao_gerente(self, senha_gerente="", cartao_magnetico=""):
        """
        Valida credencial (senha OU cartao magnetico/cracha) de funcionarios ativos
        cujo Cargo possui PermissaoLiberacoes = true (Gerente/Supervisor/Admin).
        """
        query = """
        MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
        MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
        WHERE c.PermissaoLiberacoes = true
           OR toLower(c.NomeCargo) CONTAINS 'administrador'
           OR toLower(c.NomeCargo) CONTAINS 'gerente'
           OR toLower(c.NomeCargo) CONTAINS 'supervisor'
        RETURN pes.NomeCompleto AS nome,
               f.Matricula AS matricula,
               f.FuncionarioID AS funcionario_id,
               c.NomeCargo AS cargo,
               f.SenhaHash AS senha
        """
        resultados = self.executar_query(query)
        if not resultados:
            return None

        cartao_raw = (cartao_magnetico or "").strip()
        if cartao_raw:
            # Limpa delimitadores comuns de leitores de tarja magnetica (;...?, %...?, CARD:, CRACHA:)
            cartao_limpo = re.sub(r"^(?:card[:\-]?|cracha[:\-]?|[;%]+)", "", cartao_raw, flags=re.IGNORECASE)
            cartao_limpo = re.sub(r"[?=\s]+$", "", cartao_limpo).strip().lower()
            if cartao_limpo:
                for r in resultados:
                    if cartao_limpo in (
                        (r["matricula"] or "").strip().lower(),
                        (r["funcionario_id"] or "").strip().lower(),
                    ):
                        return {
                            "nome": r["nome"],
                            "matricula": r["matricula"],
                            "cargo": r["cargo"],
                            "metodo": "cartao_magnetico",
                        }

        senha_limpa = (senha_gerente or "").strip()
        if senha_limpa:
            for r in resultados:
                if self.verificar_senha(senha_limpa, r["senha"]):
                    return {
                        "nome": r["nome"],
                        "matricula": r["matricula"],
                        "cargo": r["cargo"],
                        "metodo": "senha",
                    }
        return None

    # ==========================================
    # MODULO DE ESTOQUE E PRODUTOS (Isotopos + Colecoes de Estado)
    # ==========================================

    def _cypher_sincronizar_estado_produto(self) -> str:
        """Trecho Cypher reutilizavel que posiciona (p) na colecao correta conforme ne.Quantidade e nr.EstoqueMinimo."""
        return """
        WITH p, ne, nr
        WHERE NOT (:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO]->(p)
        OPTIONAL MATCH (st_old)-[r_old:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO]->(p)
        DELETE r_old
        WITH p, ne, nr
        MATCH (pdisp:ProdutoDisponiveL {Status: 'Disponivel'}),
              (pbaix:ProdutoEstoqueBaixO {Status: 'EstoqueBaixo'}),
              (pesg:ProdutoEsgotadO {Status: 'Esgotado'})
        FOREACH (_ IN CASE WHEN ne.Quantidade <= 0 THEN [1] ELSE [] END |
            CREATE (pesg)-[:IS_PRODUTO_ESGOTADO {Desde: datetime()}]->(p)
        )
        FOREACH (_ IN CASE WHEN ne.Quantidade > 0 AND ne.Quantidade <= nr.EstoqueMinimo THEN [1] ELSE [] END |
            CREATE (pbaix)-[:IS_PRODUTO_ESTOQUE_BAIXO {Desde: datetime()}]->(p)
        )
        FOREACH (_ IN CASE WHEN ne.Quantidade > nr.EstoqueMinimo THEN [1] ELSE [] END |
            CREATE (pdisp)-[:IS_PRODUTO_DISPONIVEL {Desde: datetime()}]->(p)
        )
        """

    def listar_opcoes_catalogo(self):
        """Retorna setores, fabricantes e fornecedores ativos do grafo para popular os formularios."""
        setores = self.executar_query(
            """
            MATCH (:SetoreS)-[:TEM_SETOR]->(s:Setor)
            RETURN s.SetorID AS id, s.NomeSetor AS nome, coalesce(s.Corredor, '') AS corredor
            ORDER BY s.NomeSetor
            """
        ) or []
        fabricantes = self.executar_query(
            """
            MATCH (:FabricanteS)-[:TEM_FABRICANTE]->(f:Fabricante)
            RETURN f.FabricanteID AS id, f.NomeFabricante AS nome
            ORDER BY f.NomeFabricante
            """
        ) or []
        fornecedores = self.executar_query(
            """
            MATCH (:FornecedorAtivO)-[:IS_FORNECEDOR_ATIVO]->(f:Fornecedor)
            OPTIONAL MATCH (f)-[:FORNECE_PARA]->(s:Setor)
            RETURN f.FornecedorID AS id,
                   f.NomeFantasia AS nome,
                   f.CNPJ AS cnpj,
                   coalesce(head(collect(s.NomeSetor)), '') AS setor
            ORDER BY f.NomeFantasia
            """
        ) or []
        return {
            "setores": setores,
            "fabricantes": fabricantes,
            "fornecedores": fornecedores,
        }

    def pesquisar_produtos_catalogo(self, busca="", setor="Todos", estado="Todos"):
        """Pesquisa produtos por codigo, nome, ProdutoID, fabricante ou fornecedor, com filtros de Setor e Estado no Grafo."""
        setor_norm = "Todos" if (not setor or setor == "Todos") else _normalizar_nome_setor(setor)
        mapa_estado = {
            "disponivel": "ProdutoDisponiveL",
            "estoquebaixo": "ProdutoEstoqueBaixO",
            "estoque baixo": "ProdutoEstoqueBaixO",
            "esgotado": "ProdutoEsgotadO",
            "descontinuado": "ProdutoDescontinuadO",
            "produtodisponivel": "ProdutoDisponiveL",
            "produtoestoquebaixo": "ProdutoEstoqueBaixO",
            "produtoesgotado": "ProdutoEsgotadO",
            "produtodescontinuado": "ProdutoDescontinuadO",
        }
        estado_label = "Todos" if (not estado or estado == "Todos") else mapa_estado.get(_sem_acento(estado).lower(), estado)

        query = """
        MATCH (s:Setor)-[:CONTEM_PRODUTO]->(p:Produto)
        MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
        OPTIONAL MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
        OPTIONAL MATCH (p)-[:FABRICADO_POR]->(fab:Fabricante)
        OPTIONAL MATCH (p)-[:TEM_FORNECEDOR_PRINCIPAL]->(forn:Fornecedor)
        OPTIONAL MATCH (st)-[r]->(p)
        WHERE st:ProdutoDisponiveL OR st:ProdutoEstoqueBaixO OR st:ProdutoEsgotadO OR st:ProdutoDescontinuadO
        WITH p, s, ne, nr, np, fab, forn, coalesce(head(labels(st)), 'ProdutoDisponiveL') AS estado_grafo
        WHERE ($setor = 'Todos' OR s.NomeSetor = $setor)
          AND ($estado = 'Todos' OR estado_grafo = $estado)
          AND (
              $busca = ''
              OR toLower(p.NomeProduto) CONTAINS toLower($busca)
              OR p.CodigoBarras CONTAINS $busca
              OR toLower(p.ProdutoID) CONTAINS toLower($busca)
              OR toLower(coalesce(fab.NomeFabricante, '')) CONTAINS toLower($busca)
              OR toLower(coalesce(forn.NomeFantasia, '')) CONTAINS toLower($busca)
          )
        RETURN p.ProdutoID AS produto_id,
               p.CodigoBarras AS codigo_barras,
               p.NomeProduto AS nome,
               coalesce(p.PesoVolume, '') AS peso_ml,
               p.PrecoUnitario AS preco,
               coalesce(p.CustoUnitario, 0.0) AS custo_unitario,
               s.NomeSetor AS setor,
               coalesce(fab.NomeFabricante, '') AS fabricante,
               coalesce(forn.NomeFantasia, '') AS fornecedor,
               ne.Quantidade AS estoque,
               nr.EstoqueMinimo AS estoque_minimo,
               coalesce(np.QuantidadeEmPedido, 0) AS em_pedido,
               estado_grafo AS estado_grafo,
               coalesce(p.CaminhoImagem, '') AS caminho_imagem
        ORDER BY p.ProdutoID ASC
        """
        return self.executar_query(query, {
            "busca": (busca or "").strip(),
            "setor": setor_norm,
            "estado": estado_label,
        }) or []

    def alterar_status_produto(self, codigo_barras, descontinuar: bool):
        """Never Delete Nodes: move o Produto para ProdutoDescontinuadO ou reativa na colecao conforme NivelEstoque."""
        if descontinuar:
            query = """
            MATCH (p:Produto {CodigoBarras: $codigo})
            MATCH (pdesc:ProdutoDescontinuadO {Status: 'Descontinuado'})
            OPTIONAL MATCH (st_old)-[r_old:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO|IS_PRODUTO_DESCONTINUADO]->(p)
            DELETE r_old
            CREATE (pdesc)-[:IS_PRODUTO_DESCONTINUADO {Desde: datetime()}]->(p)
            RETURN p.CodigoBarras AS codigo_barras, 'ProdutoDescontinuadO' AS estado_grafo
            """
            res = self.executar_query(query, {"codigo": codigo_barras})
            return res[0] if res else None

        query = f"""
        MATCH (p:Produto {{CodigoBarras: $codigo}})
        MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
        OPTIONAL MATCH (:ProdutoDescontinuadO)-[r_desc:IS_PRODUTO_DESCONTINUADO]->(p)
        DELETE r_desc
        {self._cypher_sincronizar_estado_produto()}
        WITH p
        MATCH (st)-[]->(p)
        WHERE st:ProdutoDisponiveL OR st:ProdutoEstoqueBaixO OR st:ProdutoEsgotadO
        RETURN p.CodigoBarras AS codigo_barras, head(labels(st)) AS estado_grafo
        """
        res = self.executar_query(query, {"codigo": codigo_barras})
        return res[0] if res else None

    def cadastrar_produto(
        self,
        codigo_barras,
        nome,
        preco,
        validade,
        peso_ml,
        fabricante,
        setor,
        quantidade,
        caminho_imagem="",
        custo_unitario=0.0,
        estoque_minimo=15,
        fornecedor_id="",
        numero_lote="",
        data_fabricacao="",
        preco_compra_lote=None,
        preco_venda_lote=None,
    ):
        """Cadastra Produto + Isotopos (NivelEstoque/Pedido/Reposicao) + Fabricante + Fornecedor + Lote Inteligente + Estados."""
        setor_norm = _normalizar_nome_setor(setor)
        fab_nome = (fabricante or "").strip() or "Nao Informado"
        val_iso = _parse_data_validade(validade)
        fab_iso = _parse_data_validade(data_fabricacao) or datetime.date.today().isoformat()
        novo_pid = f"PRD-{str(uuid.uuid4())[:6].upper()}"
        novo_sid = f"SET-{str(uuid.uuid4())[:6].upper()}"
        novo_fid = f"FAB-{str(uuid.uuid4())[:6].upper()}"
        novo_lid = f"LOT-{str(uuid.uuid4())[:6].upper()}"
        num_lote = (numero_lote or "").strip() or f"L{datetime.date.today().strftime('%y%m')}-{str(uuid.uuid4())[:4].upper()}"
        custo_val = float(custo_unitario) if custo_unitario not in (None, "") else 0.0
        p_compra = float(preco_compra_lote) if preco_compra_lote not in (None, "") else custo_val
        p_venda = float(preco_venda_lote) if preco_venda_lote not in (None, "") else float(preco)
        min_val = int(estoque_minimo) if estoque_minimo not in (None, "") else 15
        qtd_int = int(quantidade or 0)
        criar_lote = bool(val_iso or (numero_lote or "").strip() or qtd_int > 0)
        if qtd_int <= 0:
            status_lote = "Esgotado"
        elif val_iso and val_iso < datetime.date.today().isoformat():
            status_lote = "Vencido"
        else:
            status_lote = "Ativo"

        query = f"""
        MATCH (est:Estoque {{EstoqueID: 'MATRIZ'}})
        MATCH (sets:SetoreS {{Name: 'SetoreS'}})
        MATCH (fabs:FabricanteS {{Name: 'FabricanteS'}})
        MATCH (la:LoteAtivO {{Status: 'Ativo'}}),
              (le:LoteEsgotadO {{Status: 'Esgotado'}}),
              (lv:LoteVencidO {{Status: 'Vencido'}})

        MERGE (s:Setor {{NomeSetor: $setor}})
        ON CREATE SET s.SetorID = $novo_sid, s.Descricao = $setor, s.ControlaTemperatura = false
        MERGE (sets)-[:TEM_SETOR]->(s)
        MERGE (est)-[:CONTROLA_SETOR]->(s)

        MERGE (fab:Fabricante {{NomeFabricante: $fabricante}})
        ON CREATE SET fab.FabricanteID = $novo_fid
        MERGE (fabs)-[:TEM_FABRICANTE]->(fab)

        MERGE (p:Produto {{CodigoBarras: $codigo_barras}})
        ON CREATE SET
            p.ProdutoID = $novo_pid,
            p.NomeProduto = $nome,
            p.PrecoUnitario = toFloat($preco),
            p.CustoUnitario = toFloat($custo_unitario),
            p.PesoVolume = $peso_ml,
            p.CaminhoImagem = $caminho_imagem
        ON MATCH SET
            p.NomeProduto = $nome,
            p.PrecoUnitario = toFloat($preco),
            p.CustoUnitario = CASE WHEN toFloat($custo_unitario) > 0 THEN toFloat($custo_unitario) ELSE p.CustoUnitario END,
            p.PesoVolume = $peso_ml,
            p.CaminhoImagem = CASE WHEN $caminho_imagem <> '' THEN $caminho_imagem ELSE p.CaminhoImagem END

        MERGE (s)-[:CONTEM_PRODUTO]->(p)
        MERGE (p)-[:PERTENCE_AO_SETOR]->(s)
        MERGE (p)-[:FABRICADO_POR]->(fab)

        WITH p, la, le, lv
        OPTIONAL MATCH (forn:Fornecedor {{FornecedorID: $fornecedor_id}})
        FOREACH (_ IN CASE WHEN forn IS NOT NULL THEN [1] ELSE [] END |
            MERGE (forn)-[:FORNECE_PRODUTO]->(p)
            MERGE (p)-[:TEM_FORNECEDOR_PRINCIPAL]->(forn)
        )

        WITH p, la, le, lv
        MERGE (ne:NivelEstoque {{ProdutoID: p.ProdutoID}})
        ON CREATE SET ne.Quantidade = toInteger($quantidade), ne.UltimaAtualizacao = datetime()
        ON MATCH SET ne.Quantidade = ne.Quantidade + toInteger($quantidade), ne.UltimaAtualizacao = datetime()
        MERGE (p)-[:TEM_NIVEL_ESTOQUE]->(ne)

        MERGE (np:NivelPedido {{ProdutoID: p.ProdutoID}})
        ON CREATE SET np.QuantidadeEmPedido = 0, np.UltimaAtualizacao = datetime()
        MERGE (p)-[:TEM_NIVEL_PEDIDO]->(np)

        MERGE (nr:NivelReposicao {{ProdutoID: p.ProdutoID}})
        ON CREATE SET nr.EstoqueMinimo = toInteger($estoque_minimo), nr.UltimaAtualizacao = datetime()
        ON MATCH SET nr.EstoqueMinimo = toInteger($estoque_minimo), nr.UltimaAtualizacao = datetime()
        MERGE (p)-[:TEM_NIVEL_REPOSICAO]->(nr)

        FOREACH (_ IN CASE WHEN $criar_lote THEN [1] ELSE [] END |
            CREATE (l:Lote {{
                LoteID: $novo_lid,
                NumeroLote: $num_lote,
                DataFabricacao: date($fab_iso),
                DataValidade: CASE WHEN $val_iso IS NOT NULL THEN date($val_iso) ELSE null END,
                DataEntrada: datetime(),
                DataEsgotamento: CASE WHEN $status_lote = 'Esgotado' THEN datetime() ELSE null END,
                QuantidadeInicial: toInteger($quantidade),
                QuantidadeLote: toInteger($quantidade),
                PrecoCompra: toFloat($p_compra),
                PrecoVenda: toFloat($p_venda),
                StatusLote: $status_lote
            }})
            CREATE (p)-[:TEM_LOTE]->(l)
            FOREACH (__ IN CASE WHEN $status_lote = 'Ativo' THEN [1] ELSE [] END |
                CREATE (la)-[:IS_LOTE_ATIVO {{Desde: datetime()}}]->(l)
            )
            FOREACH (__ IN CASE WHEN $status_lote = 'Esgotado' THEN [1] ELSE [] END |
                CREATE (le)-[:IS_LOTE_ESGOTADO {{Desde: datetime()}}]->(l)
            )
            FOREACH (__ IN CASE WHEN $status_lote = 'Vencido' THEN [1] ELSE [] END |
                CREATE (lv)-[:IS_LOTE_VENCIDO {{Desde: datetime()}}]->(l)
            )
        )
        {self._cypher_sincronizar_estado_produto()}
        RETURN p.CodigoBarras AS codigo_barras, p.ProdutoID AS produto_id, $num_lote AS numero_lote
        """
        return self.executar_query(query, {
            "codigo_barras": codigo_barras,
            "nome": nome,
            "preco": preco,
            "custo_unitario": custo_val,
            "p_compra": p_compra,
            "p_venda": p_venda,
            "estoque_minimo": min_val,
            "fornecedor_id": (fornecedor_id or "").strip(),
            "peso_ml": peso_ml,
            "fabricante": fab_nome,
            "setor": setor_norm,
            "quantidade": qtd_int,
            "caminho_imagem": caminho_imagem,
            "val_iso": val_iso,
            "fab_iso": fab_iso,
            "criar_lote": criar_lote,
            "status_lote": status_lote,
            "novo_pid": novo_pid,
            "novo_sid": novo_sid,
            "novo_fid": novo_fid,
            "novo_lid": novo_lid,
            "num_lote": num_lote,
        })

    def adicionar_lote_produto(
        self,
        codigo_barras,
        numero_lote,
        quantidade,
        data_fabricacao="",
        data_validade="",
        preco_compra=None,
        preco_venda=None,
    ):
        """Adiciona um novo no (:Lote) com PrecoCompra/PrecoVenda e Estado, soma ao NivelEstoque com trava APOC."""
        qtd = int(quantidade or 0)
        if qtd <= 0:
            return {"erro": "A quantidade do lote deve ser maior que zero."}
        fab_iso = _parse_data_validade(data_fabricacao) or datetime.date.today().isoformat()
        val_iso = _parse_data_validade(data_validade)
        if data_validade and data_validade.strip() and not val_iso:
            return {"erro": "Data de validade inválida. Use DD/MM/AAAA (ex: 31/12/2027)."}
        if data_fabricacao and data_fabricacao.strip() and not _parse_data_validade(data_fabricacao):
            return {"erro": "Data de fabricação inválida. Use DD/MM/AAAA (ex: 01/12/2026)."}

        novo_lid = f"LOT-{str(uuid.uuid4())[:6].upper()}"
        num_lote = (numero_lote or "").strip() or f"L{datetime.date.today().strftime('%y%m')}-{str(uuid.uuid4())[:4].upper()}"
        status_lote = "Vencido" if (val_iso and val_iso < datetime.date.today().isoformat()) else "Ativo"
        pc = float(preco_compra) if preco_compra not in (None, "") else None
        pv = float(preco_venda) if preco_venda not in (None, "") else None

        query = f"""
        MATCH (p:Produto {{CodigoBarras: $codigo}})
        MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
        MATCH (la:LoteAtivO {{Status: 'Ativo'}}), (lv:LoteVencidO {{Status: 'Vencido'}})
        CALL apoc.lock.nodes([ne])
        SET ne.Quantidade = ne.Quantidade + toInteger($qtd),
            ne.UltimaAtualizacao = datetime()
        CREATE (l:Lote {{
            LoteID: $novo_lid,
            NumeroLote: $num_lote,
            DataFabricacao: date($fab_iso),
            DataValidade: CASE WHEN $val_iso IS NOT NULL THEN date($val_iso) ELSE null END,
            DataEntrada: datetime(),
            DataEsgotamento: null,
            QuantidadeInicial: toInteger($qtd),
            QuantidadeLote: toInteger($qtd),
            PrecoCompra: toFloat(coalesce($pc, p.CustoUnitario, 0.0)),
            PrecoVenda: toFloat(coalesce($pv, p.PrecoUnitario)),
            StatusLote: $status_lote
        }})
        CREATE (p)-[:TEM_LOTE]->(l)
        FOREACH (_ IN CASE WHEN $status_lote = 'Ativo' THEN [1] ELSE [] END |
            CREATE (la)-[:IS_LOTE_ATIVO {{Desde: datetime()}}]->(l)
        )
        FOREACH (_ IN CASE WHEN $status_lote = 'Vencido' THEN [1] ELSE [] END |
            CREATE (lv)-[:IS_LOTE_VENCIDO {{Desde: datetime()}}]->(l)
        )
        {self._cypher_sincronizar_estado_produto()}
        RETURN $novo_lid AS lote_id, $num_lote AS numero_lote, ne.Quantidade AS novo_estoque
        """
        res = self.executar_query(query, {
            "codigo": codigo_barras,
            "qtd": qtd,
            "novo_lid": novo_lid,
            "num_lote": num_lote,
            "fab_iso": fab_iso,
            "val_iso": val_iso,
            "pc": pc,
            "pv": pv,
            "status_lote": status_lote,
        })
        if not res:
            return {"erro": "Produto não encontrado no grafo."}
        return res[0]

    def iniciar_promocao_lote(self, lote_id, preco_promocional, motivo=""):
        """Move o Lote para (:LoteEmPromocaO) e cria no temporal (:PromocaoLote) com DataInicio."""
        preco_p = float(preco_promocional or 0.0)
        if preco_p <= 0:
            return {"erro": "Informe um preço promocional maior que zero."}
        check = self.executar_query(
            """
            MATCH (p:Produto)-[:TEM_LOTE]->(l:Lote {LoteID: $lid})
            OPTIONAL MATCH (l)-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true})
            RETURN l.NumeroLote AS num,
                   l.QuantidadeLote AS qtd,
                   l.StatusLote AS status,
                   coalesce(l.PrecoVenda, p.PrecoUnitario) AS preco_atual,
                   coalesce(pr.PromocaoID, '') AS promo_aberta
            """,
            {"lid": lote_id},
        )
        if not check:
            return {"erro": "Lote não encontrado."}
        row = check[0]
        if int(row["qtd"] or 0) <= 0 or row["status"] == "Esgotado":
            return {"erro": f"Lote {row['num']} já está esgotado e não pode entrar em promoção."}
        if row["promo_aberta"]:
            return {"erro": f"Lote {row['num']} já possui uma promoção ativa ({row['promo_aberta']}). Encerre-a primeiro."}

        promo_id = f"PRM-{str(uuid.uuid4())[:6].upper()}"
        self.executar_query(
            """
            MATCH (l:Lote {LoteID: $lid})
            MATCH (lp:LoteEmPromocaO {Status: 'EmPromocao'})
            CALL apoc.lock.nodes([l])
            OPTIONAL MATCH (st_old)-[r_old:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(l)
            DELETE r_old
            SET l.StatusLote = 'EmPromocao'
            CREATE (lp)-[:IS_LOTE_EM_PROMOCAO {Desde: datetime()}]->(l)
            CREATE (pr:PromocaoLote {
                PromocaoID: $pid,
                PrecoPromocional: toFloat($preco_p),
                PrecoAnterior: toFloat($preco_ant),
                DataInicio: datetime(),
                DataFim: null,
                Motivo: $motivo,
                Ativa: true
            })
            CREATE (l)-[:TEVE_PROMOCAO]->(pr)
            """,
            {
                "lid": lote_id,
                "pid": promo_id,
                "preco_p": preco_p,
                "preco_ant": float(row["preco_atual"] or preco_p),
                "motivo": (motivo or "").strip() or "Promoção de giro / proximidade de validade",
            },
        )
        return {
            "promocao_id": promo_id,
            "lote_id": lote_id,
            "numero_lote": row["num"],
            "preco_promocional": preco_p,
            "mensagem": f"Lote {row['num']} colocado em PROMOÇÃO por R$ {preco_p:.2f} ({promo_id})! O PDV aplicará esse preço automaticamente no FEFO.",
        }

    def encerrar_promocao_lote(self, lote_id):
        """Fecha o no (:PromocaoLote) ativo gravando DataFim e devolve o Lote para LoteAtivO (ou Vencido/Esgotado)."""
        res = self.executar_query(
            """
            MATCH (l:Lote {LoteID: $lid})-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true})
            MATCH (la:LoteAtivO {Status: 'Ativo'}),
                  (le:LoteEsgotadO {Status: 'Esgotado'}),
                  (lv:LoteVencidO {Status: 'Vencido'})
            CALL apoc.lock.nodes([l, pr])
            SET pr.DataFim = datetime(),
                pr.Ativa = false,
                l.StatusLote = CASE
                    WHEN l.QuantidadeLote <= 0 THEN 'Esgotado'
                    WHEN l.DataValidade IS NOT NULL AND l.DataValidade < date() THEN 'Vencido'
                    ELSE 'Ativo'
                END
            WITH l, pr, la, le, lv
            OPTIONAL MATCH (st_old)-[r_old:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(l)
            DELETE r_old
            WITH l, pr, la, le, lv
            FOREACH (_ IN CASE WHEN l.StatusLote = 'Ativo' THEN [1] ELSE [] END |
                CREATE (la)-[:IS_LOTE_ATIVO {Desde: datetime()}]->(l)
            )
            FOREACH (_ IN CASE WHEN l.StatusLote = 'Esgotado' THEN [1] ELSE [] END |
                CREATE (le)-[:IS_LOTE_ESGOTADO {Desde: datetime()}]->(l)
            )
            FOREACH (_ IN CASE WHEN l.StatusLote = 'Vencido' THEN [1] ELSE [] END |
                CREATE (lv)-[:IS_LOTE_VENCIDO {Desde: datetime()}]->(l)
            )
            RETURN l.NumeroLote AS num,
                   pr.PromocaoID AS pid,
                   duration.inSeconds(pr.DataInicio, pr.DataFim).seconds AS duracao_seg,
                   l.StatusLote AS novo_status
            """,
            {"lid": lote_id},
        )
        if not res:
            return {"erro": "Nenhuma promoção ativa encontrada neste lote."}
        row = res[0]
        dur_txt = _formatar_duracao_segundos(row.get("duracao_seg", 0))
        return {
            "promocao_id": row["pid"],
            "lote_id": lote_id,
            "duracao_texto": dur_txt,
            "novo_status": row["novo_status"],
            "mensagem": f"Promoção {row['pid']} do lote {row['num']} encerrada (duração: {dur_txt}). Lote retornou para {row['novo_status']}.",
        }

    def listar_lotes_produto(self, codigo_barras):
        """Retorna todos os lotes do produto em ordem FEFO com metricas completas (permanencia, promocao, margem real)."""
        rows = self.executar_query(
            """
            MATCH (p:Produto {CodigoBarras: $codigo})-[:TEM_LOTE]->(l:Lote)
            OPTIONAL MATCH (st)-[]->(l)
            WHERE st:LoteAtivO OR st:LoteEmPromocaO OR st:LoteEsgotadO OR st:LoteVencidO
            OPTIONAL MATCH (po:PedidoCompra)-[:GEROU_LOTE]->(l)
            WITH p, l, coalesce(head(labels(st)), 'LoteAtivO') AS estado_grafo, coalesce(po.PONumber, '') AS po_origem
            OPTIONAL MATCH (l)-[:TEVE_PROMOCAO]->(pr:PromocaoLote)
            WITH p, l, estado_grafo, po_origem, pr
            ORDER BY pr.DataInicio ASC
            WITH p, l, estado_grafo, po_origem,
                 collect(CASE WHEN pr IS NOT NULL THEN {
                     promocao_id: pr.PromocaoID,
                     preco_promocional: pr.PrecoPromocional,
                     preco_anterior: pr.PrecoAnterior,
                     data_inicio: toString(pr.DataInicio),
                     data_fim: toString(pr.DataFim),
                     motivo: coalesce(pr.Motivo, ''),
                     ativa: pr.Ativa,
                     duracao_seg: duration.inSeconds(pr.DataInicio, coalesce(pr.DataFim, datetime())).seconds
                 } END) AS promos_raw
            RETURN l.LoteID AS lote_id,
                   l.NumeroLote AS numero_lote,
                   toString(l.DataFabricacao) AS data_fabricacao,
                   toString(l.DataValidade) AS data_validade,
                   toString(l.DataEntrada) AS data_entrada,
                   toString(l.DataEsgotamento) AS data_esgotamento,
                   coalesce(l.QuantidadeInicial, l.QuantidadeLote) AS quantidade_inicial,
                   l.QuantidadeLote AS quantidade,
                   coalesce(l.PrecoCompra, p.CustoUnitario, 0.0) AS preco_compra,
                   coalesce(l.PrecoVenda, p.PrecoUnitario, 0.0) AS preco_venda,
                   l.StatusLote AS status,
                   estado_grafo AS estado_grafo,
                   po_origem AS po_origem,
                   CASE WHEN l.DataEntrada IS NOT NULL
                        THEN duration.inSeconds(l.DataEntrada, coalesce(l.DataEsgotamento, datetime())).seconds
                        ELSE 0 END AS tempo_estoque_seg,
                   [x IN promos_raw WHERE x IS NOT NULL] AS promocoes
            ORDER BY l.DataValidade ASC, l.DataEntrada ASC, l.LoteID ASC
            """,
            {"codigo": codigo_barras},
        ) or []

        # Vendas agregadas por lote (query separada para evitar produto cartesiano com promocoes)
        vendas_rows = self.executar_query(
            """
            MATCH (:Produto {CodigoBarras: $codigo})-[:TEM_LOTE]->(l:Lote)
            MATCH (:Venda)-[vb:BAIXOU_DO_LOTE]->(l)
            RETURN l.LoteID AS lote_id,
                   sum(vb.Quantidade) AS qtd_vendida_rastreada,
                   sum(vb.Quantidade * vb.PrecoVendaPraticado) AS receita_realizada,
                   sum(CASE WHEN vb.EmPromocao THEN vb.Quantidade ELSE 0 END) AS qtd_vendida_promo
            """,
            {"codigo": codigo_barras},
        ) or []
        vendas_map = {v["lote_id"]: v for v in vendas_rows}

        for lt in rows:
            lt["data_fabricacao"] = _formatar_data_br(lt.get("data_fabricacao"))
            lt["data_validade"] = _formatar_data_br(lt.get("data_validade"))
            lt["data_entrada"] = _formatar_datahora(lt.get("data_entrada"))
            lt["data_esgotamento"] = _formatar_datahora(lt.get("data_esgotamento"))
            lt["preco_compra"] = round(float(lt.get("preco_compra") or 0.0), 2)
            lt["preco_venda"] = round(float(lt.get("preco_venda") or 0.0), 2)

            q_ini = int(lt.get("quantidade_inicial") or 0)
            q_rest = int(lt.get("quantidade") or 0)
            lt["vendido"] = max(0, q_ini - q_rest)

            est_seg = int(lt.get("tempo_estoque_seg") or 0)
            lt["tempo_estoque_horas"] = round(est_seg / 3600.0, 2)
            lt["tempo_estoque_texto"] = _formatar_duracao_segundos(est_seg)

            promo_seg_total = 0
            promo_ativa = None
            for pr in lt.get("promocoes") or []:
                pseg = int(pr.get("duracao_seg") or 0)
                promo_seg_total += pseg
                pr["data_inicio"] = _formatar_datahora(pr.get("data_inicio"))
                pr["data_fim"] = _formatar_datahora(pr.get("data_fim"))
                pr["duracao_texto"] = _formatar_duracao_segundos(pseg)
                if pr.get("ativa"):
                    promo_ativa = pr

            lt["em_promocao"] = promo_ativa is not None
            lt["promocao_ativa"] = promo_ativa
            lt["preco_efetivo"] = round(float(promo_ativa["preco_promocional"]), 2) if promo_ativa else lt["preco_venda"]
            lt["tempo_promocao_horas"] = round(promo_seg_total / 3600.0, 2)
            lt["tempo_promocao_texto"] = _formatar_duracao_segundos(promo_seg_total) if promo_seg_total > 0 else "Nunca entrou"

            v = vendas_map.get(lt["lote_id"])
            if v:
                qv = int(v["qtd_vendida_rastreada"] or 0)
                rec = round(float(v["receita_realizada"] or 0.0), 2)
                custo_v = round(qv * lt["preco_compra"], 2)
                lucro = round(rec - custo_v, 2)
                lt["qtd_vendida_rastreada"] = qv
                lt["qtd_vendida_promo"] = int(v["qtd_vendida_promo"] or 0)
                lt["receita_realizada"] = rec
                lt["custo_vendido"] = custo_v
                lt["lucro_realizado"] = lucro
                lt["margem_real_pct"] = round((lucro / rec) * 100.0, 1) if rec > 0 else 0.0
            else:
                lt["qtd_vendida_rastreada"] = 0
                lt["qtd_vendida_promo"] = 0
                lt["receita_realizada"] = 0.0
                lt["custo_vendido"] = 0.0
                lt["lucro_realizado"] = 0.0
                lt["margem_real_pct"] = None
        return rows

    def _baixar_lotes_fefo(self, venda_id, itens_resumo):
        """
        Baixa FEFO (First Expired, First Out):
          - Deduz a quantidade vendida dos lotes ativos/em promocao ordenados por DataValidade ASC
          - Grava (:Venda)-[:BAIXOU_DO_LOTE {Quantidade, PrecoVendaPraticado, EmPromocao}]->(:Lote)
          - Quando o lote zera: registra DataEsgotamento, encerra PromocaoLote aberta e move para (:LoteEsgotadO)
        """
        for it in itens_resumo:
            restante = int(it["quantidade"])
            if restante <= 0:
                continue
            lotes = self.executar_query(
                """
                MATCH (p:Produto {CodigoBarras: $cod})-[:TEM_LOTE]->(l:Lote)
                WHERE l.StatusLote IN ['Ativo', 'EmPromocao'] AND l.QuantidadeLote > 0
                OPTIONAL MATCH (l)-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true})
                RETURN l.LoteID AS lid,
                       l.QuantidadeLote AS qtd,
                       coalesce(l.PrecoVenda, p.PrecoUnitario) AS preco_venda,
                       pr.PrecoPromocional AS preco_promo,
                       (pr IS NOT NULL) AS em_promocao
                ORDER BY l.DataValidade ASC, l.DataEntrada ASC, l.LoteID ASC
                """,
                {"cod": it["codigo_barras"]},
            ) or []
            atualizacoes = []
            for lt in lotes:
                if restante <= 0:
                    break
                disp = int(lt["qtd"] or 0)
                abater = min(disp, restante)
                nova_qtd = disp - abater
                restante -= abater
                em_promo = bool(lt["em_promocao"])
                preco_prat = float(lt["preco_promo"]) if em_promo and lt["preco_promo"] is not None else float(lt["preco_venda"] or it["preco"])
                atualizacoes.append({
                    "lid": lt["lid"],
                    "abater": abater,
                    "nova_qtd": nova_qtd,
                    "esgotou": nova_qtd == 0,
                    "preco_prat": preco_prat,
                    "em_promo": em_promo,
                })
            if atualizacoes:
                self.executar_query(
                    """
                    MATCH (v:Venda {VendaID: $venda_id})
                    MATCH (le:LoteEsgotadO {Status: 'Esgotado'})
                    UNWIND $updates AS u
                    MATCH (l:Lote {LoteID: u.lid})
                    CALL apoc.lock.nodes([l])
                    SET l.QuantidadeLote = toInteger(u.nova_qtd),
                        l.StatusLote = CASE WHEN u.esgotou THEN 'Esgotado' ELSE l.StatusLote END,
                        l.DataEsgotamento = CASE WHEN u.esgotou THEN datetime() ELSE l.DataEsgotamento END
                    CREATE (v)-[:BAIXOU_DO_LOTE {
                        Quantidade: toInteger(u.abater),
                        PrecoVendaPraticado: toFloat(u.preco_prat),
                        EmPromocao: u.em_promo
                    }]->(l)
                    WITH v, le, u, l
                    OPTIONAL MATCH (l)-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true})
                    FOREACH (_ IN CASE WHEN u.esgotou AND pr IS NOT NULL THEN [1] ELSE [] END |
                        SET pr.DataFim = datetime(), pr.Ativa = false
                    )
                    WITH le, u, l
                    OPTIONAL MATCH (st_old)-[r_old:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(l)
                    WHERE u.esgotou
                    DELETE r_old
                    FOREACH (_ IN CASE WHEN u.esgotou THEN [1] ELSE [] END |
                        CREATE (le)-[:IS_LOTE_ESGOTADO {Desde: datetime()}]->(l)
                    )
                    """,
                    {"venda_id": venda_id, "updates": atualizacoes},
                )

    def buscar_produto_pdv(self, codigo_barras):
        """Retorna o produto para o PDV aplicando automaticamente o preco promocional do lote FEFO ativo (se houver)."""
        query = """
        MATCH (p:Produto {CodigoBarras: $codigo_barras})-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        OPTIONAL MATCH (p)-[:PERTENCE_AO_SETOR]->(s:Setor)
        OPTIONAL MATCH (p)-[:TEM_LOTE]->(l:Lote)
        WHERE l.StatusLote IN ['Ativo', 'EmPromocao'] AND l.QuantidadeLote > 0
        WITH p, ne, s, l
        ORDER BY l.DataValidade ASC, l.DataEntrada ASC, l.LoteID ASC
        WITH p, ne, s, head(collect(l)) AS lote_fefo
        OPTIONAL MATCH (lote_fefo)-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true})
        RETURN p.CodigoBarras AS codigo_barras,
               p.NomeProduto AS nome,
               coalesce(p.PesoVolume, '') AS peso_volume,
               coalesce(s.NomeSetor, '') AS setor,
               coalesce(p.CaminhoImagem, '') AS caminho_imagem,
               toFloat(coalesce(pr.PrecoPromocional, lote_fefo.PrecoVenda, p.PrecoUnitario)) AS preco,
               toFloat(coalesce(lote_fefo.PrecoVenda, p.PrecoUnitario)) AS preco_original,
               (pr IS NOT NULL) AS em_promocao,
               coalesce(pr.Motivo, '') AS motivo_promocao,
               coalesce(lote_fefo.NumeroLote, '') AS lote_fefo,
               toString(lote_fefo.DataValidade) AS validade_fefo,
               ne.Quantidade AS estoque
        """
        resultado = self.executar_query(query, {"codigo_barras": codigo_barras})
        if not resultado:
            return None
        row = resultado[0]
        row["validade_fefo"] = _formatar_data_br(row.get("validade_fefo"))
        return row

    def pesquisar_produtos_pdv(self, termo=""):
        """Busca rapida de produtos para o modal F2 do PDV (traz preco FEFO/promocao, foto e estoque)."""
        query = """
        MATCH (s:Setor)-[:CONTEM_PRODUTO]->(p:Produto)
        MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        WHERE NOT (:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO]->(p)
          AND (
              $busca = ''
              OR toLower(p.NomeProduto) CONTAINS toLower($busca)
              OR p.CodigoBarras CONTAINS $busca
              OR toLower(s.NomeSetor) CONTAINS toLower($busca)
          )
        OPTIONAL MATCH (p)-[:TEM_LOTE]->(l:Lote)
        WHERE l.StatusLote IN ['Ativo', 'EmPromocao'] AND l.QuantidadeLote > 0
        WITH p, s, ne, l
        ORDER BY l.DataValidade ASC, l.DataEntrada ASC, l.LoteID ASC
        WITH p, s, ne, head(collect(l)) AS lote_fefo
        OPTIONAL MATCH (lote_fefo)-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true})
        RETURN p.CodigoBarras AS codigo_barras,
               p.NomeProduto AS nome,
               coalesce(p.PesoVolume, '') AS peso_volume,
               s.NomeSetor AS setor,
               coalesce(p.CaminhoImagem, '') AS caminho_imagem,
               toFloat(coalesce(pr.PrecoPromocional, lote_fefo.PrecoVenda, p.PrecoUnitario)) AS preco,
               toFloat(coalesce(lote_fefo.PrecoVenda, p.PrecoUnitario)) AS preco_original,
               (pr IS NOT NULL) AS em_promocao,
               coalesce(lote_fefo.NumeroLote, '') AS lote_fefo,
               toString(lote_fefo.DataValidade) AS validade_fefo,
               ne.Quantidade AS estoque
        ORDER BY (CASE WHEN pr IS NOT NULL THEN 0 ELSE 1 END), (CASE WHEN coalesce(p.CaminhoImagem, '') <> '' THEN 0 ELSE 1 END), p.NomeProduto ASC
        LIMIT 30
        """
        rows = self.executar_query(query, {"busca": (termo or "").strip()}) or []
        for r in rows:
            r["validade_fefo"] = _formatar_data_br(r.get("validade_fefo"))
        return rows

    def listar_opcoes_pdv(self):
        """Retorna caixas ativos (:CaixaAtivO) e clientes (:Cliente) para o PDV."""
        caixas = self.executar_query("""
            MATCH (:CaixaAtivO)-[:IS_CAIXA_ATIVO]->(cx:Caixa)
            RETURN cx.CaixaID AS id, cx.NomeCaixa AS nome, coalesce(cx.TipoCaixa, 'Convencional') AS tipo
            ORDER BY cx.NomeCaixa ASC
        """) or []
        clientes = self.executar_query("""
            MATCH (:ClienteS)-[:TEM_CLIENTE]->(cli:Cliente)
            RETURN cli.ClienteID AS id,
                   cli.NomeCliente AS nome,
                   coalesce(cli.Documento, '') AS documento,
                   coalesce(cli.NivelFidelidade, 'Padrao') AS fidelidade
            ORDER BY (CASE WHEN cli.ClienteID = 'CLI-000' THEN 0 ELSE 1 END), cli.NomeCliente ASC
        """) or []
        return {"caixas": caixas, "clientes": clientes}

    def registrar_venda(self, matricula_operador, forma_pagamento, total, lista_itens, num_caixa="Caixa 01", cliente_id="CLI-000"):
        """
        Grava a Venda normalizada (Caixa, FormaPagamento, Cliente, Operador, VendaConcluidA),
        baixa o isotopo NivelEstoque com trava APOC, faz baixa FEFO nos lotes e move automaticamente o estado do Produto.
        """
        id_cupom = f"CP{str(uuid.uuid4())[:6].upper()}"
        venda_id = f"VND-{str(uuid.uuid4())[:8].upper()}"
        forma_norm = _normalizar_forma_pagamento(forma_pagamento)
        cli_id = (cliente_id or "CLI-000").strip() or "CLI-000"

        resumo = {}
        for item in lista_itens:
            cod = item["codigo_barras"]
            qtd_it = int(item.get("quantidade") or 1)
            if cod in resumo:
                resumo[cod]["quantidade"] += qtd_it
            else:
                resumo[cod] = {"codigo_barras": cod, "preco": float(item["preco"]), "quantidade": qtd_it}

        itens_cypher = []
        for seq, it in enumerate(resumo.values(), 1):
            it["seq"] = seq
            it["subtotal"] = round(it["quantidade"] * it["preco"], 2)
            itens_cypher.append(it)

        query = f"""
        MATCH (f:Funcionario {{Matricula: $matricula}})
        MATCH (vndc:VendaConcluidA {{Status: 'Concluida'}})
        OPTIONAL MATCH (cli_sel:Cliente {{ClienteID: $cliente_id}})
        MATCH (cli_def:Cliente {{ClienteID: 'CLI-000'}})
        WITH f, vndc, coalesce(cli_sel, cli_def) AS cli
        MATCH (pg:FormaPagamento {{NomeFormaPagamento: $forma_pagamento}})
        MATCH (cxa:CaixaAtivO {{Status: 'Ativo'}})

        MERGE (cx:Caixa {{NomeCaixa: $caixa}})
        ON CREATE SET cx.CaixaID = 'CX-' + $cupom, cx.TipoCaixa = 'Convencional', cx.Localizacao = 'Frente de Loja'
        WITH f, vndc, cli, pg, cx, cxa
        OPTIONAL MATCH (cxa)-[rcx:IS_CAIXA_ATIVO]->(cx)
        FOREACH (_ IN CASE WHEN rcx IS NULL THEN [1] ELSE [] END |
            CREATE (cxa)-[:IS_CAIXA_ATIVO]->(cx)
        )

        CREATE (v:Venda {{
            VendaID: $venda_id,
            Cupom: $cupom,
            DataHora: datetime(),
            Total: toFloat($total)
        }})
        CREATE (v)-[:REALIZADA_POR {{DataHora: datetime()}}]->(f)
        CREATE (v)-[:NO_CAIXA]->(cx)
        CREATE (v)-[:PAGO_COM {{Valor: toFloat($total)}}]->(pg)
        CREATE (v)-[:VENDA_PARA_CLIENTE]->(cli)
        CREATE (vndc)-[:IS_VENDA_CONCLUIDA {{DataHora: datetime()}}]->(v)

        WITH v, $itens AS lista_itens
        UNWIND lista_itens AS item
        MATCH (p:Produto {{CodigoBarras: item.codigo_barras}})
        MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
        CALL apoc.lock.nodes([ne])
        CREATE (v)-[:CONTEM_ITEM {{
            ItemSeq: toInteger(item.seq),
            Quantidade: toInteger(item.quantidade),
            PrecoUnitario: toFloat(item.preco),
            Desconto: 0.0,
            Subtotal: toFloat(item.subtotal)
        }}]->(p)
        SET ne.Quantidade = ne.Quantidade - toInteger(item.quantidade),
            ne.UltimaAtualizacao = datetime()
        WITH v, p, ne, nr
        WHERE NOT (:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO]->(p)
        OPTIONAL MATCH (st_old)-[r_old:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO]->(p)
        DELETE r_old
        WITH v, p, ne, nr
        MATCH (pdisp:ProdutoDisponiveL {{Status: 'Disponivel'}}),
              (pbaix:ProdutoEstoqueBaixO {{Status: 'EstoqueBaixo'}}),
              (pesg:ProdutoEsgotadO {{Status: 'Esgotado'}})
        FOREACH (_ IN CASE WHEN ne.Quantidade <= 0 THEN [1] ELSE [] END |
            CREATE (pesg)-[:IS_PRODUTO_ESGOTADO {{Desde: datetime()}}]->(p)
        )
        FOREACH (_ IN CASE WHEN ne.Quantidade > 0 AND ne.Quantidade <= nr.EstoqueMinimo THEN [1] ELSE [] END |
            CREATE (pbaix)-[:IS_PRODUTO_ESTOQUE_BAIXO {{Desde: datetime()}}]->(p)
        )
        FOREACH (_ IN CASE WHEN ne.Quantidade > nr.EstoqueMinimo THEN [1] ELSE [] END |
            CREATE (pdisp)-[:IS_PRODUTO_DISPONIVEL {{Desde: datetime()}}]->(p)
        )
        RETURN DISTINCT v.Cupom AS cupom
        """
        resultado = self.executar_query(query, {
            "matricula": matricula_operador,
            "venda_id": venda_id,
            "cupom": id_cupom,
            "total": total,
            "forma_pagamento": forma_norm,
            "caixa": num_caixa,
            "cliente_id": cli_id,
            "itens": itens_cypher,
        })
        if resultado:
            self._baixar_lotes_fefo(venda_id, itens_cypher)
            return resultado[0]["cupom"]
        return None

    def listar_produtos_compras(self, termo_busca="", filtro_estado="Todos"):
        mapa_estado = {
            "disponivel": "ProdutoDisponiveL",
            "estoquebaixo": "ProdutoEstoqueBaixO",
            "esgotado": "ProdutoEsgotadO",
            "descontinuado": "ProdutoDescontinuadO",
            "alerta": "ALERTA",
            "produtodisponivel": "ProdutoDisponiveL",
            "produtoestoquebaixo": "ProdutoEstoqueBaixO",
            "produtoesgotado": "ProdutoEsgotadO",
            "produtodescontinuado": "ProdutoDescontinuadO",
        }
        est_norm = "Todos" if (not filtro_estado or filtro_estado == "Todos") else mapa_estado.get(_sem_acento(filtro_estado).lower(), filtro_estado)
        query = """
        MATCH (s:Setor)-[:CONTEM_PRODUTO]->(p:Produto)
        MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
        OPTIONAL MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
        OPTIONAL MATCH (p)-[:TEM_FORNECEDOR_PRINCIPAL]->(forn:Fornecedor)
        OPTIONAL MATCH (st)-[r]->(p)
        WHERE st:ProdutoDisponiveL OR st:ProdutoEstoqueBaixO OR st:ProdutoEsgotadO OR st:ProdutoDescontinuadO
        WITH s, p, ne, nr, np, forn, coalesce(head(labels(st)), 'ProdutoDisponiveL') AS estado
        WHERE (toLower(p.NomeProduto) CONTAINS toLower($busca) OR p.CodigoBarras CONTAINS $busca OR toLower(coalesce(forn.NomeFantasia, '')) CONTAINS toLower($busca))
          AND (
              $estado = 'Todos'
              OR ($estado = 'ALERTA' AND estado IN ['ProdutoEstoqueBaixO', 'ProdutoEsgotadO'])
              OR estado = $estado
          )
        WITH s, p, ne, nr, np, forn, estado,
             coalesce(np.QuantidadeEmPedido, 0) AS em_pedido
        RETURN p.ProdutoID AS produto_id,
               p.CodigoBarras AS codigo,
               p.NomeProduto AS nome,
               s.NomeSetor AS setor,
               coalesce(forn.FornecedorID, '') AS fornecedor_id,
               coalesce(forn.NomeFantasia, '') AS fornecedor_nome,
               coalesce(p.CustoUnitario, p.PrecoUnitario * 0.65) AS custo_unitario,
               ne.Quantidade AS estoque,
               nr.EstoqueMinimo AS estoque_minimo,
               em_pedido AS em_pedido,
               estado AS estado_grafo,
               CASE
                   WHEN (ne.Quantidade + em_pedido) <= nr.EstoqueMinimo AND estado <> 'ProdutoDescontinuadO'
                   THEN CASE WHEN (nr.EstoqueMinimo * 2 - ne.Quantidade - em_pedido) > 10
                             THEN (nr.EstoqueMinimo * 2 - ne.Quantidade - em_pedido)
                             ELSE 10 END
                   ELSE 0
               END AS qtd_sugerida
        ORDER BY estoque ASC
        """
        resultado = self.executar_query(query, {"busca": termo_busca or "", "estado": est_norm})
        return resultado if resultado else []

    def obter_faixas_aprovacao(self):
        """Le as faixas de aprovacao L1/L2/L3 diretamente dos nos (:Cargo) no grafo (Regras como Dados)."""
        rows = self.executar_query(
            """
            MATCH (:CargoS)-[:TEM_CARGO]->(c:Cargo)
            WHERE c.NivelAprovacao IN ['L1', 'L2', 'L3'] AND c.LimiteAprovacao IS NOT NULL
            RETURN c.NivelAprovacao AS nivel,
                   min(c.BaseAprovacao) AS base,
                   max(c.LimiteAprovacao) AS limite
            ORDER BY nivel
            """
        ) or []
        return {r["nivel"]: {"base": float(r["base"] or 0.0), "limite": float(r["limite"] or 0.0)} for r in rows}

    def recomendar_reposicao_por_fornecedor(self):
        """
        Agrupa todos os produtos abaixo do minimo (estoque + em_pedido <= estoque_minimo)
        em 1 recomendacao de PO consolidada por Fornecedor (padrao Markt-Plus).
        """
        faixas = self.obter_faixas_aprovacao()
        l1_lim = faixas.get("L1", {}).get("limite", 5000.0)
        l2_lim = faixas.get("L2", {}).get("limite", 12500.0)

        rows = self.executar_query(
            """
            MATCH (forn:Fornecedor)-[:FORNECE_PRODUTO]->(p:Produto)
            MATCH (:FornecedorAtivO)-[:IS_FORNECEDOR_ATIVO]->(forn)
            MATCH (p)-[:PERTENCE_AO_SETOR]->(s:Setor)
            MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
            MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
            OPTIONAL MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
            OPTIONAL MATCH (st)-[]->(p)
            WHERE st:ProdutoDisponiveL OR st:ProdutoEstoqueBaixO OR st:ProdutoEsgotadO OR st:ProdutoDescontinuadO
            WITH forn, p, s, ne, nr, coalesce(np.QuantidadeEmPedido, 0) AS em_pedido,
                 coalesce(head(labels(st)), 'ProdutoDisponiveL') AS estado
            WHERE estado <> 'ProdutoDescontinuadO'
              AND (ne.Quantidade + em_pedido) <= nr.EstoqueMinimo
            WITH forn, p, s, ne, nr, em_pedido, estado,
                 CASE WHEN (nr.EstoqueMinimo * 2 - ne.Quantidade - em_pedido) > 10
                      THEN (nr.EstoqueMinimo * 2 - ne.Quantidade - em_pedido)
                      ELSE 10 END AS qtd_rec,
                 coalesce(p.CustoUnitario, p.PrecoUnitario * 0.65) AS custo
            ORDER BY forn.NomeFantasia, ne.Quantidade ASC
            RETURN forn.FornecedorID AS fornecedor_id,
                   forn.NomeFantasia AS fornecedor_nome,
                   coalesce(forn.PrazoEntregaDias, 3) AS prazo_entrega,
                   p.ProdutoID AS produto_id,
                   p.CodigoBarras AS codigo_barras,
                   p.NomeProduto AS nome,
                   s.NomeSetor AS setor,
                   ne.Quantidade AS estoque,
                   em_pedido AS em_pedido,
                   nr.EstoqueMinimo AS estoque_minimo,
                   qtd_rec AS qtd_recomendada,
                   custo AS custo_unitario,
                   estado AS estado_grafo
            """
        ) or []

        agrupado = {}
        for r in rows:
            fid = r["fornecedor_id"]
            if fid not in agrupado:
                agrupado[fid] = {
                    "fornecedor_id": fid,
                    "fornecedor_nome": r["fornecedor_nome"],
                    "prazo_entrega": r["prazo_entrega"],
                    "tem_esgotado": False,
                    "valor_estimado": 0.0,
                    "itens": [],
                }
            sub = round(int(r["qtd_recomendada"]) * float(r["custo_unitario"]), 2)
            agrupado[fid]["valor_estimado"] = round(agrupado[fid]["valor_estimado"] + sub, 2)
            if r["estado_grafo"] == "ProdutoEsgotadO":
                agrupado[fid]["tem_esgotado"] = True
            agrupado[fid]["itens"].append({
                "produto_id": r["produto_id"],
                "codigo_barras": r["codigo_barras"],
                "nome": r["nome"],
                "setor": r["setor"],
                "estoque": r["estoque"],
                "em_pedido": r["em_pedido"],
                "estoque_minimo": r["estoque_minimo"],
                "qtd_recomendada": r["qtd_recomendada"],
                "custo_unitario": round(float(r["custo_unitario"]), 2),
                "subtotal": sub,
                "estado_grafo": r["estado_grafo"],
            })

        cards = list(agrupado.values())
        for c in cards:
            v = c["valor_estimado"]
            if c["tem_esgotado"] or v > l2_lim:
                c["nivel_necessario"] = "L3"
            elif v > l1_lim:
                c["nivel_necessario"] = "L2"
            else:
                c["nivel_necessario"] = "L1"
        return cards

    def listar_pedidos_compra(self, filtro_estado="Todos", busca=""):
        faixas = self.obter_faixas_aprovacao()
        l1_lim = faixas.get("L1", {}).get("limite", 5000.0)
        l2_lim = faixas.get("L2", {}).get("limite", 12500.0)

        query = """
        MATCH (st)-[]->(po:PedidoCompra)
        WHERE st:NewPoS OR st:PriorityPoS OR st:ApprovedPoS OR st:SubmittedPoS OR st:RejectedPoS OR st:CancelledPoS OR st:ClosedPoS
        WITH po, head(labels(st)) AS estado
        OPTIONAL MATCH (po)-[:PO_PARA_FORNECEDOR]->(forn:Fornecedor)
        WITH po, estado, forn
        WHERE ($estado = 'Todos' OR estado = $estado)
          AND (
              $busca = ''
              OR toLower(po.PONumber) CONTAINS toLower($busca)
              OR toLower(coalesce(forn.NomeFantasia, '')) CONTAINS toLower($busca)
              OR toLower(coalesce(po.Justificativa, '')) CONTAINS toLower($busca)
          )
        OPTIONAL MATCH (po)-[:PO_TRANSPORTADORA]->(trp:Transportadora)
        OPTIONAL MATCH (po)-[:PO_CRIADO_POR]->(:Funcionario)-[:TEM_PESSOA]->(criador:Pessoa)
        OPTIONAL MATCH (po)-[:HAS_PREVIOUS_PO]->(prev_po:PedidoCompra)
        OPTIONAL MATCH (next_po:PedidoCompra)-[:HAS_PREVIOUS_PO]->(po)
        WITH po, estado, forn, trp, criador, prev_po, next_po

        OPTIONAL MATCH (po)-[r_l1a:HAS_L1_PO_APPROVAL]->(:Funcionario)-[:TEM_PESSOA]->(p_l1a:Pessoa)
        OPTIONAL MATCH (po)-[r_l2a:HAS_L2_PO_APPROVAL]->(:Funcionario)-[:TEM_PESSOA]->(p_l2a:Pessoa)
        OPTIONAL MATCH (po)-[r_l3a:HAS_L3_PO_APPROVAL]->(:Funcionario)-[:TEM_PESSOA]->(p_l3a:Pessoa)
        OPTIONAL MATCH (po)-[r_pa:PO_APROVADO_POR]->(:Funcionario)-[:TEM_PESSOA]->(p_pa:Pessoa)
        OPTIONAL MATCH (po)-[r_rej:HAS_L1_PO_REJECTION|HAS_L2_PO_REJECTION|HAS_L3_PO_REJECTION|PO_REJEITADO_POR]->(:Funcionario)-[:TEM_PESSOA]->(p_rej:Pessoa)
        OPTIONAL MATCH (po)-[r_buy:HAS_BUYER_PO_APPROVAL]->(:Funcionario)-[:TEM_PESSOA]->(p_buy:Pessoa)
        OPTIONAL MATCH (po)-[r_wh:HAS_WAREHOUSE_DELIVERY]->(:Funcionario)-[:TEM_PESSOA]->(p_wh:Pessoa)
        OPTIONAL MATCH (po)-[r_fin:HAS_FINANCE_PAYMENT]->(:Funcionario)-[:TEM_PESSOA]->(p_fin:Pessoa)
        WITH po, estado, forn, trp, criador, prev_po, next_po,
             p_l1a, p_l2a, p_l3a, p_pa, r_pa,
             head(collect(CASE WHEN p_rej IS NOT NULL THEN {
                 nome: p_rej.NomeCompleto,
                 tipo: type(r_rej),
                 nivel: coalesce(r_rej.Nivel, ''),
                 motivo: coalesce(r_rej.Comentario, r_rej.Motivo, '')
             } END)) AS rejeicao,
             p_buy, p_wh, p_fin

        OPTIONAL MATCH (po)-[it:TEM_ITEM_PO]->(p:Produto)
        WITH po, estado, forn, trp, criador, prev_po, next_po,
             p_l1a, p_l2a, p_l3a, p_pa, r_pa, rejeicao, p_buy, p_wh, p_fin, it, p
        ORDER BY it.ItemSeq
        WITH po, estado, forn, trp, criador, prev_po, next_po,
             p_l1a, p_l2a, p_l3a, p_pa, r_pa, rejeicao, p_buy, p_wh, p_fin,
             collect(CASE WHEN p IS NOT NULL THEN {
                 produto_id: p.ProdutoID,
                 codigo_barras: p.CodigoBarras,
                 nome: p.NomeProduto,
                 quantidade: it.QuantidadePedida,
                 recomendada: coalesce(it.QuantidadeRecomendada, it.QuantidadePedida),
                 custo_unitario: it.CustoUnitario,
                 subtotal: it.Subtotal
             } END) AS itens_raw

        RETURN po.PONumber AS po_number,
               toString(po.DataCriacao) AS data_criacao,
               coalesce(forn.FornecedorID, '') AS fornecedor_id,
               coalesce(forn.NomeFantasia, '--') AS fornecedor_nome,
               coalesce(trp.NomeFantasia, '--') AS transportadora,
               coalesce(criador.NomeCompleto, '--') AS criado_por,
               po.ValorTotal AS valor_total,
               po.Origem AS origem,
               coalesce(po.Justificativa, '') AS justificativa,
               estado AS estado_grafo,
               coalesce(prev_po.PONumber, '') AS po_anterior,
               coalesce(next_po.PONumber, '') AS resubmetido_em,
               coalesce(p_l1a.NomeCompleto, '') AS l1_aprovador,
               coalesce(p_l2a.NomeCompleto, '') AS l2_aprovador,
               coalesce(p_l3a.NomeCompleto, '') AS l3_aprovador,
               coalesce(p_pa.NomeCompleto, '') AS legado_aprovador,
               coalesce(r_pa.Nivel, '') AS legado_nivel,
               rejeicao AS rejeicao,
               coalesce(p_buy.NomeCompleto, '') AS comprador_nome,
               coalesce(p_wh.NomeCompleto, '') AS recebimento_nome,
               coalesce(p_fin.NomeCompleto, '') AS financeiro_nome,
               [x IN itens_raw WHERE x IS NOT NULL] AS itens
        ORDER BY po.DataCriacao DESC, po.PONumber DESC
        """
        rows = self.executar_query(query, {"estado": filtro_estado or "Todos", "busca": (busca or "").strip()}) or []
        for r in rows:
            r["data_criacao"] = _formatar_datahora(r.get("data_criacao"))
            val = float(r.get("valor_total") or 0.0)
            est = r["estado_grafo"]

            if est == "PriorityPoS" or val > l2_lim:
                r["nivel_necessario"] = "L3"
            elif val > l1_lim:
                r["nivel_necessario"] = "L2"
            else:
                r["nivel_necessario"] = "L1"

            # Proxima etapa exata da cascata Markt-Plus
            tem_l1 = bool(r["l1_aprovador"])
            tem_l2 = bool(r["l2_aprovador"])
            tem_wh = bool(r["recebimento_nome"])
            r["tem_l1"] = tem_l1
            r["tem_l2"] = tem_l2
            r["entregue_estoque"] = tem_wh

            if est == "PriorityPoS":
                r["proximo_nivel"] = "L3"
                r["proxima_etapa"] = "Aguardando L3 (Prioritário direto)"
            elif est == "NewPoS":
                if not tem_l1:
                    r["proximo_nivel"] = "L1"
                    r["proxima_etapa"] = "Aguardando visto L1" + (f" (escalará até {r['nivel_necessario']})" if r["nivel_necessario"] != "L1" else "")
                elif val > l1_lim and not tem_l2:
                    r["proximo_nivel"] = "L2"
                    r["proxima_etapa"] = "L1 ✓ · Aguardando visto L2" + (" (escalará para L3)" if val > l2_lim else "")
                else:
                    r["proximo_nivel"] = "L3"
                    r["proxima_etapa"] = "L1 ✓ L2 ✓ · Aguardando aprovação final L3"
            elif est == "ApprovedPoS":
                r["proximo_nivel"] = "COMPRADOR"
                r["proxima_etapa"] = "Aprovado · Aguardando Comprador submeter"
            elif est == "SubmittedPoS":
                if not tem_wh:
                    r["proximo_nivel"] = "RECEBIMENTO"
                    r["proxima_etapa"] = "Submetido · Aguardando Recebimento físico"
                else:
                    r["proximo_nivel"] = "FINANCEIRO"
                    r["proxima_etapa"] = "Entregue no estoque · Aguardando Financeiro pagar"
            elif est == "RejectedPoS":
                r["proximo_nivel"] = "ASSISTENTE"
                r["proxima_etapa"] = f"Já resubmetido em {r['resubmetido_em']}" if r["resubmetido_em"] else "Rejeitado · Resubmeter ou Cancelar"
            elif est == "CancelledPoS":
                r["proximo_nivel"] = ""
                r["proxima_etapa"] = "Cancelado (Never Delete)"
            else:
                r["proximo_nivel"] = ""
                r["proxima_etapa"] = "Fechado (Recebido & Pago)"

            # Alertas de desvio (>3x ou <1/3 da quantidade recomendada)
            desvios = []
            for it in r["itens"]:
                q = int(it["quantidade"] or 0)
                rec = int(it["recomendada"] or 0)
                if rec > 0 and (q > rec * 3 or q < rec / 3):
                    desvios.append(f"{it['nome']}: {q} vs rec {rec}")
            r["alertas_desvio"] = desvios
        return rows

    def criar_pedido_compra(self, fornecedor_id, matricula_criador, justificativa, itens, prioritario=False):
        """Cria 1 PedidoCompra consolidado para um Fornecedor (multi-itens) em NewPoS ou PriorityPoS."""
        if not justificativa or not justificativa.strip():
            return {"erro": "Justificativa obrigatória para criar um Pedido de Compra."}
        if not itens:
            return {"erro": "Informe ao menos um produto para o Pedido de Compra."}

        seq_res = self.executar_query("MATCH (po:PedidoCompra) RETURN count(po) AS c")
        next_num = (seq_res[0]["c"] if seq_res else 0) + 1
        po_number = f"PO-{next_num:04d}-{str(uuid.uuid4())[:3].upper()}"
        just_final = justificativa.strip()
        if prioritario and not just_final.upper().startswith("PRIORITY:"):
            just_final = f"PRIORITY: {just_final}"

        itens_norm = []
        valor_total = 0.0
        alertas = []
        for seq, it in enumerate(itens, 1):
            qtd = int(it["quantidade"])
            if qtd <= 0:
                continue
            rec = int(it.get("recomendada") or qtd)
            custo = float(it.get("custo_unitario", 0.0))
            sub = round(qtd * custo, 2)
            valor_total = round(valor_total + sub, 2)
            if rec > 0 and (qtd > rec * 3 or qtd < rec / 3):
                alertas.append(f"EAN {it['codigo_barras']}: pedido {qtd} vs recomendado {rec}")
            itens_norm.append({
                "seq": seq,
                "codigo_barras": it["codigo_barras"],
                "qtd": qtd,
                "rec": rec,
                "custo": custo,
                "subtotal": sub,
            })
        if not itens_norm:
            return {"erro": "Todas as quantidades informadas eram zero."}

        query = """
        MATCH (forn:Fornecedor {FornecedorID: $fornecedor_id})
        MATCH (criador:Funcionario {Matricula: $matricula})
        MATCH (npo:NewPoS {Name: 'NewPoS'}), (ppo:PriorityPoS {Name: 'PriorityPoS'})
        OPTIONAL MATCH (trp:Transportadora {TransportadoraID: 'TRP-01'})
        CREATE (po:PedidoCompra {
            PONumber: $po_number,
            DataCriacao: datetime(),
            ValorTotal: toFloat($valor_total),
            Origem: 'ui',
            Justificativa: $justificativa
        })
        CREATE (po)-[:PO_CRIADO_POR {DataHora: datetime(), Origem: 'ui', Justificativa: $justificativa}]->(criador)
        CREATE (po)-[:PO_PARA_FORNECEDOR]->(forn)
        FOREACH (_ IN CASE WHEN trp IS NOT NULL THEN [1] ELSE [] END |
            CREATE (po)-[:PO_TRANSPORTADORA]->(trp)
        )
        FOREACH (_ IN CASE WHEN $prioritario THEN [1] ELSE [] END |
            CREATE (ppo)-[:IS_PRIORITY_PO_STATE {DataHora: datetime()}]->(po)
        )
        FOREACH (_ IN CASE WHEN NOT $prioritario THEN [1] ELSE [] END |
            CREATE (npo)-[:IS_NEW_PO_STATE {DataHora: datetime()}]->(po)
        )
        WITH po, $itens AS lista
        UNWIND lista AS it
        MATCH (p:Produto {CodigoBarras: it.codigo_barras})
        CREATE (po)-[:TEM_ITEM_PO {
            ItemSeq: toInteger(it.seq),
            QuantidadePedida: toInteger(it.qtd),
            QuantidadeRecomendada: toInteger(it.rec),
            CustoUnitario: toFloat(it.custo),
            Desconto: 0.0,
            Subtotal: toFloat(it.subtotal)
        }]->(p)
        RETURN DISTINCT po.PONumber AS po_number
        """
        res = self.executar_query(query, {
            "fornecedor_id": fornecedor_id,
            "matricula": matricula_criador,
            "po_number": po_number,
            "valor_total": valor_total,
            "justificativa": just_final,
            "prioritario": bool(prioritario),
            "itens": itens_norm,
        })
        if not res:
            return {"erro": "Não foi possível gravar o PO (verifique fornecedor, matrícula e produtos)."}
        return {
            "po_number": res[0]["po_number"],
            "valor_total": valor_total,
            "estado": "PriorityPoS" if prioritario else "NewPoS",
            "alertas_desvio": alertas,
        }

    def resubmeter_pedido_compra(self, po_rejeitado, matricula_criador, justificativa, itens):
        """
        Never Delete Nodes: cria um novo PedidoCompra em NewPoS ligado ao PO rejeitado
        via [:HAS_PREVIOUS_PO {DataHora, Origem, Justificativa}].
        """
        if not justificativa or not justificativa.strip():
            return {"erro": "Justificativa obrigatória explicando o ajuste feito na resubmissão."}
        check = self.executar_query(
            """
            MATCH (:RejectedPoS)-[:IS_REJECTED_PO_STATE]->(old:PedidoCompra {PONumber: $po})
            MATCH (old)-[:PO_PARA_FORNECEDOR]->(forn:Fornecedor)
            OPTIONAL MATCH (novo:PedidoCompra)-[:HAS_PREVIOUS_PO]->(old)
            RETURN forn.FornecedorID AS fornecedor_id, coalesce(novo.PONumber, '') AS ja_resubmetido
            """,
            {"po": po_rejeitado},
        )
        if not check:
            return {"erro": f"{po_rejeitado} não está em RejectedPoS."}
        if check[0]["ja_resubmetido"]:
            return {"erro": f"{po_rejeitado} já foi resubmetido anteriormente em {check[0]['ja_resubmetido']}."}

        criado = self.criar_pedido_compra(
            check[0]["fornecedor_id"],
            matricula_criador,
            justificativa.strip(),
            itens,
            prioritario=False,
        )
        if "erro" in criado:
            return criado

        self.executar_query(
            """
            MATCH (novo:PedidoCompra {PONumber: $novo_po}), (ant:PedidoCompra {PONumber: $ant_po})
            CREATE (novo)-[:HAS_PREVIOUS_PO {DataHora: datetime(), Origem: 'ui', Justificativa: $just}]->(ant)
            """,
            {"novo_po": criado["po_number"], "ant_po": po_rejeitado, "just": justificativa.strip()},
        )
        criado["po_anterior"] = po_rejeitado
        return criado

    def decidir_pedido_compra(self, po_number, acao, matricula_usuario, motivo="", lotes=None):
        """
        Ciclo governado completo Markt-Plus:
          - aprovar  : cascata real L1 -> L2 -> L3 (passthrough em NewPoS) e L3 direto em PriorityPoS
          - rejeitar : rejeicao no nivel atual (HAS_L1/L2/L3_PO_REJECTION -> RejectedPoS)
          - submeter : Comprador/Gerente submete ApprovedPoS -> SubmittedPoS (HAS_BUYER_PO_APPROVAL + NivelPedido)
          - receber  : Recebimento/Estoque registra entrega fisica (HAS_WAREHOUSE_DELIVERY + NivelEstoque + Lote)
          - pagar    : Financeiro paga PO ja entregue (HAS_FINANCE_PAYMENT -> ClosedPoS)
          - cancelar : move para CancelledPoS (Never Delete)
        """
        acao = (acao or "").strip().lower()
        faixas = self.obter_faixas_aprovacao()
        l1_lim = faixas.get("L1", {}).get("limite", 5000.0)
        l2_lim = faixas.get("L2", {}).get("limite", 12500.0)
        l3_lim = faixas.get("L3", {}).get("limite", 500000.0)

        info = self.executar_query(
            """
            MATCH (st)-[]->(po:PedidoCompra {PONumber: $po})
            WHERE st:NewPoS OR st:PriorityPoS OR st:ApprovedPoS OR st:SubmittedPoS OR st:RejectedPoS OR st:CancelledPoS OR st:ClosedPoS
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario {Matricula: $mat})
            OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            RETURN head(labels(st)) AS estado,
                   po.ValorTotal AS valor,
                   coalesce(c.NivelAprovacao, 'Nenhum') AS nivel_cargo,
                   coalesce(c.LimiteAprovacao, 0.0) AS limite_cargo,
                   coalesce(c.NomeCargo, '') AS nome_cargo,
                   EXISTS { (po)-[:HAS_L1_PO_APPROVAL]->(:Funcionario) } AS tem_l1,
                   EXISTS { (po)-[:HAS_L2_PO_APPROVAL]->(:Funcionario) } AS tem_l2,
                   EXISTS { (po)-[:HAS_WAREHOUSE_DELIVERY]->(:Funcionario) } AS tem_entrega
            """,
            {"po": po_number, "mat": matricula_usuario},
        )
        if not info:
            return {"erro": "PO ou funcionário ativo não localizado."}
        row = info[0]
        estado = row["estado"]
        valor = float(row["valor"] or 0.0)
        nivel_cargo = row["nivel_cargo"]
        nome_cargo = row["nome_cargo"]
        tem_l1 = bool(row["tem_l1"])
        tem_l2 = bool(row["tem_l2"])
        tem_entrega = bool(row["tem_entrega"])

        if acao == "aprovar":
            if estado not in ("NewPoS", "PriorityPoS"):
                return {"erro": f"PO em estado {estado} não pode ser aprovado."}
            if estado == "PriorityPoS":
                if nivel_cargo != "L3":
                    return {"erro": "PO Prioritário (PriorityPoS) exige aprovação direta de nível L3 (Gerente Geral ou Administrador)."}
                self.executar_query(
                    """
                    MATCH (ppo:PriorityPoS)-[r:IS_PRIORITY_PO_STATE]->(po:PedidoCompra {PONumber: $po})
                    MATCH (apo:ApprovedPoS {Name: 'ApprovedPoS'})
                    MATCH (f:Funcionario {Matricula: $mat})
                    DELETE r
                    CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po)
                    CREATE (po)-[:HAS_L3_PO_APPROVAL {DataHora: datetime(), Comentario: $com, Origem: 'ui'}]->(f)
                    """,
                    {"po": po_number, "mat": matricula_usuario, "com": motivo or "Aprovação prioritária direta L3"},
                )
                return {"po_number": po_number, "novo_estado": "ApprovedPoS", "mensagem": f"{po_number} aprovado diretamente em L3 (PriorityPoS → ApprovedPoS)!"}

            if valor > l3_lim:
                return {"erro": f"Valor R$ {valor:,.2f} excede o limite máximo L3 (R$ {l3_lim:,.2f}). Ajuste a quantidade ou altere a política de faixas."}

            # Cascata L1 -> L2 -> L3 em NewPoS
            if not tem_l1:
                if nivel_cargo != "L1":
                    return {"erro": f"Etapa atual exige visto L1 (Supervisor de Caixa ou Gerente de RH). Seu cargo é {nome_cargo} ({nivel_cargo})."}
                if valor <= l1_lim:
                    self.executar_query(
                        """
                        MATCH (npo:NewPoS)-[r:IS_NEW_PO_STATE]->(po:PedidoCompra {PONumber: $po})
                        MATCH (apo:ApprovedPoS {Name: 'ApprovedPoS'})
                        MATCH (f:Funcionario {Matricula: $mat})
                        DELETE r
                        CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po)
                        CREATE (po)-[:HAS_L1_PO_APPROVAL {DataHora: datetime(), Comentario: $com, Origem: 'ui'}]->(f)
                        """,
                        {"po": po_number, "mat": matricula_usuario, "com": motivo or "Aprovado dentro da alçada L1"},
                    )
                    return {"po_number": po_number, "novo_estado": "ApprovedPoS", "mensagem": f"{po_number} aprovado em L1 (NewPoS → ApprovedPoS)!"}
                self.executar_query(
                    """
                    MATCH (po:PedidoCompra {PONumber: $po}), (f:Funcionario {Matricula: $mat})
                    CREATE (po)-[:HAS_L1_PO_APPROVAL {DataHora: datetime(), Comentario: $com, Origem: 'ui'}]->(f)
                    """,
                    {"po": po_number, "mat": matricula_usuario, "com": motivo or "Visto L1 (passthrough acima da alçada L1)"},
                )
                return {"po_number": po_number, "novo_estado": "NewPoS", "passthrough": True, "mensagem": f"Etapa L1 aprovada em {po_number}! Como o valor (R$ {valor:,.2f}) supera L1, segue em NewPoS aguardando L2."}

            if valor > l1_lim and not tem_l2:
                if nivel_cargo != "L2":
                    return {"erro": f"L1 já aprovou; etapa atual exige visto L2 (Gerente de Compras). Seu cargo é {nome_cargo} ({nivel_cargo})."}
                if valor <= l2_lim:
                    self.executar_query(
                        """
                        MATCH (npo:NewPoS)-[r:IS_NEW_PO_STATE]->(po:PedidoCompra {PONumber: $po})
                        MATCH (apo:ApprovedPoS {Name: 'ApprovedPoS'})
                        MATCH (f:Funcionario {Matricula: $mat})
                        DELETE r
                        CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po)
                        CREATE (po)-[:HAS_L2_PO_APPROVAL {DataHora: datetime(), Comentario: $com, Origem: 'ui'}]->(f)
                        """,
                        {"po": po_number, "mat": matricula_usuario, "com": motivo or "Aprovado na alçada L2"},
                    )
                    return {"po_number": po_number, "novo_estado": "ApprovedPoS", "mensagem": f"{po_number} aprovado em L2 (NewPoS → ApprovedPoS)!"}
                self.executar_query(
                    """
                    MATCH (po:PedidoCompra {PONumber: $po}), (f:Funcionario {Matricula: $mat})
                    CREATE (po)-[:HAS_L2_PO_APPROVAL {DataHora: datetime(), Comentario: $com, Origem: 'ui'}]->(f)
                    """,
                    {"po": po_number, "mat": matricula_usuario, "com": motivo or "Visto L2 (passthrough acima da alçada L2)"},
                )
                return {"po_number": po_number, "novo_estado": "NewPoS", "passthrough": True, "mensagem": f"Etapa L2 aprovada em {po_number}! Como o valor (R$ {valor:,.2f}) supera L2, segue em NewPoS aguardando L3."}

            if nivel_cargo != "L3":
                return {"erro": f"L1 e L2 já aprovaram; etapa final exige L3 (Gerente Geral ou Administrador). Seu cargo é {nome_cargo} ({nivel_cargo})."}
            self.executar_query(
                """
                MATCH (npo:NewPoS)-[r:IS_NEW_PO_STATE]->(po:PedidoCompra {PONumber: $po})
                MATCH (apo:ApprovedPoS {Name: 'ApprovedPoS'})
                MATCH (f:Funcionario {Matricula: $mat})
                DELETE r
                CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po)
                CREATE (po)-[:HAS_L3_PO_APPROVAL {DataHora: datetime(), Comentario: $com, Origem: 'ui'}]->(f)
                """,
                {"po": po_number, "mat": matricula_usuario, "com": motivo or "Aprovação final L3"},
            )
            return {"po_number": po_number, "novo_estado": "ApprovedPoS", "mensagem": f"{po_number} aprovado em L3 (cascata L1→L2→L3 concluída → ApprovedPoS)!"}

        if acao == "rejeitar":
            if estado not in ("NewPoS", "PriorityPoS"):
                return {"erro": f"PO em estado {estado} não pode ser rejeitado."}
            if nivel_cargo not in ("L1", "L2", "L3"):
                return {"erro": "Apenas aprovadores L1/L2/L3 podem rejeitar um PO."}
            rel_rej = f"HAS_{nivel_cargo}_PO_REJECTION"
            self.executar_query(
                f"""
                MATCH (st)-[r:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE]->(po:PedidoCompra {{PONumber: $po}})
                MATCH (rpo:RejectedPoS {{Name: 'RejectedPoS'}})
                MATCH (f:Funcionario {{Matricula: $mat}})
                DELETE r
                CREATE (rpo)-[:IS_REJECTED_PO_STATE {{DataHora: datetime()}}]->(po)
                CREATE (po)-[:{rel_rej} {{DataHora: datetime(), Comentario: $motivo, Origem: 'ui'}}]->(f)
                """,
                {"po": po_number, "mat": matricula_usuario, "motivo": motivo or f"Rejeitado em {nivel_cargo}"},
            )
            return {"po_number": po_number, "novo_estado": "RejectedPoS", "mensagem": f"{po_number} rejeitado em {nivel_cargo} ({rel_rej} → RejectedPoS)."}

        if acao == "submeter":
            if estado != "ApprovedPoS":
                return {"erro": "Somente POs em ApprovedPoS podem ser submetidos ao fornecedor."}
            if nome_cargo not in ("Comprador", "Gerente de Compras", "Gerente Geral", "Administrador"):
                return {"erro": f"Somente Comprador ou Gerência pode submeter POs ao fornecedor (seu cargo: {nome_cargo})."}
            self.executar_query(
                """
                MATCH (apo:ApprovedPoS)-[r:IS_APPROVED_PO_STATE]->(po:PedidoCompra {PONumber: $po})
                MATCH (spo:SubmittedPoS {Name: 'SubmittedPoS'})
                MATCH (f:Funcionario {Matricula: $mat})
                DELETE r
                CREATE (spo)-[:IS_SUBMITTED_PO_STATE {DataHora: datetime()}]->(po)
                CREATE (po)-[:HAS_BUYER_PO_APPROVAL {DataHora: datetime(), Comentario: 'Submetido ao fornecedor', Origem: 'ui'}]->(f)
                WITH po
                MATCH (po)-[it:TEM_ITEM_PO]->(p:Produto)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
                CALL apoc.lock.nodes([np])
                SET np.QuantidadeEmPedido = np.QuantidadeEmPedido + it.QuantidadePedida,
                    np.UltimaAtualizacao = datetime()
                """,
                {"po": po_number, "mat": matricula_usuario},
            )
            return {"po_number": po_number, "novo_estado": "SubmittedPoS", "mensagem": f"{po_number} submetido ao fornecedor por {nome_cargo} (HAS_BUYER_PO_APPROVAL + NivelPedido atualizado)!"}

        if acao == "receber":
            if estado != "SubmittedPoS":
                return {"erro": "Somente POs em SubmittedPoS podem ser recebidos no estoque."}
            if tem_entrega:
                return {"erro": f"{po_number} já teve a entrega física registrada. Aguardando pagamento pelo Financeiro."}
            if nome_cargo not in ("Conferente de Recebimento", "Estoquista", "Gerente Geral", "Administrador"):
                return {"erro": f"Somente Conferente de Recebimento, Estoquista ou Gerência pode registrar entrada física (seu cargo: {nome_cargo})."}
            lote_prefix = f"L{datetime.date.today().strftime('%y%m')}-{po_number}"
            val_padrao = (datetime.date.today() + datetime.timedelta(days=180)).isoformat()
            lotes_map = {}
            for lt in (lotes or []):
                cod = (lt.get("codigo_barras") or "").strip()
                if not cod:
                    continue
                val_raw = (lt.get("data_validade") or "").strip()
                fab_raw = (lt.get("data_fabricacao") or "").strip()
                val_iso = _parse_data_validade(val_raw) if val_raw else None
                fab_iso = _parse_data_validade(fab_raw) if fab_raw else None
                if val_raw and not val_iso:
                    return {"erro": f"Data de validade inválida para EAN {cod}: '{val_raw}'. Use DD/MM/AAAA."}
                if fab_raw and not fab_iso:
                    return {"erro": f"Data de fabricação inválida para EAN {cod}: '{fab_raw}'. Use DD/MM/AAAA."}
                lotes_map[cod] = {
                    "numero_lote": (lt.get("numero_lote") or "").strip() or None,
                    "fab": fab_iso,
                    "val": val_iso,
                    "preco_venda": float(lt["preco_venda"]) if lt.get("preco_venda") not in (None, "") else None,
                }
            self.executar_query(
                f"""
                MATCH (:SubmittedPoS)-[:IS_SUBMITTED_PO_STATE]->(po:PedidoCompra {{PONumber: $po}})
                MATCH (f:Funcionario {{Matricula: $mat}})
                MATCH (la:LoteAtivO {{Status: 'Ativo'}})
                CREATE (po)-[:HAS_WAREHOUSE_DELIVERY {{DataHora: datetime(), Comentario: 'Entrega conferida e incorporada ao estoque', Origem: 'ui'}}]->(f)
                WITH po, la
                MATCH (po)-[it:TEM_ITEM_PO]->(p:Produto)
                MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
                MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
                MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
                CALL apoc.lock.nodes([ne, np])
                SET ne.Quantidade = ne.Quantidade + it.QuantidadePedida,
                    ne.UltimaAtualizacao = datetime(),
                    np.QuantidadeEmPedido = CASE WHEN np.QuantidadeEmPedido >= it.QuantidadePedida
                                                 THEN np.QuantidadeEmPedido - it.QuantidadePedida ELSE 0 END,
                    np.UltimaAtualizacao = datetime()
                WITH po, la, it, p, ne, np, nr, $lotes_map[p.CodigoBarras] AS lm
                CREATE (l:Lote {{
                    LoteID: 'LOT-' + $po + '-' + toString(it.ItemSeq),
                    NumeroLote: coalesce(lm.numero_lote, $lote_prefix + '-' + toString(it.ItemSeq)),
                    DataFabricacao: CASE WHEN lm.fab IS NOT NULL THEN date(lm.fab) ELSE date() END,
                    DataValidade: date(coalesce(lm.val, $val_padrao)),
                    DataEntrada: datetime(),
                    DataEsgotamento: null,
                    QuantidadeInicial: it.QuantidadePedida,
                    QuantidadeLote: it.QuantidadePedida,
                    PrecoCompra: toFloat(it.CustoUnitario),
                    PrecoVenda: toFloat(coalesce(lm.preco_venda, p.PrecoUnitario)),
                    StatusLote: 'Ativo'
                }})
                CREATE (p)-[:TEM_LOTE]->(l)
                CREATE (po)-[:GEROU_LOTE]->(l)
                CREATE (la)-[:IS_LOTE_ATIVO {{Desde: datetime()}}]->(l)
                {self._cypher_sincronizar_estado_produto()}
                """,
                {"po": po_number, "mat": matricula_usuario, "lote_prefix": lote_prefix, "val_padrao": val_padrao, "lotes_map": lotes_map},
            )
            return {"po_number": po_number, "novo_estado": "SubmittedPoS", "entregue_estoque": True, "mensagem": f"{po_number} recebido no estoque (HAS_WAREHOUSE_DELIVERY + Lotes reais + NivelEstoque)! Agora aguarda o Financeiro pagar e fechar."}

        if acao == "pagar":
            if estado != "SubmittedPoS":
                return {"erro": "Somente POs em SubmittedPoS podem ser pagos e fechados."}
            if not tem_entrega:
                return {"erro": f"O Financeiro só pode pagar {po_number} após o Recebimento físico (HAS_WAREHOUSE_DELIVERY)."}
            if nome_cargo not in ("Financeiro", "Gerente Geral", "Administrador"):
                return {"erro": f"Somente o Financeiro ou Gerência pode registrar pagamento e fechar PO (seu cargo: {nome_cargo})."}
            self.executar_query(
                """
                MATCH (spo:SubmittedPoS)-[r:IS_SUBMITTED_PO_STATE]->(po:PedidoCompra {PONumber: $po})
                MATCH (cpo:ClosedPoS {Name: 'ClosedPoS'})
                MATCH (f:Funcionario {Matricula: $mat})
                DELETE r
                CREATE (cpo)-[:IS_CLOSED_PO_STATE {DataHora: datetime()}]->(po)
                CREATE (po)-[:HAS_FINANCE_PAYMENT {DataHora: datetime(), Comentario: $com, Origem: 'ui'}]->(f)
                """,
                {"po": po_number, "mat": matricula_usuario, "com": motivo or "Pago pelo Financeiro e PO encerrado"},
            )
            return {"po_number": po_number, "novo_estado": "ClosedPoS", "mensagem": f"{po_number} pago pelo Financeiro (HAS_FINANCE_PAYMENT → ClosedPoS)!"}

        if acao == "cancelar":
            if estado not in ("RejectedPoS", "NewPoS", "PriorityPoS"):
                return {"erro": f"PO em estado {estado} não pode ser cancelado."}
            self.executar_query(
                """
                MATCH (st)-[r:IS_REJECTED_PO_STATE|IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE]->(po:PedidoCompra {PONumber: $po})
                MATCH (xpo:CancelledPoS {Name: 'CancelledPoS'})
                MATCH (f:Funcionario {Matricula: $mat})
                DELETE r
                CREATE (xpo)-[:IS_CANCELLED_PO_STATE {DataHora: datetime()}]->(po)
                CREATE (po)-[:PO_CANCELADO_POR {DataHora: datetime(), Motivo: $motivo}]->(f)
                """,
                {"po": po_number, "mat": matricula_usuario, "motivo": motivo or "Cancelado pelo usuário"},
            )
            return {"po_number": po_number, "novo_estado": "CancelledPoS", "mensagem": f"{po_number} movido para CancelledPoS (Never Delete)."}

        return {"erro": f"Ação desconhecida: {acao}"}

    def alterar_faixas_aprovacao(self, matricula_usuario, l1_novo, l2_novo, l3_novo, justificativa):
        """
        Governanca Markt-Plus (PolicyChange): altera os limites L1/L2/L3 de forma contigua
        (0 < L1 < L2 < L3), com trava APOC e registro imutavel (:PolicyChange).
        """
        l1 = float(l1_novo)
        l2 = float(l2_novo)
        l3 = float(l3_novo)
        if not (0 < l1 < l2 < l3):
            return {"erro": "Faixas inválidas: exige 0 < L1 < L2 < L3 (faixas estritamente contíguas, sem lacunas)."}
        if not justificativa or not justificativa.strip():
            return {"erro": "Justificativa obrigatória para alterar a política de aprovação."}

        verif = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario {Matricula: $mat})
            MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            RETURN c.NomeCargo AS cargo, coalesce(c.NivelAprovacao, 'Nenhum') AS nivel
            """,
            {"mat": matricula_usuario},
        )
        if not verif or verif[0]["cargo"] not in ("Administrador", "Gerente Geral"):
            return {"erro": "Somente Administrador ou Gerente Geral (L3) pode alterar a política de faixas de aprovação."}

        atuais = self.obter_faixas_aprovacao()
        l1_ant = atuais.get("L1", {}).get("limite", 5000.0)
        l2_ant = atuais.get("L2", {}).get("limite", 12500.0)
        l3_ant = atuais.get("L3", {}).get("limite", 500000.0)
        pc_id = f"POL-{str(uuid.uuid4())[:6].upper()}"

        self.executar_query(
            """
            MATCH (f:Funcionario {Matricula: $mat})
            MATCH (c:Cargo) WHERE c.NivelAprovacao IN ['L1', 'L2', 'L3']
            WITH f, collect(c) AS cargos
            CALL apoc.lock.nodes(cargos)
            CREATE (pc:PolicyChange {
                PolicyChangeID: $pc_id,
                DataHora: datetime(),
                Justificativa: $just,
                L1Antes: toFloat($l1_ant), L1Depois: toFloat($l1),
                L2Antes: toFloat($l2_ant), L2Depois: toFloat($l2),
                L3Antes: toFloat($l3_ant), L3Depois: toFloat($l3)
            })
            CREATE (pc)-[:REQUESTED_BY]->(f)
            WITH pc, cargos
            UNWIND cargos AS c
            SET c.BaseAprovacao = CASE c.NivelAprovacao
                    WHEN 'L1' THEN 0.0
                    WHEN 'L2' THEN toFloat($l1)
                    WHEN 'L3' THEN toFloat($l2)
                END,
                c.LimiteAprovacao = CASE c.NivelAprovacao
                    WHEN 'L1' THEN toFloat($l1)
                    WHEN 'L2' THEN toFloat($l2)
                    WHEN 'L3' THEN toFloat($l3)
                END
            CREATE (pc)-[:CHANGED_ROLE]->(c)
            """,
            {
                "mat": matricula_usuario,
                "pc_id": pc_id,
                "just": justificativa.strip(),
                "l1_ant": l1_ant, "l1": l1,
                "l2_ant": l2_ant, "l2": l2,
                "l3_ant": l3_ant, "l3": l3,
            },
        )
        return {
            "policy_change_id": pc_id,
            "faixas": self.obter_faixas_aprovacao(),
            "mensagem": f"Política {pc_id} aplicada! L1 ≤ {l1:,.2f} · L2 ≤ {l2:,.2f} · L3 ≤ {l3:,.2f}",
        }

    def listar_historico_politicas(self):
        rows = self.executar_query(
            """
            MATCH (pc:PolicyChange)-[:REQUESTED_BY]->(:Funcionario)-[:TEM_PESSOA]->(p:Pessoa)
            RETURN pc.PolicyChangeID AS id,
                   toString(pc.DataHora) AS data,
                   p.NomeCompleto AS solicitante,
                   pc.Justificativa AS justificativa,
                   pc.L1Antes AS l1_antes, pc.L1Depois AS l1_depois,
                   pc.L2Antes AS l2_antes, pc.L2Depois AS l2_depois,
                   pc.L3Antes AS l3_antes, pc.L3Depois AS l3_depois
            ORDER BY pc.DataHora DESC
            """
        ) or []
        for r in rows:
            r["data"] = _formatar_datahora(r.get("data"))
        return rows

    def atualizar_estoque_minimo(self, codigo_barras, novo_minimo):
        query = f"""
        MATCH (p:Produto {{CodigoBarras: $codigo}})
        MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
        SET nr.EstoqueMinimo = toInteger($minimo),
            nr.UltimaAtualizacao = datetime()
        {self._cypher_sincronizar_estado_produto()}
        RETURN p.NomeProduto AS nome
        """
        return self.executar_query(query, {"codigo": codigo_barras, "minimo": novo_minimo})

    def buscar_produto_completo(self, codigo_barras):
        """Retorna a ficha normalizada completa do Produto (Identidade + Relacionamentos + Isotopos + Lotes Inteligentes + Estado)."""
        query = """
        MATCH (s:Setor)-[:CONTEM_PRODUTO]->(p:Produto {CodigoBarras: $codigo})
        MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
        OPTIONAL MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
        OPTIONAL MATCH (p)-[:FABRICADO_POR]->(fab:Fabricante)
        OPTIONAL MATCH (p)-[:TEM_FORNECEDOR_PRINCIPAL]->(forn:Fornecedor)
        OPTIONAL MATCH (st)-[]->(p)
        WHERE st:ProdutoDisponiveL OR st:ProdutoEstoqueBaixO OR st:ProdutoEsgotadO OR st:ProdutoDescontinuadO
        RETURN p.ProdutoID AS produto_id,
               p.CodigoBarras AS codigo_barras,
               p.NomeProduto AS nome,
               p.PrecoUnitario AS preco,
               coalesce(p.CustoUnitario, 0.0) AS custo_unitario,
               ne.Quantidade AS quantidade,
               nr.EstoqueMinimo AS estoque_minimo,
               coalesce(np.QuantidadeEmPedido, 0) AS em_pedido,
               toString(ne.UltimaAtualizacao) AS ultima_atualizacao,
               coalesce(p.PesoVolume, '') AS peso_ml,
               coalesce(fab.NomeFabricante, '') AS fabricante,
               s.NomeSetor AS setor,
               s.SetorID AS setor_id,
               coalesce(forn.FornecedorID, '') AS fornecedor_id,
               coalesce(forn.NomeFantasia, '') AS fornecedor_nome,
               coalesce(head(labels(st)), 'ProdutoDisponiveL') AS estado_grafo,
               (head(labels(st)) = 'ProdutoDescontinuadO') AS descontinuado,
               coalesce(p.CaminhoImagem, '') AS caminho_imagem
        """
        resultado = self.executar_query(query, {"codigo": codigo_barras})
        if not resultado:
            return None
        row = resultado[0]
        row["ultima_atualizacao"] = _formatar_datahora(row.get("ultima_atualizacao"))
        lotes = self.listar_lotes_produto(codigo_barras)
        row["lotes"] = lotes
        ativos = [lt for lt in lotes if lt.get("quantidade", 0) > 0 and lt.get("data_validade")]
        row["validade"] = ativos[0]["data_validade"] if ativos else (lotes[0]["data_validade"] if lotes else "")
        return row

    def atualizar_produto_existente(
        self,
        codigo_barras,
        nome,
        preco,
        validade,
        peso_ml,
        fabricante,
        quantidade,
        custo_unitario=None,
        estoque_minimo=None,
        setor=None,
        fornecedor_id=None,
    ):
        fab_nome = (fabricante or "").strip() or "Nao Informado"
        val_iso = _parse_data_validade(validade)
        setor_norm = _normalizar_nome_setor(setor) if setor else None
        forn_id = fornecedor_id.strip() if isinstance(fornecedor_id, str) else None
        novo_fid = f"FAB-{str(uuid.uuid4())[:6].upper()}"
        novo_lid = f"LOT-{str(uuid.uuid4())[:6].upper()}"
        num_lote = f"L{datetime.date.today().strftime('%y%m')}-{str(uuid.uuid4())[:4].upper()}"

        query = f"""
        MATCH (p:Produto {{CodigoBarras: $codigo_barras}})
        MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
        MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
        MATCH (fabs:FabricanteS {{Name: 'FabricanteS'}})

        SET p.NomeProduto = $nome,
            p.PrecoUnitario = toFloat($preco),
            p.CustoUnitario = CASE WHEN $custo_unitario IS NOT NULL THEN toFloat($custo_unitario) ELSE p.CustoUnitario END,
            p.PesoVolume = $peso_ml,
            ne.Quantidade = toInteger($quantidade),
            ne.UltimaAtualizacao = datetime(),
            nr.EstoqueMinimo = CASE WHEN $estoque_minimo IS NOT NULL THEN toInteger($estoque_minimo) ELSE nr.EstoqueMinimo END,
            nr.UltimaAtualizacao = CASE WHEN $estoque_minimo IS NOT NULL THEN datetime() ELSE nr.UltimaAtualizacao END

        WITH p, ne, nr, fabs
        MERGE (fab:Fabricante {{NomeFabricante: $fabricante}})
        ON CREATE SET fab.FabricanteID = $novo_fid
        MERGE (fabs)-[:TEM_FABRICANTE]->(fab)
        WITH p, ne, nr, fab
        OPTIONAL MATCH (p)-[rf:FABRICADO_POR]->(:Fabricante)
        DELETE rf
        CREATE (p)-[:FABRICADO_POR]->(fab)

        WITH p, ne, nr
        OPTIONAL MATCH (s_novo:Setor {{NomeSetor: $setor}})
        FOREACH (_ IN CASE WHEN s_novo IS NOT NULL THEN [1] ELSE [] END |
            MERGE (s_novo)-[:CONTEM_PRODUTO]->(p)
            MERGE (p)-[:PERTENCE_AO_SETOR]->(s_novo)
        )
        WITH p, ne, nr, s_novo
        OPTIONAL MATCH (s_old:Setor)-[r_old_s:CONTEM_PRODUTO]->(p)
        WHERE s_novo IS NOT NULL AND s_old <> s_novo
        DELETE r_old_s
        WITH p, ne, nr, s_novo
        OPTIONAL MATCH (p)-[r_old_p:PERTENCE_AO_SETOR]->(s_old2:Setor)
        WHERE s_novo IS NOT NULL AND s_old2 <> s_novo
        DELETE r_old_p

        WITH p, ne, nr
        OPTIONAL MATCH (forn_novo:Fornecedor {{FornecedorID: $fornecedor_id}})
        WITH p, ne, nr, forn_novo
        OPTIONAL MATCH (p)-[r_fp:TEM_FORNECEDOR_PRINCIPAL]->(forn_old:Fornecedor)
        WHERE $fornecedor_id IS NOT NULL AND (forn_novo IS NULL OR forn_old <> forn_novo)
        DELETE r_fp
        WITH p, ne, nr, forn_novo
        OPTIONAL MATCH (forn_old2:Fornecedor)-[r_f2:FORNECE_PRODUTO]->(p)
        WHERE $fornecedor_id IS NOT NULL AND (forn_novo IS NULL OR forn_old2 <> forn_novo)
        DELETE r_f2
        FOREACH (_ IN CASE WHEN forn_novo IS NOT NULL THEN [1] ELSE [] END |
            MERGE (forn_novo)-[:FORNECE_PRODUTO]->(p)
            MERGE (p)-[:TEM_FORNECEDOR_PRINCIPAL]->(forn_novo)
        )

        WITH p, ne, nr
        OPTIONAL MATCH (p)-[:TEM_LOTE]->(l:Lote)
        WITH p, ne, nr, head(collect(l)) AS lote_atual
        FOREACH (_ IN CASE WHEN $val_iso IS NOT NULL AND lote_atual IS NOT NULL THEN [1] ELSE [] END |
            SET lote_atual.DataValidade = date($val_iso),
                lote_atual.QuantidadeLote = toInteger($quantidade)
        )
        FOREACH (_ IN CASE WHEN $val_iso IS NOT NULL AND lote_atual IS NULL THEN [1] ELSE [] END |
            CREATE (l_new:Lote {{
                LoteID: $novo_lid,
                NumeroLote: $num_lote,
                DataFabricacao: date(),
                DataValidade: date($val_iso),
                QuantidadeLote: toInteger($quantidade),
                StatusLote: 'Ativo'
            }})
            CREATE (p)-[:TEM_LOTE]->(l_new)
        )
        {self._cypher_sincronizar_estado_produto()}
        RETURN p.CodigoBarras AS codigo_barras
        """
        return self.executar_query(query, {
            "codigo_barras": codigo_barras,
            "nome": nome,
            "preco": preco,
            "custo_unitario": float(custo_unitario) if custo_unitario not in (None, "") else None,
            "estoque_minimo": int(estoque_minimo) if estoque_minimo not in (None, "") else None,
            "setor": setor_norm,
            "fornecedor_id": forn_id,
            "peso_ml": peso_ml,
            "fabricante": fab_nome,
            "quantidade": quantidade,
            "val_iso": val_iso,
            "novo_fid": novo_fid,
            "novo_lid": novo_lid,
            "num_lote": num_lote,
        })

    def listar_historico_vendas(self, termo_busca="", filtro_caixa="Todos", filtro_pagamento="Todos", filtro_estado="Todos"):
        pg_norm = "Todos" if (not filtro_pagamento or filtro_pagamento == "Todos") else _normalizar_forma_pagamento(filtro_pagamento)
        query = """
        MATCH (st)-[]->(v:Venda)-[:REALIZADA_POR]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
        WHERE st:VendaConcluidA OR st:VendaCanceladA
        MATCH (v)-[:NO_CAIXA]->(cx:Caixa)
        MATCH (v)-[:PAGO_COM]->(pg:FormaPagamento)
        OPTIONAL MATCH (v)-[:VENDA_PARA_CLIENTE]->(cli:Cliente)
        WITH v, head(labels(st)) AS estado, pes, cx, pg, cli
        WHERE (
            toLower(v.Cupom) CONTAINS toLower($busca)
            OR toLower(pes.NomeCompleto) CONTAINS toLower($busca)
            OR toLower(coalesce(cli.NomeCliente, '')) CONTAINS toLower($busca)
        )
          AND ($caixa = 'Todos' OR cx.NomeCaixa = $caixa)
          AND ($pagamento = 'Todos' OR pg.NomeFormaPagamento = $pagamento)
          AND ($estado = 'Todos' OR estado = $estado)
        RETURN v.VendaID AS venda_id,
               v.Cupom AS cupom,
               v.DataHora AS data,
               v.Total AS total,
               pg.NomeFormaPagamento AS pagamento,
               pes.NomeCompleto AS operador,
               cx.NomeCaixa AS caixa,
               coalesce(cli.NomeCliente, 'Consumidor Final') AS cliente,
               estado AS estado_grafo
        ORDER BY v.DataHora DESC
        """
        resultado = self.executar_query(query, {
            "busca": termo_busca or "",
            "caixa": filtro_caixa or "Todos",
            "pagamento": pg_norm,
            "estado": filtro_estado or "Todos",
        }) or []
        for r in resultado:
            r["data"] = _formatar_datahora(r.get("data"))
        return resultado

    def obter_opcoes_e_kpis_vendas(self):
        caixas = self.executar_query(
            "MATCH (cx:Caixa) RETURN cx.NomeCaixa AS nome ORDER BY cx.NomeCaixa"
        ) or []
        formas = self.executar_query(
            "MATCH (:FormaPagamentoS)-[:TEM_FORMA_PAGAMENTO]->(pg:FormaPagamento) RETURN pg.NomeFormaPagamento AS nome ORDER BY pg.NomeFormaPagamento"
        ) or []
        kpi_v = self.executar_query(
            """
            MATCH (st)-[]->(v:Venda)
            WHERE st:VendaConcluidA OR st:VendaCanceladA
            RETURN count(CASE WHEN st:VendaConcluidA THEN 1 END) AS concluidas,
                   count(CASE WHEN st:VendaCanceladA THEN 1 END) AS canceladas,
                   round(sum(CASE WHEN st:VendaConcluidA THEN v.Total ELSE 0 END), 2) AS faturamento
            """
        )
        kpi_c = self.executar_query(
            """
            MATCH (st)-[]->(sc:SolicitacaoCancelamento)
            WHERE st:CancelamentoPendentE OR st:CancelamentoAprovadO OR st:CancelamentoNegadO
            RETURN count(sc) AS total_cancelamentos
            """
        )
        kv = kpi_v[0] if kpi_v else {"concluidas": 0, "canceladas": 0, "faturamento": 0.0}
        conc = int(kv["concluidas"] or 0)
        fat = float(kv["faturamento"] or 0.0)
        return {
            "caixas": [c["nome"] for c in caixas],
            "formas_pagamento": [f["nome"] for f in formas],
            "kpis": {
                "concluidas": conc,
                "canceladas": int(kv["canceladas"] or 0),
                "faturamento": fat,
                "ticket_medio": round(fat / conc, 2) if conc > 0 else 0.0,
                "cancelamentos_item": int(kpi_c[0]["total_cancelamentos"]) if kpi_c else 0,
            },
        }

    def cancelar_venda(self, cupom):
        """Never Delete Nodes: move Venda de VendaConcluidA para VendaCanceladA."""
        res = self.executar_query(
            """
            MATCH (vc:VendaConcluidA)-[r:IS_VENDA_CONCLUIDA]->(v:Venda {Cupom: $cupom})
            MATCH (vx:VendaCanceladA {Status: 'Cancelada'})
            DELETE r
            CREATE (vx)-[:IS_VENDA_CANCELADA {DataHora: datetime()}]->(v)
            RETURN v.Cupom AS cupom, 'VendaCanceladA' AS estado_grafo
            """,
            {"cupom": cupom},
        )
        return res[0] if res else None

    def listar_auditoria_cancelamentos(self, filtro_estado="Todos"):
        query = """
        MATCH (st)-[]->(sc:SolicitacaoCancelamento)
        WHERE st:CancelamentoPendentE OR st:CancelamentoAprovadO OR st:CancelamentoNegadO
        WITH sc, head(labels(st)) AS estado
        WHERE $estado = 'Todos' OR estado = $estado
        OPTIONAL MATCH (sc)-[:CANCELAMENTO_NA_VENDA]->(v:Venda)
        OPTIONAL MATCH (sc)-[:CANCELAMENTO_NO_CAIXA]->(cx:Caixa)
        OPTIONAL MATCH (sc)-[:CANCELAMENTO_DO_PRODUTO]->(p:Produto)
        OPTIONAL MATCH (sc)-[:SOLICITADO_POR]->(:Funcionario)-[:TEM_PESSOA]->(op:Pessoa)
        OPTIONAL MATCH (sc)-[:DECIDIDO_POR]->(:Funcionario)-[:TEM_PESSOA]->(ger:Pessoa)
        RETURN sc.CancelamentoID AS id,
               coalesce(v.Cupom, '--') AS cupom,
               coalesce(cx.NomeCaixa, 'Caixa 01') AS caixa,
               sc.ItemSeq AS item_seq,
               coalesce(sc.ProdutoNome, p.NomeProduto, '--') AS produto,
               coalesce(sc.OperadorNome, op.NomeCompleto, '--') AS operador,
               coalesce(nullIf(sc.AutorizadoPorNome, ''), ger.NomeCompleto, '--') AS decisor,
               sc.TipoAutorizacao AS tipo,
               coalesce(sc.Motivo, '') AS motivo,
               toString(sc.DataHora) AS data,
               estado AS estado_grafo
        ORDER BY sc.DataHora DESC
        """
        rows = self.executar_query(query, {"estado": filtro_estado or "Todos"}) or []
        for r in rows:
            r["data"] = _formatar_datahora(r.get("data"))
        return rows

    def listar_itens_cupom(self, cupom):
        query = """
        MATCH (v:Venda {Cupom: $cupom})-[r:CONTEM_ITEM]->(p:Produto)
        RETURN p.CodigoBarras AS codigo,
               p.NomeProduto AS nome,
               r.Quantidade AS quantidade,
               r.PrecoUnitario AS preco
        ORDER BY r.ItemSeq
        """
        resultado = self.executar_query(query, {"cupom": cupom})
        return resultado if resultado else []

    # ==========================================
    # MODULO DE FORNECEDORES (Fornecedor + Contato + Endereco + Ativo/Inativo)
    # ==========================================

    def cadastrar_fornecedor(
        self,
        cnpj,
        razao_social,
        nome_fantasia,
        telefone,
        email,
        setor,
        contato_nome="",
        contato_cargo="",
        site="",
        prazo_entrega=3,
        logradouro="",
        cidade="",
        uf="",
        cep="",
    ):
        setor_norm = _normalizar_nome_setor(setor)
        novo_fid = f"FOR-{str(uuid.uuid4())[:6].upper()}"
        novo_cid = f"CNT-{novo_fid}"
        novo_eid = f"END-{novo_fid}"
        novo_sid = f"SET-{str(uuid.uuid4())[:6].upper()}"
        prazo_int = int(prazo_entrega) if prazo_entrega not in (None, "") else 3

        query = """
        MATCH (sets:SetoreS {Name: 'SetoreS'})
        MATCH (est:Estoque {EstoqueID: 'MATRIZ'})
        MATCH (fa:FornecedorAtivO {Status: 'Ativo'})

        MERGE (s:Setor {NomeSetor: $setor})
        ON CREATE SET s.SetorID = $novo_sid, s.Descricao = $setor, s.ControlaTemperatura = false
        MERGE (sets)-[:TEM_SETOR]->(s)
        MERGE (est)-[:CONTROLA_SETOR]->(s)

        MERGE (f:Fornecedor {CNPJ: $cnpj})
        ON CREATE SET
            f.FornecedorID = $novo_fid,
            f.RazaoSocial = $razao_social,
            f.NomeFantasia = $nome_fantasia,
            f.Site = $site,
            f.PrazoEntregaDias = toInteger($prazo_entrega)
        ON MATCH SET
            f.RazaoSocial = $razao_social,
            f.NomeFantasia = $nome_fantasia,
            f.Site = CASE WHEN $site <> '' THEN $site ELSE f.Site END,
            f.PrazoEntregaDias = toInteger($prazo_entrega)

        WITH f, s, fa
        OPTIONAL MATCH (f)-[rs_old:FORNECE_PARA]->(s_old:Setor)
        WHERE s_old <> s
        DELETE rs_old
        MERGE (f)-[:FORNECE_PARA]->(s)

        WITH f, fa
        OPTIONAL MATCH (f)-[:TEM_CONTATO]->(c_ex:Contato)
        FOREACH (_ IN CASE WHEN c_ex IS NULL THEN [1] ELSE [] END |
            CREATE (c_new:Contato {
                ContatoID: $novo_cid,
                Nome: CASE WHEN $contato_nome <> '' THEN $contato_nome ELSE $nome_fantasia END,
                Cargo: $contato_cargo,
                Telefone: $telefone,
                Email: $email
            })
            CREATE (f)-[:TEM_CONTATO]->(c_new)
        )
        FOREACH (_ IN CASE WHEN c_ex IS NOT NULL THEN [1] ELSE [] END |
            SET c_ex.Nome = CASE WHEN $contato_nome <> '' THEN $contato_nome ELSE c_ex.Nome END,
                c_ex.Cargo = CASE WHEN $contato_cargo <> '' THEN $contato_cargo ELSE c_ex.Cargo END,
                c_ex.Telefone = $telefone,
                c_ex.Email = $email
        )

        WITH f, fa
        OPTIONAL MATCH (f)-[:TEM_ENDERECO_FORNECEDOR]->(e_ex:Endereco)
        FOREACH (_ IN CASE WHEN e_ex IS NULL AND ($logradouro <> '' OR $cidade <> '') THEN [1] ELSE [] END |
            CREATE (e_new:Endereco {
                EnderecoID: $novo_eid,
                Logradouro: $logradouro,
                Cidade: $cidade,
                UF: $uf,
                CEP: $cep
            })
            CREATE (f)-[:TEM_ENDERECO_FORNECEDOR]->(e_new)
        )
        FOREACH (_ IN CASE WHEN e_ex IS NOT NULL AND ($logradouro <> '' OR $cidade <> '' OR $uf <> '' OR $cep <> '') THEN [1] ELSE [] END |
            SET e_ex.Logradouro = $logradouro,
                e_ex.Cidade = $cidade,
                e_ex.UF = $uf,
                e_ex.CEP = $cep
        )

        WITH f, fa
        OPTIONAL MATCH (st_ex)-[]->(f)
        WHERE st_ex:FornecedorAtivO OR st_ex:FornecedorInativO
        FOREACH (_ IN CASE WHEN st_ex IS NULL THEN [1] ELSE [] END |
            CREATE (fa)-[:IS_FORNECEDOR_ATIVO {Desde: datetime()}]->(f)
        )
        RETURN f.CNPJ AS cnpj, f.FornecedorID AS fornecedor_id
        """
        return self.executar_query(query, {
            "cnpj": cnpj,
            "razao_social": razao_social,
            "nome_fantasia": nome_fantasia,
            "telefone": telefone,
            "email": email,
            "setor": setor_norm,
            "contato_nome": (contato_nome or "").strip(),
            "contato_cargo": (contato_cargo or "").strip(),
            "site": (site or "").strip(),
            "prazo_entrega": prazo_int,
            "logradouro": (logradouro or "").strip(),
            "cidade": (cidade or "").strip(),
            "uf": (uf or "").strip().upper(),
            "cep": (cep or "").strip(),
            "novo_fid": novo_fid,
            "novo_cid": novo_cid,
            "novo_eid": novo_eid,
            "novo_sid": novo_sid,
        })

    def listar_fornecedores(self, termo_busca="", filtro_setor="Todos", filtro_estado="Ativo"):
        setor_norm = "Todos" if (not filtro_setor or filtro_setor == "Todos") else _normalizar_nome_setor(filtro_setor)
        mapa_est = {
            "ativo": "FornecedorAtivO",
            "inativo": "FornecedorInativO",
            "fornecedorativo": "FornecedorAtivO",
            "fornecedorinativo": "FornecedorInativO",
        }
        est_norm = "Todos" if (not filtro_estado or filtro_estado == "Todos") else mapa_est.get(_sem_acento(filtro_estado).lower(), filtro_estado)

        query = """
        MATCH (st)-[]->(f:Fornecedor)-[:FORNECE_PARA]->(s:Setor)
        WHERE (st:FornecedorAtivO OR st:FornecedorInativO)
          AND (toLower(f.NomeFantasia) CONTAINS toLower($busca) OR toLower(f.CNPJ) CONTAINS toLower($busca) OR toLower(f.FornecedorID) CONTAINS toLower($busca))
          AND ($setor = 'Todos' OR s.NomeSetor = $setor)
          AND ($estado = 'Todos' OR head(labels(st)) = $estado)
        OPTIONAL MATCH (f)-[:TEM_CONTATO]->(c:Contato)
        OPTIONAL MATCH (f)-[:TEM_ENDERECO_FORNECEDOR]->(e:Endereco)
        OPTIONAL MATCH (f)-[:FORNECE_PRODUTO]->(p:Produto)
        OPTIONAL MATCH (po:PedidoCompra)-[:PO_PARA_FORNECEDOR]->(f)
        RETURN f.FornecedorID AS fornecedor_id,
               f.CNPJ AS cnpj,
               coalesce(f.RazaoSocial, '') AS razao_social,
               f.NomeFantasia AS nome_fantasia,
               coalesce(f.Site, '') AS site,
               coalesce(f.PrazoEntregaDias, 3) AS prazo_entrega,
               coalesce(c.Nome, '') AS contato_nome,
               coalesce(c.Cargo, '') AS contato_cargo,
               coalesce(c.Telefone, '') AS telefone,
               coalesce(c.Email, '') AS email,
               coalesce(e.Logradouro, '') AS logradouro,
               coalesce(e.Cidade, '') AS cidade,
               coalesce(e.UF, '') AS uf,
               coalesce(e.CEP, '') AS cep,
               s.NomeSetor AS setor,
               head(labels(st)) AS estado_grafo,
               count(DISTINCT p) AS qtd_produtos,
               count(DISTINCT po) AS qtd_pos
        ORDER BY s.NomeSetor, f.NomeFantasia
        """
        resultado = self.executar_query(query, {"busca": termo_busca or "", "setor": setor_norm, "estado": est_norm})
        return resultado if resultado else []

    def buscar_fornecedor_detalhado(self, fornecedor_id):
        res = self.executar_query(
            """
            MATCH (st)-[]->(f:Fornecedor {FornecedorID: $fid})
            WHERE st:FornecedorAtivO OR st:FornecedorInativO
            OPTIONAL MATCH (f)-[:FORNECE_PARA]->(s:Setor)
            OPTIONAL MATCH (f)-[:TEM_CONTATO]->(c:Contato)
            OPTIONAL MATCH (f)-[:TEM_ENDERECO_FORNECEDOR]->(e:Endereco)
            OPTIONAL MATCH (f)-[:FORNECE_PRODUTO]->(p:Produto)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
            WITH f, head(labels(st)) AS estado, s, c, e,
                 collect(CASE WHEN p IS NOT NULL THEN {
                     produto_id: p.ProdutoID,
                     codigo_barras: p.CodigoBarras,
                     nome: p.NomeProduto,
                     estoque: ne.Quantidade,
                     custo: coalesce(p.CustoUnitario, 0.0)
                 } END) AS prods
            RETURN f.FornecedorID AS fornecedor_id,
                   f.CNPJ AS cnpj,
                   coalesce(f.RazaoSocial, '') AS razao_social,
                   f.NomeFantasia AS nome_fantasia,
                   coalesce(f.Site, '') AS site,
                   coalesce(f.PrazoEntregaDias, 3) AS prazo_entrega,
                   coalesce(s.NomeSetor, '') AS setor,
                   coalesce(c.Nome, '') AS contato_nome,
                   coalesce(c.Cargo, '') AS contato_cargo,
                   coalesce(c.Telefone, '') AS telefone,
                   coalesce(c.Email, '') AS email,
                   coalesce(e.Logradouro, '') AS logradouro,
                   coalesce(e.Cidade, '') AS cidade,
                   coalesce(e.UF, '') AS uf,
                   coalesce(e.CEP, '') AS cep,
                   estado AS estado_grafo,
                   [x IN prods WHERE x IS NOT NULL] AS produtos
            """,
            {"fid": fornecedor_id},
        )
        return res[0] if res else None

    def alterar_status_fornecedor(self, fornecedor_id, ativar: bool):
        """Never Delete Nodes: move Fornecedor entre FornecedorAtivO e FornecedorInativO."""
        res = self.executar_query(
            """
            MATCH (f:Fornecedor {FornecedorID: $fid})
            MATCH (fa:FornecedorAtivO {Status: 'Ativo'}), (fi:FornecedorInativO {Status: 'Inativo'})
            OPTIONAL MATCH (st_old)-[r_old:IS_FORNECEDOR_ATIVO|IS_FORNECEDOR_INATIVO]->(f)
            DELETE r_old
            FOREACH (_ IN CASE WHEN $ativar THEN [1] ELSE [] END |
                CREATE (fa)-[:IS_FORNECEDOR_ATIVO {Desde: datetime()}]->(f)
            )
            FOREACH (_ IN CASE WHEN NOT $ativar THEN [1] ELSE [] END |
                CREATE (fi)-[:IS_FORNECEDOR_INATIVO {Desde: datetime()}]->(f)
            )
            RETURN f.FornecedorID AS fornecedor_id,
                   CASE WHEN $ativar THEN 'FornecedorAtivO' ELSE 'FornecedorInativO' END AS estado_grafo
            """,
            {"fid": fornecedor_id, "ativar": bool(ativar)},
        )
        return res[0] if res else None

    # ==========================================
    # RH AVANCADO (Diretorio, Cargos Dinamicos, Historico e Reativacao)
    # ==========================================

    def listar_cargos_e_supervisores(self):
        cargos = self.executar_query(
            """
            MATCH (:CargoS)-[:TEM_CARGO]->(c:Cargo)
            RETURN c.CargoID AS id,
                   c.NomeCargo AS nome,
                   coalesce(c.Descricao, '') AS descricao,
                   coalesce(c.NivelAprovacao, 'Nenhum') AS nivel_aprovacao,
                   c.BaseAprovacao AS base_aprovacao,
                   c.LimiteAprovacao AS limite_aprovacao,
                   coalesce(c.PermissaoEstoque, false) AS perm_estoque,
                   coalesce(c.PermissaoCompras, false) AS perm_compras,
                   coalesce(c.PermissaoRH, false) AS perm_rh,
                   coalesce(c.PermissaoFornecedores, false) AS perm_fornecedores,
                   coalesce(c.PermissaoVendas, false) AS perm_vendas,
                   coalesce(c.PermissaoLiberacoes, false) AS perm_liberacoes,
                   coalesce(c.PermissaoPDV, false) AS perm_pdv
            ORDER BY c.NomeCargo
            """
        ) or []
        supervisores = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(p:Pessoa)
            OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            RETURN f.FuncionarioID AS id,
                   f.Matricula AS matricula,
                   p.NomeCompleto AS nome,
                   coalesce(c.NomeCargo, '') AS cargo
            ORDER BY p.NomeCompleto
            """
        ) or []
        return {"cargos": cargos, "supervisores": supervisores}

    def listar_funcionarios(self, busca="", filtro_estado="Ativo", filtro_cargo="Todos"):
        mapa_est = {
            "ativo": "FuncionarioAtivO",
            "desligado": "FuncionarioDesligadO",
            "funcionarioativo": "FuncionarioAtivO",
            "funcionariodesligado": "FuncionarioDesligadO",
        }
        est_norm = "Todos" if (not filtro_estado or filtro_estado == "Todos") else mapa_est.get(_sem_acento(filtro_estado).lower(), filtro_estado)
        query = """
        MATCH (st)-[]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
        WHERE (st:FuncionarioAtivO OR st:FuncionarioDesligadO)
          AND ($estado = 'Todos' OR head(labels(st)) = $estado)
        OPTIONAL MATCH (c_at:Cargo)-[:CARGO_ATIVO]->(f)
        OPTIONAL MATCH (c_an:Cargo)-[ra:CARGO_ANTERIOR]->(f)
        WITH f, pes, head(labels(st)) AS estado, c_at, c_an, ra
        ORDER BY ra.Ate DESC
        WITH f, pes, estado, c_at, collect(c_an) AS cargos_ant
        WITH f, pes, estado, coalesce(c_at, head(cargos_ant)) AS cargo_node
        WHERE ($cargo = 'Todos' OR coalesce(cargo_node.NomeCargo, '') = $cargo)
          AND (
              $busca = ''
              OR toLower(pes.NomeCompleto) CONTAINS toLower($busca)
              OR toLower(f.Matricula) CONTAINS toLower($busca)
              OR toLower(coalesce(cargo_node.NomeCargo, '')) CONTAINS toLower($busca)
          )
        OPTIONAL MATCH (f)-[:REPORTA_PARA]->(sup:Funcionario)-[:TEM_PESSOA]->(spes:Pessoa)
        RETURN f.FuncionarioID AS funcionario_id,
               f.Matricula AS matricula,
               pes.NomeCompleto AS nome,
               coalesce(cargo_node.NomeCargo, '--') AS cargo,
               coalesce(cargo_node.NivelAprovacao, 'Nenhum') AS nivel_aprovacao,
               coalesce(spes.NomeCompleto, '--') AS supervisor,
               coalesce(f.Email, '') AS email,
               toString(f.DataAdmissao) AS data_admissao,
               estado AS estado_grafo
        ORDER BY estado ASC, f.Matricula ASC
        """
        rows = self.executar_query(query, {"busca": busca or "", "estado": est_norm, "cargo": filtro_cargo or "Todos"}) or []
        for r in rows:
            r["data_admissao"] = _formatar_data_br(r.get("data_admissao"))
        return rows

    def buscar_funcionario_detalhado(self, matricula):
        """Busca funcionario (ativo ou desligado) com Pessoa, Cargo, Historico de Cargos e Auditoria."""
        res = self.executar_query(
            """
            MATCH (st)-[]->(f:Funcionario {Matricula: $mat})-[:TEM_PESSOA]->(pes:Pessoa)
            WHERE st:FuncionarioAtivO OR st:FuncionarioDesligadO
            OPTIONAL MATCH (c_at:Cargo)-[r_at:CARGO_ATIVO]->(f)
            OPTIONAL MATCH (c_an:Cargo)-[r_an:CARGO_ANTERIOR]->(f)
            WITH f, pes, head(labels(st)) AS estado, c_at, r_at, c_an, r_an
            ORDER BY r_an.Ate DESC
            WITH f, pes, estado, c_at, r_at,
                 collect(CASE WHEN c_an IS NOT NULL THEN {
                     cargo: c_an.NomeCargo,
                     desde: toString(r_an.Desde),
                     ate: toString(r_an.Ate)
                 } END) AS historico_raw
            OPTIONAL MATCH (f)-[:REPORTA_PARA]->(sup:Funcionario)-[:TEM_PESSOA]->(spes:Pessoa)
            OPTIONAL MATCH (v:Venda)-[:REALIZADA_POR]->(f)
            OPTIONAL MATCH (po:PedidoCompra)-[:PO_CRIADO_POR]->(f)
            RETURN f.FuncionarioID AS funcionario_id,
                   f.Matricula AS matricula,
                   pes.NomeCompleto AS nome,
                   coalesce(f.Email, '') AS email,
                   coalesce(f.Telefone, '') AS telefone,
                   toString(f.DataAdmissao) AS data_admissao,
                   coalesce(c_at.NomeCargo, '') AS cargo,
                   coalesce(c_at.NivelAprovacao, 'Nenhum') AS nivel_aprovacao,
                   toString(r_at.Desde) AS cargo_desde,
                   coalesce(sup.FuncionarioID, '') AS supervisor_id,
                   coalesce(spes.NomeCompleto, '--') AS supervisor_nome,
                   pes.CPFCriptografado AS cpf_criptografado,
                   estado AS estado_grafo,
                   [x IN historico_raw WHERE x IS NOT NULL] AS historico_cargos,
                   count(DISTINCT v) AS qtd_vendas,
                   count(DISTINCT po) AS qtd_pos
            """,
            {"mat": matricula},
        )
        if not res:
            return None
        row = res[0]
        row["data_admissao"] = _formatar_data_br(row.get("data_admissao"))
        row["cargo_desde"] = _formatar_data_br(row.get("cargo_desde"))
        for h in row.get("historico_cargos") or []:
            h["desde"] = _formatar_data_br(h.get("desde"))
            h["ate"] = _formatar_data_br(h.get("ate"))
        return row

    def reativar_funcionario(self, matricula, cargo=""):
        """Never Delete Nodes: reativa funcionario desligado movendo para FuncionarioAtivO."""
        res = self.executar_query(
            """
            MATCH (fdes:FuncionarioDesligadO)-[r_des:IS_FUNCIONARIO_DESLIGADO]->(f:Funcionario {Matricula: $mat})
            MATCH (fati:FuncionarioAtivO {Status: 'Ativo'})
            DELETE r_des
            CREATE (fati)-[:IS_FUNCIONARIO_ATIVO {Desde: date()}]->(f)
            WITH f
            OPTIONAL MATCH (c_alvo:Cargo {NomeCargo: $cargo})
            OPTIONAL MATCH (c_ult:Cargo)-[ra:CARGO_ANTERIOR]->(f)
            WITH f, c_alvo, c_ult, ra
            ORDER BY ra.Ate DESC
            WITH f, c_alvo, collect(c_ult) AS cargos_ult
            WITH f, coalesce(c_alvo, head(cargos_ult)) AS c_final
            FOREACH (_ IN CASE WHEN c_final IS NOT NULL THEN [1] ELSE [] END |
                CREATE (c_final)-[:CARGO_ATIVO {Desde: date()}]->(f)
            )
            RETURN f.Matricula AS matricula, 'FuncionarioAtivO' AS estado_grafo
            """,
            {"mat": matricula, "cargo": (cargo or "").strip()},
        )
        return res[0] if res else None

    # ==========================================
    # MODULO DE CANCELAMENTOS REMOTOS (Auditoria no Grafo)
    # ==========================================

    def solicitar_cancelamento_item(self, caixa, item_seq, produto, matricula_operador, nome_operador=""):
        req_id = f"CANC-{str(uuid.uuid4())[:6].upper()}"
        query = """
        MATCH (cp:CancelamentoPendentE {Status: 'Pendente'})
        OPTIONAL MATCH (cx:Caixa {NomeCaixa: $caixa})
        OPTIONAL MATCH (op:Funcionario {Matricula: $matricula})-[:TEM_PESSOA]->(pes:Pessoa)
        WITH cp, cx, op,
             CASE WHEN $nome_operador <> '' THEN $nome_operador ELSE coalesce(pes.NomeCompleto, 'Nao identificado') END AS op_nome
        CREATE (sc:SolicitacaoCancelamento {
            CancelamentoID: $req_id,
            ItemSeq: toInteger($item_seq),
            TipoAutorizacao: 'Remota',
            Motivo: 'Solicitacao remota PDV',
            ProdutoNome: $produto,
            OperadorNome: op_nome,
            AutorizadoPorNome: '',
            DataHora: datetime()
        })
        CREATE (cp)-[:IS_CANCELAMENTO_PENDENTE {DataHora: datetime()}]->(sc)
        FOREACH (_ IN CASE WHEN cx IS NOT NULL THEN [1] ELSE [] END |
            CREATE (sc)-[:CANCELAMENTO_NO_CAIXA]->(cx)
        )
        FOREACH (_ IN CASE WHEN op IS NOT NULL THEN [1] ELSE [] END |
            CREATE (sc)-[:SOLICITADO_POR]->(op)
        )
        RETURN sc.CancelamentoID AS id,
               $caixa AS caixa,
               sc.ItemSeq AS item_seq,
               sc.ProdutoNome AS produto,
               $matricula AS matricula_operador,
               sc.OperadorNome AS nome_operador,
               'PENDENTE' AS status,
               '' AS autorizado_por
        """
        res = self.executar_query(query, {
            "req_id": req_id,
            "caixa": caixa,
            "item_seq": item_seq,
            "produto": produto,
            "matricula": matricula_operador,
            "nome_operador": nome_operador or "",
        })
        return res[0] if res else None

    def listar_cancelamentos_pendentes(self):
        query = """
        MATCH (:CancelamentoPendentE)-[:IS_CANCELAMENTO_PENDENTE]->(sc:SolicitacaoCancelamento)
        OPTIONAL MATCH (sc)-[:CANCELAMENTO_NO_CAIXA]->(cx:Caixa)
        OPTIONAL MATCH (sc)-[:CANCELAMENTO_DO_PRODUTO]->(p:Produto)
        OPTIONAL MATCH (sc)-[:SOLICITADO_POR]->(op:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
        RETURN sc.CancelamentoID AS id,
               coalesce(cx.NomeCaixa, 'Caixa 01') AS caixa,
               sc.ItemSeq AS item_seq,
               coalesce(sc.ProdutoNome, p.NomeProduto, '') AS produto,
               coalesce(op.Matricula, '') AS matricula_operador,
               coalesce(sc.OperadorNome, pes.NomeCompleto, 'Nao identificado') AS nome_operador,
               'PENDENTE' AS status,
               coalesce(sc.AutorizadoPorNome, '') AS autorizado_por
        ORDER BY sc.DataHora DESC
        """
        return self.executar_query(query) or []

    def buscar_cancelamento_por_id(self, req_id):
        query = """
        MATCH (sc:SolicitacaoCancelamento {CancelamentoID: $req_id})
        OPTIONAL MATCH (st)-[r]->(sc)
        WHERE st:CancelamentoPendentE OR st:CancelamentoAprovadO OR st:CancelamentoNegadO
        OPTIONAL MATCH (sc)-[:CANCELAMENTO_NO_CAIXA]->(cx:Caixa)
        OPTIONAL MATCH (sc)-[:CANCELAMENTO_DO_PRODUTO]->(p:Produto)
        OPTIONAL MATCH (sc)-[:SOLICITADO_POR]->(op:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
        OPTIONAL MATCH (sc)-[:DECIDIDO_POR]->(:Funcionario)-[:TEM_PESSOA]->(ger:Pessoa)
        RETURN sc.CancelamentoID AS id,
               coalesce(cx.NomeCaixa, 'Caixa 01') AS caixa,
               sc.ItemSeq AS item_seq,
               coalesce(sc.ProdutoNome, p.NomeProduto, '') AS produto,
               coalesce(op.Matricula, '') AS matricula_operador,
               coalesce(sc.OperadorNome, pes.NomeCompleto, 'Nao identificado') AS nome_operador,
               CASE
                   WHEN st:CancelamentoAprovadO THEN 'APROVADO'
                   WHEN st:CancelamentoNegadO THEN 'NEGADO'
                   ELSE 'PENDENTE'
               END AS status,
               coalesce(nullIf(sc.AutorizadoPorNome, ''), ger.NomeCompleto, '') AS autorizado_por
        """
        res = self.executar_query(query, {"req_id": req_id})
        return res[0] if res else None

    def responder_cancelamento_item(self, req_id, status, autorizado_por):
        aprovado = status.strip().upper() == "APROVADO"
        query = """
        MATCH (sc:SolicitacaoCancelamento {CancelamentoID: $req_id})
        MATCH (ca:CancelamentoAprovadO {Status: 'Aprovado'}),
              (cn:CancelamentoNegadO {Status: 'Negado'})
        OPTIONAL MATCH (st_old)-[r_old:IS_CANCELAMENTO_PENDENTE|IS_CANCELAMENTO_APROVADO|IS_CANCELAMENTO_NEGADO]->(sc)
        DELETE r_old
        SET sc.AutorizadoPorNome = $autorizado_por
        WITH sc, ca, cn
        OPTIONAL MATCH (ger:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
        WHERE toLower(pes.NomeCompleto) = toLower($autorizado_por) OR ger.Matricula = $autorizado_por
        WITH sc, ca, cn, head(collect(ger)) AS gerente
        FOREACH (_ IN CASE WHEN $aprovado THEN [1] ELSE [] END |
            CREATE (ca)-[:IS_CANCELAMENTO_APROVADO {DataHora: datetime()}]->(sc)
        )
        FOREACH (_ IN CASE WHEN NOT $aprovado THEN [1] ELSE [] END |
            CREATE (cn)-[:IS_CANCELAMENTO_NEGADO {DataHora: datetime()}]->(sc)
        )
        FOREACH (_ IN CASE WHEN gerente IS NOT NULL THEN [1] ELSE [] END |
            CREATE (sc)-[:DECIDIDO_POR {DataHora: datetime(), Decisao: $decisao}]->(gerente)
        )
        RETURN sc.CancelamentoID AS id
        """
        res = self.executar_query(query, {
            "req_id": req_id,
            "aprovado": aprovado,
            "decisao": "Aprovado" if aprovado else "Negado",
            "autorizado_por": autorizado_por,
        })
        if not res:
            return None
        return self.buscar_cancelamento_por_id(req_id)


if __name__ == "__main__":
    db = ConexaoNeo4j()
    if db.driver:
        db.setup_inicial()
        db.fechar()
