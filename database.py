import os
import re
import json
import calendar
import unicodedata
import datetime
import uuid
import hashlib
import secrets
from neo4j import GraphDatabase
from dotenv import load_dotenv
from cryptography.fernet import Fernet

load_dotenv()

RETENCAO_PDV_MESES = 12
_FUSO_BR = datetime.timezone(datetime.timedelta(hours=-3))
_MESES_PT = [
    "", "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
    "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
]


def _agora_br() -> datetime.datetime:
    return datetime.datetime.now(_FUSO_BR)


def _subtrair_meses(dt: datetime.datetime, meses: int) -> datetime.datetime:
    total = (dt.year * 12 + (dt.month - 1)) - int(meses)
    ano = total // 12
    mes = (total % 12) + 1
    dia = min(dt.day, calendar.monthrange(ano, mes)[1])
    return dt.replace(year=ano, month=mes, day=dia)


def _resolver_intervalo_auditoria(
    modo: str = "ultimos_12m",
    data_dia: str = "",
    mes=None,
    ano=None,
    data_inicio: str = "",
    data_fim: str = "",
    retencao_meses: int = RETENCAO_PDV_MESES,
):
    """Resolve filtros Dia / Mes / Ano / Periodo / Ultimos 12m em (dt_ini_iso, dt_fim_iso, descricao)."""
    m = (modo or "ultimos_12m").strip().lower()
    agora = _agora_br()

    if m == "todos":
        return None, None, "Todo o histórico operacional"

    if m == "dia":
        iso = _parse_data_validade(data_dia) or agora.strftime("%Y-%m-%d")
        d0 = datetime.date.fromisoformat(iso)
        d1 = d0 + datetime.timedelta(days=1)
        ini = f"{d0.isoformat()}T00:00:00-03:00"
        fim = f"{d1.isoformat()}T00:00:00-03:00"
        return ini, fim, f"Dia {d0.strftime('%d/%m/%Y')}"

    if m == "mes":
        a = int(ano) if ano not in (None, "", "Todos") else agora.year
        ms = int(mes) if mes not in (None, "", "Todos") else agora.month
        ms = max(1, min(12, ms))
        d0 = datetime.date(a, ms, 1)
        d1 = datetime.date(a + 1, 1, 1) if ms == 12 else datetime.date(a, ms + 1, 1)
        ini = f"{d0.isoformat()}T00:00:00-03:00"
        fim = f"{d1.isoformat()}T00:00:00-03:00"
        return ini, fim, f"{_MESES_PT[ms]}/{a}"

    if m == "ano":
        a = int(ano) if ano not in (None, "", "Todos") else agora.year
        ini = f"{a}-01-01T00:00:00-03:00"
        fim = f"{a + 1}-01-01T00:00:00-03:00"
        return ini, fim, f"Ano {a}"

    if m == "periodo":
        iso_i = _parse_data_validade(data_inicio)
        iso_f = _parse_data_validade(data_fim)
        if not iso_i and not iso_f:
            return _resolver_intervalo_auditoria("ultimos_12m", retencao_meses=retencao_meses)
        d0 = datetime.date.fromisoformat(iso_i or iso_f)
        d1 = datetime.date.fromisoformat(iso_f or iso_i)
        if d1 < d0:
            d0, d1 = d1, d0
        ini = f"{d0.isoformat()}T00:00:00-03:00"
        fim = f"{(d1 + datetime.timedelta(days=1)).isoformat()}T00:00:00-03:00"
        return ini, fim, f"{d0.strftime('%d/%m/%Y')} a {d1.strftime('%d/%m/%Y')}"

    # Padrao: ultimos_12m (janela ativa de retencao)
    corte = _subtrair_meses(agora, retencao_meses).replace(hour=0, minute=0, second=0, microsecond=0)
    amanha = (agora + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return corte.isoformat(), amanha.isoformat(), f"Últimos {retencao_meses} meses (janela ativa)"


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


def _formatar_hora_hhmm(valor) -> str:
    if not valor:
        return ""
    s = str(valor)
    m = re.search(r"T(\d{2}:\d{2})", s)
    if m:
        return m.group(1)
    m2 = re.match(r"^(\d{2}:\d{2})", s)
    return m2.group(1) if m2 else ""


def _formatar_minutos_hm(minutos, com_sinal: bool = False) -> str:
    m = int(round(float(minutos or 0)))
    sinal = ""
    if com_sinal:
        sinal = "+" if m > 0 else ("-" if m < 0 else "")
    elif m < 0:
        sinal = "-"
    ab = abs(m)
    return f"{sinal}{ab // 60}h{ab % 60:02d}"


def _parse_iso_dt_local(valor) -> datetime.datetime | None:
    if not valor:
        return None
    s = re.sub(r"\[.*?\]$", "", str(valor).strip())
    try:
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    except Exception:
        return None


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
            print(f"Banco Neo4j não localizado: {e}")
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
    # SEGURANCA (HASH DE SENHA E CRIPTOGRAFIA DO CPF)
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
    # SETUP INICIAL 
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
            c.PermissaoPDV = false,
            c.PermissaoBuscaAvancada = true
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
    # MODULO DE RH E USUARIOS 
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
        carga_horaria_diaria_min=None,
        horario_entrada_previsto="",
        genero="",
        estado_civil="",
        naturalidade="",
        data_nascimento="",
        permissoes=None,
        restaurar_permissoes_cargo=False,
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
        eh_pdv = "operador" in cargo_lower
        eh_lib = eh_gerente or "supervisor" in cargo_lower
        carga_default = 360 if eh_pdv else 480
        carga_min_param = int(carga_horaria_diaria_min) if carga_horaria_diaria_min not in (None, "") else None
        h_prev_param = (horario_entrada_previsto or "").strip()
        if h_prev_param and not re.match(r"^\d{2}:\d{2}$", h_prev_param):
            h_prev_param = ""
        dn_iso = _parse_data_validade(data_nascimento) if data_nascimento else None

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
            f.SenhaHash = coalesce($senha_hash, ''),
            f.CargaHorariaDiariaMin = toInteger(coalesce($carga_min, $carga_default)),
            f.HorarioEntradaPrevisto = CASE WHEN $h_prev <> '' THEN $h_prev ELSE '08:00' END
        ON MATCH SET
            f.Matricula = $matricula,
            f.Email = CASE WHEN $email <> '' THEN $email ELSE f.Email END,
            f.Telefone = CASE WHEN $telefone <> '' THEN $telefone ELSE f.Telefone END,
            f.SenhaHash = CASE WHEN $senha_hash IS NOT NULL THEN $senha_hash ELSE f.SenhaHash END,
            f.CargaHorariaDiariaMin = CASE WHEN $carga_min IS NOT NULL THEN toInteger($carga_min) ELSE coalesce(f.CargaHorariaDiariaMin, toInteger($carga_default)) END,
            f.HorarioEntradaPrevisto = CASE WHEN $h_prev <> '' THEN $h_prev ELSE coalesce(f.HorarioEntradaPrevisto, '08:00') END

        WITH f, c, emp, fati
        OPTIONAL MATCH (f)-[:TEM_PESSOA]->(pes_ex:Pessoa)
        FOREACH (_ IN CASE WHEN pes_ex IS NULL THEN [1] ELSE [] END |
            CREATE (pes_new:Pessoa {
                PessoaID: $novo_pid,
                PrimeiroNome: $primeiro,
                Sobrenome: $sobrenome,
                NomeCompleto: $nome,
                DataNascimento: CASE WHEN $dn_iso IS NOT NULL THEN date($dn_iso) ELSE null END,
                Genero: CASE WHEN $genero <> '' THEN $genero ELSE null END,
                EstadoCivil: CASE WHEN $estado_civil <> '' THEN $estado_civil ELSE null END,
                Naturalidade: CASE WHEN $naturalidade <> '' THEN $naturalidade ELSE null END,
                CPFHash: $cpf_hash,
                CPFCriptografado: $cpf_cript
            })
            CREATE (f)-[:TEM_PESSOA]->(pes_new)
        )
        FOREACH (_ IN CASE WHEN pes_ex IS NOT NULL THEN [1] ELSE [] END |
            SET pes_ex.PrimeiroNome = $primeiro,
                pes_ex.Sobrenome = $sobrenome,
                pes_ex.NomeCompleto = $nome,
                pes_ex.DataNascimento = CASE WHEN $dn_iso IS NOT NULL THEN date($dn_iso) ELSE pes_ex.DataNascimento END,
                pes_ex.Genero = CASE WHEN $genero <> '' THEN $genero ELSE pes_ex.Genero END,
                pes_ex.EstadoCivil = CASE WHEN $estado_civil <> '' THEN $estado_civil ELSE pes_ex.EstadoCivil END,
                pes_ex.Naturalidade = CASE WHEN $naturalidade <> '' THEN $naturalidade ELSE pes_ex.Naturalidade END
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
        res = self.executar_query(query, {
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
            "carga_min": carga_min_param,
            "carga_default": carga_default,
            "h_prev": h_prev_param,
            "dn_iso": dn_iso,
            "genero": (genero or "").strip(),
            "estado_civil": (estado_civil or "").strip(),
            "naturalidade": (naturalidade or "").strip(),
        })
        if res and (restaurar_permissoes_cargo or isinstance(permissoes, dict)):
            self.atualizar_permissoes_funcionario(
                matricula,
                permissoes=permissoes,
                restaurar_padrao_cargo=bool(restaurar_permissoes_cargo),
            )
        return res

    def atualizar_permissoes_funcionario(self, matricula, permissoes=None, restaurar_padrao_cargo=False):
        """Grava apenas excecoes individuais (override) no no (:Funcionario); igual ao Cargo fica null (heranca pura)."""
        if restaurar_padrao_cargo or not isinstance(permissoes, dict):
            self.executar_query(
                """
                MATCH (f:Funcionario {Matricula: $mat})
                SET f.PermissaoEstoque = null,
                    f.PermissaoCompras = null,
                    f.PermissaoRH = null,
                    f.PermissaoFornecedores = null,
                    f.PermissaoVendas = null,
                    f.PermissaoLiberacoes = null,
                    f.PermissaoBuscaAvancada = null
                """,
                {"mat": matricula},
            )
            return

        def _opt_bool(chave):
            if chave not in permissoes or permissoes[chave] is None:
                return None
            return bool(permissoes[chave])

        self.executar_query(
            """
            MATCH (f:Funcionario {Matricula: $mat})
            OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            SET f.PermissaoEstoque = CASE WHEN $est IS NULL OR $est = coalesce(c.PermissaoEstoque, false) THEN null ELSE $est END,
                f.PermissaoCompras = CASE WHEN $comp IS NULL OR $comp = coalesce(c.PermissaoCompras, false) THEN null ELSE $comp END,
                f.PermissaoRH = CASE WHEN $rh IS NULL OR $rh = coalesce(c.PermissaoRH, false) THEN null ELSE $rh END,
                f.PermissaoFornecedores = CASE WHEN $forn IS NULL OR $forn = coalesce(c.PermissaoFornecedores, false) THEN null ELSE $forn END,
                f.PermissaoVendas = CASE WHEN $vnd IS NULL OR $vnd = coalesce(c.PermissaoVendas, false) THEN null ELSE $vnd END,
                f.PermissaoLiberacoes = CASE WHEN $lib IS NULL OR $lib = coalesce(c.PermissaoLiberacoes, false) THEN null ELSE $lib END,
                f.PermissaoBuscaAvancada = CASE WHEN $mer IS NULL OR $mer = coalesce(c.PermissaoBuscaAvancada, false) THEN null ELSE $mer END
            """,
            {
                "mat": matricula,
                "est": _opt_bool("estoque"),
                "comp": _opt_bool("compras"),
                "rh": _opt_bool("rh"),
                "forn": _opt_bool("fornecedores"),
                "vnd": _opt_bool("vendas"),
                "lib": _opt_bool("liberacoes"),
                "mer": _opt_bool("merito"),
            },
        )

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
               coalesce(f.PermissaoEstoque, c.PermissaoEstoque, false) AS perm_estoque,
               coalesce(f.PermissaoCompras, c.PermissaoCompras, false) AS perm_compras,
               coalesce(f.PermissaoRH, c.PermissaoRH, false) AS perm_rh,
               coalesce(f.PermissaoFornecedores, c.PermissaoFornecedores, false) AS perm_fornecedores,
               coalesce(f.PermissaoVendas, c.PermissaoVendas, false) AS perm_vendas,
               coalesce(f.PermissaoLiberacoes, c.PermissaoLiberacoes, false) AS perm_liberacoes,
               coalesce(c.PermissaoPDV, false) AS perm_pdv,
               coalesce(f.PermissaoBuscaAvancada, c.PermissaoBuscaAvancada, false) AS perm_merito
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
        WHERE coalesce(f.PermissaoLiberacoes, c.PermissaoLiberacoes, false) = true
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
    # MODULO DE ESTOQUE E PRODUTOS 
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
        matricula_usuario="",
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

        WITH p, la, le, lv, ne, nr
        OPTIONAL MATCH (f_autor:Funcionario {{Matricula: $matricula_usuario}})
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
            FOREACH (__ IN CASE WHEN f_autor IS NOT NULL THEN [1] ELSE [] END |
                CREATE (l)-[:LOTE_CADASTRADO_POR {{DataHora: datetime()}}]->(f_autor)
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
            "matricula_usuario": (matricula_usuario or "").strip(),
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
        matricula_usuario="",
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
        WITH p, ne, nr, l
        OPTIONAL MATCH (f_autor:Funcionario {{Matricula: $matricula_usuario}})
        FOREACH (_ IN CASE WHEN f_autor IS NOT NULL THEN [1] ELSE [] END |
            CREATE (l)-[:LOTE_CADASTRADO_POR {{DataHora: datetime()}}]->(f_autor)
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
            "matricula_usuario": (matricula_usuario or "").strip(),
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
            OPTIONAL MATCH (l)-[r_aut:LOTE_CADASTRADO_POR]->(f_aut:Funcionario)-[:TEM_PESSOA]->(p_aut:Pessoa)
            WITH p, l,
                 coalesce(head(labels(st)), 'LoteAtivO') AS estado_grafo,
                 coalesce(po.PONumber, '') AS po_origem,
                 coalesce(p_aut.NomeCompleto, '') AS cadastrado_por,
                 coalesce(f_aut.Matricula, '') AS cadastrado_por_matricula,
                 toString(r_aut.DataHora) AS cadastrado_em
            OPTIONAL MATCH (l)-[:TEVE_PROMOCAO]->(pr:PromocaoLote)
            WITH p, l, estado_grafo, po_origem, cadastrado_por, cadastrado_por_matricula, cadastrado_em, pr
            ORDER BY pr.DataInicio ASC
            WITH p, l, estado_grafo, po_origem, cadastrado_por, cadastrado_por_matricula, cadastrado_em,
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
                   cadastrado_por AS cadastrado_por,
                   cadastrado_por_matricula AS cadastrado_por_matricula,
                   cadastrado_em AS cadastrado_em,
                   CASE WHEN l.DataEntrada IS NOT NULL
                        THEN duration.inSeconds(l.DataEntrada, coalesce(l.DataEsgotamento, datetime())).seconds
                        ELSE 0 END AS tempo_estoque_seg,
                   [x IN promos_raw WHERE x IS NOT NULL] AS promocoes
            ORDER BY l.DataValidade ASC, l.DataEntrada ASC, l.LoteID ASC
            """,
            {"codigo": codigo_barras},
        ) or []

        # Vendas agregadas por lote 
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
            lt["cadastrado_em"] = _formatar_datahora(lt.get("cadastrado_em"))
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
                   coalesce(cli.NivelFidelidade, 'Padrao') AS fidelidade,
                   toFloat(coalesce(
                       cli.DescontoPercentual,
                       CASE cli.NivelFidelidade
                           WHEN 'Ouro' THEN 8.0
                           WHEN 'Prata' THEN 5.0
                           WHEN 'Bronze' THEN 3.0
                           ELSE 0.0
                       END
                   )) AS desconto_pct,
                   coalesce(cli.Telefone, '') AS telefone
            ORDER BY (CASE WHEN cli.ClienteID = 'CLI-000' THEN 0 ELSE 1 END), cli.NomeCliente ASC
        """) or []
        return {"caixas": caixas, "clientes": clientes}

    def cadastrar_cliente_clube(self, nome, documento, nivel_fidelidade="Bronze", desconto_pct=None, telefone="", email=""):
        """Cadastra novo (:Cliente) no Clube Markt-Plus com validacao de CPF, verificacao de duplicidade e desconto."""
        nome_limpo = (nome or "").strip()
        if not nome_limpo:
            return {"erro": "Informe o nome completo do cliente."}

        doc_digitos = re.sub(r"\D", "", (documento or "").strip())
        if len(doc_digitos) == 11:
            if not self.validar_cpf(doc_digitos):
                return {"erro": f"O CPF '{documento}' não é válido. Verifique os 11 dígitos."}
            tipo_cli = "PF"
            doc_gravar = doc_digitos
        elif len(doc_digitos) == 14:
            tipo_cli = "PJ"
            doc_gravar = f"{doc_digitos[:2]}.{doc_digitos[2:5]}.{doc_digitos[5:8]}/{doc_digitos[8:12]}-{doc_digitos[12:]}"
        else:
            return {"erro": "Informe um CPF (11 dígitos) ou CNPJ (14 dígitos) válido."}

        # Verifica duplicidade por digitos normalizados
        existentes = self.executar_query(
            """
            MATCH (:ClienteS)-[:TEM_CLIENTE]->(cli:Cliente)
            WHERE cli.Documento IS NOT NULL AND cli.Documento <> ''
            RETURN cli.ClienteID AS id, cli.NomeCliente AS nome, cli.Documento AS documento,
                   coalesce(cli.NivelFidelidade, 'Padrao') AS fidelidade,
                   toFloat(coalesce(cli.DescontoPercentual, 0.0)) AS desconto_pct
            """
        ) or []
        for ex in existentes:
            if re.sub(r"\D", "", ex.get("documento") or "") == doc_digitos:
                return {"erro": f"Este CPF/CNPJ já está cadastrado no Clube para {ex['nome']} ({ex['fidelidade']} · {ex['desconto_pct']:.0f}% desc.).", "cliente_existente": ex}

        nivel = (nivel_fidelidade or "Bronze").strip()
        if nivel not in ("Bronze", "Prata", "Ouro", "Padrao"):
            nivel = "Bronze"
        mapa_desc = {"Padrao": 0.0, "Bronze": 3.0, "Prata": 5.0, "Ouro": 8.0}
        desc_val = float(desconto_pct) if desconto_pct not in (None, "") else mapa_desc[nivel]
        desc_val = max(0.0, min(50.0, round(desc_val, 2)))

        novo_cid = f"CLI-{str(uuid.uuid4())[:6].upper()}"
        res = self.executar_query(
            """
            MATCH (clis:ClienteS {Name: 'ClienteS'})
            CREATE (cli:Cliente {
                ClienteID: $cid,
                NomeCliente: $nome,
                TipoCliente: $tipo,
                Documento: $doc,
                NivelFidelidade: $nivel,
                DescontoPercentual: toFloat($desc),
                Telefone: $tel,
                Email: $email,
                DataCadastro: date()
            })
            CREATE (clis)-[:TEM_CLIENTE]->(cli)
            RETURN cli.ClienteID AS id,
                   cli.NomeCliente AS nome,
                   cli.Documento AS documento,
                   cli.NivelFidelidade AS fidelidade,
                   cli.DescontoPercentual AS desconto_pct,
                   coalesce(cli.Telefone, '') AS telefone
            """,
            {
                "cid": novo_cid,
                "nome": nome_limpo,
                "tipo": tipo_cli,
                "doc": doc_gravar,
                "nivel": nivel,
                "desc": desc_val,
                "tel": (telefone or "").strip(),
                "email": (email or "").strip(),
            },
        )
        if not res:
            return {"erro": "Falha ao gravar Cliente Clube no Neo4j."}
        return res[0]

    def verificar_permissao_pdv(self, matricula_operador):
        """
        Segregacao de Funcoes no PDV:
        Somente funcionarios ATIVOS cujo Cargo possui PermissaoPDV = true e PermissaoLiberacoes = false
        (Operador de Caixa) podem registrar vendas. Supervisores/Gerentes/Admin nao realizam vendas.
        """
        res = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario {Matricula: $mat})
            OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            RETURN coalesce(c.NomeCargo, '') AS cargo,
                   coalesce(c.PermissaoPDV, false) AS perm_pdv,
                   coalesce(c.PermissaoLiberacoes, false) AS perm_lib
            """,
            {"mat": (matricula_operador or "").strip()},
        )
        if not res:
            return False, "", "Funcionário inativo ou matrícula não localizada para operar o PDV."
        row = res[0]
        cargo = row["cargo"] or "Sem Cargo"
        if not row["perm_pdv"] or row["perm_lib"]:
            return (
                False,
                cargo,
                f"Segregação de funções: o cargo '{cargo}' não tem permissão para realizar vendas no PDV. "
                "Somente Operadores de Caixa podem registrar vendas (supervisores/gerentes atuam em liberações e gestão).",
            )
        return True, cargo, ""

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
            desc_it = float(item.get("desconto") or 0.0)
            if cod in resumo:
                resumo[cod]["quantidade"] += qtd_it
                resumo[cod]["desconto"] = round(resumo[cod]["desconto"] + desc_it, 2)
            else:
                resumo[cod] = {"codigo_barras": cod, "preco": float(item["preco"]), "quantidade": qtd_it, "desconto": round(desc_it, 2)}

        itens_cypher = []
        for seq, it in enumerate(resumo.values(), 1):
            it["seq"] = seq
            bruto_it = round(it["quantidade"] * it["preco"], 2)
            it["subtotal"] = round(max(0.0, bruto_it - it["desconto"]), 2)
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
            Desconto: toFloat(coalesce(item.desconto, 0.0)),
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

    def simular_what_if_faixas_aprovacao(self, l1_prop: float, l2_prop: float, l3_prop: float, dias_historico: int = 90):
        """
        Simulador What-If 100% Read-Only (padrao NorthWind PLUS / Marcos Pinedo):
        Ensaia em copia na memoria qual seria o impacto das faixas propostas (L1/L2/L3)
        sobre a fila aberta (NewPoS / PriorityPoS) e historico recente sem gravar nada no grafo.
        """
        try:
            p1, p2, p3 = float(l1_prop), float(l2_prop), float(l3_prop)
        except (TypeError, ValueError):
            return {"erro": "Informe valores numéricos válidos para L1, L2 e L3."}

        if not (0 < p1 < p2 < p3):
            return {"erro": "As faixas propostas devem ser estritamente contíguas: 0 < L1 < L2 < L3."}

        atuais = self.obter_faixas_aprovacao()
        a1 = float(atuais.get("L1", {}).get("limite", 5000.0))
        a2 = float(atuais.get("L2", {}).get("limite", 12500.0))
        a3 = float(atuais.get("L3", {}).get("limite", 500000.0))

        from template_loader import obter_template
        tpl = obter_template("POs Elegiveis para What-If de Faixas L1/L2/L3")
        cypher = tpl["cypher"] if tpl else """
        MATCH (st)-[r:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE|IS_APPROVED_PO_STATE|IS_SUBMITTED_PO_STATE|IS_CLOSED_PO_STATE]->(po:PedidoCompra)
        WHERE st:NewPoS OR st:PriorityPoS OR po.DataCriacao >= datetime() - duration({days: $dias_historico})
        OPTIONAL MATCH (po)-[:PO_PARA_FORNECEDOR]->(forn:Fornecedor)
        RETURN po.PONumber AS po_number,
               head(labels(st)) AS estado_grafo,
               po.ValorTotal AS valor_total,
               toString(po.DataCriacao) AS data_criacao,
               coalesce(forn.NomeFantasia, '--') AS fornecedor,
               (st:NewPoS OR st:PriorityPoS) AS em_fila_aprovacao
        ORDER BY em_fila_aprovacao DESC, po.DataCriacao DESC
        """

        def _tx_read(tx):
            return [dict(r) for r in tx.run(cypher, dias_historico=max(1, int(dias_historico or 90)))]

        with self.driver.session(database=self.database) as sess:
            snapshot = sess.execute_read(_tx_read)

        def _classificar(valor: float, estado: str, t1: float, t2: float, t3: float) -> str:
            if estado == "PriorityPoS":
                return "ACIMA_L3" if valor > t3 else "L3"
            if valor <= t1:
                return "L1"
            if valor <= t2:
                return "L2"
            if valor <= t3:
                return "L3"
            return "ACIMA_L3"

        dist_atual = {"L1": 0, "L2": 0, "L3": 0, "ACIMA_L3": 0}
        dist_prop = {"L1": 0, "L2": 0, "L3": 0, "ACIMA_L3": 0}
        dist_fila_atual = {"L1": 0, "L2": 0, "L3": 0, "ACIMA_L3": 0}
        dist_fila_prop = {"L1": 0, "L2": 0, "L3": 0, "ACIMA_L3": 0}
        impactados = []
        total_fila = 0

        for po in snapshot:
            val = float(po.get("valor_total") or 0.0)
            est = po.get("estado_grafo") or "NewPoS"
            em_fila = bool(po.get("em_fila_aprovacao"))
            alc_at = _classificar(val, est, a1, a2, a3)
            alc_pr = _classificar(val, est, p1, p2, p3)
            dist_atual[alc_at] += 1
            dist_prop[alc_pr] += 1
            if em_fila:
                total_fila += 1
                dist_fila_atual[alc_at] += 1
                dist_fila_prop[alc_pr] += 1
            if alc_at != alc_pr:
                impactados.append({
                    "po_number": po["po_number"],
                    "fornecedor": po.get("fornecedor") or "--",
                    "estado_grafo": est,
                    "em_fila_aprovacao": em_fila,
                    "valor_total": round(val, 2),
                    "alcada_atual": alc_at,
                    "alcada_proposta": alc_pr,
                    "data_criacao": _formatar_datahora(po.get("data_criacao")),
                })

        avisos = []
        if total_fila < 5:
            avisos.append(
                f"Amostra pequena na fila aberta ({total_fila} PO(s) em NewPoS/PriorityPoS): avalie também o impacto sobre o histórico de {dias_historico} dias ({len(snapshot)} POs)."
            )
        if dist_prop["ACIMA_L3"] > 0:
            avisos.append(
                f"Atenção: {dist_prop['ACIMA_L3']} PO(s) ficariam ACIMA do novo teto L3 (R$ {p3:,.2f}) e não poderiam ser aprovados sem elevar L3."
            )
        if not impactados:
            avisos.append("Nenhum PO da amostra mudaria de faixa com os valores propostos.")

        return {
            "somente_leitura": True,
            "template_utilizado": tpl["titulo"] if tpl else "fallback",
            "faixas_atuais": {"L1": a1, "L2": a2, "L3": a3},
            "faixas_propostas": {"L1": p1, "L2": p2, "L3": p3},
            "dias_historico": int(dias_historico or 90),
            "total_pos_analisados": len(snapshot),
            "total_pos_em_fila": total_fila,
            "total_pos_impactados": len(impactados),
            "distribuicao_atual": dist_atual,
            "distribuicao_proposta": dist_prop,
            "distribuicao_fila_atual": dist_fila_atual,
            "distribuicao_fila_proposta": dist_fila_prop,
            "pos_impactados": impactados,
            "premissas": [
                f"Simulação executada em cópia isolada na memória via execute_read (0 escritas no grafo vivo).",
                f"Base analisada: {total_fila} PO(s) em fila aberta (NewPoS/PriorityPoS) + histórico dos últimos {dias_historico} dias ({len(snapshot)} POs no total).",
                "POs em PriorityPoS sempre exigem aprovação direta em L3 independentemente de L1/L2.",
            ],
            "avisos": avisos,
        }

    def analisar_risco_ruptura_demanda(self, dias_janela: int = 30, dias_cobertura_extra: int = 7):
        """
        Previsao de Demanda Real & Alerta de Ruptura (inspirado em DESIGN_stuck_orders / DESIGN_priority_pos):
        Cruza velocidade real de vendas do PDV com estoque, em transito e prazo de entrega do fornecedor.
        """
        janela = max(7, min(365, int(dias_janela or 30)))
        extra = max(1, min(60, int(dias_cobertura_extra or 7)))

        from template_loader import obter_template
        tpl = obter_template("Analise de Risco de Ruptura e Demanda Real do PDV")
        cypher = tpl["cypher"] if tpl else """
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
        ORDER BY ne.Quantidade ASC, vendas_periodo DESC
        """
        rows = self.executar_query(cypher, {"dias_janela": janela}) or []

        itens = []
        por_fornecedor = {}
        contadores = {"CRITICO": 0, "ALERTA": 0, "SEGURO": 0}

        for r in rows:
            est = int(r.get("estoque") or 0)
            em_po = int(r.get("em_pedido") or 0)
            est_min = int(r.get("estoque_minimo") or 10)
            prazo = max(1, int(r.get("prazo_entrega_dias") or 3))
            vendas = int(r.get("vendas_periodo") or 0)
            custo = round(float(r.get("custo_unitario") or 10.0), 2)

            media_dia = round(vendas / float(janela), 2)
            # Se nao houve venda na janela mas esta zerado/baixo, estima taxa minima pela politica de estoque minimo
            media_efetiva = media_dia if media_dia > 0 else (round(est_min / 15.0, 2) if est <= est_min else 0.0)
            dias_cob = round(est / media_efetiva, 1) if media_efetiva > 0 else 999.0
            dias_cob_po = round((est + em_po) / media_efetiva, 1) if media_efetiva > 0 else 999.0

            horizonte = prazo + extra
            demanda_alvo = int(round(media_efetiva * horizonte))
            alvo_total = max(demanda_alvo, est_min * 2) if (est == 0 or dias_cob <= horizonte) else demanda_alvo
            qtd_sug = max(0, alvo_total - (est + em_po))
            if est == 0 and qtd_sug == 0:
                qtd_sug = max(10, est_min)

            if est <= 0 or (media_efetiva > 0 and dias_cob <= prazo):
                risco = "CRITICO"
            elif est <= est_min or (media_efetiva > 0 and dias_cob <= horizonte):
                risco = "ALERTA"
            else:
                risco = "SEGURO"

            contadores[risco] += 1
            item = {
                "codigo": r["codigo"],
                "nome": r["nome"],
                "setor": r["setor"],
                "estado_grafo": r["estado_grafo"],
                "estoque": est,
                "em_pedido": em_po,
                "estoque_minimo": est_min,
                "vendas_periodo": vendas,
                "media_diaria": media_dia,
                "prazo_entrega_dias": prazo,
                "dias_cobertura": None if dias_cob >= 999.0 else dias_cob,
                "dias_cobertura_com_po": None if dias_cob_po >= 999.0 else dias_cob_po,
                "risco": risco,
                "recomenda_prioritario": risco == "CRITICO",
                "qtd_sugerida_demanda": qtd_sug,
                "custo_unitario": custo,
                "fornecedor_id": r["fornecedor_id"],
                "fornecedor_nome": r["fornecedor_nome"],
            }
            itens.append(item)

            if risco in ("CRITICO", "ALERTA") and qtd_sug > 0 and r["fornecedor_id"]:
                fid = r["fornecedor_id"]
                grp = por_fornecedor.setdefault(
                    fid,
                    {
                        "fornecedor_id": fid,
                        "fornecedor_nome": r["fornecedor_nome"],
                        "prazo_entrega_dias": prazo,
                        "tem_critico": False,
                        "total_estimado": 0.0,
                        "itens": [],
                    },
                )
                if risco == "CRITICO":
                    grp["tem_critico"] = True
                sub = round(qtd_sug * custo, 2)
                grp["total_estimado"] = round(grp["total_estimado"] + sub, 2)
                grp["itens"].append(item)

        ordem_risco = {"CRITICO": 0, "ALERTA": 1, "SEGURO": 2}
        itens.sort(key=lambda x: (ordem_risco[x["risco"]], x["dias_cobertura"] if x["dias_cobertura"] is not None else 9999.0, x["estoque"]))
        grupos = sorted(por_fornecedor.values(), key=lambda g: (0 if g["tem_critico"] else 1, -g["total_estimado"]))

        return {
            "dias_janela": janela,
            "dias_cobertura_extra": extra,
            "resumo": contadores,
            "grupos_fornecedor": grupos,
            "produtos": itens,
        }

    def recomendar_cross_sell_pdv(self, codigos_carrinho=None, cliente_id: str = "CLI-000", limite: int = 4):
        """
        Motor de Recomendacao Cross-Sell + Giro FEFO no PDV (inspirado no Recommendation Engine do NorthWind PLUS):
        Combina co-ocorrencia em cestas de compra, afinidade do Cliente Clube e lotes em promocao/validade proxima.
        """
        cods = [c.strip() for c in (codigos_carrinho or []) if c and c.strip()]
        cid = (cliente_id or "CLI-000").strip() or "CLI-000"
        lim = max(1, min(8, int(limite or 4)))

        from template_loader import obter_template
        tpl = obter_template("Motor de Recomendacao Cross-Sell e Giro FEFO no PDV")
        cypher = tpl["cypher"] if tpl else """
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
        LIMIT $limite
        """
        rows = self.executar_query(cypher, {"codigos_carrinho": cods, "cliente_id": cid, "limite": lim}) or []

        # Fallback: se carrinho vazio e nao ha lotes vencendo/em promocao, retorna top vendidos disponiveis
        if not rows:
            rows = self.executar_query(
                """
                MATCH (st)-[:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO]->(rec:Produto)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
                WHERE ne.Quantidade > 0 AND NOT rec.CodigoBarras IN $codigos_carrinho
                OPTIONAL MATCH (rec)<-[it:CONTEM_ITEM]-(:Venda)
                RETURN rec.CodigoBarras AS codigo,
                       rec.NomeProduto AS nome,
                       toFloat(rec.PrecoUnitario) AS preco,
                       ne.Quantidade AS estoque,
                       0 AS co_ocorrencias,
                       0 AS afinidade_cliente,
                       false AS em_promocao,
                       null AS lote_validade,
                       coalesce(sum(it.Quantidade), 1) AS score
                ORDER BY score DESC
                LIMIT $limite
                """,
                {"codigos_carrinho": cods, "limite": lim},
            ) or []

        recomendacoes = []
        for r in rows:
            co = int(r.get("co_ocorrencias") or 0)
            af = int(r.get("afinidade_cliente") or 0)
            promo = bool(r.get("em_promocao"))
            val = _formatar_data_br(r.get("lote_validade"))
            if co > 0 and promo:
                motivo = f"🛒 Combina com a cesta ({co}x) + 🏷️ Promoção"
            elif co > 0:
                motivo = f"🛒 Quem levou estes itens também levou ({co}x)"
            elif af > 0:
                motivo = f"⭐ Favorito do Cliente Clube ({af} compra(s))"
            elif promo:
                motivo = "🏷️ Lote em Promoção FEFO"
            elif val:
                motivo = f"⏳ Giro FEFO (val. {val})"
            else:
                motivo = "🔥 Mais vendido da loja"

            recomendacoes.append({
                "codigo": r["codigo"],
                "nome": r["nome"],
                "preco": round(float(r.get("preco") or 0.0), 2),
                "estoque": int(r.get("estoque") or 0),
                "em_promocao": promo,
                "lote_validade": val,
                "co_ocorrencias": co,
                "afinidade_cliente": af,
                "score": int(r.get("score") or 0),
                "motivo": motivo,
            })
        return recomendacoes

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
                r["proximo_nivel"] = "GERENTE_COMPRAS"
                r["proxima_etapa"] = "Aprovado · Aguardando Gerente de Compras submeter ao fornecedor"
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
            if nome_cargo not in ("Gerente de Compras", "Gerente Geral", "Administrador"):
                return {"erro": f"Somente Gerente de Compras ou Gerência Geral pode submeter POs ao fornecedor (seu cargo: {nome_cargo})."}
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
                WITH po, la, f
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
                WITH po, la, f, it, p, ne, np, nr, $lotes_map[p.CodigoBarras] AS lm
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
                CREATE (l)-[:LOTE_CADASTRADO_POR {{DataHora: datetime()}}]->(f)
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
        if not verif or verif[0]["cargo"] not in ("Administrador", "Gerente Geral", "Gerente de Compras"):
            return {"erro": "Acesso negado: somente Gerente Geral, Gerente de Compras (ou Administrador) pode alterar a política de faixas L1/L2/L3."}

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

    def listar_historico_vendas(
        self,
        termo_busca="",
        filtro_caixa="Todos",
        filtro_pagamento="Todos",
        filtro_estado="Todos",
        modo_periodo="ultimos_12m",
        data_dia="",
        mes=None,
        ano=None,
        data_inicio="",
        data_fim="",
    ):
        pg_norm = "Todos" if (not filtro_pagamento or filtro_pagamento == "Todos") else _normalizar_forma_pagamento(filtro_pagamento)
        dt_ini, dt_fim, _ = _resolver_intervalo_auditoria(
            modo=modo_periodo,
            data_dia=data_dia,
            mes=mes,
            ano=ano,
            data_inicio=data_inicio,
            data_fim=data_fim,
        )
        query = """
        MATCH (st)-[]->(v:Venda)-[:REALIZADA_POR]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
        WHERE (st:VendaConcluidA OR st:VendaCanceladA)
          AND ($dt_ini IS NULL OR v.DataHora >= datetime($dt_ini))
          AND ($dt_fim IS NULL OR v.DataHora < datetime($dt_fim))
        MATCH (v)-[:NO_CAIXA]->(cx:Caixa)
        MATCH (v)-[:PAGO_COM]->(pg:FormaPagamento)
        OPTIONAL MATCH (v)-[:VENDA_PARA_CLIENTE]->(cli:Cliente)
        WITH v,
             head(collect(DISTINCT head(labels(st)))) AS estado,
             head(collect(DISTINCT pes.NomeCompleto)) AS operador,
             head(collect(DISTINCT cx.NomeCaixa)) AS caixa,
             head(collect(DISTINCT pg.NomeFormaPagamento)) AS pagamento,
             head(collect(DISTINCT cli.NomeCliente)) AS nome_cli
        WHERE (
            toLower(v.Cupom) CONTAINS toLower($busca)
            OR toLower(coalesce(operador, '')) CONTAINS toLower($busca)
            OR toLower(coalesce(nome_cli, '')) CONTAINS toLower($busca)
        )
          AND ($caixa = 'Todos' OR caixa = $caixa)
          AND ($pagamento = 'Todos' OR pagamento = $pagamento)
          AND ($estado = 'Todos' OR estado = $estado)
        RETURN v.VendaID AS venda_id,
               v.Cupom AS cupom,
               v.DataHora AS data,
               v.Total AS total,
               pagamento AS pagamento,
               operador AS operador,
               caixa AS caixa,
               coalesce(nome_cli, 'Consumidor Final') AS cliente,
               estado AS estado_grafo
        ORDER BY v.DataHora DESC
        """
        resultado = self.executar_query(query, {
            "busca": termo_busca or "",
            "caixa": filtro_caixa or "Todos",
            "pagamento": pg_norm,
            "estado": filtro_estado or "Todos",
            "dt_ini": dt_ini,
            "dt_fim": dt_fim,
        }) or []
        for r in resultado:
            r["data"] = _formatar_datahora(r.get("data"))
        return resultado

    def obter_opcoes_e_kpis_vendas(
        self,
        modo_periodo="ultimos_12m",
        data_dia="",
        mes=None,
        ano=None,
        data_inicio="",
        data_fim="",
    ):
        dt_ini, dt_fim, periodo_desc = _resolver_intervalo_auditoria(
            modo=modo_periodo,
            data_dia=data_dia,
            mes=mes,
            ano=ano,
            data_inicio=data_inicio,
            data_fim=data_fim,
        )
        caixas = self.executar_query(
            "MATCH (cx:Caixa) RETURN cx.NomeCaixa AS nome ORDER BY cx.NomeCaixa"
        ) or []
        formas = self.executar_query(
            "MATCH (:FormaPagamentoS)-[:TEM_FORMA_PAGAMENTO]->(pg:FormaPagamento) RETURN pg.NomeFormaPagamento AS nome ORDER BY pg.NomeFormaPagamento"
        ) or []
        kpi_v = self.executar_query(
            """
            MATCH (st)-[]->(v:Venda)
            WHERE (st:VendaConcluidA OR st:VendaCanceladA)
              AND ($dt_ini IS NULL OR v.DataHora >= datetime($dt_ini))
              AND ($dt_fim IS NULL OR v.DataHora < datetime($dt_fim))
            WITH DISTINCT v, head(labels(st)) AS estado
            RETURN count(CASE WHEN estado = 'VendaConcluidA' THEN 1 END) AS concluidas,
                   count(CASE WHEN estado = 'VendaCanceladA' THEN 1 END) AS canceladas,
                   round(sum(CASE WHEN estado = 'VendaConcluidA' THEN v.Total ELSE 0 END), 2) AS faturamento
            """,
            {"dt_ini": dt_ini, "dt_fim": dt_fim},
        )
        kpi_c = self.executar_query(
            """
            MATCH (st)-[]->(sc:SolicitacaoCancelamento)
            WHERE (st:CancelamentoPendentE OR st:CancelamentoAprovadO OR st:CancelamentoNegadO)
              AND ($dt_ini IS NULL OR sc.DataHora >= datetime($dt_ini))
              AND ($dt_fim IS NULL OR sc.DataHora < datetime($dt_fim))
            RETURN count(DISTINCT sc) AS total_cancelamentos
            """,
            {"dt_ini": dt_ini, "dt_fim": dt_fim},
        )
        anos_rows = self.executar_query(
            """
            CALL () {
                MATCH (v:Venda) RETURN v.DataHora.year AS ano
                UNION
                MATCH (sc:SolicitacaoCancelamento) RETURN sc.DataHora.year AS ano
                UNION
                MATCH (rm:ResumoMensalPDV) RETURN rm.Ano AS ano
            }
            RETURN DISTINCT ano ORDER BY ano DESC
            """
        ) or []
        ano_atual = _agora_br().year
        anos_set = {ano_atual}
        for r in anos_rows:
            if r.get("ano"):
                anos_set.add(int(r["ano"]))
        anos_disponiveis = sorted(anos_set, reverse=True)

        # Indicadores rapidos de retencao 12 meses
        agora = _agora_br()
        dt_corte = _subtrair_meses(agora, RETENCAO_PDV_MESES).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        dt_alerta = _subtrair_meses(agora, RETENCAO_PDV_MESES - 1).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        ret_info = self.executar_query(
            """
            OPTIONAL MATCH (v_venc:Venda) WHERE v_venc.DataHora < datetime($dt_corte)
            WITH count(DISTINCT v_venc) AS v_vencidas
            OPTIONAL MATCH (v_prox:Venda) WHERE v_prox.DataHora >= datetime($dt_corte) AND v_prox.DataHora < datetime($dt_alerta)
            WITH v_vencidas, count(DISTINCT v_prox) AS v_expirando
            OPTIONAL MATCH (sc_venc:SolicitacaoCancelamento) WHERE sc_venc.DataHora < datetime($dt_corte)
            RETURN v_vencidas, v_expirando, count(DISTINCT sc_venc) AS c_vencidos
            """,
            {"dt_corte": dt_corte, "dt_alerta": dt_alerta},
        )
        ri = ret_info[0] if ret_info else {}

        kv = kpi_v[0] if kpi_v else {"concluidas": 0, "canceladas": 0, "faturamento": 0.0}
        conc = int(kv["concluidas"] or 0)
        fat = float(kv["faturamento"] or 0.0)
        return {
            "caixas": [c["nome"] for c in caixas],
            "formas_pagamento": [f["nome"] for f in formas],
            "anos_disponiveis": anos_disponiveis,
            "periodo_descricao": periodo_desc,
            "retencao": {
                "meses": RETENCAO_PDV_MESES,
                "data_corte": _formatar_data_br(dt_corte),
                "vencidos_12m": int(ri.get("v_vencidas") or 0) + int(ri.get("c_vencidos") or 0),
                "expirando_30d": int(ri.get("v_expirando") or 0),
            },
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

    def listar_auditoria_cancelamentos(
        self,
        filtro_estado="Todos",
        termo_busca="",
        modo_periodo="ultimos_12m",
        data_dia="",
        mes=None,
        ano=None,
        data_inicio="",
        data_fim="",
    ):
        dt_ini, dt_fim, _ = _resolver_intervalo_auditoria(
            modo=modo_periodo,
            data_dia=data_dia,
            mes=mes,
            ano=ano,
            data_inicio=data_inicio,
            data_fim=data_fim,
        )
        query = """
        MATCH (st)-[]->(sc:SolicitacaoCancelamento)
        WHERE (st:CancelamentoPendentE OR st:CancelamentoAprovadO OR st:CancelamentoNegadO)
          AND ($dt_ini IS NULL OR sc.DataHora >= datetime($dt_ini))
          AND ($dt_fim IS NULL OR sc.DataHora < datetime($dt_fim))
        WITH sc, head(collect(DISTINCT head(labels(st)))) AS estado
        WHERE $estado = 'Todos' OR estado = $estado
        OPTIONAL MATCH (sc)-[:CANCELAMENTO_NA_VENDA]->(v:Venda)
        OPTIONAL MATCH (sc)-[:CANCELAMENTO_NO_CAIXA]->(cx:Caixa)
        OPTIONAL MATCH (sc)-[:CANCELAMENTO_DO_PRODUTO]->(p:Produto)
        OPTIONAL MATCH (sc)-[:SOLICITADO_POR]->(:Funcionario)-[:TEM_PESSOA]->(op:Pessoa)
        OPTIONAL MATCH (sc)-[rdec:DECIDIDO_POR]->(:Funcionario)-[:TEM_PESSOA]->(ger:Pessoa)
        WITH sc, estado,
             head(collect(DISTINCT v.Cupom)) AS v_cupom,
             head(collect(DISTINCT cx.NomeCaixa)) AS cx_nome,
             head(collect(DISTINCT p.NomeProduto)) AS p_nome,
             head(collect(DISTINCT op.NomeCompleto)) AS op_nome,
             head(collect(DISTINCT ger.NomeCompleto)) AS ger_nome
        WITH sc, estado,
             coalesce(v_cupom, '--') AS cupom,
             coalesce(cx_nome, 'Caixa 01') AS caixa,
             coalesce(sc.ProdutoNome, p_nome, '--') AS produto,
             coalesce(sc.OperadorNome, op_nome, '--') AS operador,
             coalesce(nullIf(sc.AutorizadoPorNome, ''), ger_nome, '--') AS decisor
        WHERE $busca = ''
           OR toLower(sc.CancelamentoID) CONTAINS toLower($busca)
           OR toLower(cupom) CONTAINS toLower($busca)
           OR toLower(produto) CONTAINS toLower($busca)
           OR toLower(operador) CONTAINS toLower($busca)
           OR toLower(decisor) CONTAINS toLower($busca)
        RETURN sc.CancelamentoID AS id,
               cupom AS cupom,
               caixa AS caixa,
               sc.ItemSeq AS item_seq,
               produto AS produto,
               operador AS operador,
               decisor AS decisor,
               sc.TipoAutorizacao AS tipo,
               coalesce(sc.Motivo, '') AS motivo,
               toString(sc.DataHora) AS data,
               estado AS estado_grafo
        ORDER BY sc.DataHora DESC
        """
        rows = self.executar_query(
            query,
            {
                "estado": filtro_estado or "Todos",
                "busca": (termo_busca or "").strip(),
                "dt_ini": dt_ini,
                "dt_fim": dt_fim,
            },
        ) or []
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
    # POLITICA DE RETENCAO 12 MESES E EXPURGO AUTOMATICO DOS PDVs
    # ==========================================

    def obter_status_retencao_pdv(self, retencao_meses: int = RETENCAO_PDV_MESES):
        """Retorna diagnostico completo da janela de 12 meses, resumos mensais e historico de expurgos."""
        meses = max(1, int(retencao_meses or RETENCAO_PDV_MESES))
        agora = _agora_br()
        dt_corte = _subtrair_meses(agora, meses).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        dt_alerta = _subtrair_meses(agora, max(1, meses - 1)).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()

        stats_v = self.executar_query(
            """
            OPTIONAL MATCH (v:Venda)
            WITH collect(v) AS vendas
            RETURN size(vendas) AS total,
                   size([x IN vendas WHERE x.DataHora < datetime($dt_corte)]) AS vencidas,
                   size([x IN vendas WHERE x.DataHora >= datetime($dt_corte) AND x.DataHora < datetime($dt_alerta)]) AS expirando_30d,
                   toString(reduce(mn = null, x IN vendas | CASE WHEN mn IS NULL OR x.DataHora < mn THEN x.DataHora ELSE mn END)) AS mais_antiga,
                   toString(reduce(mx = null, x IN vendas | CASE WHEN mx IS NULL OR x.DataHora > mx THEN x.DataHora ELSE mx END)) AS mais_recente
            """,
            {"dt_corte": dt_corte, "dt_alerta": dt_alerta},
        )
        sv = stats_v[0] if stats_v else {}

        stats_c = self.executar_query(
            """
            OPTIONAL MATCH (sc:SolicitacaoCancelamento)
            WITH collect(sc) AS cancs
            RETURN size(cancs) AS total,
                   size([x IN cancs WHERE x.DataHora < datetime($dt_corte)]) AS vencidos,
                   size([x IN cancs WHERE x.DataHora >= datetime($dt_corte) AND x.DataHora < datetime($dt_alerta)]) AS expirando_30d
            """,
            {"dt_corte": dt_corte, "dt_alerta": dt_alerta},
        )
        sc = stats_c[0] if stats_c else {}

        resumos = self.executar_query(
            """
            MATCH (rm:ResumoMensalPDV)
            RETURN rm.AnoMes AS ano_mes,
                   rm.Ano AS ano,
                   rm.Mes AS mes,
                   rm.VendasConcluidas AS concluidas,
                   rm.VendasCanceladas AS canceladas,
                   rm.Faturamento AS faturamento,
                   rm.TicketMedio AS ticket_medio,
                   rm.CancelamentosItem AS cancelamentos_item,
                   coalesce(rm.ArquivoMorto, '') AS arquivo_morto,
                   toString(rm.ConsolidadoEm) AS consolidado_em
            ORDER BY rm.AnoMes DESC
            """
        ) or []
        for r in resumos:
            r["consolidado_em"] = _formatar_datahora(r.get("consolidado_em"))

        historico = self.executar_query(
            """
            MATCH (er:ExpurgoRetencao)
            RETURN er.ExpurgoID AS id,
                   toString(er.DataHora) AS data_hora,
                   er.RetencaoMeses AS retencao_meses,
                   toString(er.DataCorte) AS data_corte,
                   er.VendasRemovidas AS vendas_removidas,
                   er.CancelamentosRemovidos AS cancelamentos_removidos,
                   er.MesesConsolidados AS meses_consolidados,
                   er.Origem AS origem,
                   er.Responsavel AS responsavel,
                   coalesce(er.ArquivoMorto, '') AS arquivo_morto
            ORDER BY er.DataHora DESC
            LIMIT 30
            """
        ) or []
        for h in historico:
            h["data_hora"] = _formatar_datahora(h.get("data_hora"))
            h["data_corte"] = _formatar_data_br(h.get("data_corte"))

        return {
            "retencao_meses": meses,
            "data_corte": _formatar_data_br(dt_corte),
            "data_corte_iso": dt_corte,
            "vendas_ativas": int(sv.get("total") or 0),
            "vendas_vencidas": int(sv.get("vencidas") or 0),
            "cancelamentos_ativos": int(sc.get("total") or 0),
            "cancelamentos_vencidos": int(sc.get("vencidos") or 0),
            "expirando_30d": int(sv.get("expirando_30d") or 0) + int(sc.get("expirando_30d") or 0),
            "venda_mais_antiga": _formatar_datahora(sv.get("mais_antiga")) or "--",
            "venda_mais_recente": _formatar_datahora(sv.get("mais_recente")) or "--",
            "resumos_mensais": resumos,
            "historico_expurgos": historico,
        }

    def executar_expurgo_retencao_pdv(
        self,
        retencao_meses: int = RETENCAO_PDV_MESES,
        origem: str = "AUTOMATICO",
        responsavel: str = "Sistema (Retencao 12M)",
        matricula_responsavel: str = "",
        simulacao: bool = False,
        pasta_arquivo: str = None,
    ):
        """
        Expurgo automatico de 12 meses para registros operacionais dos PDVs:
        1. Seleciona (:Venda) e (:SolicitacaoCancelamento) com DataHora < hoje - 12 meses.
        2. Consolida resumo mensal imutavel (:ResumoMensalPDV) no grafo.
        3. Salva arquivo morto auditavel (JSON) em arquivos_expurgados_pdv/ para fins fiscais.
        4. Deleta automaticamente os nos operacionais vencidos (> 12 meses) do grafo.
        5. Registra evento de auditoria (:ExpurgoRetencao).
        """
        meses = max(1, int(retencao_meses or RETENCAO_PDV_MESES))
        agora = _agora_br()
        dt_corte = _subtrair_meses(agora, meses).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()

        vendas_vencidas = self.executar_query(
            """
            MATCH (st)-[]->(v:Venda)
            WHERE (st:VendaConcluidA OR st:VendaCanceladA)
              AND v.DataHora < datetime($dt_corte)
            OPTIONAL MATCH (v)-[:REALIZADA_POR]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
            OPTIONAL MATCH (v)-[:NO_CAIXA]->(cx:Caixa)
            OPTIONAL MATCH (v)-[:PAGO_COM]->(pg:FormaPagamento)
            OPTIONAL MATCH (v)-[:VENDA_PARA_CLIENTE]->(cli:Cliente)
            OPTIONAL MATCH (v)-[ci:CONTEM_ITEM]->(p:Produto)
            WITH v,
                 head(collect(DISTINCT head(labels(st)))) AS estado,
                 head(collect(DISTINCT f.Matricula)) AS matricula_operador,
                 head(collect(DISTINCT pes.NomeCompleto)) AS operador,
                 head(collect(DISTINCT cx.NomeCaixa)) AS caixa,
                 head(collect(DISTINCT pg.NomeFormaPagamento)) AS pagamento,
                 head(collect(DISTINCT cli.NomeCliente)) AS cliente,
                 collect(CASE WHEN p IS NOT NULL THEN {
                     item_seq: ci.ItemSeq,
                     codigo: p.CodigoBarras,
                     produto: p.NomeProduto,
                     quantidade: ci.Quantidade,
                     preco_unitario: ci.PrecoUnitario,
                     desconto: coalesce(ci.Desconto, 0.0),
                     subtotal: coalesce(ci.Subtotal, ci.Quantidade * ci.PrecoUnitario)
                 } END) AS itens_raw
            RETURN v.VendaID AS venda_id,
                   v.Cupom AS cupom,
                   toString(v.DataHora) AS data_hora,
                   v.DataHora.year AS ano,
                   v.DataHora.month AS mes,
                   v.Total AS total,
                   estado AS estado,
                   coalesce(matricula_operador, '') AS matricula_operador,
                   coalesce(operador, '') AS operador,
                   coalesce(caixa, '') AS caixa,
                   coalesce(pagamento, '') AS pagamento,
                   coalesce(cliente, 'Consumidor Final') AS cliente,
                   [it IN itens_raw WHERE it IS NOT NULL] AS itens
            ORDER BY v.DataHora ASC
            """,
            {"dt_corte": dt_corte},
        ) or []

        cancs_vencidos = self.executar_query(
            """
            MATCH (sc:SolicitacaoCancelamento)
            OPTIONAL MATCH (sc)-[:CANCELAMENTO_NA_VENDA]->(v:Venda)
            WHERE sc.DataHora < datetime($dt_corte)
               OR (v IS NOT NULL AND v.DataHora < datetime($dt_corte))
            OPTIONAL MATCH (st)-[]->(sc)
            WHERE st:CancelamentoPendentE OR st:CancelamentoAprovadO OR st:CancelamentoNegadO
            OPTIONAL MATCH (sc)-[:CANCELAMENTO_NO_CAIXA]->(cx:Caixa)
            OPTIONAL MATCH (sc)-[:CANCELAMENTO_DO_PRODUTO]->(p:Produto)
            WITH DISTINCT sc,
                 head(collect(DISTINCT head(labels(st)))) AS estado,
                 head(collect(DISTINCT v.Cupom)) AS cupom,
                 head(collect(DISTINCT cx.NomeCaixa)) AS caixa,
                 head(collect(DISTINCT p.NomeProduto)) AS p_nome
            RETURN sc.CancelamentoID AS id,
                   toString(sc.DataHora) AS data_hora,
                   sc.DataHora.year AS ano,
                   sc.DataHora.month AS mes,
                   coalesce(cupom, '--') AS cupom,
                   coalesce(caixa, 'Caixa 01') AS caixa,
                   sc.ItemSeq AS item_seq,
                   coalesce(sc.ProdutoNome, p_nome, '--') AS produto,
                   coalesce(sc.OperadorNome, '--') AS operador,
                   coalesce(sc.AutorizadoPorNome, '--') AS decisor,
                   sc.TipoAutorizacao AS tipo,
                   coalesce(sc.Motivo, '') AS motivo,
                   coalesce(estado, 'CancelamentoPendentE') AS estado
            ORDER BY sc.DataHora ASC
            """,
            {"dt_corte": dt_corte},
        ) or []

        # Agrupa por AnoMes para resumo mensal
        por_mes = {}
        for v in vendas_vencidas:
            ano = int(v["ano"])
            mes = int(v["mes"])
            chave = f"{ano:04d}-{mes:02d}"
            b = por_mes.setdefault(chave, {"ano": ano, "mes": mes, "concluidas": 0, "canceladas": 0, "faturamento": 0.0, "cancelamentos_item": 0})
            if v["estado"] == "VendaConcluidA":
                b["concluidas"] += 1
                b["faturamento"] += float(v["total"] or 0.0)
            else:
                b["canceladas"] += 1

        for c in cancs_vencidos:
            ano = int(c["ano"])
            mes = int(c["mes"])
            chave = f"{ano:04d}-{mes:02d}"
            b = por_mes.setdefault(chave, {"ano": ano, "mes": mes, "concluidas": 0, "canceladas": 0, "faturamento": 0.0, "cancelamentos_item": 0})
            b["cancelamentos_item"] += 1

        if simulacao:
            return {
                "simulacao": True,
                "retencao_meses": meses,
                "data_corte": _formatar_data_br(dt_corte),
                "vendas_elegiveis": len(vendas_vencidas),
                "cancelamentos_elegiveis": len(cancs_vencidos),
                "meses_afetados": sorted(por_mes.keys()),
                "mensagem": (
                    f"Simulação concluída: {len(vendas_vencidas)} venda(s) e {len(cancs_vencidos)} cancelamento(s) "
                    f"anteriores a {_formatar_data_br(dt_corte)} seriam arquivados e removidos."
                ),
            }

        if not vendas_vencidas and not cancs_vencidos:
            return {
                "simulacao": False,
                "executado": False,
                "retencao_meses": meses,
                "data_corte": _formatar_data_br(dt_corte),
                "vendas_removidas": 0,
                "cancelamentos_removidos": 0,
                "meses_consolidados": 0,
                "arquivo_morto": "",
                "mensagem": f"Nenhum registro de PDV anterior a {_formatar_data_br(dt_corte)} (janela de {meses} meses já está limpa).",
            }

        # 1. Salva arquivo morto auditavel (JSON) antes de deletar do grafo
        expurgo_id = f"EXP-{agora.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:5].upper()}"
        base_dir = pasta_arquivo or os.path.join(os.path.dirname(os.path.abspath(__file__)), "arquivos_expurgados_pdv")
        os.makedirs(base_dir, exist_ok=True)
        nome_arq = f"expurgo_pdv_{agora.strftime('%Y%m%d_%H%M%S')}_{expurgo_id}.json"
        caminho_arq = os.path.join(base_dir, nome_arq)

        payload_arquivo = {
            "expurgo_id": expurgo_id,
            "gerado_em": agora.isoformat(),
            "retencao_meses": meses,
            "data_corte": dt_corte,
            "origem": origem,
            "responsavel": responsavel,
            "resumo_por_mes": por_mes,
            "vendas_expurgadas": vendas_vencidas,
            "cancelamentos_expurgados": cancs_vencidos,
        }
        with open(caminho_arq, "w", encoding="utf-8") as fp:
            json.dump(payload_arquivo, fp, ensure_ascii=False, indent=2)

        # 2. Consolida (:ResumoMensalPDV) no grafo (soma com eventual resumo ja existente no mesmo AnoMes)
        for chave, dados in sorted(por_mes.items()):
            self.executar_query(
                """
                MATCH (e:Empresa)
                WITH head(collect(e)) AS emp
                MERGE (rm:ResumoMensalPDV {AnoMes: $ano_mes})
                ON CREATE SET
                    rm.Ano = $ano,
                    rm.Mes = $mes,
                    rm.VendasConcluidas = $conc,
                    rm.VendasCanceladas = $canc,
                    rm.Faturamento = round($fat, 2),
                    rm.TicketMedio = CASE WHEN $conc > 0 THEN round($fat / $conc, 2) ELSE 0.0 END,
                    rm.CancelamentosItem = $canc_item,
                    rm.ArquivoMorto = $arquivo,
                    rm.ConsolidadoEm = datetime()
                ON MATCH SET
                    rm.VendasConcluidas = rm.VendasConcluidas + $conc,
                    rm.VendasCanceladas = rm.VendasCanceladas + $canc,
                    rm.Faturamento = round(rm.Faturamento + $fat, 2),
                    rm.TicketMedio = CASE
                        WHEN (rm.VendasConcluidas + $conc) > 0
                        THEN round((rm.Faturamento + $fat) / (rm.VendasConcluidas + $conc), 2)
                        ELSE 0.0
                    END,
                    rm.CancelamentosItem = rm.CancelamentosItem + $canc_item,
                    rm.ArquivoMorto = $arquivo,
                    rm.ConsolidadoEm = datetime()
                WITH emp, rm
                WHERE emp IS NOT NULL
                MERGE (emp)-[:TEM_RESUMO_MENSAL_PDV]->(rm)
                """,
                {
                    "ano_mes": chave,
                    "ano": int(dados["ano"]),
                    "mes": int(dados["mes"]),
                    "conc": int(dados["concluidas"]),
                    "canc": int(dados["canceladas"]),
                    "fat": round(float(dados["faturamento"]), 2),
                    "canc_item": int(dados["cancelamentos_item"]),
                    "arquivo": nome_arq,
                },
            )

        # 3. Deleta os nos operacionais vencidos (> 12 meses) do grafo
        canc_ids = [c["id"] for c in cancs_vencidos]
        venda_ids = [v["venda_id"] for v in vendas_vencidas]

        if canc_ids:
            self.executar_query(
                """
                UNWIND $ids AS cid
                MATCH (sc:SolicitacaoCancelamento {CancelamentoID: cid})
                DETACH DELETE sc
                """,
                {"ids": canc_ids},
            )

        if venda_ids:
            self.executar_query(
                """
                UNWIND $ids AS vid
                MATCH (v:Venda {VendaID: vid})
                DETACH DELETE v
                """,
                {"ids": venda_ids},
            )

        # 4. Grava log de auditoria imutavel (:ExpurgoRetencao)
        self.executar_query(
            """
            MATCH (e:Empresa)
            WITH head(collect(e)) AS emp
            CREATE (er:ExpurgoRetencao {
                ExpurgoID: $eid,
                DataHora: datetime(),
                RetencaoMeses: $meses,
                DataCorte: datetime($dt_corte),
                VendasRemovidas: $v_rem,
                CancelamentosRemovidos: $c_rem,
                MesesConsolidados: $m_cons,
                Origem: $origem,
                Responsavel: $resp,
                ArquivoMorto: $arquivo
            })
            FOREACH (_ IN CASE WHEN emp IS NOT NULL THEN [1] ELSE [] END |
                CREATE (emp)-[:REGISTROU_EXPURGO_RETENCAO]->(er)
            )
            WITH er
            OPTIONAL MATCH (f:Funcionario {Matricula: $mat})
            FOREACH (_ IN CASE WHEN f IS NOT NULL THEN [1] ELSE [] END |
                CREATE (er)-[:EXPURGO_EXECUTADO_POR]->(f)
            )
            RETURN er.ExpurgoID AS id
            """,
            {
                "eid": expurgo_id,
                "meses": meses,
                "dt_corte": dt_corte,
                "v_rem": len(venda_ids),
                "c_rem": len(canc_ids),
                "m_cons": len(por_mes),
                "origem": origem,
                "resp": responsavel,
                "arquivo": nome_arq,
                "mat": (matricula_responsavel or "").strip().upper(),
            },
        )

        return {
            "simulacao": False,
            "executado": True,
            "expurgo_id": expurgo_id,
            "retencao_meses": meses,
            "data_corte": _formatar_data_br(dt_corte),
            "vendas_removidas": len(venda_ids),
            "cancelamentos_removidos": len(canc_ids),
            "meses_consolidados": len(por_mes),
            "arquivo_morto": nome_arq,
            "caminho_arquivo": caminho_arq,
            "mensagem": (
                f"Expurgo {expurgo_id} concluído: {len(venda_ids)} venda(s) e {len(canc_ids)} cancelamento(s) "
                f"anteriores a {_formatar_data_br(dt_corte)} arquivados em '{nome_arq}' e removidos do PDV operacional."
            ),
        }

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
                   coalesce(c.PermissaoPDV, false) AS perm_pdv,
                   coalesce(c.PermissaoBuscaAvancada, false) AS perm_merito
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
                   toString(pes.DataNascimento) AS data_nascimento,
                   coalesce(pes.Genero, '') AS genero,
                   coalesce(pes.EstadoCivil, '') AS estado_civil,
                   coalesce(pes.Naturalidade, '') AS naturalidade,
                   coalesce(f.Email, '') AS email,
                   coalesce(f.Telefone, '') AS telefone,
                   coalesce(f.CargaHorariaDiariaMin, 480) AS carga_horaria_diaria_min,
                   coalesce(f.HorarioEntradaPrevisto, '08:00') AS horario_entrada_previsto,
                   toString(f.DataAdmissao) AS data_admissao,
                   coalesce(c_at.NomeCargo, '') AS cargo,
                   coalesce(c_at.NivelAprovacao, 'Nenhum') AS nivel_aprovacao,
                   toString(r_at.Desde) AS cargo_desde,
                   coalesce(sup.FuncionarioID, '') AS supervisor_id,
                   coalesce(spes.NomeCompleto, '--') AS supervisor_nome,
                   pes.CPFCriptografado AS cpf_criptografado,
                   estado AS estado_grafo,
                   [x IN historico_raw WHERE x IS NOT NULL] AS historico_cargos,
                   {
                       estoque: coalesce(f.PermissaoEstoque, c_at.PermissaoEstoque, false),
                       compras: coalesce(f.PermissaoCompras, c_at.PermissaoCompras, false),
                       rh: coalesce(f.PermissaoRH, c_at.PermissaoRH, false),
                       fornecedores: coalesce(f.PermissaoFornecedores, c_at.PermissaoFornecedores, false),
                       vendas: coalesce(f.PermissaoVendas, c_at.PermissaoVendas, false),
                       liberacoes: coalesce(f.PermissaoLiberacoes, c_at.PermissaoLiberacoes, false),
                       merito: coalesce(f.PermissaoBuscaAvancada, c_at.PermissaoBuscaAvancada, false)
                   } AS permissoes,
                   {
                       estoque: coalesce(c_at.PermissaoEstoque, false),
                       compras: coalesce(c_at.PermissaoCompras, false),
                       rh: coalesce(c_at.PermissaoRH, false),
                       fornecedores: coalesce(c_at.PermissaoFornecedores, false),
                       vendas: coalesce(c_at.PermissaoVendas, false),
                       liberacoes: coalesce(c_at.PermissaoLiberacoes, false),
                       merito: coalesce(c_at.PermissaoBuscaAvancada, false)
                   } AS permissoes_cargo,
                   (f.PermissaoEstoque IS NOT NULL OR f.PermissaoCompras IS NOT NULL OR f.PermissaoRH IS NOT NULL
                    OR f.PermissaoFornecedores IS NOT NULL OR f.PermissaoVendas IS NOT NULL
                    OR f.PermissaoLiberacoes IS NOT NULL OR f.PermissaoBuscaAvancada IS NOT NULL) AS permissoes_customizadas,
                   count(DISTINCT v) AS qtd_vendas,
                   count(DISTINCT po) AS qtd_pos
            """,
            {"mat": matricula},
        )
        if not res:
            return None
        row = res[0]
        row["data_admissao"] = _formatar_data_br(row.get("data_admissao"))
        row["data_nascimento"] = _formatar_data_br(row.get("data_nascimento"))
        row["cargo_desde"] = _formatar_data_br(row.get("cargo_desde"))
        for h in row.get("historico_cargos") or []:
            h["desde"] = _formatar_data_br(h.get("desde"))
            h["ate"] = _formatar_data_br(h.get("ate"))
        row["dependentes"] = self.listar_dependentes_funcionario(matricula)
        return row

    def listar_dependentes_funcionario(self, matricula):
        rows = self.executar_query(
            """
            MATCH (:Funcionario {Matricula: $mat})-[:TEM_PESSOA]->(:Pessoa)-[:TEM_DEPENDENTE]->(d:Dependente)
            MATCH (:DependenteAtivO)-[:IS_DEPENDENTE_ATIVO]->(d)
            RETURN d.DependenteID AS id,
                   d.NomeCompleto AS nome,
                   d.Parentesco AS parentesco,
                   toString(d.DataNascimento) AS data_nascimento,
                   CASE WHEN d.DataNascimento IS NOT NULL THEN duration.between(d.DataNascimento, date()).years ELSE null END AS idade,
                   coalesce(d.Genero, '') AS genero
            ORDER BY d.DataNascimento ASC, d.NomeCompleto ASC
            """,
            {"mat": (matricula or "").strip()},
        ) or []
        for d in rows:
            d["data_nascimento"] = _formatar_data_br(d.get("data_nascimento"))
        return rows

    def adicionar_dependente(self, matricula, nome, parentesco, data_nascimento="", genero=""):
        nome_l = (nome or "").strip()
        par_l = (parentesco or "").strip() or "Filho"
        if not nome_l:
            return {"erro": "Informe o nome completo do dependente."}
        dn_iso = _parse_data_validade(data_nascimento) if data_nascimento else None
        if data_nascimento and data_nascimento.strip() and not dn_iso:
            return {"erro": "Data de nascimento inválida. Use DD/MM/AAAA."}
        dep_id = f"DEP-{str(uuid.uuid4())[:6].upper()}"
        res = self.executar_query(
            """
            MATCH (:Funcionario {Matricula: $mat})-[:TEM_PESSOA]->(p:Pessoa)
            MATCH (depa:DependenteAtivO {Status: 'Ativo'})
            CREATE (d:Dependente {
                DependenteID: $did,
                NomeCompleto: $nome,
                Parentesco: $par,
                DataNascimento: CASE WHEN $dn IS NOT NULL THEN date($dn) ELSE null END,
                Genero: CASE WHEN $gen <> '' THEN $gen ELSE null END
            })
            CREATE (p)-[:TEM_DEPENDENTE]->(d)
            CREATE (depa)-[:IS_DEPENDENTE_ATIVO {Desde: datetime()}]->(d)
            RETURN d.DependenteID AS id, d.NomeCompleto AS nome, d.Parentesco AS parentesco,
                   toString(d.DataNascimento) AS data_nascimento,
                   CASE WHEN d.DataNascimento IS NOT NULL THEN duration.between(d.DataNascimento, date()).years ELSE null END AS idade,
                   coalesce(d.Genero, '') AS genero
            """,
            {"mat": matricula.strip(), "did": dep_id, "nome": nome_l, "par": par_l, "dn": dn_iso, "gen": (genero or "").strip()},
        )
        if not res:
            return {"erro": "Funcionário não encontrado."}
        row = res[0]
        row["data_nascimento"] = _formatar_data_br(row.get("data_nascimento"))
        return row

    def remover_dependente(self, dependente_id):
        """Never Delete Nodes: move Dependente de DependenteAtivO para DependenteRemovidO."""
        res = self.executar_query(
            """
            MATCH (depa:DependenteAtivO)-[r_at:IS_DEPENDENTE_ATIVO]->(d:Dependente {DependenteID: $did})
            MATCH (depr:DependenteRemovidO {Status: 'Removido'})
            DELETE r_at
            CREATE (depr)-[:IS_DEPENDENTE_REMOVIDO {DataHora: datetime()}]->(d)
            RETURN d.DependenteID AS id, 'DependenteRemovidO' AS estado_grafo
            """,
            {"did": (dependente_id or "").strip()},
        )
        return bool(res)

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
        WITH sc, ca, cn
        OPTIONAL MATCH (sc)-[r_dec_old:DECIDIDO_POR]->(:Funcionario)
        DELETE r_dec_old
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

    # ==========================================
    # MODULO DE BUSCA AVANCADA, ASSIDUIDADE E PREMIACOES (EXCLUSIVO GERENTES)
    # ==========================================

    def usuario_tem_permissao_merito(self, matricula):
        """Confirma no grafo se a matricula e de um funcionario ATIVO com PermissaoBuscaAvancada = true."""
        res = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario {Matricula: $mat})
            MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            RETURN coalesce(f.PermissaoBuscaAvancada, c.PermissaoBuscaAvancada, false) AS ok, c.NomeCargo AS cargo
            """,
            {"mat": (matricula or "").strip()},
        )
        return bool(res and res[0].get("ok"))

    def buscar_ranking_merito(
        self,
        dias=30,
        cargo="Todos",
        busca="",
        preset="score",
        min_vendas=0,
        max_faltas=None,
        min_assiduidade=0.0,
        min_pontualidade=0.0,
    ):
        """
        Busca Avancada & Merito (BI Gerencial):
        Combina Assiduidade (:RegistroPonto), Vendas (:Venda), Qualidade (:SolicitacaoCancelamento),
        Produtividade em Compras (POs) e Premiacoes (:Premiacao) sem produto cartesiano.
        """
        dias_int = int(dias or 0)
        data_corte = (datetime.date.today() - datetime.timedelta(days=dias_int)).isoformat() if dias_int > 0 else None

        # 1. Funcionarios ativos + cargo
        funcs = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(p:Pessoa)
            OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            RETURN f.Matricula AS matricula,
                   f.FuncionarioID AS funcionario_id,
                   p.NomeCompleto AS nome,
                   coalesce(c.NomeCargo, '--') AS cargo,
                   coalesce(c.NivelAprovacao, 'Nenhum') AS nivel_aprovacao,
                   toString(f.DataAdmissao) AS data_admissao
            ORDER BY p.NomeCompleto ASC
            """
        ) or []

        # 2. Assiduidade & Banco de Horas (:RegistroPonto)
        ponto_rows = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:REGISTROU_PONTO]->(rp:RegistroPonto)
            WHERE $corte IS NULL OR rp.Data >= date($corte)
            RETURN f.Matricula AS matricula,
                   count(rp) AS dias_reg,
                   sum(CASE WHEN rp.Tipo IN ['Presente', 'Atraso'] THEN 1 ELSE 0 END) AS dias_pres,
                   sum(CASE WHEN rp.Tipo = 'Presente' THEN 1 ELSE 0 END) AS dias_pontuais,
                   sum(CASE WHEN rp.Tipo = 'Atraso' THEN 1 ELSE 0 END) AS atrasos,
                   sum(coalesce(rp.MinutosAtraso, 0)) AS min_atraso,
                   sum(CASE WHEN rp.Tipo = 'FaltaJustificada' THEN 1 ELSE 0 END) AS faltas_j,
                   sum(CASE WHEN rp.Tipo = 'FaltaInjustificada' THEN 1 ELSE 0 END) AS faltas_i,
                   sum(coalesce(rp.MinutosTrabalhados, 0)) AS min_trabalhados,
                   sum(coalesce(rp.SaldoMinutos, 0)) AS banco_horas_min
            """,
            {"corte": data_corte},
        ) or []
        ponto_map = {r["matricula"]: r for r in ponto_rows}

        # 3. Vendas concluidas (:VendaConcluidA)
        vendas_rows = self.executar_query(
            """
            MATCH (:VendaConcluidA)-[:IS_VENDA_CONCLUIDA]->(v:Venda)-[:REALIZADA_POR]->(f:Funcionario)
            WHERE $corte IS NULL OR date(v.DataHora) >= date($corte)
            RETURN f.Matricula AS matricula,
                   count(v) AS qtd_vendas,
                   sum(toFloat(v.Total)) AS faturamento
            """,
            {"corte": data_corte},
        ) or []
        vendas_map = {r["matricula"]: r for r in vendas_rows}

        # 4. Cancelamentos PDV solicitados por operador
        canc_rows = self.executar_query(
            """
            MATCH (sc:SolicitacaoCancelamento)-[:SOLICITADO_POR]->(f:Funcionario)
            WHERE $corte IS NULL OR date(sc.DataHora) >= date($corte)
            RETURN f.Matricula AS matricula, count(sc) AS qtd_canc
            """,
            {"corte": data_corte},
        ) or []
        canc_map = {r["matricula"]: int(r["qtd_canc"] or 0) for r in canc_rows}

        # 5. Acoes em Pedidos de Compra (criacao, aprovacao, comprador, recebimento, financeiro)
        po_rows = self.executar_query(
            """
            MATCH (po:PedidoCompra)-[r:PO_CRIADO_POR|PO_APROVADO_POR|HAS_L1_PO_APPROVAL|HAS_L2_PO_APPROVAL|HAS_L3_PO_APPROVAL|HAS_BUYER_PO_APPROVAL|HAS_WAREHOUSE_DELIVERY|HAS_FINANCE_PAYMENT]->(f:Funcionario)
            WHERE $corte IS NULL OR date(coalesce(r.DataHora, po.DataCriacao)) >= date($corte)
            RETURN f.Matricula AS matricula, count(r) AS acoes_po
            """,
            {"corte": data_corte},
        ) or []
        po_map = {r["matricula"]: int(r["acoes_po"] or 0) for r in po_rows}

        # 6. Premiacoes ja recebidas
        prem_rows = self.executar_query(
            """
            MATCH (pm:Premiacao)-[:PREMIOU_FUNCIONARIO]->(f:Funcionario)
            RETURN f.Matricula AS matricula, count(pm) AS qtd_prem
            """
        ) or []
        prem_map = {r["matricula"]: int(r["qtd_prem"] or 0) for r in prem_rows}

        # 7. Lideranca & Gestao de Equipe (subordinados via REPORTA_PARA + liberacoes PDV decididas)
        eq_rows = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(sub:Funcionario)-[:REPORTA_PARA]->(sup:Funcionario)
            RETURN sup.Matricula AS matricula, collect(sub.Matricula) AS subs
            """
        ) or []
        equipe_map = {}
        for row in eq_rows:
            subs = row["subs"] or []
            eq_vendas = sum(int(vendas_map.get(sm, {}).get("qtd_vendas") or 0) for sm in subs)
            eq_fat = round(sum(float(vendas_map.get(sm, {}).get("faturamento") or 0.0) for sm in subs), 2)
            eq_canc = sum(int(canc_map.get(sm, 0) or 0) for sm in subs)
            equipe_map[row["matricula"]] = {
                "tamanho": len(subs),
                "vendas": eq_vendas,
                "faturamento": eq_fat,
                "cancelamentos": eq_canc,
            }

        lib_rows = self.executar_query(
            """
            MATCH (sc:SolicitacaoCancelamento)-[r:DECIDIDO_POR]->(sup:Funcionario)
            WHERE $corte IS NULL OR date(coalesce(r.DataHora, sc.DataHora)) >= date($corte)
            RETURN sup.Matricula AS matricula, count(sc) AS qtd_lib
            """,
            {"corte": data_corte},
        ) or []
        lib_map = {r["matricula"]: int(r["qtd_lib"] or 0) for r in lib_rows}

        max_fat_global = max([float(v["faturamento"] or 0.0) for v in vendas_rows] or [1.0])
        max_eq_fat_global = max([float(e["faturamento"] or 0.0) for e in equipe_map.values()] or [1.0])
        max_po_global = max([int(p["acoes_po"] or 0) for p in po_rows] or [1])
        max_lib_global = max(list(lib_map.values()) or [1])

        lista = []
        termo_norm = _sem_acento(busca or "").lower()
        cargo_filtro = (cargo or "Todos").strip()

        for fn in funcs:
            mat = fn["matricula"]
            if cargo_filtro and cargo_filtro != "Todos" and fn["cargo"] != cargo_filtro:
                continue
            if termo_norm and termo_norm not in _sem_acento(fn["nome"]).lower() and termo_norm not in mat.lower():
                continue

            pt = ponto_map.get(mat, {})
            dias_reg = int(pt.get("dias_reg") or 0)
            dias_pres = int(pt.get("dias_pres") or 0)
            dias_pont = int(pt.get("dias_pontuais") or 0)
            atrasos = int(pt.get("atrasos") or 0)
            min_atraso = int(pt.get("min_atraso") or 0)
            fj = int(pt.get("faltas_j") or 0)
            fi = int(pt.get("faltas_i") or 0)
            tot_faltas = fj + fi
            assid_pct = round((dias_pres / dias_reg) * 100.0, 1) if dias_reg > 0 else 100.0
            pontualidade_pct = round((dias_pont / dias_reg) * 100.0, 1) if dias_reg > 0 else 100.0

            vd = vendas_map.get(mat, {})
            qtd_v = int(vd.get("qtd_vendas") or 0)
            fat = round(float(vd.get("faturamento") or 0.0), 2)
            ticket = round(fat / qtd_v, 2) if qtd_v > 0 else 0.0
            qtd_canc = canc_map.get(mat, 0)
            acoes_po = po_map.get(mat, 0)
            qtd_prem = prem_map.get(mat, 0)
            eq = equipe_map.get(mat, {"tamanho": 0, "vendas": 0, "faturamento": 0.0, "cancelamentos": 0})
            lib_dec = lib_map.get(mat, 0)

            # Score de Merito (0 a 100):
            #   - 50 pts: Assiduidade (penalidade maior em falta injustificada)
            #   - 15 pts: Pontualidade (sem atrasos)
            #   - 25 pts: Produtividade conforme funcao:
            #       * Operador de Caixa -> vendas diretas no PDV
            #       * Supervisor / Gestor -> desempenho da equipe subordinada (REPORTA_PARA) + governanca/liberacoes
            #       * Compras/Estoque/Fin -> acoes em POs
            #   - 10 pts: Qualidade operacional (zero cancelamentos proprios ou baixa taxa na equipe)
            pts_assid = max(0.0, (assid_pct / 100.0) * 50.0 - fi * 5.0)
            pts_pont = max(0.0, 15.0 - atrasos * 4.0)
            ratio_v = (fat / max_fat_global) if max_fat_global > 0 else 0.0
            ratio_po = (acoes_po / max_po_global) if max_po_global > 0 else 0.0
            ratio_eq = (eq["faturamento"] / max_eq_fat_global) if eq["faturamento"] > 0 and max_eq_fat_global > 0 else 0.0
            ratio_lib = (lib_dec / max_lib_global) if lib_dec > 0 and max_lib_global > 0 else 0.0
            ratio_lider = (ratio_eq * 0.75 + ratio_lib * 0.25) if (eq["faturamento"] > 0 or lib_dec > 0) else 0.0
            pts_prod = round(max(ratio_v, ratio_po, ratio_lider) * 25.0, 1)
            pts_qual = max(0.0, 10.0 - qtd_canc * 2.5)
            score = round(min(100.0, pts_assid + pts_pont + pts_prod + pts_qual), 1)

            badges = []
            if dias_reg > 0 and tot_faltas == 0:
                badges.append("🏅 Nunca Faltou")
            if dias_reg > 0 and tot_faltas == 0 and atrasos == 0:
                badges.append("⏰ 100% Pontual")
            if qtd_v > 0 and qtd_canc == 0:
                badges.append("✅ Zero Cancelamentos")
            if eq["tamanho"] > 0 and eq["faturamento"] > 0:
                badges.append("👥 Líder de Equipe")
            if lib_dec >= 2:
                badges.append("🛡️ Gestão PDV")
            if acoes_po >= 3:
                badges.append("📋 Destaque Compras")

            # Filtros numericos combinados
            if qtd_v < int(min_vendas or 0):
                continue
            if max_faltas is not None and str(max_faltas).strip() != "" and tot_faltas > int(max_faltas):
                continue
            if assid_pct < float(min_assiduidade or 0.0):
                continue
            if pontualidade_pct < float(min_pontualidade or 0.0):
                continue

            # Filtros de preset
            if preset == "nunca_faltou" and not (dias_reg > 0 and tot_faltas == 0):
                continue
            if preset == "pontual_100" and not (dias_reg > 0 and tot_faltas == 0 and atrasos == 0):
                continue
            if preset == "top_vendas" and qtd_v <= 0:
                continue
            if preset == "zero_cancelamentos" and not (qtd_v > 0 and qtd_canc == 0):
                continue

            lista.append({
                "matricula": mat,
                "funcionario_id": fn["funcionario_id"],
                "nome": fn["nome"],
                "cargo": fn["cargo"],
                "data_admissao": _formatar_data_br(fn.get("data_admissao")),
                "dias_registrados": dias_reg,
                "dias_presentes": dias_pres,
                "dias_pontuais": dias_pont,
                "atrasos": atrasos,
                "minutos_atraso": min_atraso,
                "faltas_justificadas": fj,
                "faltas_injustificadas": fi,
                "total_faltas": tot_faltas,
                "assiduidade_pct": assid_pct,
                "pontualidade_pct": pontualidade_pct,
                "minutos_trabalhados": int(pt.get("min_trabalhados") or 0),
                "horas_trabalhadas_texto": _formatar_minutos_hm(pt.get("min_trabalhados") or 0),
                "banco_horas_min": int(pt.get("banco_horas_min") or 0),
                "banco_horas_texto": _formatar_minutos_hm(pt.get("banco_horas_min") or 0, com_sinal=True),
                "qtd_vendas": qtd_v,
                "faturamento": fat,
                "ticket_medio": ticket,
                "qtd_cancelamentos": qtd_canc,
                "acoes_po": acoes_po,
                "equipe_tamanho": eq["tamanho"],
                "equipe_vendas": eq["vendas"],
                "equipe_faturamento": eq["faturamento"],
                "equipe_cancelamentos": eq["cancelamentos"],
                "liberacoes_decididas": lib_dec,
                "qtd_premiacoes": qtd_prem,
                "score_merito": score,
                "badges": badges,
            })

        # Ordenacao inteligente conforme preset escolhido
        if preset == "top_vendas":
            lista.sort(key=lambda x: (-x["faturamento"], -x["qtd_vendas"], -x["score_merito"]))
        elif preset in ("nunca_faltou", "pontual_100"):
            lista.sort(key=lambda x: (-x["assiduidade_pct"], x["atrasos"], -x["score_merito"], -x["faturamento"]))
        elif preset == "zero_cancelamentos":
            lista.sort(key=lambda x: (x["qtd_cancelamentos"], -x["qtd_vendas"], -x["score_merito"]))
        else:
            lista.sort(key=lambda x: (-x["score_merito"], -x["assiduidade_pct"], -x["faturamento"]))

        # Marca badge de Top Vendas para o maior faturamento
        if lista:
            top_v = max(lista, key=lambda x: x["faturamento"])
            if top_v["faturamento"] > 0 and "💰 Top Vendas" not in top_v["badges"]:
                top_v["badges"].insert(0, "💰 Top Vendas")

        cargos_disp = sorted({fn["cargo"] for fn in funcs if fn["cargo"] and fn["cargo"] != "--"})
        return {"ranking": lista, "cargos": cargos_disp, "total_encontrados": len(lista)}

    def autenticar_para_ponto(self, matricula="", senha="", cartao_magnetico=""):
        """Autentica qualquer funcionario ATIVO via Matricula+Senha ou Cartao Magnetico/Cracha para bater ponto."""
        rows = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(p:Pessoa)
            OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            RETURN f.Matricula AS matricula,
                   f.FuncionarioID AS funcionario_id,
                   p.NomeCompleto AS nome,
                   coalesce(c.NomeCargo, '--') AS cargo,
                   f.SenhaHash AS senha_hash,
                   coalesce(f.CargaHorariaDiariaMin, 480) AS carga_diaria_min,
                   coalesce(f.HorarioEntradaPrevisto, '08:00') AS horario_entrada_previsto
            """
        ) or []

        cartao_raw = (cartao_magnetico or "").strip()
        if cartao_raw:
            cartao_limpo = re.sub(r"^(?:card[:\-]?|cracha[:\-]?|[;%]+)", "", cartao_raw, flags=re.IGNORECASE)
            cartao_limpo = re.sub(r"[?=\s]+$", "", cartao_limpo).strip().lower()
            if cartao_limpo:
                for r in rows:
                    if cartao_limpo in ((r["matricula"] or "").strip().lower(), (r["funcionario_id"] or "").strip().lower()):
                        return {
                            "matricula": r["matricula"],
                            "nome": r["nome"],
                            "cargo": r["cargo"],
                            "carga_diaria_min": int(r["carga_diaria_min"] or 480),
                            "horario_entrada_previsto": r["horario_entrada_previsto"] or "08:00",
                            "metodo": "cartao_magnetico",
                        }

        mat_limpa = (matricula or "").strip().lower()
        senha_limpa = (senha or "").strip()
        if mat_limpa and senha_limpa:
            for r in rows:
                if (r["matricula"] or "").strip().lower() == mat_limpa and self.verificar_senha(senha_limpa, r["senha_hash"]):
                    return {
                        "matricula": r["matricula"],
                        "nome": r["nome"],
                        "cargo": r["cargo"],
                        "carga_diaria_min": int(r["carga_diaria_min"] or 480),
                        "horario_entrada_previsto": r["horario_entrada_previsto"] or "08:00",
                        "metodo": "senha",
                    }
        return None

    def consultar_ponto_hoje(self, matricula, data_ref=None):
        """Retorna as 4 batidas de hoje, tempo trabalhado ao vivo, carga contratual, proxima batida e banco de horas do mes."""
        dt_hoje = data_ref or datetime.date.today()
        dt_iso = dt_hoje.isoformat()
        mes_ini = dt_hoje.replace(day=1).isoformat()
        pid = f"PNT-{matricula}-{dt_iso.replace('-', '')}"

        res = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario {Matricula: $mat})-[:TEM_PESSOA]->(p:Pessoa)
            OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            OPTIONAL MATCH (f)-[:REGISTROU_PONTO]->(rp:RegistroPonto {PontoID: $pid})
            OPTIONAL MATCH (f)-[:REGISTROU_PONTO]->(rpm:RegistroPonto)
            WHERE rpm.Data >= date($mes_ini)
            WITH f, p, c, rp, sum(coalesce(rpm.SaldoMinutos, 0)) AS banco_mes_min,
                 sum(coalesce(rpm.MinutosTrabalhados, 0)) AS trab_mes_min
            RETURN f.Matricula AS matricula,
                   p.NomeCompleto AS nome,
                   coalesce(c.NomeCargo, '--') AS cargo,
                   coalesce(f.CargaHorariaDiariaMin, 480) AS carga_diaria_min,
                   coalesce(f.HorarioEntradaPrevisto, '08:00') AS horario_entrada_previsto,
                   rp.PontoID AS ponto_id,
                   rp.Tipo AS tipo,
                   coalesce(rp.MinutosAtraso, 0) AS minutos_atraso,
                   coalesce(rp.Observacao, '') AS observacao,
                   toString(rp.HoraEntrada) AS hora_entrada_iso,
                   toString(rp.HoraSaidaIntervalo) AS hora_saida_int_iso,
                   toString(rp.HoraRetornoIntervalo) AS hora_retorno_int_iso,
                   toString(rp.HoraSaida) AS hora_saida_iso,
                   rp.MinutosTrabalhados AS min_trab_gravado,
                   rp.MinutosIntervalo AS min_int_gravado,
                   rp.SaldoMinutos AS saldo_gravado,
                   coalesce(rp.StatusJornada, 'NaoIniciada') AS status_jornada,
                   toInteger(coalesce(banco_mes_min, 0)) AS banco_mes_min,
                   toInteger(coalesce(trab_mes_min, 0)) AS trab_mes_min
            """,
            {"mat": matricula, "pid": pid, "mes_ini": mes_ini},
        )
        if not res:
            return None
        r = res[0]
        carga = int(r["carga_diaria_min"] or 480)
        agora = datetime.datetime.now()
        dt_e = _parse_iso_dt_local(r.get("hora_entrada_iso"))
        dt_si = _parse_iso_dt_local(r.get("hora_saida_int_iso"))
        dt_ri = _parse_iso_dt_local(r.get("hora_retorno_int_iso"))
        dt_s = _parse_iso_dt_local(r.get("hora_saida_iso"))

        # Calcula minutos trabalhados ao vivo ou consolidados
        min_trab = 0
        min_int = int(r.get("min_int_gravado") or 0)
        if dt_e and dt_s:
            min_trab = int(r.get("min_trab_gravado") or 0)
            if min_trab <= 0:
                if dt_si and dt_ri:
                    min_int = max(0, int((dt_ri - dt_si).total_seconds() // 60))
                    min_trab = max(0, int((dt_si - dt_e).total_seconds() // 60) + int((dt_s - dt_ri).total_seconds() // 60))
                else:
                    min_trab = max(0, int((dt_s - dt_e).total_seconds() // 60))
        elif dt_e and dt_si and dt_ri:
            min_int = max(0, int((dt_ri - dt_si).total_seconds() // 60))
            min_trab = max(0, int((dt_si - dt_e).total_seconds() // 60) + int((agora - dt_ri).total_seconds() // 60))
        elif dt_e and dt_si:
            min_trab = max(0, int((dt_si - dt_e).total_seconds() // 60))
            min_int = max(0, int((agora - dt_si).total_seconds() // 60))
        elif dt_e:
            min_trab = max(0, int((agora - dt_e).total_seconds() // 60))

        # Determina proxima batida esperada
        status_j = r.get("status_jornada") or "NaoIniciada"
        if not dt_e:
            proxima = "ENTRADA"
            status_j = "Falta" if r.get("tipo") in ("FaltaJustificada", "FaltaInjustificada") else "NaoIniciada"
        elif dt_s:
            proxima = "CONCLUIDO"
            status_j = "Concluida"
        elif dt_si and not dt_ri:
            proxima = "RETORNO_INTERVALO"
            status_j = "EmIntervalo"
        elif dt_ri and not dt_s:
            proxima = "SAIDA"
            status_j = "Retornou"
        else:
            proxima = "SAIDA_INTERVALO"
            status_j = "Aberta"

        restantes = max(0, carga - min_trab)
        saldo_dia = int(r["saldo_gravado"]) if r.get("saldo_gravado") is not None else (min_trab - carga if dt_s else 0)
        progresso_pct = min(100, int(round((min_trab / carga) * 100))) if carga > 0 else 0

        return {
            "matricula": r["matricula"],
            "nome": r["nome"],
            "cargo": r["cargo"],
            "data": _formatar_data_br(dt_iso),
            "carga_diaria_min": carga,
            "carga_diaria_texto": _formatar_minutos_hm(carga),
            "horario_entrada_previsto": r["horario_entrada_previsto"],
            "status_jornada": status_j,
            "entrada_batida": dt_e is not None,
            "proxima_batida": proxima,
            "pode_sair_direto": (dt_e is not None and dt_si is None and dt_s is None),
            "hora_entrada": _formatar_hora_hhmm(r.get("hora_entrada_iso")),
            "hora_saida_intervalo": _formatar_hora_hhmm(r.get("hora_saida_int_iso")),
            "hora_retorno_intervalo": _formatar_hora_hhmm(r.get("hora_retorno_int_iso")),
            "hora_saida": _formatar_hora_hhmm(r.get("hora_saida_iso")),
            "minutos_trabalhados": min_trab,
            "trabalhado_texto": _formatar_minutos_hm(min_trab),
            "minutos_intervalo": min_int,
            "intervalo_texto": _formatar_minutos_hm(min_int),
            "minutos_restantes": restantes,
            "restantes_texto": _formatar_minutos_hm(restantes),
            "progresso_pct": progresso_pct,
            "minutos_atraso": int(r.get("minutos_atraso") or 0),
            "saldo_dia_min": saldo_dia,
            "saldo_dia_texto": _formatar_minutos_hm(saldo_dia, com_sinal=True),
            "banco_horas_mes_min": int(r.get("banco_mes_min") or 0),
            "banco_horas_mes_texto": _formatar_minutos_hm(r.get("banco_mes_min") or 0, com_sinal=True),
            "trabalhado_mes_texto": _formatar_minutos_hm(r.get("trab_mes_min") or 0),
        }

    def registrar_batida_ponto(
        self,
        matricula,
        tipo_batida="",
        observacao="",
        confirmar_saida_antecipada=False,
        agora_override=None,
    ):
        """
        Registra uma das 4 batidas reais no (:RegistroPonto) de hoje:
          ENTRADA -> SAIDA_INTERVALO -> RETORNO_INTERVALO -> SAIDA
        Calcula atraso CLT (10 min tolerancia), minutos trabalhados e Banco de Horas (SaldoMinutos).
        """
        estado = self.consultar_ponto_hoje(matricula, data_ref=agora_override.date() if agora_override else None)
        if not estado:
            return {"erro": f"Funcionário ativo '{matricula}' não localizado."}

        acao = (tipo_batida or "").strip().upper() or estado["proxima_batida"]
        if acao == "CONCLUIDO":
            return {"erro": f"A jornada de hoje ({estado['data']}) já foi concluída com saída às {estado['hora_saida']}."}
        if acao not in ("ENTRADA", "SAIDA_INTERVALO", "RETORNO_INTERVALO", "SAIDA"):
            return {"erro": f"Tipo de batida inválido: '{acao}'. Use ENTRADA, SAIDA_INTERVALO, RETORNO_INTERVALO ou SAIDA."}

        # Validacao da ordem cronologica
        if acao == "ENTRADA" and estado["entrada_batida"]:
            return {"erro": f"Entrada de hoje já registrada às {estado['hora_entrada']}."}
        if acao in ("SAIDA_INTERVALO", "RETORNO_INTERVALO", "SAIDA") and not estado["entrada_batida"]:
            return {"erro": "Registre primeiro a batida de ENTRADA antes de prosseguir."}
        if acao == "SAIDA_INTERVALO" and estado["hora_saida_intervalo"]:
            return {"erro": f"Saída para intervalo já registrada às {estado['hora_saida_intervalo']}."}
        if acao == "RETORNO_INTERVALO":
            if not estado["hora_saida_intervalo"]:
                return {"erro": "Registre primeiro a SAÍDA PARA INTERVALO."}
            if estado["hora_retorno_intervalo"]:
                return {"erro": f"Retorno do intervalo já registrado às {estado['hora_retorno_intervalo']}."}
        if acao == "SAIDA":
            if estado["hora_saida"]:
                return {"erro": f"Saída final de hoje já registrada às {estado['hora_saida']}."}
            if estado["hora_saida_intervalo"] and not estado["hora_retorno_intervalo"]:
                return {"erro": "Você está em intervalo! Registre o RETORNO DO INTERVALO antes da Saída Final."}

        agora_local = agora_override or datetime.datetime.now().replace(microsecond=0)
        dt_iso = agora_local.date().isoformat()
        ts_iso = agora_local.strftime("%Y-%m-%dT%H:%M:%S-03:00")
        pid = f"PNT-{matricula}-{dt_iso.replace('-', '')}"
        carga = estado["carga_diaria_min"]
        obs_txt = (observacao or "").strip()

        if acao == "ENTRADA":
            h_prev = estado["horario_entrada_previsto"] or "08:00"
            try:
                hp, mp = map(int, h_prev.split(":"))
            except Exception:
                hp, mp = 8, 0
            dt_prev = agora_local.replace(hour=hp, minute=mp, second=0, microsecond=0)
            diff_min = int((agora_local - dt_prev).total_seconds() // 60)
            atraso = diff_min if diff_min > 10 else 0  # tolerancia CLT 10 min
            tipo_ponto = "Atraso" if atraso > 0 else "Presente"
            self.executar_query(
                """
                MATCH (f:Funcionario {Matricula: $mat})
                MERGE (rp:RegistroPonto {PontoID: $pid})
                SET rp.Data = date($dt),
                    rp.Tipo = $tipo,
                    rp.MinutosAtraso = toInteger($atraso),
                    rp.HoraEntrada = datetime($ts),
                    rp.CargaPrevistaMin = toInteger($carga),
                    rp.MinutosTrabalhados = 0,
                    rp.MinutosIntervalo = 0,
                    rp.SaldoMinutos = 0,
                    rp.StatusJornada = 'Aberta',
                    rp.Observacao = CASE WHEN $obs <> '' THEN $obs ELSE coalesce(rp.Observacao, 'Ponto eletrônico') END
                MERGE (f)-[:REGISTROU_PONTO]->(rp)
                """,
                {"mat": matricula, "pid": pid, "dt": dt_iso, "tipo": tipo_ponto, "atraso": atraso, "ts": ts_iso, "carga": carga, "obs": obs_txt},
            )
            novo = self.consultar_ponto_hoje(matricula, data_ref=agora_local.date())
            aviso_atr = f" (atraso de {atraso} min em relação às {h_prev})" if atraso > 0 else " (no horário!)"
            return {"acao": acao, "mensagem": f"🟢 Entrada registrada às {novo['hora_entrada']}{aviso_atr}.", "ponto": novo}

        if acao == "SAIDA_INTERVALO":
            self.executar_query(
                """
                MATCH (:Funcionario {Matricula: $mat})-[:REGISTROU_PONTO]->(rp:RegistroPonto {PontoID: $pid})
                SET rp.HoraSaidaIntervalo = datetime($ts),
                    rp.StatusJornada = 'EmIntervalo',
                    rp.Observacao = CASE WHEN $obs <> '' THEN $obs ELSE rp.Observacao END
                """,
                {"mat": matricula, "pid": pid, "ts": ts_iso, "obs": obs_txt},
            )
            novo = self.consultar_ponto_hoje(matricula, data_ref=agora_local.date())
            return {"acao": acao, "mensagem": f"☕ Saída para intervalo registrada às {novo['hora_saida_intervalo']}. Bom descanso!", "ponto": novo}

        if acao == "RETORNO_INTERVALO":
            self.executar_query(
                """
                MATCH (:Funcionario {Matricula: $mat})-[:REGISTROU_PONTO]->(rp:RegistroPonto {PontoID: $pid})
                SET rp.HoraRetornoIntervalo = datetime($ts),
                    rp.MinutosIntervalo = toInteger(duration.inSeconds(rp.HoraSaidaIntervalo, datetime($ts)).seconds / 60),
                    rp.StatusJornada = 'Retornou',
                    rp.Observacao = CASE WHEN $obs <> '' THEN $obs ELSE rp.Observacao END
                """,
                {"mat": matricula, "pid": pid, "ts": ts_iso, "obs": obs_txt},
            )
            novo = self.consultar_ponto_hoje(matricula, data_ref=agora_local.date())
            return {"acao": acao, "mensagem": f"🔁 Retorno do intervalo registrado às {novo['hora_retorno_intervalo']} (intervalo de {novo['intervalo_texto']}).", "ponto": novo}

        # SAIDA FINAL: calcula exatamente os minutos trabalhados e valida carga horaria contratual
        calc = self.executar_query(
            """
            MATCH (:Funcionario {Matricula: $mat})-[:REGISTROU_PONTO]->(rp:RegistroPonto {PontoID: $pid})
            WITH rp, datetime($ts) AS dt_fim
            WITH rp, dt_fim,
                 CASE
                     WHEN rp.HoraSaidaIntervalo IS NOT NULL AND rp.HoraRetornoIntervalo IS NOT NULL THEN
                         toInteger(duration.inSeconds(rp.HoraEntrada, rp.HoraSaidaIntervalo).seconds / 60)
                         + toInteger(duration.inSeconds(rp.HoraRetornoIntervalo, dt_fim).seconds / 60)
                     ELSE
                         toInteger(duration.inSeconds(rp.HoraEntrada, dt_fim).seconds / 60)
                 END AS min_trab_raw,
                 CASE
                     WHEN rp.HoraSaidaIntervalo IS NOT NULL AND rp.HoraRetornoIntervalo IS NOT NULL THEN
                         toInteger(duration.inSeconds(rp.HoraSaidaIntervalo, rp.HoraRetornoIntervalo).seconds / 60)
                     ELSE 0
                 END AS min_int_raw
            RETURN CASE WHEN min_trab_raw < 0 THEN 0 ELSE min_trab_raw END AS min_trab,
                   CASE WHEN min_int_raw < 0 THEN 0 ELSE min_int_raw END AS min_int,
                   coalesce(rp.CargaPrevistaMin, toInteger($carga)) AS carga_prev
            """,
            {"mat": matricula, "pid": pid, "ts": ts_iso, "carga": carga},
        )
        c_row = calc[0]
        min_trab = int(c_row["min_trab"] or 0)
        min_int = int(c_row["min_int"] or 0)
        carga_prev = int(c_row["carga_prev"] or carga)
        saldo = min_trab - carga_prev

        if saldo < 0 and not confirmar_saida_antecipada:
            faltam = abs(saldo)
            return {
                "aviso_antecipada": True,
                "faltam_min": faltam,
                "faltam_texto": _formatar_minutos_hm(faltam),
                "trabalhado_min": min_trab,
                "trabalhado_texto": _formatar_minutos_hm(min_trab),
                "carga_texto": _formatar_minutos_hm(carga_prev),
                "mensagem": (
                    f"Atenção: você trabalhou {_formatar_minutos_hm(min_trab)} de {_formatar_minutos_hm(carga_prev)} "
                    f"(faltam {_formatar_minutos_hm(faltam)} para completar a carga contratual). "
                    "Deseja confirmar a saída antecipada e lançar o débito no Banco de Horas?"
                ),
            }

        obs_final = obs_txt or (f"Saída antecipada ({_formatar_minutos_hm(saldo, com_sinal=True)})" if saldo < 0 else "Jornada concluída")
        self.executar_query(
            """
            MATCH (:Funcionario {Matricula: $mat})-[:REGISTROU_PONTO]->(rp:RegistroPonto {PontoID: $pid})
            SET rp.HoraSaida = datetime($ts),
                rp.MinutosTrabalhados = toInteger($min_trab),
                rp.MinutosIntervalo = toInteger($min_int),
                rp.CargaPrevistaMin = toInteger($carga_prev),
                rp.SaldoMinutos = toInteger($saldo),
                rp.StatusJornada = 'Concluida',
                rp.Observacao = $obs
            """,
            {"mat": matricula, "pid": pid, "ts": ts_iso, "min_trab": min_trab, "min_int": min_int, "carga_prev": carga_prev, "saldo": saldo, "obs": obs_final},
        )
        novo = self.consultar_ponto_hoje(matricula, data_ref=agora_local.date())
        return {
            "acao": acao,
            "mensagem": (
                f"🔴 Saída registrada às {novo['hora_saida']}! Trabalhado: {novo['trabalhado_texto']} / "
                f"{novo['carga_diaria_texto']} · Saldo do dia: {novo['saldo_dia_texto']}."
            ),
            "ponto": novo,
        }

    def registrar_ponto_funcionario(self, matricula_alvo, data_str, tipo, minutos_atraso=0, observacao=""):
        """Registra ou atualiza o ponto (:RegistroPonto) de um funcionario ativo em determinada data (lancamento gerencial)."""
        tipos_validos = ("Presente", "Atraso", "FaltaJustificada", "FaltaInjustificada")
        if tipo not in tipos_validos:
            return {"erro": f"Tipo inválido. Use: {', '.join(tipos_validos)}."}
        dt_iso = _parse_data_validade(data_str) or datetime.date.today().isoformat()
        if data_str and data_str.strip() and not _parse_data_validade(data_str):
            return {"erro": "Data inválida. Use DD/MM/AAAA ou AAAA-MM-DD."}
        mins = int(minutos_atraso or 0) if tipo == "Atraso" else 0
        pid = f"PNT-{matricula_alvo}-{dt_iso.replace('-', '')}"
        eh_falta = tipo in ("FaltaJustificada", "FaltaInjustificada")

        res = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario {Matricula: $mat})-[:TEM_PESSOA]->(p:Pessoa)
            WITH f, p, coalesce(f.CargaHorariaDiariaMin, 480) AS carga
            MERGE (rp:RegistroPonto {PontoID: $pid})
            SET rp.Data = date($dt),
                rp.Tipo = $tipo,
                rp.MinutosAtraso = toInteger($mins),
                rp.Observacao = $obs,
                rp.CargaPrevistaMin = coalesce(rp.CargaPrevistaMin, carga),
                rp.MinutosTrabalhados = CASE WHEN $eh_falta THEN 0 ELSE coalesce(rp.MinutosTrabalhados, carga - toInteger($mins)) END,
                rp.SaldoMinutos = CASE
                    WHEN $tipo = 'FaltaInjustificada' THEN -carga
                    WHEN $tipo = 'FaltaJustificada' THEN 0
                    ELSE coalesce(rp.SaldoMinutos, -toInteger($mins))
                END,
                rp.StatusJornada = CASE WHEN $eh_falta THEN 'Falta' ELSE coalesce(rp.StatusJornada, 'Concluida') END
            MERGE (f)-[:REGISTROU_PONTO]->(rp)
            RETURN rp.PontoID AS ponto_id, p.NomeCompleto AS nome, toString(rp.Data) AS data, rp.Tipo AS tipo
            """,
            {"mat": matricula_alvo, "pid": pid, "dt": dt_iso, "tipo": tipo, "mins": mins, "obs": (observacao or "").strip(), "eh_falta": eh_falta},
        )
        if not res:
            return {"erro": f"Funcionário ativo '{matricula_alvo}' não encontrado."}
        row = res[0]
        row["data"] = _formatar_data_br(row["data"])
        return row

    def listar_historico_ponto(self, matricula="", limite=80):
        rows = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(p:Pessoa)
            MATCH (f)-[:REGISTROU_PONTO]->(rp:RegistroPonto)
            WHERE $mat = '' OR f.Matricula = $mat
            RETURN rp.PontoID AS ponto_id,
                   f.Matricula AS matricula,
                   p.NomeCompleto AS nome,
                   toString(rp.Data) AS data,
                   rp.Tipo AS tipo,
                   rp.MinutosAtraso AS minutos_atraso,
                   toString(rp.HoraEntrada) AS hora_entrada,
                   toString(rp.HoraSaidaIntervalo) AS hora_saida_intervalo,
                   toString(rp.HoraRetornoIntervalo) AS hora_retorno_intervalo,
                   toString(rp.HoraSaida) AS hora_saida,
                   coalesce(rp.MinutosTrabalhados, 0) AS minutos_trabalhados,
                   coalesce(rp.CargaPrevistaMin, f.CargaHorariaDiariaMin, 480) AS carga_prevista_min,
                   coalesce(rp.SaldoMinutos, 0) AS saldo_minutos,
                   coalesce(rp.StatusJornada, 'Concluida') AS status_jornada,
                   coalesce(rp.Observacao, '') AS observacao
            ORDER BY rp.Data DESC, p.NomeCompleto ASC
            LIMIT toInteger($lim)
            """,
            {"mat": (matricula or "").strip(), "lim": int(limite or 80)},
        ) or []
        for r in rows:
            r["data"] = _formatar_data_br(r.get("data"))
            r["hora_entrada"] = _formatar_hora_hhmm(r.get("hora_entrada"))
            r["hora_saida_intervalo"] = _formatar_hora_hhmm(r.get("hora_saida_intervalo"))
            r["hora_retorno_intervalo"] = _formatar_hora_hhmm(r.get("hora_retorno_intervalo"))
            r["hora_saida"] = _formatar_hora_hhmm(r.get("hora_saida"))
            r["trabalhado_texto"] = _formatar_minutos_hm(r.get("minutos_trabalhados") or 0)
            r["carga_texto"] = _formatar_minutos_hm(r.get("carga_prevista_min") or 480)
            r["saldo_texto"] = _formatar_minutos_hm(r.get("saldo_minutos") or 0, com_sinal=True)
        return rows

    def obter_resumo_banco_horas(self, dias=30):
        corte = (datetime.date.today() - datetime.timedelta(days=int(dias or 30))).isoformat()
        rows = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(p:Pessoa)
            OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            OPTIONAL MATCH (f)-[:REGISTROU_PONTO]->(rp:RegistroPonto)
            WHERE rp IS NULL OR rp.Data >= date($corte)
            RETURN f.Matricula AS matricula,
                   p.NomeCompleto AS nome,
                   coalesce(c.NomeCargo, '--') AS cargo,
                   coalesce(f.CargaHorariaDiariaMin, 480) AS carga_diaria_min,
                   coalesce(f.HorarioEntradaPrevisto, '08:00') AS horario_entrada_previsto,
                   count(rp) AS dias_registrados,
                   sum(coalesce(rp.MinutosTrabalhados, 0)) AS minutos_trabalhados,
                   sum(coalesce(rp.SaldoMinutos, 0)) AS saldo_minutos
            ORDER BY saldo_minutos DESC, p.NomeCompleto ASC
            """,
            {"corte": corte},
        ) or []
        for r in rows:
            r["carga_texto"] = _formatar_minutos_hm(r["carga_diaria_min"])
            r["trabalhado_texto"] = _formatar_minutos_hm(r["minutos_trabalhados"])
            r["saldo_texto"] = _formatar_minutos_hm(r["saldo_minutos"], com_sinal=True)
        return rows

    def conceder_premiacao(self, matricula_premiado, matricula_gerente, categoria, descricao, valor_bonus=0.0):
        """Grava uma premiacao imutavel (:Premiacao — Never Delete) ligando premiado e gerente."""
        if not descricao or not descricao.strip():
            return {"erro": "Informe o motivo/descrição da premiação."}
        pm_id = f"PREM-{datetime.date.today().strftime('%Y%m')}-{str(uuid.uuid4())[:4].upper()}"
        res = self.executar_query(
            """
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario {Matricula: $mat_p})-[:TEM_PESSOA]->(pes:Pessoa)
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(g:Funcionario {Matricula: $mat_g})-[:TEM_PESSOA]->(gpes:Pessoa)
            CREATE (pm:Premiacao {
                PremiacaoID: $pm_id,
                DataHora: datetime(),
                Categoria: $cat,
                Descricao: $desc,
                ValorBonus: toFloat($bonus)
            })
            CREATE (pm)-[:PREMIOU_FUNCIONARIO]->(f)
            CREATE (pm)-[:PREMIADO_POR]->(g)
            RETURN pm.PremiacaoID AS id, pes.NomeCompleto AS premiado, gpes.NomeCompleto AS gerente
            """,
            {
                "mat_p": matricula_premiado,
                "mat_g": matricula_gerente,
                "pm_id": pm_id,
                "cat": (categoria or "DestaqueGeral").strip(),
                "desc": descricao.strip(),
                "bonus": float(valor_bonus or 0.0),
            },
        )
        if not res:
            return {"erro": "Funcionário premiado ou gerente não localizado."}
        return res[0]

    def listar_premiacoes(self, ano=None):
        ano_int = int(ano) if ano not in (None, "", 0, "0") else None
        rows = self.executar_query(
            """
            MATCH (pm:Premiacao)-[:PREMIOU_FUNCIONARIO]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
            WHERE $ano IS NULL OR pm.DataHora.year = toInteger($ano)
            OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
            MATCH (pm)-[:PREMIADO_POR]->(g:Funcionario)-[:TEM_PESSOA]->(gpes:Pessoa)
            RETURN pm.PremiacaoID AS id,
                   toString(pm.DataHora) AS data_hora,
                   pm.Categoria AS categoria,
                   pm.Descricao AS descricao,
                   coalesce(pm.ValorBonus, 0.0) AS valor_bonus,
                   f.Matricula AS matricula_premiado,
                   pes.NomeCompleto AS nome_premiado,
                   coalesce(c.NomeCargo, '--') AS cargo_premiado,
                   g.Matricula AS matricula_gerente,
                   gpes.NomeCompleto AS nome_gerente
            ORDER BY pm.DataHora DESC
            """,
            {"ano": ano_int},
        ) or []
        for r in rows:
            r["data_hora"] = _formatar_datahora(r.get("data_hora"))
        return rows


if __name__ == "__main__":
    db = ConexaoNeo4j()
    if db.driver:
        db.setup_inicial()
        db.fechar()
