"""
Gerador sincronizado da Ontologia RDF/OWL (.ttl) e da Semantica Curada (kb/semantics.json)
a partir do schema oficial Cypher 25 (schema/MercadoPLUS_GraphType_v1.cypher).
Garante 100% de alinhamento entre GRAPH TYPE, RDF/OWL e semantics.json na mesma ONTOLOGY_VERSION.
"""

import json
import os
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
GRAPH_TYPE_PATH = ROOT / "schema" / "MercadoPLUS_GraphType_v1.cypher"
RDF_OUT_PATH = ROOT / "schema" / "MercadoPLUS_Graph_RDF-turtle_v1.5.ttl"
SEMANTICS_OUT_PATH = ROOT / "kb" / "semantics.json"
ONTOLOGY_VERSION = "v1.5"

NODE_MEANINGS = {
    "Empresa": "Entidade raiz que representa a matriz do supermercado Markt-Plus.",
    "Estoque": "Unidade central de controle de estoque conectada aos setores, produtos e lotes.",
    "Setor": "Departamento/categoria comercial do supermercado (ex.: Mercearia, Bebidas, Frios).",
    "Fabricante": "Marca ou industria fabricante dos produtos comercializados.",
    "Fornecedor": "Parceiro comercial que fornece produtos e recebe Pedidos de Compra (POs).",
    "Transportadora": "Empresa responsavel pela entrega logistica dos Pedidos de Compra.",
    "Contato": "Informacoes de contato (telefone, e-mail, responsavel) separadas das entidades principais.",
    "Endereco": "Endereco fisico normalizado (logradouro, bairro, cidade, UF, CEP) separado das entidades.",
    "Produto": "Proper Noun Node de identidade do produto (EAN, nome, preco, peso). Estoque vive em isotopos.",
    "NivelEstoque": "Isotopo mutavel que armazena a quantidade fisica atual em estoque (protegido por apoc.lock.nodes).",
    "NivelPedido": "Isotopo mutavel que armazena a quantidade atualmente em transito em Pedidos de Compra.",
    "NivelReposicao": "Isotopo mutavel que armazena o ponto minimo de reposicao (estoque minimo) do produto.",
    "Lote": "Lote fisico de um produto com validade, fabricacao, preco de compra/venda e baixa FEFO.",
    "PromocaoLote": "Registro historico de periodo promocional aplicado a um lote especifico.",
    "Cargo": "Papel organizacional que carrega permissoes RBAC e faixas financeiras L1/L2/L3 (Regras como Dados).",
    "Pessoa": "Dados pessoais (CPF cifrado Fernet LGPD, genero, estado civil, naturalidade, nascimento) separados de Funcionario.",
    "Dependente": "Dependente familiar vinculado a uma Pessoa (Never Delete via DependenteAtivO / DependenteRemovidO).",
    "Funcionario": "Identidade corporativa do colaborador (matricula, senha hash PBKDF2, jornada e sobrescrita opcional de permissoes).",
    "Caixa": "Terminal fisico de Frente de Caixa (PDV 01 a 06).",
    "FormaPagamento": "Modalidade de pagamento aceita no PDV (Dinheiro, PIX, Debito, Credito, Vale).",
    "Cliente": "Cliente do Clube Markt-Plus (CPF/CNPJ, nivel de fidelidade e desconto automatico no PDV).",
    "Venda": "Cupom de venda registrado no PDV por um Operador de Caixa (itens na aresta CONTEM_ITEM).",
    "PedidoCompra": "Pedido de Compra (PO) governado em cascata L1 -> L2 -> L3, recebimento fisico e pagamento financeiro.",
    "SolicitacaoCancelamento": "Pedido de cancelamento de item no PDV auditado com decisao de supervisor/gerente.",
    "PolicyChange": "Registro imutavel de alteracao governada nas faixas de aprovacao L1/L2/L3.",
    "RegistroPonto": "Folha diaria de ponto eletronico (4 batidas cronologicas, horas trabalhadas e saldo no banco de horas).",
    "Premiacao": "Reconhecimento gerencial auditavel concedido a um funcionario (merito, pontualidade, vendas, lideranca).",
    "ResumoMensalPDV": "Consolidacao mensal imutavel preservada no grafo quando vendas antigas (>12m) sao arquivadas em JSON.",
    "ExpurgoRetencao": "Log imutavel de auditoria de cada ciclo automatico ou manual da politica de retencao de 12 meses dos PDVs.",
}

REL_MEANINGS = {
    "IS_PRODUTO_DISPONIVEL": "Posiciona o Produto na colecao de estado Disponivel (acima do estoque minimo).",
    "IS_PRODUTO_ESTOQUE_BAIXO": "Posiciona o Produto na colecao Estoque Baixo (elegivel para reposicao).",
    "IS_PRODUTO_ESGOTADO": "Posiciona o Produto na colecao Esgotado (quantidade fisica igual a zero).",
    "IS_PRODUTO_DESCONTINUADO": "Posiciona o Produto na colecao Descontinuado (Never Delete).",
    "TEM_NIVEL_ESTOQUE": "Liga o Produto ao seu isotopo mutavel NivelEstoque.",
    "TEM_NIVEL_PEDIDO": "Liga o Produto ao seu isotopo mutavel NivelPedido.",
    "TEM_NIVEL_REPOSICAO": "Liga o Produto ao seu isotopo mutavel NivelReposicao.",
    "TEM_LOTE": "Liga o Produto aos seus Lotes fisicos (consumidos por ordem FEFO).",
    "LOTE_CADASTRADO_POR": "Audita qual Funcionario cadastrou o Lote e em qual DataHora.",
    "TEVE_PROMOCAO": "Liga o Lote aos seus periodos promocionais (PromocaoLote).",
    "GEROU_LOTE": "Rastreia qual PedidoCompra originou a entrada do Lote no recebimento fisico.",
    "BAIXOU_DO_LOTE": "Registra a baixa FEFO de cada Venda sobre um Lote com quantidade, preco praticado e flag promocional.",
    "REALIZADA_POR": "Vincula a Venda ao Operador de Caixa (Funcionario) que a registrou.",
    "CONTEM_ITEM": "Registra quantidade, preco unitario, desconto e subtotal de cada Produto em uma Venda.",
    "CARGO_ATIVO": "Indica o Cargo atualmente ocupado pelo Funcionario.",
    "CARGO_ANTERIOR": "Preserva o historico temporal (Desde/Ate) de cargos anteriores do Funcionario.",
    "REPORTA_PARA": "Define a hierarquia direta entre Funcionario subordinado e seu Supervisor/Gerente.",
    "TEM_DEPENDENTE": "Vincula a Pessoa aos seus Dependentes familiares.",
    "IS_DEPENDENTE_ATIVO": "Posiciona o Dependente como ativo no cadastro de RH.",
    "IS_DEPENDENTE_REMOVIDO": "Arquiva o Dependente removido sem deleta-lo do grafo (Never Delete).",
    "REGISTROU_PONTO": "Liga o Funcionario aos seus registros diarios de Ponto Eletronico (4 batidas).",
    "PREMIOU_FUNCIONARIO": "Liga uma Premiacao ao Funcionario premiado.",
    "PREMIADO_POR": "Audita qual Gerente concedeu a Premiacao.",
    "PO_CRIADO_POR": "Audita qual Funcionario criou o PedidoCompra, com Origem e Justificativa.",
    "HAS_L1_PO_APPROVAL": "Registra aprovacao/visto L1 do PedidoCompra com DataHora, Comentario e Origem.",
    "HAS_L2_PO_APPROVAL": "Registra aprovacao/visto L2 do PedidoCompra com DataHora, Comentario e Origem.",
    "HAS_L3_PO_APPROVAL": "Registra aprovacao final L3 do PedidoCompra (inclusive PriorityPoS).",
    "HAS_PREVIOUS_PO": "Encadeia um PedidoCompra resubmetido ao PO anterior rejeitado (rastreabilidade completa).",
    "HAS_BUYER_PO_APPROVAL": "Registra submissao oficial do PO aprovado ao fornecedor.",
    "HAS_WAREHOUSE_DELIVERY": "Registra conferencia fisica da entrega no deposito e geracao de Lotes.",
    "HAS_FINANCE_PAYMENT": "Registra pagamento financeiro e encerramento do PO em ClosedPoS.",
    "REQUESTED_BY": "Audita o Funcionario que solicitou uma alteracao de politica L1/L2/L3 (:PolicyChange).",
    "CHANGED_ROLE": "Liga a alteracao (:PolicyChange) a cada Cargo cujas faixas foram atualizadas.",
    "DECIDIDO_POR": "Audita o Supervisor/Gerente que aprovou ou negou uma SolicitacaoCancelamento no PDV.",
    "TEM_RESUMO_MENSAL_PDV": "Liga a Empresa aos resumos mensais consolidados preservados apos o expurgo de 12 meses.",
    "REGISTROU_EXPURGO_RETENCAO": "Liga a Empresa ao log imutavel de cada execucao da politica de retencao 12M.",
    "EXPURGO_EXECUTADO_POR": "Audita o Gerente que disparou manualmente um expurgo de retencao.",
}

WORKFLOWS = [
    {
        "nome": "Ciclo de Venda no PDV & FEFO",
        "resumo": "Operador de Caixa registra Venda (VendaConcluidA), baixa estoque via FEFO dos Lotes e aplica desconto Clube Markt-Plus.",
        "colecao_raiz": "VendaS",
        "estados": ["VendaConcluidA", "VendaCanceladA"],
        "relacionamentos": ["IS_VENDA_CONCLUIDA", "IS_VENDA_CANCELADA", "REALIZADA_POR", "NO_CAIXA", "PAGO_COM", "VENDA_PARA_CLIENTE", "CONTEM_ITEM", "BAIXOU_DO_LOTE"],
        "palavras_chave": ["venda", "cupom", "faturamento", "pdv", "caixa", "operador", "clube", "desconto", "ticket"],
    },
    {
        "nome": "Cancelamento Remoto de Item no PDV",
        "resumo": "Operador solicita cancelamento (CancelamentoPendentE) e Supervisor/Gerente aprova ou nega registrando DECIDIDO_POR.",
        "colecao_raiz": "CancelamentoS",
        "estados": ["CancelamentoPendentE", "CancelamentoAprovadO", "CancelamentoNegadO"],
        "relacionamentos": ["IS_CANCELAMENTO_PENDENTE", "IS_CANCELAMENTO_APROVADO", "IS_CANCELAMENTO_NEGADO", "SOLICITADO_POR", "DECIDIDO_POR", "CANCELAMENTO_DO_PRODUTO"],
        "palavras_chave": ["cancelamento", "estorno", "liberacao", "supervisor", "negado", "aprovado", "pendente"],
    },
    {
        "nome": "Gestao de Estoque & Lotes Inteligentes",
        "resumo": "Produtos transitam entre Disponivel/EstoqueBaixo/Esgotado/Descontinuado; Lotes transitam entre Ativo/EmPromocao/Esgotado/Vencido.",
        "colecao_raiz": "ProdutoS / LoteS",
        "estados": ["ProdutoDisponiveL", "ProdutoEstoqueBaixO", "ProdutoEsgotadO", "ProdutoDescontinuadO", "LoteAtivO", "LoteEmPromocaO", "LoteEsgotadO", "LoteVencidO"],
        "relacionamentos": ["TEM_NIVEL_ESTOQUE", "TEM_NIVEL_PEDIDO", "TEM_NIVEL_REPOSICAO", "TEM_LOTE", "LOTE_CADASTRADO_POR", "TEVE_PROMOCAO"],
        "palavras_chave": ["estoque", "produto", "lote", "validade", "vencimento", "promocao", "esgotado", "fefo", "margem"],
    },
    {
        "nome": "Compras Governadas (Cascata L1 -> L2 -> L3 + PriorityPoS)",
        "resumo": "PO criado em NewPoS/PriorityPoS passa por vistos contiguos L1/L2/L3, submissao ao fornecedor, recebimento fisico (GEROU_LOTE) e pagamento (ClosedPoS).",
        "colecao_raiz": "PoS",
        "estados": ["NewPoS", "PriorityPoS", "ApprovedPoS", "SubmittedPoS", "RejectedPoS", "CancelledPoS", "ClosedPoS"],
        "relacionamentos": ["IS_NEW_PO_STATE", "IS_PRIORITY_PO_STATE", "IS_APPROVED_PO_STATE", "IS_SUBMITTED_PO_STATE", "IS_REJECTED_PO_STATE", "IS_CANCELLED_PO_STATE", "IS_CLOSED_PO_STATE", "PO_CRIADO_POR", "HAS_L1_PO_APPROVAL", "HAS_L2_PO_APPROVAL", "HAS_L3_PO_APPROVAL", "HAS_PREVIOUS_PO", "HAS_BUYER_PO_APPROVAL", "HAS_WAREHOUSE_DELIVERY", "HAS_FINANCE_PAYMENT", "GEROU_LOTE"],
        "palavras_chave": ["compra", "po", "pedido", "aprovacao", "prioritario", "rejeitado", "fornecedor", "recebimento", "financeiro", "faixa", "alcada"],
    },
    {
        "nome": "RH, Ponto Eletronico (4 Batidas), Dependentes & Merito",
        "resumo": "Funcionarios ativos/desligados, Dependentes ativos/removidos (Never Delete), Ponto 4 batidas com banco de horas e Premiacoes.",
        "colecao_raiz": "DiretorioFuncionarioS / DependenteS",
        "estados": ["FuncionarioAtivO", "FuncionarioDesligadO", "DependenteAtivO", "DependenteRemovidO"],
        "relacionamentos": ["IS_FUNCIONARIO_ATIVO", "IS_FUNCIONARIO_DESLIGADO", "CARGO_ATIVO", "CARGO_ANTERIOR", "REPORTA_PARA", "TEM_PESSOA", "TEM_DEPENDENTE", "IS_DEPENDENTE_ATIVO", "IS_DEPENDENTE_REMOVIDO", "REGISTROU_PONTO", "PREMIOU_FUNCIONARIO", "PREMIADO_POR"],
        "palavras_chave": ["funcionario", "rh", "cargo", "ponto", "falta", "atraso", "pontualidade", "banco de horas", "dependente", "filho", "premiacao", "merito", "casado", "solteiro"],
    },
    {
        "nome": "Politica de Retencao 12 Meses dos PDVs",
        "resumo": "Vendas e cancelamentos com mais de 12 meses sao salvos em JSON fiscal, consolidados em ResumoMensalPDV e removidos do grafo operacional com log em ExpurgoRetencao.",
        "colecao_raiz": "Empresa",
        "estados": ["ResumoMensalPDV", "ExpurgoRetencao"],
        "relacionamentos": ["TEM_RESUMO_MENSAL_PDV", "REGISTROU_EXPURGO_RETENCAO", "EXPURGO_EXECUTADO_POR"],
        "palavras_chave": ["retencao", "expurgo", "12 meses", "arquivo morto", "resumo mensal", "auditoria"],
    },
]


def _eh_colecao(label: str, body: str) -> bool:
    if label == "ResumoMensalPDV":
        return False
    return (label[-1].isupper() and not label.isupper()) or ("Status :: STRING NOT NULL" in body)


def _descrever_no(label: str, is_col: bool) -> str:
    if label in NODE_MEANINGS:
        return NODE_MEANINGS[label]
    if is_col:
        return f"Colecao de estado/dominio (Lean Node) '{label}' no grafo Markt-Plus."
    return f"Entidade de dominio '{label}' no grafo Markt-Plus."


def _descrever_rel(rel: str, src: str, dst: str) -> str:
    if rel in REL_MEANINGS:
        return REL_MEANINGS[rel]
    return f"Relacionamento direcionado de :{src} para :{dst}."


def gerar():
    gt = GRAPH_TYPE_PATH.read_text(encoding="utf-8")

    # Parse nodes with keys
    node_pattern = re.compile(
        r"\((\w+):(\w+)\s*=>\s*\{([^}]*)\}\)\s*REQUIRE\s*\(\w+\.(\w+)\)\s*IS\s+KEY",
        re.S,
    )
    nodes = []
    for var, label, body, key_prop in node_pattern.findall(gt):
        props = re.findall(r"(\w+)\s*::\s*([A-Z ]+?)(?:,|\n|$)", body)
        is_col = _eh_colecao(label, body)
        nodes.append({
            "label": label,
            "kind": "Collection" if is_col else "Entity",
            "key": key_prop,
            "properties": [{"name": p.strip(), "type": t.strip()} for p, t in props],
            "meaning": _descrever_no(label, is_col),
        })

    # Parse relationships
    rel_pattern = re.compile(
        r"\(:(\w+)\)-\[:(\w+)\s*=>\s*\{([^}]*)\}\]->\(:(\w+)\)",
        re.S,
    )
    rels = []
    for src, rtype, body, dst in rel_pattern.findall(gt):
        props = re.findall(r"(\w+)\s*::\s*([A-Z ]+?)(?:,|\n|$)", body)
        rels.append({
            "type": rtype,
            "from": src,
            "to": dst,
            "properties": [{"name": p.strip(), "type": t.strip()} for p, t in props],
            "meaning": _descrever_rel(rtype, src, dst),
        })

    # 1. Write RDF/OWL Turtle file
    ttl_lines = [
        "# ============================================================================",
        f"# Markt-Plus — RDF/OWL Ontology (ONTOLOGY_VERSION: {ONTOLOGY_VERSION})",
        "# Gerado em sincronia estrita com schema/MercadoPLUS_GraphType_v1.cypher",
        "# Referencia arquitetural: NorthWind PLUS (Marcos Pinedo)",
        "# ============================================================================",
        "@prefix :     <http://marktplus.local/ontology#> .",
        "@prefix owl:  <http://www.w3.org/2002/07/owl#> .",
        "@prefix rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .",
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .",
        "@prefix xsd:  <http://www.w3.org/2001/XMLSchema#> .",
        "",
        "<http://marktplus.local/ontology> a owl:Ontology ;",
        f'    owl:versionInfo "{ONTOLOGY_VERSION}" ;',
        '    rdfs:label "Markt-Plus Graph-Native Ontology"@pt-BR ;',
        '    rdfs:comment "Ontologia Graph-Native do ERP Markt-Plus (Supermercado & PDV sobre Neo4j Cypher 25)."@pt-BR .',
        "",
        "# ------- Top-Level Classes (Proper Noun Nodes vs Collections) -------",
        ":Entity a owl:Class ;",
        '    rdfs:label "Entity"@en ;',
        '    rdfs:comment "Proper Noun Node que guarda identidade pura da entidade de negocio."@pt-BR .',
        "",
        ":Collection a owl:Class ;",
        '    rdfs:label "Collection"@en ;',
        '    rdfs:comment "Lean Node / Hub de estado ou conjunto explicito (PascalCase terminando em maiuscula)."@pt-BR .',
        "",
        "# ------- Node Classes -------",
    ]
    for n in nodes:
        ttl_lines.extend([
            f":{n['label']} a owl:Class ;",
            f"    rdfs:subClassOf :{n['kind']} ;",
            f"    owl:hasKey ( :{n['key']} ) ;",
            f'    rdfs:comment "{n["meaning"].replace(chr(34), chr(39))}"@pt-BR .',
            "",
        ])

    ttl_lines.append("# ------- Relationship Object Properties -------")
    for r in rels:
        ttl_lines.extend([
            f":{r['type']} a owl:ObjectProperty ;",
            f"    rdfs:domain :{r['from']} ;",
            f"    rdfs:range :{r['to']} ;",
            f'    rdfs:comment "{r["meaning"].replace(chr(34), chr(39))}"@pt-BR .',
            "",
        ])

    RDF_OUT_PATH.write_text("\n".join(ttl_lines), encoding="utf-8")

    # 2. Write kb/semantics.json
    SEMANTICS_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    semantics = {
        "ontology_version": ONTOLOGY_VERSION,
        "system": "Markt-Plus ERP & PDV (Neo4j Graph-Native)",
        "reference": "NorthWind PLUS — Marcos Pinedo (https://github.com/Flyer-Boy/NewApproach)",
        "principles": [
            "The graph is the system of record (zero ETL, zero relational tables).",
            "Proper Noun Nodes: entidades guardam identidade; estado e contexto vivem em relacionamentos.",
            "State lives in relationships: colecoes explicitas terminando em letra maiuscula.",
            "Never delete nodes (excecao de negocio documentada: retencao 12 meses de PDV com arquivo morto JSON + ResumoMensalPDV + ExpurgoRetencao).",
            "Read-only nodes com lista curta de isotopos mutaveis sob apoc.lock.nodes.",
            "Every decision leaves a record (DataHora, Origem, Justificativa/Comentario na aresta).",
            "Directed patterns only in Cypher; AI agent is strictly Read-Only.",
        ],
        "isotopes_and_exceptions": {
            "isotopes": [
                "NivelEstoque.Quantidade",
                "NivelPedido.QuantidadeEmPedido",
                "NivelReposicao.EstoqueMinimo",
            ],
            "mutable_operational_exceptions": [
                "Lote.QuantidadeLote (sob apoc.lock.nodes na baixa FEFO)",
                "Lote.DataEsgotamento (definida quando QuantidadeLote zera)",
                "RegistroPonto (4 batidas cronologicas acumuladas no mesmo dia)",
            ],
            "retention_exception": "Expurgo automatico de 12 meses em :Venda e :SolicitacaoCancelamento com backup JSON fiscal, consolidacao em :ResumoMensalPDV e auditoria em :ExpurgoRetencao.",
        },
        "active_po_states_on_order": ["NewPoS", "PriorityPoS", "ApprovedPoS", "SubmittedPoS"],
        "workflows": WORKFLOWS,
        "nodes": {n["label"]: {"kind": n["kind"], "key": n["key"], "meaning": n["meaning"]} for n in nodes},
        "relationships": {r["type"]: {"from": r["from"], "to": r["to"], "meaning": r["meaning"]} for r in rels},
    }
    SEMANTICS_OUT_PATH.write_text(json.dumps(semantics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Gerado com sucesso ({ONTOLOGY_VERSION}): {len(nodes)} nos, {len(rels)} relacionamentos.")
    print(f"  RDF/OWL: {RDF_OUT_PATH}")
    print(f"  Semantics: {SEMANTICS_OUT_PATH}")


if __name__ == "__main__":
    gerar()
