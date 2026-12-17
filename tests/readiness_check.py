"""
Markt-Plus — Readiness Check (Pre-Demo / Pre-Stress-Test)
Inspirado no guia Graph-Native de Marcos Pinedo (NorthWind PLUS):
Exibe contagens por estado em todos os workflows, itens travados, retencao 12m,
saude das invariantes e sincronia da ONTOLOGY_VERSION.
"""

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from database import ConexaoNeo4j


def executar_readiness_check(verbose: bool = True) -> dict:
    db = ConexaoNeo4j()
    try:
        sem_path = ROOT / "kb" / "semantics.json"
        ont_ver = json.loads(sem_path.read_text(encoding="utf-8")).get("ontology_version", "?") if sem_path.is_file() else "N/A"

        pipeline = {}
        consultas = {
            "produtos": """
                MATCH (st)-[r:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO|IS_PRODUTO_DESCONTINUADO]->(p:Produto)
                RETURN head(labels(st)) AS estado, count(DISTINCT p) AS total ORDER BY estado
            """,
            "lotes": """
                MATCH (st)-[r:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(l:Lote)
                RETURN head(labels(st)) AS estado, count(DISTINCT l) AS total ORDER BY estado
            """,
            "pos": """
                MATCH (st)-[r:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE|IS_APPROVED_PO_STATE|IS_SUBMITTED_PO_STATE|IS_REJECTED_PO_STATE|IS_CANCELLED_PO_STATE|IS_CLOSED_PO_STATE]->(po:PedidoCompra)
                RETURN head(labels(st)) AS estado, count(DISTINCT po) AS total ORDER BY estado
            """,
            "vendas": """
                MATCH (st)-[r:IS_VENDA_CONCLUIDA|IS_VENDA_CANCELADA]->(v:Venda)
                RETURN head(labels(st)) AS estado, count(DISTINCT v) AS total ORDER BY estado
            """,
            "cancelamentos": """
                MATCH (st)-[r:IS_CANCELAMENTO_PENDENTE|IS_CANCELAMENTO_APROVADO|IS_CANCELAMENTO_NEGADO]->(sc:SolicitacaoCancelamento)
                RETURN head(labels(st)) AS estado, count(DISTINCT sc) AS total ORDER BY estado
            """,
            "funcionarios": """
                MATCH (st)-[r:IS_FUNCIONARIO_ATIVO|IS_FUNCIONARIO_DESLIGADO]->(f:Funcionario)
                RETURN head(labels(st)) AS estado, count(DISTINCT f) AS total ORDER BY estado
            """,
            "dependentes": """
                MATCH (st)-[r:IS_DEPENDENTE_ATIVO|IS_DEPENDENTE_REMOVIDO]->(d:Dependente)
                RETURN head(labels(st)) AS estado, count(DISTINCT d) AS total ORDER BY estado
            """,
        }
        for chave, q in consultas.items():
            rows = db.executar_query(q) or []
            pipeline[chave] = {r["estado"]: int(r["total"]) for r in rows}

        # Checagem de invariantes criticas (0 anomalias esperado)
        anomalias = db.executar_query(
            """
            CALL () {
                MATCH (p:Produto)
                OPTIONAL MATCH (st)-[r:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO|IS_PRODUTO_DESCONTINUADO]->(p)
                WITH p, count(r) AS q WHERE q <> 1
                RETURN 'Produto_estado_invalido' AS tipo, count(p) AS qtd
                UNION ALL
                MATCH (l:Lote)
                OPTIONAL MATCH (st)-[r:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(l)
                WITH l, count(r) AS q WHERE q <> 1
                RETURN 'Lote_estado_invalido' AS tipo, count(l) AS qtd
                UNION ALL
                MATCH (po:PedidoCompra)
                OPTIONAL MATCH (st)-[r:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE|IS_APPROVED_PO_STATE|IS_SUBMITTED_PO_STATE|IS_REJECTED_PO_STATE|IS_CANCELLED_PO_STATE|IS_CLOSED_PO_STATE]->(po)
                WITH po, count(r) AS q WHERE q <> 1
                RETURN 'PO_estado_invalido' AS tipo, count(po) AS qtd
                UNION ALL
                MATCH (d:Dependente)
                OPTIONAL MATCH (st)-[r:IS_DEPENDENTE_ATIVO|IS_DEPENDENTE_REMOVIDO]->(d)
                WITH d, count(r) AS q WHERE q <> 1
                RETURN 'Dependente_estado_invalido' AS tipo, count(d) AS qtd
                UNION ALL
                MATCH (p:Produto)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
                WHERE ne.Quantidade < 0
                RETURN 'Estoque_negativo' AS tipo, count(p) AS qtd
            }
            RETURN tipo, qtd
            """
        ) or []
        anomalias_map = {a["tipo"]: int(a["qtd"]) for a in anomalias}
        saudavel = all(v == 0 for v in anomalias_map.values())

        retencao = db.obter_status_retencao_pdv()
        res = {
            "ontology_version": ont_ver,
            "database": db.database,
            "saudavel": saudavel,
            "anomalias": anomalias_map,
            "pipeline": pipeline,
            "retencao_12m": {
                "data_corte": retencao["data_corte"],
                "vendas_ativas": retencao["vendas_ativas"],
                "vendas_vencidas": retencao["vendas_vencidas"],
                "resumos_mensais": len(retencao["resumos_mensais"]),
            },
        }
        if verbose:
            print(f"\n=== MARKT-PLUS READINESS CHECK (ONTOLOGY {ont_ver} | DB={db.database}) ===")
            for k, mapa in pipeline.items():
                resumo = ", ".join(f"{e}: {c}" for e, c in mapa.items()) or "vazio"
                print(f"  [{k.upper():13}] {resumo}")
            print(f"  [RETENCAO 12M ] corte={retencao['data_corte']} | ativas={retencao['vendas_ativas']} | vencidas={retencao['vendas_vencidas']} | resumos={len(retencao['resumos_mensais'])}")
            print(f"  [INVARIANTES  ] {'OK (0 anomalias)' if saudavel else anomalias_map}")
        return res
    finally:
        db.fechar()


if __name__ == "__main__":
    out = executar_readiness_check(verbose=True)
    sys.exit(0 if out["saudavel"] else 1)
