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
  5. comprador-recebimento -- COM-001 submete ApprovedPoS -> SubmittedPoS e REC-001
                              registra entrega fisica criando (:Lote) + GEROU_LOTE
  6. financeiro-pagamento  -- FIN-001 paga e fecha POs entregues (SubmittedPoS -> ClosedPoS)

Otimizacoes Cypher 25 aplicadas (reducao ~55% de clausulas MATCH):
  - Cache leve de chaves quase estaticas (operadores, caixas, pagamentos, clientes)
    sorteadas em Python e resolvidas em 1 unico MATCH por chave primaria (IS KEY).
  - Padroes compostos ancorados no mesmo no (Produto + 3 isotopos em 1 MATCH).
  - Subqueries CALL (...) { ... } para selecao FEFO (LIMIT 1 sem collect) e troca
    condicional de estado (so grava quando o estado realmente muda).
  - 100% padroes direcionados, estado canonico via colecoes (sem depender de StatusLote).

Modos de uso:
  python tests/markt_plus_stress_test.py --database marktplus-stress --loop all --rate 30 --duracao 30 --verificar-invariantes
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
_REFS_LOCK = threading.Lock()
_REFS_CACHE: dict[str, dict[str, list[str]]] = {}


def _obter_refs(driver: Driver, database: str) -> dict[str, list[str]]:
    """Carrega 1 unica vez por database as chaves quase estaticas para sortear em Python."""
    if database in _REFS_CACHE:
        return _REFS_CACHE[database]
    with _REFS_LOCK:
        if database in _REFS_CACHE:
            return _REFS_CACHE[database]
        with driver.session(database=database) as s:
            rec = s.run(
                """
                CALL () {
                    MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)
                    MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
                    WHERE coalesce(f.PermissaoPDV, c.PermissaoPDV, false) = true
                    RETURN collect(DISTINCT f.Matricula) AS ops
                }
                CALL () {
                    MATCH (:CaixaAtivO)-[:IS_CAIXA_ATIVO]->(cx:Caixa)
                    RETURN collect(DISTINCT cx.CaixaID) AS caixas
                }
                CALL () {
                    MATCH (:FormaPagamentoS)-[:TEM_FORMA_PAGAMENTO]->(pg:FormaPagamento)
                    RETURN collect(DISTINCT pg.NomeFormaPagamento) AS pagamentos
                }
                CALL () {
                    MATCH (:ClienteS)-[:TEM_CLIENTE]->(cli:Cliente)
                    RETURN collect(DISTINCT cli.ClienteID) AS clientes
                }
                RETURN ops, caixas, pagamentos, clientes
                """
            ).single()
        refs = {
            "ops": (rec["ops"] if rec and rec["ops"] else ["OP-001", "OP-002", "OP-003"]),
            "caixas": (rec["caixas"] if rec and rec["caixas"] else ["CX-01"]),
            "pagamentos": (rec["pagamentos"] if rec and rec["pagamentos"] else ["PIX"]),
            "clientes": (rec["clientes"] if rec and rec["clientes"] else ["CLI-000"]),
        }
        _REFS_CACHE[database] = refs
        return refs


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
    refs = _obter_refs(driver, database)
    cupom = f"CPST{uuid.uuid4().hex[:5].upper()}"
    venda_id = f"VND-ST-{uuid.uuid4().hex[:6].upper()}"
    qtd_pedida = random.randint(1, 3)
    mat_op = random.choice(refs["ops"])
    caixa_id = random.choice(refs["caixas"])
    forma_pg = random.choice(refs["pagamentos"])
    cli_id = random.choice(refs["clientes"])

    def _work(tx):
        rec = tx.run(
            """
            // 1. Sai direto dos estados vendaveis + isotopos em 1 unico MATCH composto
            MATCH (st_p)-[:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO]->(p:Produto),
                  (nr:NivelReposicao)<-[:TEM_NIVEL_REPOSICAO]-(p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
            WHERE (st_p:ProdutoDisponiveL OR st_p:ProdutoEstoqueBaixO)
              AND ne.Quantidade >= $qtd
            WITH p, ne, nr ORDER BY rand() LIMIT 1
            // 2. Escolhe 1 lote FEFO elegivel via colecao de estado (sem collect nem StatusLote)
            CALL (p) {
                MATCH (p)-[:TEM_LOTE]->(l:Lote)<-[:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO]-(st_l)
                WHERE (st_l:LoteAtivO OR st_l:LoteEmPromocaO) AND l.QuantidadeLote >= $qtd
                RETURN l AS lote
                ORDER BY l.DataValidade ASC, l.DataEntrada ASC
                LIMIT 1
            }
            CALL apoc.lock.nodes([ne, lote])
            // Re-check obrigatorio sob lock via colecoes de estado
            WITH p, ne, nr, lote
            WHERE ne.Quantidade >= $qtd
              AND lote.QuantidadeLote >= $qtd
              AND EXISTS { (:LoteAtivO|LoteEmPromocaO)-[:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO]->(lote) }
            // 3. Lookup O(1) por chave primaria (IS KEY) sorteada em Python + promocao ativa
            MATCH (f:Funcionario {Matricula: $mat_op}),
                  (cx:Caixa {CaixaID: $caixa_id}),
                  (pg:FormaPagamento {NomeFormaPagamento: $forma_pg}),
                  (cli:Cliente {ClienteID: $cli_id}),
                  (vndc:VendaConcluidA {Status: 'Concluida'})
            OPTIONAL MATCH (lote)-[:TEVE_PROMOCAO]->(pr:PromocaoLote {Ativa: true})
            WITH p, ne, nr, lote, f, cx, pg, cli, vndc, pr,
                 toFloat(coalesce(pr.PrecoPromocional, lote.PrecoVenda, p.PrecoUnitario)) AS preco_prat,
                 (pr IS NOT NULL) AS em_promo
            WITH p, ne, nr, lote, f, cx, pg, cli, vndc, pr, preco_prat, em_promo,
                 round(preco_prat * $qtd * 100.0) / 100.0 AS total
            CREATE (v:Venda {
                VendaID: $vid, Cupom: $cupom, DataHora: datetime(), Total: toFloat(total)
            })
            CREATE (v)-[:REALIZADA_POR {DataHora: datetime()}]->(f),
                   (v)-[:NO_CAIXA]->(cx),
                   (v)-[:PAGO_COM {Valor: toFloat(total)}]->(pg),
                   (v)-[:VENDA_PARA_CLIENTE]->(cli),
                   (vndc)-[:IS_VENDA_CONCLUIDA {DataHora: datetime()}]->(v),
                   (v)-[:CONTEM_ITEM {
                       ItemSeq: 1, Quantidade: toInteger($qtd), PrecoUnitario: preco_prat,
                       Desconto: 0.0, Subtotal: toFloat(total)
                   }]->(p),
                   (v)-[:BAIXOU_DO_LOTE {
                       Quantidade: toInteger($qtd), PrecoVendaPraticado: preco_prat, EmPromocao: em_promo
                   }]->(lote)
            SET ne.Quantidade = ne.Quantidade - toInteger($qtd),
                ne.UltimaAtualizacao = datetime(),
                lote.QuantidadeLote = lote.QuantidadeLote - toInteger($qtd)
            // 4. Transicao condicional de estado do Lote (so roda quando zera!)
            CALL (lote, pr) {
                WITH lote, pr WHERE lote.QuantidadeLote = 0
                SET lote.StatusLote = 'Esgotado', lote.DataEsgotamento = datetime()
                FOREACH (_ IN CASE WHEN pr IS NOT NULL THEN [1] ELSE [] END |
                    SET pr.DataFim = datetime(), pr.Ativa = false
                )
                WITH lote
                MATCH (le:LoteEsgotadO {Status: 'Esgotado'})
                OPTIONAL MATCH (st_old)-[rl:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(lote)
                DELETE rl
                CREATE (le)-[:IS_LOTE_ESGOTADO {Desde: datetime()}]->(lote)
            }
            // 5. Transicao condicional de estado do Produto (so troca se o estado mudar!)
            CALL (p, ne, nr) {
                WITH p, ne, nr,
                     CASE
                         WHEN ne.Quantidade <= 0 THEN 'Esgotado'
                         WHEN ne.Quantidade <= nr.EstoqueMinimo THEN 'EstoqueBaixo'
                         ELSE 'Disponivel'
                     END AS novo_st
                MATCH (st_atual)-[rp:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO]->(p)
                WHERE st_atual.Status <> novo_st
                DELETE rp
                WITH p, novo_st
                MATCH (st_novo:ProdutoDisponiveL|ProdutoEstoqueBaixO|ProdutoEsgotadO {Status: novo_st})
                FOREACH (_ IN CASE WHEN novo_st = 'Esgotado' THEN [1] ELSE [] END |
                    CREATE (st_novo)-[:IS_PRODUTO_ESGOTADO {Desde: datetime()}]->(p)
                )
                FOREACH (_ IN CASE WHEN novo_st = 'EstoqueBaixo' THEN [1] ELSE [] END |
                    CREATE (st_novo)-[:IS_PRODUTO_ESTOQUE_BAIXO {Desde: datetime()}]->(p)
                )
                FOREACH (_ IN CASE WHEN novo_st = 'Disponivel' THEN [1] ELSE [] END |
                    CREATE (st_novo)-[:IS_PRODUTO_DISPONIVEL {Desde: datetime()}]->(p)
                )
            }
            RETURN v.Cupom AS cupom, p.NomeProduto AS prod, total AS total
            """,
            vid=venda_id,
            cupom=cupom,
            qtd=qtd_pedida,
            mat_op=mat_op,
            caixa_id=caixa_id,
            forma_pg=forma_pg,
            cli_id=cli_id,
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
                WHERE l.QuantidadeLote > 0
                  AND EXISTS { (:LoteAtivO)-[:IS_LOTE_ATIVO]->(l) }
                  AND NOT EXISTS { (l)-[:TEVE_PROMOCAO]->(:PromocaoLote {Ativa: true}) }
                MATCH (la:LoteAtivO)-[r:IS_LOTE_ATIVO]->(l),
                      (lp:LoteEmPromocaO {Status: 'EmPromocao'})
                DELETE r
                SET l.StatusLote = 'EmPromocao'
                CREATE (lp)-[:IS_LOTE_EM_PROMOCAO {Desde: datetime()}]->(l),
                       (pr:PromocaoLote {
                           PromocaoID: $pid,
                           PrecoPromocional: round(coalesce(l.PrecoVenda, 10.0) * 0.85 * 100.0) / 100.0,
                           PrecoAnterior: toFloat(coalesce(l.PrecoVenda, 10.0)),
                           DataInicio: datetime(),
                           DataFim: null,
                           Motivo: 'Stress test giro FEFO',
                           Ativa: true
                       }),
                       (l)-[:TEVE_PROMOCAO]->(pr)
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
            MATCH (st_l)-[r:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(l),
                  (la:LoteAtivO {Status: 'Ativo'}),
                  (le:LoteEsgotadO {Status: 'Esgotado'})
            DELETE r
            SET pr.DataFim = datetime(), pr.Ativa = false,
                l.StatusLote = CASE WHEN l.QuantidadeLote <= 0 THEN 'Esgotado' ELSE 'Ativo' END
            FOREACH (_ IN CASE WHEN l.QuantidadeLote > 0 THEN [1] ELSE [] END |
                CREATE (la)-[:IS_LOTE_ATIVO {Desde: datetime()}]->(l)
            )
            FOREACH (_ IN CASE WHEN l.QuantidadeLote <= 0 THEN [1] ELSE [] END |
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
            // 1 unico MATCH composto: fornecedor ativo -> produto nao descontinuado + 3 isotopos
            MATCH (:FornecedorAtivO)-[:IS_FORNECEDOR_ATIVO]->(forn:Fornecedor)-[:FORNECE_PRODUTO]->(p:Produto),
                  (ne:NivelEstoque)<-[:TEM_NIVEL_ESTOQUE]-(p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao),
                  (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
            WHERE NOT EXISTS { (:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO]->(p) }
              AND (ne.Quantidade + np.QuantidadeEmPedido) <= nr.EstoqueMinimo
            WITH forn, collect({p: p, ne: ne, nr: nr, np: np}) AS candidatos
            WITH forn, candidatos ORDER BY rand() LIMIT 1
            CALL apoc.lock.nodes([forn])
            WITH forn, candidatos
            WHERE NOT EXISTS {
                MATCH (st)-[:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE|IS_APPROVED_PO_STATE]->(po_ab:PedidoCompra)-[:PO_PARA_FORNECEDOR]->(forn)
            }
            // 1 unico MATCH para atores/colecoes por chave primaria
            MATCH (criador:Funcionario {Matricula: 'ACO-001'}),
                  (npo:NewPoS {Name: 'NewPoS'}),
                  (ppo:PriorityPoS {Name: 'PriorityPoS'})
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
            CREATE (po)-[:PO_CRIADO_POR {DataHora: datetime(), Origem: 'stress', Justificativa: po.Justificativa}]->(criador),
                   (po)-[:PO_PARA_FORNECEDOR]->(forn)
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
                MATCH (old)-[:PO_PARA_FORNECEDOR]->(forn:Fornecedor),
                      (criador:Funcionario {Matricula: 'ACO-001'}),
                      (npo:NewPoS {Name: 'NewPoS'})
                CREATE (novo:PedidoCompra {
                    PONumber: $novo_po, DataCriacao: datetime(),
                    ValorTotal: old.ValorTotal, Origem: 'stress',
                    Justificativa: 'Resubmissao automatica stress de ' + old.PONumber
                })
                CREATE (novo)-[:PO_CRIADO_POR {DataHora: datetime(), Origem: 'stress', Justificativa: novo.Justificativa}]->(criador),
                       (novo)-[:PO_PARA_FORNECEDOR]->(forn),
                       (npo)-[:IS_NEW_PO_STATE {DataHora: datetime()}]->(novo),
                       (novo)-[:HAS_PREVIOUS_PO {DataHora: datetime(), Origem: 'stress', Justificativa: novo.Justificativa}]->(old)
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

        # Le faixas L1/L2 em 1 unico MATCH de (:Cargo) (Regras como Dados) + PriorityPoS tem prioridade na fila
        rec = tx.run(
            """
            MATCH (c:Cargo)
            WHERE c.NivelAprovacao IN ['L1', 'L2']
            WITH max(CASE WHEN c.NivelAprovacao = 'L1' THEN c.LimiteAprovacao END) AS l1_lim,
                 max(CASE WHEN c.NivelAprovacao = 'L2' THEN c.LimiteAprovacao END) AS l2_lim
            MATCH (st)-[r_st:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE]->(po:PedidoCompra)
            WITH l1_lim, l2_lim, po ORDER BY CASE WHEN st:PriorityPoS THEN 0 ELSE 1 END, rand() LIMIT 1
            CALL apoc.lock.nodes([po])
            WITH l1_lim, l2_lim, po
            MATCH (st)-[r_st:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE]->(po),
                  (apo:ApprovedPoS {Name: 'ApprovedPoS'}),
                  (rpo:RejectedPoS {Name: 'RejectedPoS'}),
                  (f1:Funcionario {Matricula: 'SUP-001'}),
                  (f2:Funcionario {Matricula: 'COM-001'}),
                  (f3:Funcionario {Matricula: 'GER-001'})
            WITH l1_lim, l2_lim, po, r_st, apo, rpo, f1, f2, f3,
                 head(labels(st)) AS estado,
                 EXISTS { (po)-[:HAS_L1_PO_APPROVAL]->(:Funcionario) } AS tem_l1,
                 EXISTS { (po)-[:HAS_L2_PO_APPROVAL]->(:Funcionario) } AS tem_l2
            WITH l1_lim, l2_lim, po, r_st, estado, tem_l1, tem_l2, apo, rpo, f1, f2, f3,
                 ($rejeitar AND estado = 'NewPoS' AND NOT tem_l1) AS vai_rejeitar
            FOREACH (_ IN CASE WHEN vai_rejeitar THEN [1] ELSE [] END |
                DELETE r_st
                CREATE (rpo)-[:IS_REJECTED_PO_STATE {DataHora: datetime()}]->(po),
                       (po)-[:HAS_L1_PO_REJECTION {DataHora: datetime(), Comentario: 'Rejeicao simulada stress', Origem: 'stress'}]->(f1)
            )
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'PriorityPoS' THEN [1] ELSE [] END |
                DELETE r_st
                CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po),
                       (po)-[:HAS_L3_PO_APPROVAL {DataHora: datetime(), Comentario: 'Priority L3 stress', Origem: 'stress'}]->(f3)
            )
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'NewPoS' AND NOT tem_l1 AND po.ValorTotal <= l1_lim THEN [1] ELSE [] END |
                DELETE r_st
                CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po),
                       (po)-[:HAS_L1_PO_APPROVAL {DataHora: datetime(), Comentario: 'L1 direto stress', Origem: 'stress'}]->(f1)
            )
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'NewPoS' AND NOT tem_l1 AND po.ValorTotal > l1_lim THEN [1] ELSE [] END |
                CREATE (po)-[:HAS_L1_PO_APPROVAL {DataHora: datetime(), Comentario: 'L1 passthrough stress', Origem: 'stress'}]->(f1)
            )
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'NewPoS' AND tem_l1 AND NOT tem_l2 AND po.ValorTotal <= l2_lim THEN [1] ELSE [] END |
                DELETE r_st
                CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po),
                       (po)-[:HAS_L2_PO_APPROVAL {DataHora: datetime(), Comentario: 'L2 final stress', Origem: 'stress'}]->(f2)
            )
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'NewPoS' AND tem_l1 AND NOT tem_l2 AND po.ValorTotal > l2_lim THEN [1] ELSE [] END |
                CREATE (po)-[:HAS_L2_PO_APPROVAL {DataHora: datetime(), Comentario: 'L2 passthrough stress', Origem: 'stress'}]->(f2)
            )
            FOREACH (_ IN CASE WHEN NOT vai_rejeitar AND estado = 'NewPoS' AND tem_l1 AND tem_l2 THEN [1] ELSE [] END |
                DELETE r_st
                CREATE (apo)-[:IS_APPROVED_PO_STATE {DataHora: datetime()}]->(po),
                       (po)-[:HAS_L3_PO_APPROVAL {DataHora: datetime(), Comentario: 'L3 final stress', Origem: 'stress'}]->(f3)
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
# LOOP 5: comprador-recebimento (COM-001 submete + REC-001 recebe criando Lote)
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
            MATCH (f:Funcionario {Matricula: 'REC-001'}),
                  (la:LoteAtivO {Status: 'Ativo'})
            CREATE (po)-[:HAS_WAREHOUSE_DELIVERY {DataHora: datetime(), Comentario: 'Entrega stress', Origem: 'stress'}]->(f)
            WITH po, la, f
            MATCH (po)-[it:TEM_ITEM_PO]->(p:Produto),
                  (ne:NivelEstoque)<-[:TEM_NIVEL_ESTOQUE]-(p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido),
                  (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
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
            CREATE (p)-[:TEM_LOTE]->(l),
                   (po)-[:GEROU_LOTE]->(l),
                   (la)-[:IS_LOTE_ATIVO {Desde: datetime()}]->(l),
                   (l)-[:LOTE_CADASTRADO_POR {DataHora: datetime()}]->(f)
            // Troca de estado do produto somente se nao descontinuado e se mudou de estado
            CALL (p, ne, nr) {
                WITH p, ne, nr,
                     CASE
                         WHEN ne.Quantidade <= 0 THEN 'Esgotado'
                         WHEN ne.Quantidade <= nr.EstoqueMinimo THEN 'EstoqueBaixo'
                         ELSE 'Disponivel'
                     END AS novo_st
                WHERE NOT EXISTS { (:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO]->(p) }
                MATCH (st_old)-[r_old:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO]->(p)
                WHERE st_old.Status <> novo_st
                DELETE r_old
                WITH p, novo_st
                MATCH (st_novo:ProdutoDisponiveL|ProdutoEstoqueBaixO|ProdutoEsgotadO {Status: novo_st})
                FOREACH (_ IN CASE WHEN novo_st = 'Esgotado' THEN [1] ELSE [] END | CREATE (st_novo)-[:IS_PRODUTO_ESGOTADO {Desde: datetime()}]->(p))
                FOREACH (_ IN CASE WHEN novo_st = 'EstoqueBaixo' THEN [1] ELSE [] END | CREATE (st_novo)-[:IS_PRODUTO_ESTOQUE_BAIXO {Desde: datetime()}]->(p))
                FOREACH (_ IN CASE WHEN novo_st = 'Disponivel' THEN [1] ELSE [] END | CREATE (st_novo)-[:IS_PRODUTO_DISPONIVEL {Desde: datetime()}]->(p))
            }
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
            MATCH (apo:ApprovedPoS)-[r:IS_APPROVED_PO_STATE]->(po),
                  (spo:SubmittedPoS {Name: 'SubmittedPoS'}),
                  (f:Funcionario {Matricula: 'COM-001'})
            DELETE r
            CREATE (spo)-[:IS_SUBMITTED_PO_STATE {DataHora: datetime()}]->(po),
                   (po)-[:HAS_BUYER_PO_APPROVAL {DataHora: datetime(), Comentario: 'Submetido stress', Origem: 'stress'}]->(f)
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
            MATCH (spo:SubmittedPoS)-[r:IS_SUBMITTED_PO_STATE]->(po),
                  (cpo:ClosedPoS {Name: 'ClosedPoS'}),
                  (f:Funcionario {Matricula: 'FIN-001'})
            WHERE EXISTS { (po)-[:HAS_WAREHOUSE_DELIVERY]->(:Funcionario) }
            DELETE r
            CREATE (cpo)-[:IS_CLOSED_PO_STATE {DataHora: datetime()}]->(po),
                   (po)-[:HAS_FINANCE_PAYMENT {DataHora: datetime(), Comentario: 'Pago stress', Origem: 'stress'}]->(f)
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
         "MATCH (p:Produto) OPTIONAL MATCH (st)-[:IS_PRODUTO_DISPONIVEL|IS_PRODUTO_ESTOQUE_BAIXO|IS_PRODUTO_ESGOTADO|IS_PRODUTO_DESCONTINUADO]->(p) WITH p, count(st) AS q WHERE q <> 1 RETURN count(p) AS c"),
        ("Lote com != 1 colecao de estado",
         "MATCH (l:Lote) OPTIONAL MATCH (st)-[:IS_LOTE_ATIVO|IS_LOTE_EM_PROMOCAO|IS_LOTE_ESGOTADO|IS_LOTE_VENCIDO]->(l) WITH l, count(st) AS q WHERE q <> 1 RETURN count(l) AS c"),
        ("PO com != 1 colecao de estado",
         "MATCH (po:PedidoCompra) OPTIONAL MATCH (st)-[:IS_NEW_PO_STATE|IS_PRIORITY_PO_STATE|IS_APPROVED_PO_STATE|IS_SUBMITTED_PO_STATE|IS_REJECTED_PO_STATE|IS_CANCELLED_PO_STATE|IS_CLOSED_PO_STATE]->(po) WITH po, count(st) AS q WHERE q <> 1 RETURN count(po) AS c"),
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
    parser.add_argument("--loop", required=True, choices=["all", *LOOPS.keys()], help="Loop a executar ou 'all' para todos os loops do modo.")
    parser.add_argument("--modo", choices=["full", "agents"], default="full", help="'full' = 6 loops; 'agents' = 5 loops sem po-criacao (One writer per job: humanos/IA operam Compras).")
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
        if args.loop == "all":
            nomes = [k for k in LOOPS.keys() if not (args.modo == "agents" and k == "po-criacao")]
        else:
            if args.modo == "agents" and args.loop == "po-criacao":
                print("BLOQUEADO (One writer per job): no modo 'agents', po-criacao fica sob controle da UI/IA.")
                sys.exit(2)
            nomes = [args.loop]
        log.info(f"Iniciando stress test no database='{args.database}' | modo={args.modo} | loops={nomes} | rate={args.rate}/min | duracao={args.duracao}s")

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
