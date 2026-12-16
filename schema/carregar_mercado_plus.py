#!/usr/bin/env python3
"""
Cria (se nao existir) o database 'mercadoplus' no Neo4j Enterprise/Desktop,
carrega todos os 16 CSVs normalizados, aplica PBKDF2/SHA-256/Fernet nos
funcionarios e aplica o schema formal GRAPH TYPE (Cypher 25).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
import secrets
import sys
import time
from pathlib import Path

from cryptography.fernet import Fernet
from dotenv import load_dotenv
from neo4j import GraphDatabase
from neo4j.exceptions import ClientError

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "schema"
IMPORT_DIR = ROOT / "Import"
IMPORT_CYPHER = SCHEMA_DIR / "MercadoPLUS_Import_v1.cypher"
GRAPH_TYPE_CYPHER = SCHEMA_DIR / "MercadoPLUS_GraphType_v1.cypher"


def split_cypher(text: str) -> list[str]:
    stmts: list[str] = []
    buf: list[str] = []
    i, n = 0, len(text)
    in_sq = in_dq = in_bt = False
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if not (in_sq or in_dq or in_bt):
            if ch == "/" and nxt == "/":
                while i < n and text[i] != "\n":
                    i += 1
                continue
            if ch == "/" and nxt == "*":
                i += 2
                while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                    i += 1
                i += 2
                continue
            if ch == ";":
                s = "".join(buf).strip()
                if s:
                    stmts.append(s)
                buf = []
                i += 1
                continue
        if ch == "\\" and (in_sq or in_dq) and i + 1 < n:
            buf.append(ch)
            buf.append(nxt)
            i += 2
            continue
        if ch == "'" and not (in_dq or in_bt):
            in_sq = not in_sq
        elif ch == '"' and not (in_sq or in_bt):
            in_dq = not in_dq
        elif ch == "`" and not (in_sq or in_dq):
            in_bt = not in_bt
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


def gerar_hash_senha(senha: str) -> str:
    salt = secrets.token_hex(16)
    hb = hashlib.pbkdf2_hmac("sha256", senha.encode(), salt.encode(), 100_000)
    return f"{salt}${hb.hex()}"


def gerar_hash_cpf(cpf: str) -> str:
    limpo = "".join(filter(str.isdigit, str(cpf)))
    return hashlib.sha256(limpo.encode()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="Carrega o banco Markt-Plus v1.0 no Neo4j.")
    parser.add_argument("--database", default="mercadoplus", help="Nome do database alvo (padrao: mercadoplus)")
    parser.add_argument("--senha-padrao", default="123456", help="Senha inicial dos usuarios de demonstracao")
    args = parser.parse_args()

    load_dotenv(ROOT / ".env")
    uri = os.getenv("NEO4J_URI")
    user = os.getenv("NEO4J_USER", "neo4j")
    password = os.getenv("NEO4J_PASSWORD")
    chave = os.getenv("CHAVE_CRIPTOGRAFIA")
    fernet = Fernet(chave.encode()) if chave else None

    if not uri or not password:
        print("ERRO: Configure NEO4J_URI e NEO4J_PASSWORD em C:\\mercado\\.env")
        return 1

    print(f"Conectando a {uri} (database alvo: '{args.database}')...")
    driver = GraphDatabase.driver(uri, auth=(user, password), notifications_min_severity="OFF")
    driver.verify_connectivity()

    try:
        # 1. Criar database dedicado (preservando o 'neo4j' antigo intacto)
        if args.database != "neo4j":
            with driver.session(database="system") as sys_sess:
                sys_sess.run(f"CREATE DATABASE `{args.database}` IF NOT EXISTS WAIT").consume()
            print(f"OK: Database '{args.database}' pronto (database 'neo4j' antigo preservado intacto).")

        with driver.session(database=args.database) as sess:
            # 1b. Limpa eventual GRAPH TYPE Cypher 25 anterior para permitir apoc.schema.assert()
            try:
                sess.run("CYPHER 25 ALTER CURRENT GRAPH TYPE SET {}").consume()
            except Exception:
                pass

            # 2. Executar import Cypher
            stmts = split_cypher(IMPORT_CYPHER.read_text(encoding="utf-8"))
            print(f"Executando {len(stmts)} blocos de importacao em '{args.database}'...")
            t0 = time.time()
            for idx, stmt in enumerate(stmts, 1):
                first = stmt.splitlines()[0][:70]
                sess.run(stmt).consume()
                print(f"  [{idx:02d}/{len(stmts)}] OK  {first}")

            # 3. Aplicar seguranca LGPD (PBKDF2 nas senhas + SHA-256 e Fernet nos CPFs)
            print("Aplicando hashes de senha (PBKDF2) e criptografia de CPF (SHA-256 + Fernet)...")
            with (IMPORT_DIR / "funcionarios.csv").open(encoding="utf-8", newline="") as f:
                funcs = list(csv.DictReader(f))
            for fn in funcs:
                cpf_limpo = "".join(filter(str.isdigit, fn["CPF"]))
                cpf_hash = gerar_hash_cpf(cpf_limpo)
                cpf_cript = fernet.encrypt(cpf_limpo.encode()).decode() if fernet else ""
                senha_hash = gerar_hash_senha(args.senha_padrao)
                sess.run(
                    """
                    MATCH (f:Funcionario {FuncionarioID: $fid})-[:TEM_PESSOA]->(p:Pessoa)
                    SET f.SenhaHash = $senha_hash,
                        p.CPFHash = $cpf_hash,
                        p.CPFCriptografado = $cpf_cript
                    """,
                    fid=fn["FuncionarioID"],
                    senha_hash=senha_hash,
                    cpf_hash=cpf_hash,
                    cpf_cript=cpf_cript,
                ).consume()
            sess.run(
                "CREATE CONSTRAINT pessoa_cpf_unico IF NOT EXISTS FOR (p:Pessoa) REQUIRE p.CPFHash IS UNIQUE"
            ).consume()
            print(f"OK: {len(funcs)} funcionarios atualizados com seguranca LGPD (senha padrao: {args.senha_padrao}).")

            # 4. Aplicar GRAPH TYPE (Cypher 25)
            print(f"Aplicando GRAPH TYPE ({GRAPH_TYPE_CYPHER.name})...")
            gt_stmts = split_cypher(GRAPH_TYPE_CYPHER.read_text(encoding="utf-8"))
            for idx, stmt in enumerate(gt_stmts, 1):
                try:
                    sess.run("CYPHER 25 " + stmt).consume()
                    print(f"  [GT {idx}/{len(gt_stmts)}] OK")
                except ClientError as e:
                    print(f"  AVISO GRAPH TYPE bloco {idx}: {e}")
                    break

            # 5. Resumo final
            nodes = sess.run("MATCH (n) RETURN count(n) AS c").single()["c"]
            rels = sess.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
            estados_prod = sess.run(
                """
                MATCH (st)-[r]->(p:Produto)
                WHERE st:ProdutoDisponiveL OR st:ProdutoEstoqueBaixO OR st:ProdutoEsgotadO OR st:ProdutoDescontinuadO
                RETURN labels(st)[0] AS estado, count(p) AS qtd ORDER BY estado
                """
            ).data()
            estados_po = sess.run(
                """
                MATCH (st)-[r]->(po:PedidoCompra)
                WHERE st:NewPoS OR st:PriorityPoS OR st:ApprovedPoS OR st:SubmittedPoS OR st:RejectedPoS OR st:CancelledPoS OR st:ClosedPoS
                RETURN labels(st)[0] AS estado, count(po) AS qtd ORDER BY estado
                """
            ).data()
            print(f"\nConcluido em {time.time() - t0:.1f}s!")
            print(f"Grafo '{args.database}': {nodes} nos, {rels} relacionamentos.")
            print("Estados de Produto:", estados_prod)
            print("Estados de PO:", estados_po)
    finally:
        driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
