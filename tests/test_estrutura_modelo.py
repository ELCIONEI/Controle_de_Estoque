"""
Structural Scans 100% Offline (sem Neo4j e sem LLM) — Guia Graph-Native (Marcos Pinedo).
Garante que Import, GRAPH TYPE, RDF/OWL (.ttl), kb/semantics.json, kb/cypher_templates.cypher,
database.py e agente_grafo.py permaneçam em sincronia e livres de anti-patterns.
"""

import json
import pathlib
import re

from agente_grafo import ONTOLOGY_VERSION as AGENTE_VER, validar_cypher_somente_leitura
from template_loader import ONTOLOGY_VERSION as TPL_VER, carregar_templates

ROOT = pathlib.Path(__file__).resolve().parent.parent
GRAPH_TYPE_FILE = ROOT / "schema" / "MercadoPLUS_GraphType_v1.cypher"
IMPORT_FILE = ROOT / "schema" / "MercadoPLUS_Import_v1.cypher"
RDF_FILE = ROOT / "schema" / "MercadoPLUS_Graph_RDF-turtle_v1.5.ttl"
UPGRADE_FILE = ROOT / "schema" / "MercadoPLUS_v1.5_Upgrade_from_v1.4.cypher"
SEMANTICS_FILE = ROOT / "kb" / "semantics.json"
TEMPLATES_FILE = ROOT / "kb" / "cypher_templates.cypher"
DB_FILE = ROOT / "database.py"
AGENTE_FILE = ROOT / "agente_grafo.py"


def test_versao_ontologia_sincronizada_em_todos_os_arquivos():
    ver = "v1.5"
    assert AGENTE_VER == ver
    assert TPL_VER == ver
    assert ver in GRAPH_TYPE_FILE.read_text(encoding="utf-8")
    assert ver in IMPORT_FILE.read_text(encoding="utf-8")
    assert ver in RDF_FILE.read_text(encoding="utf-8")
    assert ver in UPGRADE_FILE.read_text(encoding="utf-8")
    assert ver in TEMPLATES_FILE.read_text(encoding="utf-8")
    sem = json.loads(SEMANTICS_FILE.read_text(encoding="utf-8"))
    assert sem["ontology_version"] == ver


def test_graph_type_rdf_e_semantics_concordam_em_nos_e_relacionamentos():
    gt = GRAPH_TYPE_FILE.read_text(encoding="utf-8")
    ttl = RDF_FILE.read_text(encoding="utf-8")
    sem = json.loads(SEMANTICS_FILE.read_text(encoding="utf-8"))

    gt_nodes = set(re.findall(r"\(\w+:(\w+)\s*=>\s*\{", gt))
    gt_rels = set(re.findall(r"\(:\w+\)-\[:(\w+)\s*=>\s*\{[^}]*\}\]->\(:\w+\)", gt))

    sem_nodes = set(sem["nodes"].keys())
    sem_rels = set(sem["relationships"].keys())

    assert gt_nodes == sem_nodes, f"Divergencia de nos GRAPH TYPE vs semantics.json: {gt_nodes ^ sem_nodes}"
    assert gt_rels == sem_rels, f"Divergencia de relacoes GRAPH TYPE vs semantics.json: {gt_rels ^ sem_rels}"

    for n in gt_nodes:
        assert f":{n} a owl:Class" in ttl, f"No :{n} ausente na ontologia RDF/TTL"
    for r in gt_rels:
        assert f":{r} a owl:ObjectProperty" in ttl, f"Relacionamento :{r} ausente na ontologia RDF/TTL"


def test_nenhum_relacionamento_reutilizado_entre_pares_de_labels_ou_has_generico():
    gt = GRAPH_TYPE_FILE.read_text(encoding="utf-8")
    rels = re.findall(r"\(:(\w+)\)-\[:(\w+)\s*=>\s*\{[^}]*\}\]->\(:(\w+)\)", gt)
    assert len(rels) >= 130
    por_tipo = {}
    for src, rtype, dst in rels:
        assert rtype != "HAS", "Anti-pattern: relacionamento generico :HAS proibido!"
        por_tipo.setdefault(rtype, set()).add((src, dst))
    reutilizados = {k: v for k, v in por_tipo.items() if len(v) > 1}
    assert not reutilizados, f"Relacionamentos reutilizados entre pares diferentes: {reutilizados}"


def test_todas_as_colecoes_terminam_em_letra_maiuscula():
    sem = json.loads(SEMANTICS_FILE.read_text(encoding="utf-8"))
    for label, meta in sem["nodes"].items():
        if meta["kind"] == "Collection":
            assert label[-1].isupper(), f"Colecao '{label}' deve terminar em letra maiuscula (Lean Node convention)"


def test_zero_padroes_nao_direcionados_em_database_e_templates():
    undir_re = re.compile(r"-\[\s*[a-zA-Z0-9_:|]*\s*\]-\(")
    for arq in (DB_FILE, TEMPLATES_FILE):
        for idx, linha in enumerate(arq.read_text(encoding="utf-8").splitlines(), 1):
            if linha.strip().startswith("//") or linha.strip().startswith("#"):
                continue
            if undir_re.search(linha) and "->" not in linha and "<-" not in linha:
                raise AssertionError(f"Padrao nao-direcionado encontrado em {arq.name}:{idx}: {linha.strip()}")


def test_detach_delete_restrito_apenas_a_excecao_documentada_12_meses():
    linhas = DB_FILE.read_text(encoding="utf-8").splitlines()
    metodo_atual = ""
    for idx, linha in enumerate(linhas, 1):
        m = re.match(r"^\s*def\s+(\w+)\s*\(", linha)
        if m:
            metodo_atual = m.group(1)
        if "DETACH DELETE" in linha.upper():
            assert metodo_atual == "executar_expurgo_retencao_pdv", (
                f"DETACH DELETE nao autorizado encontrado em {metodo_atual} (linha {idx}): {linha.strip()}"
            )


def test_templates_read_sao_somente_leitura_e_contam_priority_pos():
    templates = carregar_templates()
    assert len(templates) >= 8
    read_templates = [t for t in templates if t["kind"] == "read"]
    assert len(read_templates) >= 5
    for t in read_templates:
        ok, motivo = validar_cypher_somente_leitura(t["cypher"])
        assert ok, f"Template read '{t['titulo']}' falhou na trava Read-Only: {motivo}"

    # Verifica que o template de estoque a caminho inclui todos os 4 estados ativos de PO (inclusive PriorityPoS)
    tpl_est = next(t for t in templates if "Estoque a Caminho" in t["titulo"])
    for st_rel in ("IS_NEW_PO_STATE", "IS_PRIORITY_PO_STATE", "IS_APPROVED_PO_STATE", "IS_SUBMITTED_PO_STATE"):
        assert st_rel in tpl_est["cypher"], f"Estado ativo {st_rel} ausente no template de estoque a caminho!"
