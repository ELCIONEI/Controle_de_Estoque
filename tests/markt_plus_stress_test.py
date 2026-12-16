#!/usr/bin/env python3
"""
Markt-Plus Concurrency Stress Harness (inspirado em NorthwindPlus_Stress_Test.py)
=================================================================================

Executa 6 loops concorrentes de operacoes reais contra o grafo Neo4j (Cypher 25
GRAPH TYPE + APOC Lock + re-check sob lock + retry automatico em TransientError):

  1. pdv-venda             -- Vendas concorrentes nos caixas (Caixa 01..06) com baixa
                              FEFO em (:Lote) + (:NivelEstoque) sob apoc.lock.nodes
  2. lote-promocao         -- Inicia e encerra promocoes (:PromocaoLote) concorrentes
  3. po-criacao            -- Cria 1 PO consolidado por fornecedor abaixo do minimo
  4. po-aprovacao          -- Cascata real L1 -> L2 -> L3 (passthrough), PriorityPoS,
                              rejeicoes e resubmissoes (HAS_PREVIOUS_PO)
  5. comprador-recebimento -- BUY-001 submete ApprovedPoS -> SubmittedPoS e REC-001
                              registra entrega fisica criando (:Lote) + GEROU_LOTE
  6. financeiro-pagamento  -- FIN-001 paga e fecha POs entregues (SubmittedPoS -> ClosedPoS)

Modos de uso:
  # Rodar TODOS os 6 loops concorrentemente por 30 segundos no banco isolado mercadoplus_stress:
  python tests/markt_plus_stress_test.py --database mercadoplus_stress --loop all --rate 30 --duracao 30 --verificar-invariantes

  # Ou abrir terminais separados (1 loop por processo OS, igual ao NorthWind PLUS):
  python tests/markt_plus_stress_test.py --database mercadoplus_stress --loop pdv-venda --rate 40
  python tests/markt_plus_stress_test.py --database mercadoplus_stress --loop po-aprovacao --rate 20
"""

from __future__ import annotations

import argparse
import datetime
import logging
import os
import pathlib
import random
import signal
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

from dotenv import load_dotenv
from neo4j import Driver, GraphDatabase, NotificationDisabledClassification
from neo4j.exceptions import TransientError

ROOT = pathlib.Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(threadName)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("markt-plus-stress")

STOP_EVENT = threading.Event()


@dataclass
class RunStats:
    loop_name: str
    executions: int = 0
    retries: int = 0
    errors: int = 0
    no_op: int = 0
    start_time: float = field(default_factory=time.perf_counter)


def execute_with_retry(
    driver: Driver,
    work_fn: Callable,
    stats: RunStats,
    database: str,
    max_retries: int = 6,
):
    """Executa transacao de escrita com retry em TransientError (deadlocks / lock contention)."""
    attempt = 0
    while True:
        try:
            with driver.session(database=database) as session:
                return session.execute_write(work_fn)
        except TransientError as exc:
            attempt += 1
            stats.retries += 1
            if attempt > max_retries:
                log.error(f"[{stats.loop_name}] Desistiu apos {max_retries} retries: {exc}")
                stats.errors += 1
                return None
            wait = min(2 ** attempt * 0.05, 1.5) + random.uniform(0, 0.08)
            time.sleep(wait)
        except Exception as exc:
            log.error(f"[{stats.loop_name}] Erro nao recuperavel: {exc}")
            stats.errors += 1
            return None


# ---------------------------------------------------------------------------
# LOOP 1: pdv-venda (multiplos caixas + baixa FEFO concorrente sob lock)
# ---------------------------------------------------------------------------

def step_pdv_venda(driver: Driver, stats: RunStats, database: str):
    cupom = f"CPST{uuid.uuid4().hex[:5].upper()}"
    venda_id = f"VND-ST-{uuid.uuid4().hex[:6].upper()}"
    qtd_pedida = random.randint(1, 3)

    def _work(tx):
        # Escolhe 1 produto disponivel + lote FEFO, trava NivelEstoque e Lote e re-checa sob lock!
        rec = tx.run(
            """
            MATCH (p:Produto)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
            MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
            WHERE NOT (:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO]->(p)
              AND ne.Quantidade >= $qtd
            WITH p, ne, nr ORDER BY rand() LIMIT 1
            OPTIONAL MATCH (p)-[:TEM_LOTE]->(l:Lote)
            WHERE l.StatusLote IN ['Ativo', 'EmPromocao'] AND l.QuantidadeLote >= $qtd
            WITH p, ne, nr, l ORDER BY l.DataValidade ASC, l.DataEntrada ASC
            WITH p, ne, nr, head(collect(l)) AS lote
            WHERE lote IS NOT NULL
            CALL apoc.lock.nodes([ne, lote])
            // Re-check obrigatorio sob lock (evita estoque/lote negativo sob concorrencia)
            WITH p, ne, nr, lote
            WHERE ne.Quantidade >= $qtd AND lote.QuantidadeLote >= $qtd
              AND lote.StatusLote IN ['Ativo', 'EmPromocao']
            MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)
            WHERE f.Matricula IN ['OP-001', 'OP-002', 'OP-003']
            WITH p, ne, nr, lote, f ORDER BY rand() LIMIT 1
            MATCH (:CaixaAtivO)-[:IS_CAIXA_ATIVO]->(cx:Caixa)
            WITH p, ne, nr, lote, f, cx ORDER BY rand() LIMIT 1
            MATCH (:FormaPagamentoS)-[:TEM_FORMA_PAGAMENTO]->(pg:FormaPagamento)
            WITH p, ne, nr, lote, f, cx, pg ORDER BY rand() LIMIT 1
            MATCH (:ClienteS)-[:TEM_CLIENTE]->(cli:Cliente)
            WITH p, ne, nr, lote, f, cx, pg, cli ORDER BY rand() LIMIT 1
            MATCH (vndc:VendaConcluidA {Status: 'Concluida'})
            MATCH (le:LoteEsgotadO {Status: 'Esgotado'})
            OPTIONAL MATCH (lote)-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true})
            WITH p, ne, nr, lote, f, cx, pg, cli, vndc, le, pr,
                 toFloat(coalesce(pr.PrecoPromocional, lote.PrecoVenda, p.PrecoUnitario)) AS preco_prat,
                 (pr IS NOT NULL) AS em_promo
            WITH p, ne, nr, lote, f, cx, pg, cli, vndc, le, pr, preco_prat, em_promo,
                 round(preco_prat * $qtd * 100.0) / 100.0 AS total
            CREATE (v:Venda {
                VendaID: $vid, Cupom: $cupom, DataHora: datetime(), Total: toFloat(total)
            })
            CREATE (v)-[:REALIZADA_POR {DataHora: datetime()}]->(f)
            CREATE (v)-[:NO_CAIXA]->(cx)
            CREATE (v)-[:PAGO_COM {Valor: toFloat(total)}]->(pg)
            CREATE (v)-[:VENDA_PARA_CLIENTE]->(cli)
            CREATE (vndc)-[:IS_VENDA_CONCLUIDA {DataHora: datetime()}]->(v)
            CREATE (v)-[:CONTEM_ITEM {
                ItemSeq: 1, Quantidade: toInteger($qtd), PrecoUnitario: preco_prat,
                Desconto: 0.0, Subtotal: toFloat(total)
            }]->(p)
            CREATE (v)-[:BAIXOU_DO_LOTE {
                Quantidade: toInteger($qtd), PrecoVendaPraticado: preco_prat, EmPromocao: em_promo
            }]->(lote)
            SET ne.Quantidade = ne.Quantidade - toInteger($qtd),
                ne.UltimaAtualizacao = datetime(),
                lote.QuantidadeLote = lote.QuantidadeLote - toInteger($qtd)
            WITH p, ne, nr, lote, le, pr, v, total
            FOREACH (_ IN CASE WHEN lote.QuantidadeLote = 0 THEN [1] ELSE [] END |
                SET lote.StatusLote = 'Esgotado', lote.DataEsgotamento = datetime()
            )
            FOREACH (_ IN CASE WHEN lote.QuantidadeLote = 0 AND pr IS NOT NULL THEN [1] ELSE [] END |
                SET pr.DataFim = datetime(), pr.Ativa = false
            )
            WITH p, ne, nr, lote, le, v, total
            OPTIONAL MATCH (st_l)-[rl:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(lote)
            WHERE lote.QuantidadeLote = 0
            DELETE rl
            FOREACH (_ IN CASE WHEN lote.QuantidadeLote = 0 THEN [1] ELSE [] END |
                CREATE (le)-[:IS_LOTE_ESGOTADO {Desde: datetime()}]->(lote)
            )
            WITH p, ne, nr, v, total
            OPTIONAL MATCH (st_p)-[rp:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO]->(p)
            DELETE rp
            WITH p, ne, nr, v, total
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
            RETURN v.Cupom AS cupom, p.NomeProduto AS prod, total AS total
            """,
            vid=venda_id,
            cupom=cupom,
            qtd=qtd_pedida,
        ).single()
        return dict(rec) if rec else None

    res = execute_with_retry(driver, _work, stats, database)
    if res:
        stats.executions += 1
    else:
        stats.no_op += 1


# ---------------------------------------------------------------------------
# LOOP 2: lote-promocao (inicia / encerra promocoes sob lock)
# ---------------------------------------------------------------------------

def step_lote_promocao(driver: Driver, stats: RunStats, database: str):
    iniciar = random.random() < 0.55
    promo_id = f"PRM-ST-{uuid.uuid4().hex[:5].upper()}"

    def _work(tx):
        if iniciar:
            rec = tx.run(
                """
                MATCH (:LoteAtivO)-[:IS_LOTE_ATIVO]->(l:Lote)
                WHERE l.QuantidadeLote > 0
                WITH l ORDER BY rand() LIMIT 1
                CALL apoc.lock.nodes([l])
                WITH l
                WHERE l.StatusLote = 'Ativo' AND l.QuantidadeLote > 0
                  AND NOT EXISTS { (l)-[:TEVE_PROMOCAO]->(:PromocaoLote {Ativa: true}) }
                MATCH (lp:LoteEmPromocaO {Status: 'EmPromocao'})
                OPTIONAL MATCH (st)-[r:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(l)
                DELETE r
                SET l.StatusLote = 'EmPromocao'
                CREATE (lp)-[:IS_LOTE_EM_PROMOCAO {Desde: datetime()}]->(l)
                CREATE (pr:PromocaoLote {
                    PromocaoID: $pid,
                    PrecoPromocional: round(coalesce(l.PrecoVenda, 10.0) * 0.85 * 100.0) / 100.0,
                    PrecoAnterior: toFloat(coalesce(l.PrecoVenda, 10.0)),
                    DataInicio: datetime(),
                    DataFim: null,
                    Motivo: 'Stress test giro FEFO',
                    Ativa: true
                })
                CREATE (l)-[:TEVE_PROMOCAO]->(pr)
                RETURN l.NumeroLote AS lote, pr.PromocaoID AS pid
                """,
                pid=promo_id,
            ).single()
            return dict(rec) if rec else None

        rec = tx.run(
            """
            MATCH (:LoteEmPromocaO)-[:IS_LOTE_EM_PROMOCAO]->(l:Lote)-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true})
            WITH l, pr ORDER BY rand() LIMIT 1
            CALL apoc.lock.nodes([l, pr])
            WITH l, pr
            WHERE pr.Ativa = true
            MATCH (la:LoteAtivO {Status: 'Ativo'}), (le:LoteEsgotadO {Status: 'Esgotado'})
            SET pr.DataFim = datetime(), pr.Ativa = false,
                l.StatusLote = CASE WHEN l.QuantidadeLote <= 0 THEN 'Esgotado' ELSE 'Ativo' END
            WITH l, pr, la, le
            OPTIONAL MATCH (st)-[r:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(l)
            DELETE r
            FOREACH (_ IN CASE WHEN l.StatusLote = 'Ativo' THEN [1] ELSE [] END |
                CREATE (la)-[:IS_LOTE_ATIVO {Desde: datetime()}]->(l)
            )
            FOREACH (_ IN CASE WHEN l.StatusLote = 'Esgotado' THEN [1] ELSE [] END |
                CREATE (le)-[:IS_LOTE_ESGOTADO {Desde: datetime()}]->(l)
            )
            RETURN l.NumeroLote AS lote, pr.PromocaoID AS pid
            """
        ).single()
        return dict(rec) if rec else None

    res = execute_with_retry(driver, _work, stats, database)
    if res:
        stats.executions += 1
    else:
        stats.no_op += 1


# ---------------------------------------------------------------------------
# LOOP 3: po-criacao (1 PO consolidado por fornecedor abaixo do minimo)
# ---------------------------------------------------------------------------

def step_po_criacao(driver: Driver, stats: RunStats, database: str):
    po_num = f"PO-ST-{uuid.uuid4().hex[:5].upper()}"
    prioritario = random.random() < 0.15

    def _work(tx):
        rec = tx.run(
            """
            MATCH (:FornecedorAtivO)-[:IS_FORNECEDOR_ATIVO]->(forn:Fornecedor)-[:FORNECE_PRODUTO]->(p:Produto)
            MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
            MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
            MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
            WHERE NOT (:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO]->(p)
              AND (ne.Quantidade + np.QuantidadeEmPedido) <= nr.EstoqueMinimo
            WITH forn, collect({p: p, ne: ne, nr: nr, np: np}) AS candidatos
            WITH forn, candidatos ORDER BY rand() LIMIT 1
            CALL apoc.lock.nodes([forn])
            // Evita criar PO duplicado para o mesmo fornecedor se ja houver um em NewPoS/PriorityPoS/ApprovedPoS
            WITH forn, candidatos
            WHERE NOT EXISTS {
                MATCH (st)-[]->(po_ab:PedidoCompra)-[:PO_PARA_FORNECEDOR]->(forn)
                WHERE st:NewPoS OR st:PriorityPoS OR st:ApprovedPoS
            }
            MATCH (criador:Funcionario {Matricula: 'ACO-001'})
            MATCH (npo:NewPoS {Name: 'NewPoS'}), (ppo:PriorityPoS {Name: 'PriorityPoS'})
            OPTIONAL MATCH (trp:Transportadora {TransportadoraID: 'TRP-01'})
            WITH forn, candidatos[0..5] AS itens, criador, npo, ppo, trp
            WITH forn, itens, criador, npo, ppo, trp,
                 reduce(tot = 0.0, x IN itens |
                     tot + (CASE WHEN (x.nr.EstoqueMinimo * 2 - x.ne.Quantidade - x.np.QuantidadeEmPedido) > 10
                                 THEN (x.nr.EstoqueMinimo * 2 - x.ne.Quantidade - x.np.QuantidadeEmPedido) ELSE 10 END)
                           * toFloat(coalesce(x.p.CustoUnitario, 10.0))
                 ) AS val_tot
            CREATE (po:PedidoCompra {
                PONumber: $po_num,
                DataCriacao: datetime(),
                ValorTotal: round(val_tot * 100.0) / 100.0,
                Origem: 'stress',
                Justificativa: CASE WHEN $prio THEN 'PRIORITY: Reposicao automatica stress' ELSE 'Reposicao consolidada stress' END
            })
            CREATE (po)-[:PO_CRIADO_POR {DataHora: datetime(), Origem: 'stress', Justificativa: po.Justificativa}]->(criador)
            CREATE (po)-[:PO_PARA_FORNECEDOR]->(forn)
            FOREACH (_ IN CASE WHEN trp IS NOT NULL THEN [1] ELSE [] END | CREATE (po)-[:PO_TRANSPORTADORA]->(trp))
            FOREACH (_ IN CASE WHEN $prio THEN [1] ELSE [] END | CREATE (ppo)-[:IS_PRIORITY_PO_STATE {DataHora: datetime()}]->(po))
            FOREACH (_ IN CASE WHEN NOT $prio THEN [1] ELSE [] END | CREATE (npo)-[:IS_NEW_PO_STATE {DataHora: datetime()}]->(po))
            WITH po, itens
            UNWIND range(0, size(itens) - 1) AS i
            WITH po, itens[i] AS x, i + 1 AS seq
            WITH po, x.p AS prod, seq,
                 CASE WHEN (x.nr.EstoqueMinimo * 2 - x.ne.Quantidade - x.np.QuantidadeEmPedido) > 10
                      THEN (x.nr.EstoqueMinimo * 2 - x.ne.Quantidade - x.np.QuantidadeEmPedido) ELSE 10 END AS qtd,
                 toFloat(coalesce(x.p.CustoUnitario, 10.0)) AS custo
            CREATE (po)-[:TEM_ITEM_PO {
                ItemSeq: seq,
                QuantidadePedida: toInteger(qtd),
                QuantidadeRecomendada: toInteger(qtd),
                CustoUnitario: custo,
                Desconto: 0.0,
                Subtotal: round(qtd * custo * 100.0) / 100.0
            }]->(prod)
            RETURN DISTINCT po.PONumber AS po, po.ValorTotal AS valor
            """,
            po_num=po_num,
            prio=prioritario,
        ).single()
        return dict(rec) if rec else None

    res = execute_with_retry(driver, _work, stats, database)
    if res:
        stats.executions += 1
    else:
        stats.no_op += 1


# ---------------------------------------------------------------------------
# LOOP 4: po-aprovacao (cascata L1 -> L2 -> L3, PriorityPoS, rejeicao/resub)
# ---------------------------------------------------------------------------

def step_po_aprovacao(driver: Driver, stats: RunStats, database: str):
    acao_rand = random.random()

    def _work(tx):
        # 15% tenta resubmeter um RejectedPoS ainda nao resubmetido
        if acao_rand < 0.15:
            novo_po = f"PO-RS-{uuid.uuid4().hex[:5].upper()}"
            rec = tx.run(
                """
                MATCH (:RejectedPoS)-[:IS_REJECTED_PO_STATE]->(old:PedidoCompra)
                WHERE NOT EXISTS { (:PedidoCompra)-[:HAS_PREVIOUS_PO]->(old) }
                WITH old ORDER BY rand() LIMIT 1
                CALL apoc.lock.nodes([old])
                WITH old
                WHERE EXISTS { (:RejectedPoS)-[:IS_REJECTED_PO_STATE]->(old) }
                  AND NOT EXISTS { (:PedidoCompra)-[:HAS_PREVIOUS_PO]->(old) }
                MATCH (old)-[:PO_PARA_FORNECEDOR]->(forn:Fornecedor)
                MATCH (criador:Funcionario {Matricula: 'ACO-001'})
                MATCH (npo:NewPoS {Name: 'NewPoS'})
                CREATE (novo:PedidoCompra {
                    PONumber: $novo_po, DataCriacao: datetime(),
                    ValorTotal: old.ValorTotal, Origem: 'stress',
                    Justificativa: 'Resubmissao automatica stress de ' + old.PONumber
                })
                CREATE (novo)-[:PO_CRIADO_POR {DataHora: datetime(), Origem: 'stress', Justificativa: novo.Justificativa}]->(criador)
                CREATE (novo)-[:PO_PARA_FORNECEDOR]->(forn)
                CREATE (npo)-[:IS_NEW_PO_STATE {DataHora: datetime()}]->(novo)
                CREATE (novo)-[:HAS_PREVIOUS_PO {DataHora: datetime(), Origem: 'stress', Justificativa: novo.Justificativa}]->(old)
                WITH novo, old
                MATCH (old)-[it:TEM_ITEM_PO]->(p:Produto)
                CREATE (novo)-[:TEM_ITEM_PO {
                    ItemSeq: it.ItemSeq, QuantidadePedida: it.QuantidadePedida,
                    QuantidadeRecomendada: coalesce(it.QuantidadeRecomendada, it.QuantidadePedida),
                    CustoUnitario: it.CustoUnitario, Desconto: 0.0, Subtotal: it.Subtotal
                }]->(p)
                RETURN DISTINCT novo.PONumber AS po
                """,
                novo_po=novo_po,
            ).single()
            if rec:
                return dict(rec)

        # Le faixas direto dos nos (:Cargo) (Regras como Dados)
        rec = tx.run(
            """
            MATCH (c1:Cargo {NivelAprovacao: 'L1'}) WITH max(c1.LimiteAprovacao) AS l1_lim
            MATCH (c2:Cargo {NivelAprovacao: 'L2'}) WITH l1_lim, max(c2.LimiteAprovacao) AS l2_lim
            MATCH (st)-[r_st:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE]->(po:PedidoCompra)
            WITH l1_lim, l2_lim, st, po ORDER BY rand() LIMIT 1
            CALL apoc.lock.nodes([po])
            WITH l1_lim, l2_lim, po
            MATCH (st)-[r_st:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE]->(po)
            WITH l1_lim, l2_lim, po, st, r_st,
                 head(labels(st)) AS estado,
                 EXISTS { (po)-[:HAS_L1_PO_APPROVAL]->(:Funcionario) } AS tem_l1,
                 EXISTS { (po)-[:HAS_L2_PO_APPROVAL]->(:Funcionario) } AS tem_l2
            MATCH (apo:ApprovedPoS {Name: 'ApprovedPoS'}), (rpo:RejectedPoS {Name: 'RejectedPoS'})
            MATCH (f1:Funcionario {Matricula: 'SUP-001'}),
                  (f2:Funcionario {Matricula: 'COM-001'}),
                  (f3:Funcionario {Matricula: 'GER-001'})
            // 10% chance de rejeitar em L1 para exercitar o fluxo de resubmissao
            WITH l1_lim, l2_lim, po, r_st, estado, tem_l1, tem_l2, apo, rpo, f1, f2, f3,
                 ($rejeitar AND estado = 'NewPoS' AND NOT tem_l1) AS vai_rejeitar
            FOREACH (_ IN CASE WHEN vai_rejeitar THEN [1] ELSE [] END |
                DELETE r_st
                CREATE (rpo)-[:IS_REJECTED_PO_STATE {DataHora: datetime()}]->(po)
                CREATE (po)-[:HAS_L1_PO_REJECTION {DataHora: datetime(), Comentario: 'Rejeicao simulada stress', Origem: 'stress'}]->(f1)
            )
            // PriorityPoS -> L3 direto
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'PriorityPoS' THEN [1] ELSE [] END |
                DELETE r_st
                CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po)
                CREATE (po)-[:HAS_L3_PO_APPROVAL {DataHora: datetime(), Comentario: 'Priority L3 stress', Origem: 'stress'}]->(f3)
            )
            // NewPoS -> L1 (aprova direto se <= L1, senao passthrough)
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'NewPoS' AND NOT tem_l1 AND po.ValorTotal <= l1_lim THEN [1] ELSE [] END |
                DELETE r_st
                CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po)
                CREATE (po)-[:HAS_L1_PO_APPROVAL {DataHora: datetime(), Comentario: 'L1 direto stress', Origem: 'stress'}]->(f1)
            )
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'NewPoS' AND NOT tem_l1 AND po.ValorTotal > l1_lim THEN [1] ELSE [] END |
                CREATE (po)-[:HAS_L1_PO_APPROVAL {DataHora: datetime(), Comentario: 'L1 passthrough stress', Origem: 'stress'}]->(f1)
            )
            // NewPoS -> L2 (aprova se <= L2, senao passthrough)
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'NewPoS' AND tem_l1 AND NOT tem_l2 AND po.ValorTotal <= l2_lim THEN [1] ELSE [] END |
                DELETE r_st
                CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po)
                CREATE (po)-[:HAS_L2_PO_APPROVAL {DataHora: datetime(), Comentario: 'L2 final stress', Origem: 'stress'}]->(f2)
            )
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'NewPoS' AND tem_l1 AND NOT tem_l2 AND po.ValorTotal > l2_lim THEN [1] ELSE [] END |
                CREATE (po)-[:HAS_L2_PO_APPROVAL {DataHora: datetime(), Comentario: 'L2 passthrough stress', Origem: 'stress'}]->(f2)
            )
            // NewPoS -> L3 final
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'NewPoS' AND tem_l1 AND tem_l2 THEN [1] ELSE [] END |
                DELETE r_st
                CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po)
                CREATE (po)-[:HAS_L3_PO_APPROVAL {DataHora: datetime(), Comentario: 'L3 final stress', Origem: 'stress'}]->(f3)
            )
            RETURN po.PONumber AS po
            """,
            rejeitar=(acao_rand > 0.88),
        ).single()
        return dict(rec) if rec else None

    res = execute_with_retry(driver, _work, stats, database)
    if res:
        stats.executions += 1
    else:
        stats.no_op += 1


# ---------------------------------------------------------------------------
# LOOP 5: comprador-recebimento (BUY-001 submete + REC-001 recebe criando Lote)
# ---------------------------------------------------------------------------

def step_comprador_recebimento(driver: Driver, stats: RunStats, database: str):
    val_padrao = (datetime.date.today() + datetime.timedelta(days=180)).isoformat()

    def _work(tx):
        # Tenta primeiro receber um SubmittedPoS ainda nao entregue
        rec_wh = tx.run(
            """
            MATCH (:SubmittedPoS)-[:IS_SUBMITTED_PO_STATE]->(po:PedidoCompra)
            WHERE NOT EXISTS { (po)-[:HAS_WAREHOUSE_DELIVERY]->(:Funcionario) }
            WITH po ORDER BY rand() LIMIT 1
            CALL apoc.lock.nodes([po])
            WITH po
            WHERE EXISTS { (:SubmittedPoS)-[:IS_SUBMITTED_PO_STATE]->(po) }
              AND NOT EXISTS { (po)-[:HAS_WAREHOUSE_DELIVERY]->(:Funcionario) }
            MATCH (f:Funcionario {Matricula: 'REC-001'})
            MATCH (la:LoteAtivO {Status: 'Ativo'})
            CREATE (po)-[:HAS_WAREHOUSE_DELIVERY {DataHora: datetime(), Comentario: 'Entrega stress', Origem: 'stress'}]->(f)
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
            CREATE (l:Lote {
                LoteID: 'LOT-' + po.PONumber + '-' + toString(it.ItemSeq),
                NumeroLote: 'LST-' + po.PONumber + '-' + toString(it.ItemSeq),
                DataFabricacao: date(),
                DataValidade: date($val_padrao),
                DataEntrada: datetime(),
                DataEsgotamento: null,
                QuantidadeInicial: it.QuantidadePedida,
                QuantidadeLote: it.QuantidadePedida,
                PrecoCompra: toFloat(it.CustoUnitario),
                PrecoVenda: toFloat(p.PrecoUnitario),
                StatusLote: 'Ativo'
            })
            CREATE (p)-[:TEM_LOTE]->(l)
            CREATE (po)-[:GEROU_LOTE]->(l)
            CREATE (la)-[:IS_LOTE_ATIVO {Desde: datetime()}]->(l)
            CREATE (l)-[:LOTE_CADASTRADO_POR {DataHora: datetime()}]->(f)
            WITH po, p, ne, nr
            WHERE NOT (:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO]->(p)
            OPTIONAL MATCH (st_old)-[r_old:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO]->(p)
            DELETE r_old
            WITH po, p, ne, nr
            MATCH (pdisp:ProdutoDisponiveL {Status: 'Disponivel'}),
                  (pbaix:ProdutoEstoqueBaixO {Status: 'EstoqueBaixo'}),
                  (pesg:ProdutoEsgotadO {Status: 'Esgotado'})
            FOREACH (_ IN CASE WHEN ne.Quantidade <= 0 THEN [1] ELSE [] END | CREATE (pesg)-[:IS_PRODUTO_ESGOTADO {Desde: datetime()}]->(p))
            FOREACH (_ IN CASE WHEN ne.Quantidade > 0 AND ne.Quantidade <= nr.EstoqueMinimo THEN [1] ELSE [] END | CREATE (pbaix)-[:IS_PRODUTO_ESTOQUE_BAIXO {Desde: datetime()}]->(p))
            FOREACH (_ IN CASE WHEN ne.Quantidade > nr.EstoqueMinimo THEN [1] ELSE [] END | CREATE (pdisp)-[:IS_PRODUTO_DISPONIVEL {Desde: datetime()}]->(p))
            RETURN DISTINCT po.PONumber AS po, 'recebido' AS acao
            """,
            val_padrao=val_padrao,
        ).single()
        if rec_wh:
            return dict(rec_wh)

        # Senao, COM-001 (Gerente de Compras) submete um ApprovedPoS -> SubmittedPoS
        rec_buy = tx.run(
            """
            MATCH (:ApprovedPoS)-[:IS_APPROVED_PO_STATE]->(po:PedidoCompra)
            WITH po ORDER BY rand() LIMIT 1
            CALL apoc.lock.nodes([po])
            WITH po
            MATCH (apo:ApprovedPoS)-[r:IS_APPROVED_PO_STATE]->(po)
            MATCH (spo:SubmittedPoS {Name: 'SubmittedPoS'})
            MATCH (f:Funcionario {Matricula: 'COM-001'})
            DELETE r
            CREATE (spo)-[:IS_SUBMITTED_PO_STATE {DataHora: datetime()}]->(po)
            CREATE (po)-[:HAS_BUYER_PO_APPROVAL {DataHora: datetime(), Comentario: 'Submetido stress', Origem: 'stress'}]->(f)
            WITH po
            MATCH (po)-[it:TEM_ITEM_PO]->(p:Produto)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
            CALL apoc.lock.nodes([np])
            SET np.QuantidadeEmPedido = np.QuantidadeEmPedido + it.QuantidadePedida,
                np.UltimaAtualizacao = datetime()
            RETURN DISTINCT po.PONumber AS po, 'submetido' AS acao
            """
        ).single()
        return dict(rec_buy) if rec_buy else None

    res = execute_with_retry(driver, _work, stats, database)
    if res:
        stats.executions += 1
    else:
        stats.no_op += 1


# ---------------------------------------------------------------------------
# LOOP 6: financeiro-pagamento (FIN-001 paga e fecha POs ja entregues)
# ---------------------------------------------------------------------------

def step_financeiro_pagamento(driver: Driver, stats: RunStats, database: str):
    def _work(tx):
        rec = tx.run(
            """
            MATCH (:SubmittedPoS)-[:IS_SUBMITTED_PO_STATE]->(po:PedidoCompra)
            WHERE EXISTS { (po)-[:HAS_WAREHOUSE_DELIVERY]->(:Funcionario) }
            WITH po ORDER BY rand() LIMIT 1
            CALL apoc.lock.nodes([po])
            WITH po
            MATCH (spo:SubmittedPoS)-[r:IS_SUBMITTED_PO_STATE]->(po)
            WHERE EXISTS { (po)-[:HAS_WAREHOUSE_DELIVERY]->(:Funcionario) }
            MATCH (cpo:ClosedPoS {Name: 'ClosedPoS'})
            MATCH (f:Funcionario {Matricula: 'FIN-001'})
            DELETE r
            CREATE (cpo)-[:IS_CLOSED_PO_STATE {DataHora: datetime()}]->(po)
            CREATE (po)-[:HAS_FINANCE_PAYMENT {DataHora: datetime(), Comentario: 'Pago stress', Origem: 'stress'}]->(f)
            RETURN po.PONumber AS po
            """
        ).single()
        return dict(rec) if rec else None

    res = execute_with_retry(driver, _work, stats, database)
    if res:
        stats.executions += 1
    else:
        stats.no_op += 1


LOOPS: dict[str, Callable[[Driver, RunStats, str], None]] = {
    "pdv-venda": step_pdv_venda,
    "lote-promocao": step_lote_promocao,
    "po-criacao": step_po_criacao,
    "po-aprovacao": step_po_aprovacao,
    "comprador-recebimento": step_comprador_recebimento,
    "financeiro-pagamento": step_financeiro_pagamento,
}


def run_loop(loop_name: str, driver: Driver, database: str, rate: float, duracao: int) -> RunStats:
    stats = RunStats(loop_name=loop_name)
    fn = LOOPS[loop_name]
    intervalo = 60.0 / max(rate, 0.1)
    deadline = (time.perf_counter() + duracao) if duracao > 0 else None

    while not STOP_EVENT.is_set():
        if deadline and time.perf_counter() >= deadline:
            break
        t0 = time.perf_counter()
        fn(driver, stats, database)
        dt = time.perf_counter() - t0
        espera = max(0.0, intervalo - dt)
        if espera > 0:
            STOP_EVENT.wait(timeout=espera)
    return stats


def verificar_invariantes(driver: Driver, database: str) -> list[str]:
    """Audita invariantes criticas do grafo apos o teste de carga concorrente."""
    falhas = []
    checks = [
        ("Estoque negativo (NivelEstoque < 0)",
         "MATCH (ne:NivelEstoque) WHERE ne.Quantidade < 0 RETURN count(ne) AS c"),
        ("Pedido negativo (NivelPedido < 0)",
         "MATCH (np:NivelPedido) WHERE np.QuantidadeEmPedido < 0 RETURN count(np) AS c"),
        ("Lote negativo (QuantidadeLote < 0)",
         "MATCH (l:Lote) WHERE l.QuantidadeLote < 0 RETURN count(l) AS c"),
        ("Produto com != 1 colecao de estado",
         "MATCH (p:Produto) OPTIONAL MATCH (st)-[]->(p) WHERE st:ProdutoDisponiveL OR st:ProdutoEstoqueBaixO OR st:ProdutoEsgotadO OR st:ProdutoDescontinuadO WITH p, count(st) AS q WHERE q <> 1 RETURN count(p) AS c"),
        ("Lote com != 1 colecao de estado",
         "MATCH (l:Lote) OPTIONAL MATCH (st)-[]->(l) WHERE st:LoteAtivO OR st:LoteEmPromocaO OR st:LoteEsgotadO OR st:LoteVencidO WITH l, count(st) AS q WHERE q <> 1 RETURN count(l) AS c"),
        ("PO com != 1 colecao de estado",
         "MATCH (po:PedidoCompra) OPTIONAL MATCH (st)-[]->(po) WHERE st:NewPoS OR st:PriorityPoS OR st:ApprovedPoS OR st:SubmittedPoS OR st:RejectedPoS OR st:CancelledPoS OR st:ClosedPoS WITH po, count(st) AS q WHERE q <> 1 RETURN count(po) AS c"),
        ("PO pago sem entrega fisica (HAS_WAREHOUSE_DELIVERY)",
         "MATCH (po:PedidoCompra)-[:HAS_FINANCE_PAYMENT]->(:Funcionario) WHERE NOT EXISTS { (po)-[:HAS_WAREHOUSE_DELIVERY]->(:Funcionario) } RETURN count(po) AS c"),
        ("Lote com >1 promocao ativa simultanea",
         "MATCH (l:Lote)-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true}) WITH l, count(pr) AS q WHERE q > 1 RETURN count(l) AS c"),
    ]
    with driver.session(database=database) as s:
        print(f"\n=== AUDITORIA DE INVARIANTES POS-CARGA (database='{database}') ===")
        for desc, cypher in checks:
            c = s.run(cypher).single()["c"]
            status = "PASS" if c == 0 else "FAIL"
            print(f"  [{status}] {desc}: {c}")
            if c != 0:
                falhas.append(f"{desc} ({c})")
    return falhas


def main():
    parser = argparse.ArgumentParser(description="Markt-Plus Concurrency Stress Harness (6 loops Neo4j + APOC Lock).")
    parser.add_argument("--loop", required=True, choices=["all", *LOOPS.keys()], help="Loop a executar ou 'all' para todos os 6 em paralelo.")
    parser.add_argument("--rate", type=float, default=30.0, help="Execucoes por minuto por loop (padrao: 30).")
    parser.add_argument("--duracao", type=int, default=30, help="Duracao em segundos (0 = infinito ate Ctrl+C; padrao: 30s).")
    parser.add_argument("--database", default=os.getenv("NEO4J_STRESS_DATABASE", "marktplus-stress"), help="Database alvo (recomendado: marktplus-stress).")
    parser.add_argument("--verificar-invariantes", action="store_true", help="Roda auditoria de invariantes ao finalizar.")
    args = parser.parse_args()

    uri = os.getenv("NEO4J_URI")
    user = os.getenv("NEO4J_USER", "neo4j")
    pwd = os.getenv("NEO4J_PASSWORD")
    if not uri or not pwd:
        print("ERRO: Configure NEO4J_URI e NEO4J_PASSWORD em C:\\mercado\\.env")
        sys.exit(1)

    signal.signal(signal.SIGINT, lambda *_: STOP_EVENT.set())

    driver = GraphDatabase.driver(
        uri,
        auth=(user, pwd),
        notifications_disabled_classifications=[
            NotificationDisabledClassification.PERFORMANCE,
            NotificationDisabledClassification.HINT,
            NotificationDisabledClassification.UNRECOGNIZED,
        ],
    )
    try:
        nomes = list(LOOPS.keys()) if args.loop == "all" else [args.loop]
        log.info(f"Iniciando stress test no database='{args.database}' | loops={nomes} | rate={args.rate}/min | duracao={args.duracao}s")

        resultados: list[RunStats] = []
        threads = []

        def _runner(nm):
            st = run_loop(nm, driver, args.database, args.rate, args.duracao)
            resultados.append(st)

        for nm in nomes:
            t = threading.Thread(target=_runner, args=(nm,), name=nm, daemon=True)
            t.start()
            threads.append(t)

        for t in threads:
            while t.is_alive():
                t.join(timeout=0.5)

        print("\n=== RESUMO DO TESTE DE CARGA CONCORRENTE (MARKT-PLUS) ===")
        tot_exec = tot_ret = tot_err = tot_noop = 0
        for st in sorted(resultados, key=lambda x: x.loop_name):
            elapsed = max(0.001, time.perf_counter() - st.start_time)
            apm = (st.executions / elapsed) * 60.0
            tot_exec += st.executions
            tot_ret += st.retries
            tot_err += st.errors
            tot_noop += st.no_op
            print(
                f"  {st.loop_name:<22} | exec={st.executions:4d} | no-op={st.no_op:4d} | "
                f"retries={st.retries:3d} | erros={st.errors:3d} | taxa={apm:6.1f}/min"
            )
        print(f"  {'TOTAL':<22} | exec={tot_exec:4d} | no-op={tot_noop:4d} | retries={tot_ret:3d} | erros={tot_err:3d}")

        falhas = verificar_invariantes(driver, args.database) if args.verificar_invariantes else []
        sys.exit(1 if (tot_err > 0 or falhas) else 0)
    finally:
        driver.close()


if __name__ == "__main__":
    main()
