import os
from neo4j import GraphDatabase
from dotenv import load_dotenv
import datetime
import uuid
import hashlib
import secrets
from cryptography.fernet import Fernet

# Carrega as variáveis de ambiente do arquivo .env para conectar ao banco
load_dotenv()

class ConexaoNeo4j:
    def __init__(self):
        uri = os.getenv("NEO4J_URI")
        user = os.getenv("NEO4J_USER")
        password = os.getenv("NEO4J_PASSWORD")

        chave = os.getenv("CHAVE_CRIPTOGRAFIA")
        self.fernet = Fernet(chave.encode()) if chave else None
        
        try:
            self.driver = GraphDatabase.driver(
                uri, 
                auth=(user, password), 
                notifications_min_severity="OFF"
            )
            self.driver.verify_connectivity()
            print("!!! Banco de Dados NEO4J Conectado !!!.")
        except Exception as e:
            print(f"Erro ao conectar ao Neo4j: {e}")
            self.driver = None

    def fechar(self):
        if self.driver:
            self.driver.close()

    def executar_query(self, query, parametros=None):
        """Executa uma query Cypher e retorna os resultados"""
        if not self.driver:
            return None
        
        with self.driver.session() as session:
            try:
                resultado = session.run(query, parametros)
                return [registro.data() for registro in resultado]
            except Exception as e:
                print(f"Erro na query: {e}")
                return None

    # ==========================================
    # SEGURANÇA (HASH DE SENHA E CRIPTOGRAFIA CPF)
    # ==========================================

    def limpar_cpf(self, cpf):
        return "".join(filter(str.isdigit, str(cpf)))

    def validar_cpf(self, cpf):
        """Valida matematicamente os dígitos verificadores do CPF"""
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
        """Gera impressão digital irreversível (SHA-256) para trava de unicidade no Neo4j"""
        cpf_limpo = self.limpar_cpf(cpf)
        return hashlib.sha256(cpf_limpo.encode()).hexdigest()

    def criptografar_cpf(self, cpf):
        if not self.fernet:
            raise ValueError("CHAVE_CRIPTOGRAFIA não configurada no .env")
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
        """Gera hash seguro com salt aleatório (PBKDF2-HMAC-SHA256)"""
        salt = secrets.token_hex(16)
        hash_bytes = hashlib.pbkdf2_hmac("sha256", senha.encode(), salt.encode(), 100_000)
        return f"{salt}${hash_bytes.hex()}"

    def verificar_senha(self, senha_digitada, senha_salva):
        """Compara a senha digitada com o hash salvo no banco"""
        if not senha_salva:
            return False
        # Compatibilidade com senhas antigas ainda não migradas
        if "$" not in senha_salva:
            return senha_digitada == senha_salva
        salt, hash_original = senha_salva.split("$", 1)
        hash_novo = hashlib.pbkdf2_hmac("sha256", senha_digitada.encode(), salt.encode(), 100_000).hex()
        return secrets.compare_digest(hash_novo, hash_original)

    # ==========================================
    # MÓDULO DE RH E USUÁRIOS
    # ==========================================

    def setup_inicial(self):
        """Cria constraint de CPF único, nó raiz e usuário Administrador com senha em hash"""
        self.executar_query("""
            CREATE CONSTRAINT funcionario_cpf_unico IF NOT EXISTS
            FOR (f:Funcionario) REQUIRE f.cpf_hash IS UNIQUE
        """)
        senha_admin_hash = self.gerar_hash_senha("123456")
        query_setup = """
        MERGE (e:Estoque {id: 'matriz', nome: 'Estoque Central'})
        MERGE (u:Funcionario {matricula: 'admin'})
        ON CREATE SET 
            u.nome = 'Administrador do Sistema',
            u.senha = $senha_hash, 
            u.cargo = 'Administrador'
        MERGE (u)-[:ATUA_COMO]->(c:Cargo {nome: 'Administrador'})
        MERGE (u)-[:GERENCIA_GLOBAL]->(e)
        """
        self.executar_query(query_setup, {"senha_hash": senha_admin_hash})

    def buscar_funcionario_por_cpf(self, cpf):
        """Verifica se já existe algum funcionário cadastrado com este CPF"""
        cpf_hash = self.gerar_hash_cpf(cpf)
        query = """
        MATCH (u:Funcionario {cpf_hash: $cpf_hash})
        RETURN u.matricula AS matricula, u.nome AS nome, u.cargo AS cargo
        LIMIT 1
        """
        resultado = self.executar_query(query, {"cpf_hash": cpf_hash})
        return resultado[0] if resultado else None

    def cadastrar_funcionario(self, matricula, nome, senha, cargo, cpf=None, matricula_antiga=None):
        """Cria um novo funcionário (com CPF único e senha em hash) ou atualiza dados sem sobrescrever senha/CPF"""
        termo_busca = matricula_antiga if matricula_antiga else matricula
        senha_hash = self.gerar_hash_senha(senha) if senha else None
        cpf_hash = self.gerar_hash_cpf(cpf) if cpf else None
        cpf_cript = self.criptografar_cpf(cpf) if cpf else None

        query = """
        MERGE (u:Funcionario {matricula: $termo_busca})
        ON CREATE SET 
            u.matricula = $matricula,
            u.nome = $nome,
            u.senha = $senha_hash,
            u.cargo = $cargo,
            u.cpf_hash = $cpf_hash,
            u.cpf_criptografado = $cpf_cript
        ON MATCH SET
            u.matricula = $matricula,
            u.nome = $nome,
            u.cargo = $cargo,
            u.senha = CASE WHEN $senha_hash IS NOT NULL THEN $senha_hash ELSE u.senha END
            
        WITH u
        MERGE (c:Cargo {nome: $cargo})
        
        WITH u, c
        OPTIONAL MATCH (u)-[r_antigo:ATUA_COMO]->(:Cargo)
        DELETE r_antigo
        
        WITH u, c
        MERGE (u)-[:ATUA_COMO]->(c)
        MERGE (emp:Empresa {id: 'matriz'})
        MERGE (u)-[:TRABALHA_NA]->(emp)
        
        RETURN u
        """
        return self.executar_query(query, {
            "termo_busca": termo_busca,
            "matricula": matricula,
            "nome": nome,
            "senha_hash": senha_hash,
            "cargo": cargo,
            "cpf_hash": cpf_hash,
            "cpf_cript": cpf_cript
        })

    def resetar_senha_funcionario(self, matricula, nova_senha):
        """Substitui a senha do funcionário por um novo hash"""
        nova_senha_hash = self.gerar_hash_senha(nova_senha)
        query = """
        MATCH (u:Funcionario {matricula: $matricula})
        SET u.senha = $senha_hash
        RETURN u.matricula AS matricula
        """
        return self.executar_query(query, {"matricula": matricula, "senha_hash": nova_senha_hash})

    def buscar_funcionario(self, matricula):
        """Busca os dados de um funcionário específico pela matrícula"""
        query = """
        MATCH (u:Funcionario {matricula: $matricula})
        RETURN u.matricula AS matricula, u.nome AS nome, 
               u.senha AS senha, u.cargo AS cargo,
               u.cpf_criptografado AS cpf_criptografado
        """
        resultado = self.executar_query(query, {"matricula": matricula})
        return resultado[0] if resultado else None

    def excluir_funcionario(self, matricula):
        """Remove o funcionário e todos os seus relacionamentos do banco"""
        query = """
        MATCH (u:Funcionario {matricula: $matricula})
        DETACH DELETE u
        """
        self.executar_query(query, {"matricula": matricula})
        return True

    def validar_autorizacao_gerente(self, senha_gerente):
        """Valida a senha de gerentes/admins usando verificação de hash em Python"""
        query = """
        MATCH (u:Funcionario)
        WHERE toLower(u.cargo) CONTAINS 'administrador' 
           OR toLower(u.cargo) CONTAINS 'gerente'
           OR toLower(u.cargo) CONTAINS 'supervisor'
        RETURN u.nome AS nome, u.senha AS senha
        """
        resultados = self.executar_query(query)
        if not resultados:
            return None
        for r in resultados:
            if self.verificar_senha(senha_gerente, r["senha"]):
                return r["nome"]
        return None

    # ==========================================
    # MÓDULO DE ESTOQUE E PRODUTOS
    # ==========================================

    def cadastrar_produto(self, codigo_barras, nome, preco, validade, peso_ml, fabricante, setor, quantidade, caminho_imagem=""):
        """Cadastra um novo produto no banco de grafos com suporte a imagem"""
        query = """
        MERGE (e:Estoque {id: 'matriz'})
        MERGE (s:Setor {nome: $setor})
        MERGE (e)-[:TEM_SETOR]->(s)
        
        MERGE (p:Produto {codigo_barras: $codigo_barras})
        ON CREATE SET 
            p.nome = $nome,
            p.preco = toFloat($preco),
            p.validade = $validade,
            p.peso_ml = $peso_ml,
            p.fabricante = $fabricante,
            p.quantidade_em_estoque = toInteger($quantidade),
            p.caminho_imagem = $caminho_imagem
        ON MATCH SET
            p.nome = $nome,
            p.preco = toFloat($preco),
            p.validade = $validade,
            p.peso_ml = $peso_ml,
            p.fabricante = $fabricante,
            p.quantidade_em_estoque = p.quantidade_em_estoque + toInteger($quantidade),
            p.caminho_imagem = CASE WHEN $caminho_imagem <> "" THEN $caminho_imagem ELSE p.caminho_imagem END
            
        MERGE (s)-[:CONTEM_PRODUTO]->(p)
        RETURN p
        """
        
        parametros = {
            "codigo_barras": codigo_barras, "nome": nome, "preco": preco,
            "validade": validade, "peso_ml": peso_ml, "fabricante": fabricante,
            "setor": setor, "quantidade": quantidade, "caminho_imagem": caminho_imagem
        }
        
        return self.executar_query(query, parametros)

    def buscar_produto_pdv(self, codigo_barras):
        """Retorna os dados essenciais do produto para o PDV"""
        query = """
        MATCH (p:Produto {codigo_barras: $codigo_barras})
        RETURN p.codigo_barras AS codigo_barras, p.nome AS nome, p.preco AS preco, p.quantidade_em_estoque AS estoque
        """
        resultado = self.executar_query(query, {"codigo_barras": codigo_barras})
        return resultado[0] if resultado else None

    def registrar_venda(self, matricula_operador, forma_pagamento, total, lista_itens, num_caixa="Caixa 01"):
        """Grava a venda no Neo4j, conecta ao operador e baixa o estoque."""
        id_cupom = str(uuid.uuid4())[:8].upper()
        data_hora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        resumo = {}
        for item in lista_itens:
            cod = item["codigo_barras"]
            if cod in resumo:
                resumo[cod]["quantidade"] += 1
            else:
                resumo[cod] = {"codigo_barras": cod, "preco": item["preco"], "quantidade": 1}
        
        itens_cypher = list(resumo.values())

        query = """
        MATCH (f:Funcionario {matricula: $matricula})
        CREATE (v:Venda {
            cupom: $cupom,
            data_hora: $data_hora,
            total: toFloat($total),
            forma_pagamento: $forma_pagamento,
            caixa: $caixa
        })
        MERGE (v)-[:REALIZADA_POR]->(f)
        
        MERGE (hv:Modulo {nome: 'Histórico de Vendas'})
        MERGE (hv)-[:REGISTRA_VENDA]->(v)
        WITH v, $itens AS lista_itens
        UNWIND lista_itens AS item
        MATCH (p:Produto {codigo_barras: item.codigo_barras})
        CREATE (v)-[:CONTEM_ITEM {quantidade: item.quantidade, preco_unitario: item.preco}]->(p)
        SET p.quantidade_em_estoque = p.quantidade_em_estoque - item.quantidade
        
        RETURN v.cupom AS cupom
        """
        parametros = {
            "matricula": matricula_operador,
            "cupom": id_cupom,
            "data_hora": data_hora,
            "total": total,
            "forma_pagamento": forma_pagamento,
            "caixa": num_caixa,
            "itens": itens_cypher
        }
        resultado = self.executar_query(query, parametros)
        return resultado[0]["cupom"] if resultado else None

    def listar_produtos_compras(self, termo_busca=""):
        """Retorna os produtos para a planilha de compras, com busca dinâmica por nome ou código"""
        query = """
        MATCH (s:Setor)-[:CONTEM_PRODUTO]->(p:Produto)
        WHERE toLower(p.nome) CONTAINS toLower($busca) OR p.codigo_barras CONTAINS $busca
        RETURN p.codigo_barras AS codigo, p.nome AS nome, s.nome AS setor, 
               p.quantidade_em_estoque AS estoque, 
               COALESCE(p.estoque_minimo, 15) AS estoque_minimo
        ORDER BY estoque ASC
        """
        resultado = self.executar_query(query, {"busca": termo_busca})
        return resultado if resultado else []

    def atualizar_estoque_minimo(self, codigo_barras, novo_minimo):
        """Atualiza a propriedade de limite de alerta de um produto específico"""
        query = """
        MATCH (p:Produto {codigo_barras: $codigo})
        SET p.estoque_minimo = toInteger($minimo)
        RETURN p.nome
        """
        return self.executar_query(query, {"codigo": codigo_barras, "minimo": novo_minimo})

    def buscar_produto_completo(self, codigo_barras):
        """Procura todas as informações de um produto para a tela de edição de estoque"""
        query = """
        MATCH (s:Setor)-[:CONTEM_PRODUTO]->(p:Produto {codigo_barras: $codigo})
        RETURN p.codigo_barras AS codigo_barras, p.nome AS nome, p.preco AS preco, 
               p.quantidade_em_estoque AS quantidade, p.validade AS validade, 
               p.peso_ml AS peso_ml, p.fabricante AS fabricante, s.nome AS setor,
               p.caminho_imagem AS caminho_imagem
        """
        resultado = self.executar_query(query, {"codigo": codigo_barras})
        return resultado[0] if resultado else None

    def atualizar_produto_existente(self, codigo_barras, nome, preco, validade, peso_ml, fabricante, quantidade):
        """Atualiza os dados de um produto que já existe no banco"""
        query = """
        MATCH (p:Produto {codigo_barras: $codigo_barras})
        SET p.nome = $nome,
            p.preco = toFloat($preco),
            p.validade = $validade,
            p.peso_ml = $peso_ml,
            p.fabricante = $fabricante,
            p.quantidade_em_estoque = toInteger($quantidade)
        RETURN p
        """
        parametros = {
            "codigo_barras": codigo_barras, "nome": nome, "preco": preco,
            "validade": validade, "peso_ml": peso_ml, "fabricante": fabricante,
            "quantidade": quantidade
        }
        return self.executar_query(query, parametros)

    def listar_historico_vendas(self, termo_busca=""):
        """Retorna o histórico de vendas, permitindo busca por cupom ou nome do operador"""
        query = """
        MATCH (v:Venda)-[:REALIZADA_POR]->(f:Funcionario)
        WHERE toLower(v.cupom) CONTAINS toLower($busca) OR toLower(f.nome) CONTAINS toLower($busca)
        RETURN v.cupom AS cupom, v.data_hora AS data, v.total AS total, 
               v.forma_pagamento AS pagamento, f.nome AS operador, v.caixa AS caixa
        ORDER BY v.data_hora DESC
        """
        resultado = self.executar_query(query, {"busca": termo_busca})
        return resultado if resultado else []

    def listar_itens_cupom(self, cupom):
        """Retorna a lista de produtos vendidos em um cupom específico"""
        query = """
        MATCH (v:Venda {cupom: $cupom})-[r:CONTEM_ITEM]->(p:Produto)
        RETURN p.codigo_barras AS codigo, p.nome AS nome, 
               r.quantidade AS quantidade, r.preco_unitario AS preco
        """
        resultado = self.executar_query(query, {"cupom": cupom})
        return resultado if resultado else []

    # ==========================================
    # MÓDULO DE FORNECEDORES
    # ==========================================
    def cadastrar_fornecedor(self, cnpj, razao_social, nome_fantasia, telefone, email, setor):
        """Cadastra um fornecedor e cria o relacionamento com o Setor que ele atende"""
        query = """
        MERGE (s:Setor {nome: $setor})
        MERGE (f:Fornecedor {cnpj: $cnpj})
        ON CREATE SET 
            f.razao_social = $razao_social,
            f.nome_fantasia = $nome_fantasia,
            f.telefone = $telefone,
            f.email = $email
        ON MATCH SET
            f.razao_social = $razao_social,
            f.nome_fantasia = $nome_fantasia,
            f.telefone = $telefone,
            f.email = $email
        MERGE (f)-[:FORNECE_PARA]->(s)
        MERGE (forn_mod:Modulo {nome: 'Fornecedores'})
        MERGE (forn_mod)-[:POSSUI_FORNECEDOR]->(f)
        RETURN f
        """
        parametros = {
            "cnpj": cnpj, "razao_social": razao_social, "nome_fantasia": nome_fantasia,
            "telefone": telefone, "email": email, "setor": setor
        }
        return self.executar_query(query, parametros)

    def listar_fornecedores(self, termo_busca="", filtro_setor="Todos"):
        """Busca fornecedores, permitindo filtrar por texto e/ou categoria de setor"""
        query = """
        MATCH (f:Fornecedor)-[:FORNECE_PARA]->(s:Setor)
        WHERE (toLower(f.nome_fantasia) CONTAINS toLower($busca) OR toLower(f.cnpj) CONTAINS toLower($busca))
        """
        if filtro_setor != "Todos":
            query += " AND s.nome = $setor "
            
        query += """
        RETURN f.cnpj AS cnpj, f.nome_fantasia AS nome_fantasia, 
               f.telefone AS telefone, f.email AS email, s.nome AS setor
        ORDER BY s.nome, f.nome_fantasia
        """
        resultado = self.executar_query(query, {"busca": termo_busca, "setor": filtro_setor})
        return resultado if resultado else []


# Teste isolado do banco de dados
if __name__ == "__main__":
    db = ConexaoNeo4j()
    if db.driver:
        db.setup_inicial()
        db.fechar()