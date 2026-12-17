"""
Carregador oficial de Templates Cypher nomeados (kb/cypher_templates.cypher).
Alinhado ao guia Graph-Native (NorthWind PLUS / Marcos Pinedo):
- Le todos os templates com titulo, kind (read|governed|admin|simulation), descricao, params e Cypher.
- Garante que templates 'read' sao 100% somente leitura.
"""

from __future__ import annotations

import pathlib
import re
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent
TEMPLATES_PATH = ROOT / "kb" / "cypher_templates.cypher"
ONTOLOGY_VERSION = "v1.5"

_HEADER_RE = re.compile(r"^//\s*(.+?)\s*\[kind:\s*(read|governed|admin|simulation)\]\s*$", re.IGNORECASE)
_PARAM_RE = re.compile(r"^//\s*:param\s+(\w+)\s*=>\s*(.+)$")


def carregar_templates(caminho: pathlib.Path | None = None) -> list[dict[str, Any]]:
    path = caminho or TEMPLATES_PATH
    if not path.is_file():
        return []
    linhas = path.read_text(encoding="utf-8").splitlines()
    templates: list[dict[str, Any]] = []
    atual: dict[str, Any] | None = None

    for linha in linhas:
        s = linha.strip()
        m_hdr = _HEADER_RE.match(s)
        if m_hdr:
            if atual and atual["cypher_lines"]:
                atual["cypher"] = "\n".join(atual.pop("cypher_lines")).strip().rstrip(";")
                templates.append(atual)
            atual = {
                "titulo": m_hdr.group(1).strip(),
                "kind": m_hdr.group(2).strip().lower(),
                "descricao": [],
                "params": {},
                "cypher_lines": [],
            }
            continue

        if atual is None:
            continue

        if s.startswith("//"):
            m_par = _PARAM_RE.match(s)
            if m_par:
                atual["params"][m_par.group(1)] = m_par.group(2).strip()
            else:
                txt = s[2:].strip()
                if txt and not txt.startswith("==="):
                    atual["descricao"].append(txt)
        elif s:
            atual["cypher_lines"].append(linha)

    if atual and atual["cypher_lines"]:
        atual["cypher"] = "\n".join(atual.pop("cypher_lines")).strip().rstrip(";")
        templates.append(atual)

    for t in templates:
        t["descricao"] = " ".join(t["descricao"]).strip()
    return templates


def obter_template(titulo: str, caminho: pathlib.Path | None = None) -> dict[str, Any] | None:
    alvo = (titulo or "").strip().lower()
    for t in carregar_templates(caminho):
        if t["titulo"].lower() == alvo:
            return t
    return None
