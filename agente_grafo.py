"""
Agente de IA do Grafo Markt-Plus (inspirado em NorthWindPlus/Neo4jRelate/agent/agent.py)
========================================================================================

Arquitetura Hibrida com seguranca estrita Read-Only:
  1. Guarda Read-Only obrigatoria: rejeita qualquer escrita/DDL (CREATE, MERGE, SET,
     DELETE, DETACH, REMOVE, DROP, ALTER, LOAD CSV, apoc.lock, etc.) e executa
     exclusivamente dentro de session.execute_read().
  2. Modo LLM Text-to-Cypher (automatico se houver chave configurada no .env):
     - Google Gemini (GEMINI_API_KEY)
     - OpenAI (OPENAI_API_KEY)
     - Anthropic Claude (ANTHROPIC_API_KEY)
     - Ollama local (OLLAMA_MODEL)
     Carrega a ontologia real de schema/MercadoPLUS_GraphType_v1.cypher, gera Cypher
     read-only, corrige automaticamente em caso de erro de sintaxe e resume em PT-BR.
  3. Modo Motor Semantico Local em Portugues (100% offline / zero custo):
     Fallback automatico quando nao ha chave de LLM no .env (ou em caso de falha de rede).
     Interpreta perguntas naturais sobre funcionarios, assiduidade/faltas, vendas,
     faturamento por setor/caixa/pagamento, lotes/promocoes/validade, estoque critico,
     POs travados/rejeitados, fornecedores, clientes, cancelamentos e premiacoes.
"""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import re
import time
import unicodedata
import urllib.error
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent
GRAPH_TYPE_PATH = ROOT / "schema" / "MercadoPLUS_GraphType_v1.cypher"
SEMANTICS_PATH = ROOT / "kb" / "semantics.json"
LEARNED_TEMPLATES_PATH = ROOT / "kb" / "learned_templates.json"
ONTOLOGY_VERSION = "v1.5"

_STOPWORDS_PT = {
    "a", "o", "as", "os", "de", "da", "do", "das", "dos", "em", "na", "no", "nas", "nos",
    "para", "por", "com", "sem", "e", "ou", "um", "uma", "uns", "umas", "que", "qual",
    "quais", "quem", "me", "mostre", "mostrar", "liste", "listar", "diga", "fale", "sobre",
    "favor", "hoje", "agora", "aqui", "sao", "esta", "estao", "tem", "temos", "ha", "existe",
}


def _tokens_significativos(texto: str) -> list[str]:
    limpo = re.sub(r"[^a-z0-9]+", " ", _norm(texto))
    return sorted({t for t in limpo.split() if len(t) >= 2 and t not in _STOPWORDS_PT})

FORBIDDEN_CYPHER_RE = re.compile(
    r"\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|ALTER|LOAD\s+CSV|GRANT|REVOKE|DENY|"
    r"CREATE\s+DATABASE|DROP\s+DATABASE|STOP\s+DATABASE|START\s+DATABASE)\b"
    r"|CALL\s+apoc\.(lock|refactor|schema|create|merge|periodic\.commit|trigger)"
    r"|CALL\s+dbms\.",
    re.IGNORECASE,
)


def _norm(texto: str) -> str:
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


def _limpar_literais_e_comentarios(cypher: str) -> str:
    sem_coment = re.sub(r"//.*?$", "", cypher, flags=re.MULTILINE)
    sem_coment = re.sub(r"/\*.*?\*/", "", sem_coment, flags=re.DOTALL)
    sem_str = re.sub(r"'([^'\\]|\\.)*'", "''", sem_coment)
    sem_str = re.sub(r'"([^"\\]|\\.)*"', '""', sem_str)
    return sem_str


def validar_cypher_somente_leitura(cypher: str) -> tuple[bool, str]:
    """Garante que uma consulta Cypher e estritamente somente leitura."""
    if not cypher or not cypher.strip():
        return False, "Consulta Cypher vazia."
    limpo = _limpar_literais_e_comentarios(cypher)
    if ";" in limpo.strip().rstrip(";"):
        return False, "Múltiplas instruções Cypher não são permitidas."
    m = FORBIDDEN_CYPHER_RE.search(limpo)
    if m:
        return False, f"Comando de escrita/admin bloqueado pela trava Read-Only: '{m.group(0)}'."
    if not re.search(r"\b(MATCH|RETURN|CALL\s+db\.|SHOW)\b", limpo, re.IGNORECASE):
        return False, "Consulta não contém cláusula de leitura válida (MATCH/RETURN)."
    return True, ""


def _serializar_valor(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, list):
        return [_serializar_valor(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _serializar_valor(val) for k, val in v.items()}
    return str(v)


def _extrair_numero(texto_norm: str, padrao: str, padrao_default: int) -> int:
    m = re.search(padrao, texto_norm)
    if m:
        try:
            return max(1, min(200, int(m.group(1))))
        except ValueError:
            pass
    return padrao_default


def _moeda_br(v: Any) -> str:
    try:
        n = float(v or 0.0)
        return f"R$ {n:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return str(v)


class AgenteGrafoMarktPlus:
    def __init__(self, db_conexao):
        self.db = db_conexao
        self._ontologia = self._carregar_ontologia()

    def _carregar_ontologia(self) -> str:
        try:
            return GRAPH_TYPE_PATH.read_text(encoding="utf-8")
        except Exception:
            return ""

    def _carregar_semantica_resumo(self) -> str:
        try:
            if not SEMANTICS_PATH.is_file():
                return ""
            sem = json.loads(SEMANTICS_PATH.read_text(encoding="utf-8"))
            wfs = sem.get("workflows", [])
            linhas = [f"SEMANTICA DE NEGOCIO (ONTOLOGY_VERSION {sem.get('ontology_version', ONTOLOGY_VERSION)}):"]
            for wf in wfs:
                linhas.append(f"- Workflow {wf['nome']}: {wf['resumo']} | Relacoes: {', '.join(wf.get('relacionamentos', []))}")
            return "\n".join(linhas) + "\n\n"
        except Exception:
            return ""

    def obter_status_motor(self) -> dict:
        if os.getenv("GEMINI_API_KEY", "").strip():
            return {"modo": "llm", "provedor": "Google Gemini", "modelo": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"), "read_only": True, "ontology_version": ONTOLOGY_VERSION}
        if os.getenv("OPENAI_API_KEY", "").strip():
            return {"modo": "llm", "provedor": "OpenAI", "modelo": os.getenv("OPENAI_MODEL", "gpt-4o-mini"), "read_only": True, "ontology_version": ONTOLOGY_VERSION}
        if os.getenv("ANTHROPIC_API_KEY", "").strip():
            return {"modo": "llm", "provedor": "Anthropic Claude", "modelo": os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest"), "read_only": True, "ontology_version": ONTOLOGY_VERSION}
        if os.getenv("OLLAMA_MODEL", "").strip():
            return {"modo": "llm", "provedor": "Ollama (Local)", "modelo": os.getenv("OLLAMA_MODEL"), "read_only": True, "ontology_version": ONTOLOGY_VERSION}
        return {"modo": "local", "provedor": "Motor Semântico Local (Offline)", "modelo": "Markt-Plus Graph-Native PT-BR", "read_only": True, "ontology_version": ONTOLOGY_VERSION}

    def executar_cypher_leitura(self, cypher: str, params: dict | None = None) -> list[dict]:
        ok, motivo = validar_cypher_somente_leitura(cypher)
        if not ok:
            raise ValueError(motivo)
        if not self.db or not self.db.driver:
            raise RuntimeError("Conexão Neo4j indisponível.")
        cypher_limpo = cypher.strip().rstrip(";")

        def _tx_read(tx):
            return [dict(r) for r in tx.run(cypher_limpo, **(params or {}))]

        with self.db.driver.session(database=self.db.database) as sess:
            rows = sess.execute_read(_tx_read)
        return [{k: _serializar_valor(v) for k, v in r.items()} for r in rows]

    # ------------------------------------------------------------------
    # CHAMADAS HTTP PARA LLMS (Gemini / OpenAI / Anthropic / Ollama)
    # ------------------------------------------------------------------

    def _chamar_llm(self, system_prompt: str, user_prompt: str) -> tuple[str, str]:
        """Retorna (texto_resposta, nome_provedor). Levanta erro se nenhuma LLM estiver configurada."""
        gem_key = os.getenv("GEMINI_API_KEY", "").strip()
        if gem_key:
            primario = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
            candidatos = [primario]
            for fb in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-latest"):
                if fb not in candidatos:
                    candidatos.append(fb)
            body = json.dumps({
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": 2048},
            }).encode("utf-8")
            ultimo_erro = None
            for model in candidatos:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gem_key}"
                req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=25) as r:
                        d = json.loads(r.read().decode("utf-8"))
                    parts = d["candidates"][0]["content"].get("parts", [])
                    txt = "".join(p.get("text", "") for p in parts if not p.get("thought") and p.get("text"))
                    if not txt:
                        txt = "".join(p.get("text", "") for p in parts if p.get("text"))
                    if not txt.strip():
                        raise RuntimeError("Resposta vazia do modelo.")
                    return txt, f"Google Gemini ({model})"
                except Exception as exc:
                    ultimo_erro = exc
                    continue
            raise ultimo_erro or RuntimeError("Falha ao consultar Google Gemini.")

        oai_key = os.getenv("OPENAI_API_KEY", "").strip()
        if oai_key:
            model = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()
            body = json.dumps({
                "model": model,
                "temperature": 0.1,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.openai.com/v1/chat/completions",
                data=body,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {oai_key}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as r:
                d = json.loads(r.read().decode("utf-8"))
            return d["choices"][0]["message"]["content"], f"OpenAI ({model})"

        ant_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        if ant_key:
            model = os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-latest").strip()
            body = json.dumps({
                "model": model,
                "max_tokens": 1200,
                "temperature": 0.1,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.anthropic.com/v1/messages",
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "x-api-key": ant_key,
                    "anthropic-version": "2023-06-01",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as r:
                d = json.loads(r.read().decode("utf-8"))
            return d["content"][0]["text"], f"Anthropic Claude ({model})"

        ollama_model = os.getenv("OLLAMA_MODEL", "").strip()
        if ollama_model:
            ollama_url = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/") + "/api/chat"
            body = json.dumps({
                "model": ollama_model,
                "stream": False,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }).encode("utf-8")
            req = urllib.request.Request(ollama_url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=45) as r:
                d = json.loads(r.read().decode("utf-8"))
            return d["message"]["content"], f"Ollama ({ollama_model})"

        raise RuntimeError("Nenhuma LLM externa configurada.")

    def _extrair_bloco_cypher(self, texto: str) -> str:
        m = re.search(r"```(?:cypher)?\s*(.*?)```", texto, flags=re.DOTALL | re.IGNORECASE)
        if m:
            return m.group(1).strip()
        return texto.strip()

    def _formatar_historico_conversa(self, historico: list[dict] | None) -> str:
        if not historico or not isinstance(historico, list):
            return ""
        blocos = []
        recentes = [h for h in historico if isinstance(h, dict) and (h.get("pergunta") or h.get("resposta"))][-8:]
        for idx, h in enumerate(recentes, 1):
            p_txt = str(h.get("pergunta") or "").strip()[:350]
            r_txt = str(h.get("resposta") or "").strip()[:500]
            dados = h.get("dados")
            d_str = ""
            if isinstance(dados, list) and dados:
                try:
                    d_str = f"\nDados retornados: {json.dumps(dados[:5], ensure_ascii=False)[:500]}"
                except Exception:
                    d_str = ""
            blocos.append(f"[Turno {idx}]\nGerente: {p_txt}\nAssistente: {r_txt}{d_str}")
        if not blocos:
            return ""
        return (
            "HISTORICO DA CONVERSA ATUAL (resolva pronomes como 'ele', 'ela', 'dele', 'desse', 'e o segundo?' usando estes turnos):\n"
            + "\n\n".join(blocos)
            + "\n\n"
        )

    def _responder_com_llm(self, pergunta: str, historico: list[dict] | None = None) -> dict:
        ctx_hist = self._formatar_historico_conversa(historico)
        sys_cypher = (
            "Voce e o agente oficial de Neo4j Cypher 25 do supermercado Markt-Plus.\n"
            "Sua tarefa e gerar EXATAMENTE UMA consulta Cypher SOMENTE LEITURA para responder a pergunta do gerente usando EXCLUSIVAMENTE os dados do grafo.\n"
            "REGRAS CRITICAS:\n"
            "1. Se a pergunta NAO tiver relacao com os dados do supermercado/grafo nem com o historico da conversa (ex: politica, futebol, clima, historia), retorne EXATAMENTE: ```cypher\nFORA_DO_GRAFO\n```\n"
            "2. NUNCA use CREATE, MERGE, SET, DELETE, DROP, ALTER ou apoc.lock.\n"
            "3. Nao misture agregacoes com variaveis nao agrupadas na mesma expressao (use WITH separado).\n"
            "4. Nao use '$' em nomes de alias no RETURN (use o sufixo _BRL APENAS para valores monetarios em reais, nunca para contagens/quantidades).\n"
            "5. Ao consultar pessoas/funcionarios (inclusive sobre genero/cargo), retorne p.NomeCompleto e c.NomeCargo para listar os registros reais com transparencia.\n"
            "6. Use SOMENTE labels, relacionamentos e propriedades declarados no GRAPH TYPE abaixo.\n"
            "7. USE SEMPRE PADROES DIRECIONADOS (com -> ou <-) respeitando EXATAMENTE a direcao declarada no GRAPH TYPE (ex: (c:Cargo)-[:CARGO_ATIVO]->(f:Funcionario), (f:Funcionario)-[:TEM_PESSOA]->(p:Pessoa), (v:Venda)-[:REALIZADA_POR]->(f:Funcionario), (l:Lote)-[:LOTE_CADASTRADO_POR]->(f:Funcionario)). NUNCA use padroes nao-direcionados para evitar contagem dupla em pares bidirecionais.\n"
            "8. SEMPRE conecte todos os nos em um unico caminho/grafo conexo (NUNCA faca produto cartesiano — ex: (s:Setor)-[:CONTEM_PRODUTO]->(p:Produto)-[:TEM_LOTE]->(l:Lote)-[:LOTE_CADASTRADO_POR]->(f:Funcionario)).\n"
            "9. Coloque filtros WHERE logo apos MATCH (nunca apos OPTIONAL MATCH) e ancore todo OPTIONAL MATCH em um no ja vinculado.\n"
            "10. Quando a pergunta mencionar um cargo especifico (ex: 'operador de caixa', 'supervisor', 'gerente', 'estoquista'), SEMPRE filtre c.NomeCargo no WHERE (ex: toLower(c.NomeCargo) CONTAINS 'operador de caixa').\n"
            "11. CONTINUIDADE DE CONVERSA: Quando houver HISTORICO DA CONVERSA ATUAL, resolva pronomes e continuacoes ('ele', 'ela', 'dele', 'dela', 'esse produto', 'esse lote', 'e o segundo?') usando as entidades dos turnos anteriores. Se o gerente perguntar um atributo nao modelado literalmente sobre uma entidade valida da conversa, NAO retorne FORA_DO_GRAFO — consulte os dados relacionados existentes dessa entidade (ex: (p:Pessoa)-[:TEM_ENDERECO_PESSOA]->(e:Endereco)) para responder com transparencia.\n"
            "12. Para dependentes ativos, sempre considere (:DependenteAtivO)-[:IS_DEPENDENTE_ATIVO]->(d:Dependente). Retorne APENAS o bloco ```cypher ... ``` sem explicacoes.\n\n"
            f"{self._carregar_semantica_resumo()}"
            f"GRAPH TYPE DO BANCO (ONTOLOGY_VERSION {ONTOLOGY_VERSION}):\n{self._carregar_ontologia() or self._ontologia}"
        )
        prompt_cypher = f"{ctx_hist}Pergunta atual do gerente: {pergunta}"
        raw, prov = self._chamar_llm(sys_cypher, prompt_cypher)
        cypher = self._extrair_bloco_cypher(raw)

        if cypher.strip().upper() == "FORA_DO_GRAFO":
            return {
                "motor": prov,
                "modo": "llm",
                "resposta": "Essa pergunta está fora dos dados armazenados no grafo **Markt-Plus** (`mercadoplus`). Só respondo perguntas baseadas nos dados reais do supermercado.",
                "cypher": "// Consulta recusada: pergunta fora do escopo do grafo Markt-Plus",
                "colunas": [],
                "linhas": [],
                "total_linhas": 0,
            }

        try:
            rows = self.executar_cypher_leitura(cypher)
        except Exception as err1:
            # 1 tentativa automatica de autocorrecao de Cypher
            fix_raw, _ = self._chamar_llm(
                sys_cypher,
                f"{ctx_hist}A query abaixo falhou no Neo4j.\nPergunta atual: {pergunta}\nQuery: {cypher}\nErro: {err1}\nCorrija e retorne apenas o bloco ```cypher ... ```.",
            )
            cypher = self._extrair_bloco_cypher(fix_raw)
            rows = self.executar_cypher_leitura(cypher)

        # Resgate direcionado: se retornou 0 linhas, pede 1 verificacao de direcao de setas no GRAPH TYPE (mantendo 100% direcionado)
        if not rows and ("->" in cypher or "<-" in cypher):
            try:
                rev_raw, _ = self._chamar_llm(
                    sys_cypher,
                    f"{ctx_hist}A consulta abaixo retornou 0 registros no Neo4j. Verifique se alguma seta (-> / <-) foi invertida em relacao ao GRAPH TYPE ou se algum filtro esta restritivo demais. Se estiver correta e realmente nao houver dados, retorne a mesma query direcionada.\nPergunta: {pergunta}\nQuery: {cypher}",
                )
                cypher_rev = self._extrair_bloco_cypher(rev_raw)
                if cypher_rev and cypher_rev.strip() != cypher.strip() and cypher_rev.strip().upper() != "FORA_DO_GRAFO":
                    rows_rev = self.executar_cypher_leitura(cypher_rev)
                    if rows_rev:
                        cypher = cypher_rev
                        rows = rows_rev
            except Exception:
                pass

        sys_resumo = (
            "Voce e o assistente executivo de BI do Markt-Plus em uma conversa continua com o gerente. "
            "Responda em portugues do Brasil de forma clara, objetiva e direta usando EXCLUSIVAMENTE os registros retornados do Neo4j (mantendo continuidade com o historico da conversa). "
            "NUNCA invente numeros ou fatos que nao estejam nos dados. "
            "Se o grafo nao tiver um atributo especifico pedido (ex: naturalidade/cidade de nascimento, genero/sexo), diga isso claramente e apresente os dados relacionados reais retornados (ex: endereco residencial Cidade/UF/Bairro)."
        )
        resumo, _ = self._chamar_llm(
            sys_resumo,
            f"{ctx_hist}Pergunta atual: {pergunta}\nConsulta executada: {cypher}\nDados retornados do Neo4j ({len(rows)} registros):\n{json.dumps(rows[:25], ensure_ascii=False)}",
        )
        colunas = list(rows[0].keys()) if rows else []
        return {
            "motor": prov,
            "modo": "llm",
            "resposta": resumo.strip(),
            "cypher": cypher,
            "colunas": colunas,
            "linhas": rows[:50],
            "total_linhas": len(rows),
        }

    # ------------------------------------------------------------------
    # MOTOR SEMANTICO LOCAL EM PORTUGUES (100% OFFLINE & REAL CYPHER)
    # ------------------------------------------------------------------

    def _responder_local(self, pergunta: str) -> dict:
        p = _norm(pergunta)
        limite = _extrair_numero(p, r"(?:top|primeiros?|melhores?)\s*(\d+)", 15)
        dias = _extrair_numero(p, r"(?:ultimos?|proximos?|em)\s*(\d+)\s*dias?", 30)

        # 0. Aniversariantes do mes (ou de um mes especifico)
        if any(k in p for k in ("aniversario", "aniversariando", "aniversariante", "aniversariantes", "nascimento", "nasceu")):
            meses_map = {
                "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4,
                "maio": 5, "junho": 6, "julho": 7, "agosto": 8,
                "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
            }
            mes_nomes = ["", "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]
            mes_alvo = datetime.date.today().month
            for nome_m, num_m in meses_map.items():
                if nome_m in p:
                    mes_alvo = num_m
                    break
            cypher = """
MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
WHERE pes.DataNascimento IS NOT NULL AND pes.DataNascimento.month = $mes
OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
RETURN f.Matricula AS Matricula,
       pes.NomeCompleto AS Funcionario,
       coalesce(c.NomeCargo, '--') AS Cargo,
       (CASE WHEN pes.DataNascimento.day < 10 THEN '0' ELSE '' END + toString(pes.DataNascimento.day) + '/' + CASE WHEN pes.DataNascimento.month < 10 THEN '0' ELSE '' END + toString(pes.DataNascimento.month)) AS Dia_Aniversario,
       toString(pes.DataNascimento) AS Data_Nascimento,
       coalesce(f.Email, '--') AS Email
ORDER BY pes.DataNascimento.day ASC
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"mes": mes_alvo})
            nome_mes = mes_nomes[mes_alvo]
            if rows:
                nomes = ", ".join(f"**{r['Funcionario']}** ({r['Dia_Aniversario']})" for r in rows)
                resp = f"Encontrei **{len(rows)} aniversariante(s)** em **{nome_mes}**: {nomes}."
            else:
                resp = f"Nenhum funcionário ativo faz aniversário no mês de **{nome_mes}**."
            return self._montar_saida_local(resp, cypher, rows)

        # 1. Quem nunca faltou / 100% assiduo / pontual / premiar / melhor funcionario
        if any(k in p for k in ("nunca faltou", "nao faltou", "sem falta", "zero falta", "0 falta", "assiduidade", "pontual", "premiar", "melhor funcionario", "destaque")):
            so_pontual = any(k in p for k in ("pontual", "sem atraso", "zero atraso", "0 atraso"))
            quer_vendas = any(k in p for k in ("vendeu", "vendas", "faturamento", "caixa"))
            cypher = """
MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
OPTIONAL MATCH (f)-[:REGISTROU_PONTO]->(rp:RegistroPonto)
WITH f, pes, coalesce(c.NomeCargo, '--') AS cargo,
     count(rp) AS dias_reg,
     sum(CASE WHEN rp.Tipo IN ['Presente', 'Atraso'] THEN 1 ELSE 0 END) AS presencas,
     sum(CASE WHEN rp.Tipo = 'Atraso' THEN 1 ELSE 0 END) AS atrasos,
     sum(CASE WHEN rp.Tipo IN ['FaltaJustificada', 'FaltaInjustificada'] THEN 1 ELSE 0 END) AS faltas
WHERE dias_reg > 0 AND faltas = 0 AND ($so_pontual = false OR atrasos = 0)
OPTIONAL MATCH (:VendaConcluidA)-[:IS_VENDA_CONCLUIDA]->(v:Venda)-[:REALIZADA_POR]->(f)
WITH f, pes, cargo, dias_reg, presencas, atrasos, faltas,
     count(v) AS qtd_vendas,
     round(coalesce(sum(toFloat(v.Total)), 0.0) * 100.0) / 100.0 AS faturamento
RETURN f.Matricula AS Matricula,
       pes.NomeCompleto AS Funcionario,
       cargo AS Cargo,
       toString(round(toFloat(presencas) / dias_reg * 1000.0) / 10.0) + '%' AS Assiduidade,
       faltas AS Faltas,
       atrasos AS Atrasos,
       qtd_vendas AS Vendas,
       faturamento AS Faturamento_BRL
ORDER BY (CASE WHEN $quer_vendas THEN faturamento ELSE 0.0 END) DESC, atrasos ASC, qtd_vendas DESC, pes.NomeCompleto ASC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"so_pontual": so_pontual, "quer_vendas": quer_vendas, "lim": limite})
            if rows:
                top = rows[0]
                crit = "0 faltas e 0 atrasos (100% pontuais)" if so_pontual else "0 faltas (100% de assiduidade)"
                extra = f" Com destaque em vendas, **{top['Funcionario']}** ({top['Cargo']}) lidera com **{top['Vendas']} vendas** ({_moeda_br(top['Faturamento_BRL'])})." if top["Vendas"] > 0 else f" Destaque para **{top['Funcionario']}** ({top['Cargo']})."
                resp = f"Encontrei **{len(rows)} funcionário(s) ativo(s)** com **{crit}** no grafo `mercadoplus`.{extra}"
            else:
                resp = "Nenhum funcionário ativo atendeu a esse critério exato de assiduidade."
            return self._montar_saida_local(resp, cypher, rows)

        # 2. Quem mais faltou ou mais atrasou
        if any(k in p for k in ("mais faltou", "mais faltas", "faltaram", "faltou", "atraso", "atrasos")):
            cypher = """
MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
MATCH (f)-[:REGISTROU_PONTO]->(rp:RegistroPonto)
WITH f, pes, coalesce(c.NomeCargo, '--') AS cargo,
     count(rp) AS dias_reg,
     sum(CASE WHEN rp.Tipo = 'FaltaInjustificada' THEN 1 ELSE 0 END) AS faltas_injust,
     sum(CASE WHEN rp.Tipo = 'FaltaJustificada' THEN 1 ELSE 0 END) AS faltas_just,
     sum(CASE WHEN rp.Tipo = 'Atraso' THEN 1 ELSE 0 END) AS atrasos,
     sum(coalesce(rp.MinutosAtraso, 0)) AS min_atraso
WHERE (faltas_injust + faltas_just) > 0 OR atrasos > 0
RETURN f.Matricula AS Matricula,
       pes.NomeCompleto AS Funcionario,
       cargo AS Cargo,
       (faltas_injust + faltas_just) AS Total_Faltas,
       faltas_injust AS Injustificadas,
       faltas_just AS Justificadas,
       atrasos AS Atrasos,
       min_atraso AS Minutos_Atraso
ORDER BY Total_Faltas DESC, Injustificadas DESC, Atrasos DESC, Minutos_Atraso DESC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            resp = (
                f"Localizei **{len(rows)} funcionário(s)** com registro de faltas ou atrasos. "
                f"O maior índice é de **{rows[0]['Funcionario']}** ({rows[0]['Cargo']}): **{rows[0]['Total_Faltas']} falta(s)** e **{rows[0]['Atrasos']} atraso(s)**."
                if rows else "Excelente notícia: nenhum funcionário ativo possui faltas ou atrasos registrados!"
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 3. Cancelamentos no PDV
        if any(k in p for k in ("cancelamento", "cancelamentos", "cancelou", "cancelar")):
            cypher = """
MATCH (sc:SolicitacaoCancelamento)-[:SOLICITADO_POR]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
OPTIONAL MATCH (st)-[]->(sc)
WHERE st:CancelamentoPendentE OR st:CancelamentoAprovadO OR st:CancelamentoNegadO
WITH f, pes, coalesce(c.NomeCargo, '--') AS cargo,
     count(sc) AS total_canc,
     sum(CASE WHEN st:CancelamentoAprovadO THEN 1 ELSE 0 END) AS aprovados,
     sum(CASE WHEN st:CancelamentoNegadO THEN 1 ELSE 0 END) AS negados,
     sum(CASE WHEN st:CancelamentoPendentE THEN 1 ELSE 0 END) AS pendentes
RETURN f.Matricula AS Matricula,
       pes.NomeCompleto AS Operador,
       cargo AS Cargo,
       total_canc AS Total_Cancelamentos,
       aprovados AS Aprovados,
       negados AS Negados,
       pendentes AS Pendentes
ORDER BY Total_Cancelamentos DESC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            resp = (
                f"Encontrei **{len(rows)} operador(es)** com solicitações de cancelamento de item no PDV. "
                f"Quem mais solicitou foi **{rows[0]['Operador']}** ({rows[0]['Matricula']}) com **{rows[0]['Total_Cancelamentos']} ocorrência(s)**."
                if rows else "Nenhuma solicitação de cancelamento encontrada no grafo."
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 4. Premiacoes ja concedidas
        if any(k in p for k in ("premiado", "premiados", "premiacao", "premiacoes", "premio", "premios", "bonus")):
            cypher = """
MATCH (pm:Premiacao)-[:PREMIOU_FUNCIONARIO]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
MATCH (pm)-[:PREMIADO_POR]->(:Funcionario)-[:TEM_PESSOA]->(ger:Pessoa)
RETURN pm.PremiacaoID AS ID,
       substring(toString(pm.DataHora), 0, 10) AS Data,
       pes.NomeCompleto AS Premiado,
       pm.Categoria AS Categoria,
       coalesce(pm.ValorBonus, 0.0) AS Bonus_BRL,
       pm.Descricao AS Motivo,
       ger.NomeCompleto AS Concedido_Por
ORDER BY pm.DataHora DESC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            tot_bonus = sum(float(r.get("Bonus_BRL") or 0.0) for r in rows)
            resp = (
                f"Há **{len(rows)} premiação(ões)** registrada(s) no histórico imutável (`:Premiacao`), totalizando **{_moeda_br(tot_bonus)}** em bônus."
                if rows else "Ainda não há premiações registradas no grafo."
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 5. Lotes em promocao ou vencendo / validade / margem de lote
        if any(k in p for k in ("lote", "lotes", "promocao", "promocoes", "validade", "vence", "vencendo", "vencido")):
            so_promo = any(k in p for k in ("promocao", "promocoes")) and not any(k in p for k in ("vence", "vencendo", "validade"))
            dias_val = _extrair_numero(p, r"(\d+)\s*dias?", 90)
            if so_promo:
                cypher = """
MATCH (p:Produto)-[:TEM_LOTE]->(l:Lote)-[:TEVE_PROMOCAO]->(pr:PromocaoLote)
RETURN p.NomeProduto AS Produto,
       l.NumeroLote AS Lote,
       pr.PromocaoID AS Promocao,
       CASE WHEN pr.Ativa THEN 'ATIVA' ELSE 'Encerrada' END AS Status,
       pr.PrecoAnterior AS De_BRL,
       pr.PrecoPromocional AS Por_BRL,
       l.QuantidadeLote AS Qtd_Restante,
       pr.Motivo AS Motivo
ORDER BY pr.Ativa DESC, pr.DataInicio DESC
LIMIT $lim
""".strip()
                rows = self.executar_cypher_leitura(cypher, {"lim": limite})
                resp = (
                    f"Encontrei **{len(rows)} promoção(ões) de lote** registradas no grafo."
                    if rows else "Nenhum lote entrou em promoção até o momento. Você pode ativar promoções na ficha do produto em Estoque."
                )
            else:
                dt_lim = (datetime.date.today() + datetime.timedelta(days=dias_val)).isoformat()
                cypher = """
MATCH (p:Produto)-[:TEM_LOTE]->(l:Lote)
WHERE l.QuantidadeLote > 0 AND l.DataValidade IS NOT NULL AND l.DataValidade <= date($dt_lim)
OPTIONAL MATCH (st)-[]->(l)
WHERE st:LoteAtivO OR st:LoteEmPromocaO OR st:LoteEsgotadO OR st:LoteVencidO
RETURN p.NomeProduto AS Produto,
       l.NumeroLote AS Lote,
       toString(l.DataValidade) AS Validade,
       l.QuantidadeLote AS Qtd,
       coalesce(l.PrecoCompra, 0.0) AS Compra_BRL,
       coalesce(l.PrecoVenda, p.PrecoUnitario) AS Venda_BRL,
       coalesce(head(labels(st)), l.StatusLote) AS Estado
ORDER BY l.DataValidade ASC
LIMIT $lim
""".strip()
                rows = self.executar_cypher_leitura(cypher, {"dt_lim": dt_lim, "lim": limite})
                resp = (
                    f"Encontrei **{len(rows)} lote(s) ativo(s)** com validade até os próximos **{dias_val} dias** (ordenados por vencimento FEFO)."
                    if rows else f"Nenhum lote com estoque positivo vence nos próximos {dias_val} dias!"
                )
            return self._montar_saida_local(resp, cypher, rows)

        # 6. Pedidos de Compra (POs) travados / pendentes / rejeitados / resumo
        if any(k in p for k in ("pedido de compra", "pedidos de compra", " po ", " pos ", "pos ", "po ", "aprovacao", "travado", "rejeitado", "priority", "prioritario")):
            so_abertos = any(k in p for k in ("travado", "aguardando", "pendente", "aberto", "aprovacao"))
            so_rejeitados = "rejeitad" in p
            cypher = """
MATCH (st)-[]->(po:PedidoCompra)
WHERE st:NewPoS OR st:PriorityPoS OR st:ApprovedPoS OR st:SubmittedPoS OR st:RejectedPoS OR st:CancelledPoS OR st:ClosedPoS
WITH po, head(labels(st)) AS estado
WHERE ($so_rej = false OR estado = 'RejectedPoS')
  AND ($so_ab = false OR estado IN ['NewPoS', 'PriorityPoS', 'ApprovedPoS', 'SubmittedPoS'])
OPTIONAL MATCH (po)-[:PO_PARA_FORNECEDOR]->(forn:Fornecedor)
RETURN po.PONumber AS PO,
       estado AS Estado,
       coalesce(forn.NomeFantasia, '--') AS Fornecedor,
       po.ValorTotal AS Valor_BRL,
       substring(toString(po.DataCriacao), 0, 10) AS Criacao,
       coalesce(po.Justificativa, '') AS Justificativa
ORDER BY po.ValorTotal DESC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"so_ab": so_abertos, "so_rej": so_rejeitados, "lim": limite})
            tot = sum(float(r.get("Valor_BRL") or 0.0) for r in rows)
            resp = (
                f"Localizei **{len(rows)} Pedido(s) de Compra** correspondentes, somando **{_moeda_br(tot)}**."
                if rows else "Nenhum Pedido de Compra encontrado para esse filtro."
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 7. Estoque critico / esgotado / abaixo do minimo / reposicao
        if any(k in p for k in ("esgotado", "acabou", "estoque baixo", "abaixo do minimo", "minimo", "repor", "reposicao", "falta de produto", "critico")):
            cypher = """
MATCH (st)-[]->(p:Produto)
WHERE st:ProdutoEsgotadO OR st:ProdutoEstoqueBaixO
MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
MATCH (p)-[:TEM_NIVEL_REPOSICAO]->(nr:NivelReposicao)
OPTIONAL MATCH (p)-[:TEM_NIVEL_PEDIDO]->(np:NivelPedido)
OPTIONAL MATCH (p)-[:TEM_FORNECEDOR_PRINCIPAL]->(forn:Fornecedor)
RETURN p.CodigoBarras AS EAN,
       p.NomeProduto AS Produto,
       coalesce(forn.NomeFantasia, '--') AS Fornecedor,
       ne.Quantidade AS Estoque,
       nr.EstoqueMinimo AS Minimo,
       coalesce(np.QuantidadeEmPedido, 0) AS Em_PO,
       head(labels(st)) AS Estado
ORDER BY ne.Quantidade ASC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            esg = sum(1 for r in rows if r["Estado"] == "ProdutoEsgotadO")
            resp = (
                f"Há **{len(rows)} produto(s)** em alerta de reposição (**{esg} esgotado(s)** e **{len(rows) - esg} com estoque baixo**)."
                if rows else "Todos os produtos ativos estão acima do estoque mínimo!"
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 7b. Produto mais caro / mais barato / maior margem / maior estoque / patrimonio em estoque
        if any(k in p for k in ("mais caro", "maior preco", "mais caros", "mais barato", "menor preco", "mais baratos", "maior margem", "mais lucrativo", "maior estoque", "mais estoque", "valor do estoque", "patrimonio", "capital parado")):
            if any(k in p for k in ("valor do estoque", "patrimonio", "capital parado")):
                cypher = """
MATCH (p:Produto)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
WHERE NOT (:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO]->(p) AND ne.Quantidade > 0
MATCH (s:Setor)-[:CONTEM_PRODUTO]->(p)
RETURN s.NomeSetor AS Setor,
       count(p) AS Produtos,
       sum(ne.Quantidade) AS Unidades,
       round(sum(ne.Quantidade * coalesce(p.CustoUnitario, p.PrecoUnitario * 0.65)) * 100.0) / 100.0 AS Valor_Custo_BRL,
       round(sum(ne.Quantidade * p.PrecoUnitario) * 100.0) / 100.0 AS Valor_Venda_BRL
ORDER BY Valor_Venda_BRL DESC
""".strip()
                rows = self.executar_cypher_leitura(cypher)
                tot_c = sum(float(r.get("Valor_Custo_BRL") or 0) for r in rows)
                tot_v = sum(float(r.get("Valor_Venda_BRL") or 0) for r in rows)
                resp = f"O estoque ativo atual soma **{_moeda_br(tot_c)}** a preço de custo e **{_moeda_br(tot_v)}** a preço de venda (potencial bruto de **{_moeda_br(tot_v - tot_c)}**)."
                return self._montar_saida_local(resp, cypher, rows)

            eh_barato = any(k in p for k in ("mais barato", "menor preco", "mais baratos"))
            eh_margem = any(k in p for k in ("margem", "lucrativo"))
            eh_estoque = any(k in p for k in ("maior estoque", "mais estoque"))
            if eh_barato:
                ord_col, titulo_tipo = "Preco_Venda_BRL ASC", "mais barato"
            elif eh_margem:
                ord_col, titulo_tipo = "Margem_Pct DESC", "com maior margem de lucro"
            elif eh_estoque:
                ord_col, titulo_tipo = "Estoque DESC", "com maior estoque"
            else:
                ord_col, titulo_tipo = "Preco_Venda_BRL DESC", "mais caro"

            cypher = f"""
MATCH (s:Setor)-[:CONTEM_PRODUTO]->(p:Produto)
MATCH (p)-[:TEM_NIVEL_ESTOQUE]->(ne:NivelEstoque)
WHERE NOT (:ProdutoDescontinuadO)-[:IS_PRODUTO_DESCONTINUADO]->(p)
OPTIONAL MATCH (p)-[:FABRICADO_POR]->(fab:Fabricante)
RETURN p.CodigoBarras AS EAN,
       p.NomeProduto AS Produto,
       s.NomeSetor AS Setor,
       coalesce(fab.NomeFabricante, '--') AS Fabricante,
       p.PrecoUnitario AS Preco_Venda_BRL,
       coalesce(p.CustoUnitario, 0.0) AS Custo_BRL,
       CASE WHEN p.PrecoUnitario > 0 AND coalesce(p.CustoUnitario, 0.0) > 0
            THEN round((p.PrecoUnitario - p.CustoUnitario) / p.PrecoUnitario * 1000.0) / 10.0
            ELSE 0.0 END AS Margem_Pct,
       ne.Quantidade AS Estoque
ORDER BY {ord_col}
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            if rows:
                top = rows[0]
                resp = (
                    f"O produto **{titulo_tipo}** da loja hoje é **{top['Produto']}** ({top['Setor']} · {top['Fabricante']}), "
                    f"custando **{_moeda_br(top['Preco_Venda_BRL'])}** (custo {_moeda_br(top['Custo_BRL'])}, margem **{top['Margem_Pct']}%**, estoque atual: **{top['Estoque']} un.**)."
                )
            else:
                resp = "Nenhum produto ativo encontrado."
            return self._montar_saida_local(resp, cypher, rows)

        # 7c. Funcionarios desligados / mais antigo / organograma
        if any(k in p for k in ("desligado", "desligados", "demitido", "mais antigo", "tempo de casa", "organograma", "reporta")):
            if any(k in p for k in ("desligado", "desligados", "demitido")):
                cypher = """
MATCH (:FuncionarioDesligadO)-[r:IS_FUNCIONARIO_DESLIGADO]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
OPTIONAL MATCH (c:Cargo)-[:CARGO_ANTERIOR]->(f)
RETURN f.Matricula AS Matricula,
       pes.NomeCompleto AS Funcionario,
       coalesce(c.NomeCargo, '--') AS Cargo_Anterior,
       toString(f.DataAdmissao) AS Admissao,
       toString(r.Desde) AS Desligamento
ORDER BY r.Desde DESC
""".strip()
                rows = self.executar_cypher_leitura(cypher)
                resp = f"Encontrei **{len(rows)} funcionário(s) desligado(s)** preservados no histórico (*Never Delete*)." if rows else "Nenhum funcionário desligado no grafo."
                return self._montar_saida_local(resp, cypher, rows)

            if any(k in p for k in ("organograma", "reporta")):
                cypher = """
MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
OPTIONAL MATCH (f)-[:REPORTA_PARA]->(sup:Funcionario)-[:TEM_PESSOA]->(spes:Pessoa)
RETURN f.Matricula AS Matricula,
       pes.NomeCompleto AS Funcionario,
       coalesce(c.NomeCargo, '--') AS Cargo,
       coalesce(spes.NomeCompleto, 'Diretoria / Topo') AS Reporta_Para
ORDER BY Reporta_Para ASC, Cargo ASC
""".strip()
                rows = self.executar_cypher_leitura(cypher)
                resp = f"Aqui está a hierarquia ativa (**{len(rows)} funcionários** mapeados via `REPORTA_PARA`)."
                return self._montar_saida_local(resp, cypher, rows)

            cypher = """
MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
WHERE f.DataAdmissao IS NOT NULL
RETURN f.Matricula AS Matricula,
       pes.NomeCompleto AS Funcionario,
       coalesce(c.NomeCargo, '--') AS Cargo,
       toString(f.DataAdmissao) AS Data_Admissao
ORDER BY f.DataAdmissao ASC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            resp = f"O funcionário ativo mais antigo da loja é **{rows[0]['Funcionario']}** ({rows[0]['Cargo']}), admitido em **{rows[0]['Data_Admissao']}**." if rows else "Sem datas de admissão registradas."
            return self._montar_saida_local(resp, cypher, rows)

        # 7d. Vendas por Caixa ou Vendas Canceladas
        if any(k in p for k in ("por caixa", "qual caixa", "caixas", "venda cancelada", "vendas canceladas")):
            if "cancelad" in p:
                cypher = """
MATCH (:VendaCanceladA)-[:IS_VENDA_CANCELADA]->(v:Venda)
OPTIONAL MATCH (v)-[:REALIZADA_POR]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
OPTIONAL MATCH (v)-[:NO_CAIXA]->(cx:Caixa)
RETURN v.Cupom AS Cupom,
       substring(toString(v.DataHora), 0, 16) AS Data_Hora,
       v.Total AS Total_BRL,
       coalesce(pes.NomeCompleto, '--') AS Operador,
       coalesce(cx.NomeCaixa, '--') AS Caixa
ORDER BY v.DataHora DESC
LIMIT $lim
""".strip()
                rows = self.executar_cypher_leitura(cypher, {"lim": limite})
                tot = sum(float(r.get("Total_BRL") or 0) for r in rows)
                resp = f"Encontrei **{len(rows)} venda(s) cancelada(s)** (*Never Delete*), somando **{_moeda_br(tot)}**." if rows else "Nenhuma venda cancelada encontrada."
                return self._montar_saida_local(resp, cypher, rows)

            cypher = """
MATCH (:VendaConcluidA)-[:IS_VENDA_CONCLUIDA]->(v:Venda)-[:NO_CAIXA]->(cx:Caixa)
RETURN cx.NomeCaixa AS Caixa,
       coalesce(cx.TipoCaixa, '--') AS Tipo,
       count(v) AS Qtd_Vendas,
       round(sum(toFloat(v.Total)) * 100.0) / 100.0 AS Faturamento_BRL
ORDER BY Faturamento_BRL DESC
""".strip()
            rows = self.executar_cypher_leitura(cypher)
            resp = f"O caixa com maior volume foi **{rows[0]['Caixa']}** ({rows[0]['Qtd_Vendas']} vendas · **{_moeda_br(rows[0]['Faturamento_BRL'])}**)." if rows else "Sem vendas por caixa."
            return self._montar_saida_local(resp, cypher, rows)

        # 8. Produtos mais vendidos
        if any(k in p for k in ("produto mais vendido", "produtos mais vendidos", "mais vendido", "mais vendidos", "mais sai", "curva abc")):
            cypher = """
MATCH (:VendaConcluidA)-[:IS_VENDA_CONCLUIDA]->(v:Venda)-[it:CONTEM_ITEM]->(p:Produto)
MATCH (s:Setor)-[:CONTEM_PRODUTO]->(p)
RETURN p.CodigoBarras AS EAN,
       p.NomeProduto AS Produto,
       s.NomeSetor AS Setor,
       sum(it.Quantidade) AS Unidades_Vendidas,
       round(sum(toFloat(it.Subtotal)) * 100.0) / 100.0 AS Receita_BRL
ORDER BY Unidades_Vendidas DESC, Receita_BRL DESC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            resp = (
                f"O produto campeão em volume de vendas é **{rows[0]['Produto']}** ({rows[0]['Setor']}), com **{rows[0]['Unidades_Vendidas']} unidades** vendidas ({_moeda_br(rows[0]['Receita_BRL'])})."
                if rows else "Ainda não há itens de venda concluída registrados."
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 9. Faturamento por Setor
        if any(k in p for k in ("setor", "setores", "categoria", "categorias")):
            cypher = """
MATCH (:VendaConcluidA)-[:IS_VENDA_CONCLUIDA]->(v:Venda)-[it:CONTEM_ITEM]->(p:Produto)<-[:CONTEM_PRODUTO]-(s:Setor)
RETURN s.NomeSetor AS Setor,
       count(DISTINCT v) AS Cupons,
       sum(it.Quantidade) AS Unidades,
       round(sum(toFloat(it.Subtotal)) * 100.0) / 100.0 AS Faturamento_BRL
ORDER BY Faturamento_BRL DESC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            resp = (
                f"O setor que mais faturou foi **{rows[0]['Setor']}** com **{_moeda_br(rows[0]['Faturamento_BRL'])}** ({rows[0]['Unidades']} unidades em {rows[0]['Cupons']} cupons)."
                if rows else "Sem vendas por setor registradas."
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 10. Faturamento por Forma de Pagamento
        if any(k in p for k in ("forma de pagamento", "pagamento", "pix", "dinheiro", "cartao", "vale")):
            cypher = """
MATCH (:VendaConcluidA)-[:IS_VENDA_CONCLUIDA]->(v:Venda)-[:PAGO_COM]->(pg:FormaPagamento)
RETURN pg.NomeFormaPagamento AS Forma_Pagamento,
       count(v) AS Qtd_Vendas,
       round(sum(toFloat(v.Total)) * 100.0) / 100.0 AS Faturamento_BRL,
       round(avg(toFloat(v.Total)) * 100.0) / 100.0 AS Ticket_Medio_BRL
ORDER BY Faturamento_BRL DESC
""".strip()
            rows = self.executar_cypher_leitura(cypher)
            resp = (
                f"A forma de pagamento líder é **{rows[0]['Forma_Pagamento']}** com **{rows[0]['Qtd_Vendas']} vendas** somando **{_moeda_br(rows[0]['Faturamento_BRL'])}**."
                if rows else "Sem vendas concluídas por forma de pagamento."
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 11. Fornecedores
        if any(k in p for k in ("fornecedor", "fornecedores")):
            cypher = """
MATCH (:FornecedorAtivO)-[:IS_FORNECEDOR_ATIVO]->(forn:Fornecedor)
OPTIONAL MATCH (forn)-[:FORNECE_PRODUTO]->(p:Produto)
OPTIONAL MATCH (po:PedidoCompra)-[:PO_PARA_FORNECEDOR]->(forn)
WITH forn, count(DISTINCT p) AS qtd_produtos, count(DISTINCT po) AS qtd_pos,
     round(coalesce(sum(toFloat(po.ValorTotal)), 0.0) * 100.0) / 100.0 AS volume_po
RETURN forn.FornecedorID AS ID,
       forn.NomeFantasia AS Fornecedor,
       coalesce(forn.PrazoEntregaDias, 0) AS Prazo_Dias,
       qtd_produtos AS Produtos,
       qtd_pos AS POs,
       volume_po AS Volume_POs_BRL
ORDER BY qtd_produtos DESC, Volume_POs_BRL DESC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            resp = (
                f"Há **{len(rows)} fornecedor(es) ativo(s)** listados. O principal em portfólio é **{rows[0]['Fornecedor']}** ({rows[0]['Produtos']} produtos e {rows[0]['POs']} POs)."
                if rows else "Nenhum fornecedor ativo encontrado."
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 12. Clientes fidelidade
        if any(k in p for k in ("cliente", "clientes", "fidelidade")):
            cypher = """
MATCH (:VendaConcluidA)-[:IS_VENDA_CONCLUIDA]->(v:Venda)-[:VENDA_PARA_CLIENTE]->(cli:Cliente)
RETURN cli.ClienteID AS ID,
       cli.NomeCliente AS Cliente,
       coalesce(cli.NivelFidelidade, 'Padrao') AS Fidelidade,
       count(v) AS Compras,
       round(sum(toFloat(v.Total)) * 100.0) / 100.0 AS Total_Gasto_BRL
ORDER BY Total_Gasto_BRL DESC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            resp = (
                f"Top **{len(rows)} cliente(s)** por volume de compras concluídas; líder: **{rows[0]['Cliente']}** ({rows[0]['Compras']} compras · {_moeda_br(rows[0]['Total_Gasto_BRL'])})."
                if rows else "Sem compras vinculadas a clientes."
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 13. Politica de faixas L1/L2/L3
        if any(k in p for k in ("faixa", "faixas", "alcada", "alcadas", "politica", "policy")):
            cypher = """
MATCH (:CargoS)-[:TEM_CARGO]->(c:Cargo)
WHERE c.NivelAprovacao IN ['L1', 'L2', 'L3']
RETURN c.NivelAprovacao AS Nivel,
       c.NomeCargo AS Cargo,
       c.BaseAprovacao AS Base_BRL,
       c.LimiteAprovacao AS Limite_BRL
ORDER BY c.NivelAprovacao ASC, c.NomeCargo ASC
""".strip()
            rows = self.executar_cypher_leitura(cypher)
            resp = f"As faixas de aprovação vigentes nos nós `:Cargo` cobrem **{len(rows)} cargo(s) aprovador(es)** (L1, L2 e L3)."
            return self._montar_saida_local(resp, cypher, rows)

        # 14. Top vendedores / vendas por funcionario
        if any(k in p for k in ("vendeu", "vendas", "vendedor", "vendedores", "operador", "faturamento", "caixa")):
            cypher = """
MATCH (:VendaConcluidA)-[:IS_VENDA_CONCLUIDA]->(v:Venda)-[:REALIZADA_POR]->(f:Funcionario)-[:TEM_PESSOA]->(pes:Pessoa)
OPTIONAL MATCH (c:Cargo)-[:CARGO_ATIVO]->(f)
RETURN f.Matricula AS Matricula,
       pes.NomeCompleto AS Funcionario,
       coalesce(c.NomeCargo, '--') AS Cargo,
       count(v) AS Qtd_Vendas,
       round(sum(toFloat(v.Total)) * 100.0) / 100.0 AS Faturamento_BRL,
       round(avg(toFloat(v.Total)) * 100.0) / 100.0 AS Ticket_Medio_BRL
ORDER BY Faturamento_BRL DESC, Qtd_Vendas DESC
LIMIT $lim
""".strip()
            rows = self.executar_cypher_leitura(cypher, {"lim": limite})
            resp = (
                f"Quem mais vendeu foi **{rows[0]['Funcionario']}** ({rows[0]['Matricula']}), com **{rows[0]['Qtd_Vendas']} vendas** somando **{_moeda_br(rows[0]['Faturamento_BRL'])}** (ticket médio {_moeda_br(rows[0]['Ticket_Medio_BRL'])})."
                if rows else "Nenhuma venda concluída encontrada."
            )
            return self._montar_saida_local(resp, cypher, rows)

        # 15. Fallback: Resumo Executivo Geral da Loja
        cypher = """
MATCH (p:Produto) WITH count(p) AS produtos
MATCH (:FuncionarioAtivO)-[:IS_FUNCIONARIO_ATIVO]->(f:Funcionario) WITH produtos, count(f) AS funcionarios_ativos
MATCH (:VendaConcluidA)-[:IS_VENDA_CONCLUIDA]->(v:Venda)
WITH produtos, funcionarios_ativos, count(v) AS vendas_concluidas,
     round(coalesce(sum(toFloat(v.Total)), 0.0) * 100.0) / 100.0 AS faturamento_total
MATCH (po:PedidoCompra) WITH produtos, funcionarios_ativos, vendas_concluidas, faturamento_total, count(po) AS total_pos
MATCH (l:Lote) WHERE l.QuantidadeLote > 0
RETURN produtos AS Produtos,
       funcionarios_ativos AS Funcionarios_Ativos,
       vendas_concluidas AS Vendas_Concluidas,
       faturamento_total AS Faturamento_Total_BRL,
       total_pos AS Pedidos_Compra,
       count(l) AS Lotes_Ativos
""".strip()
        rows = self.executar_cypher_leitura(cypher)
        if rows:
            r = rows[0]
            resp = (
                f"Aqui está o resumo executivo atual do **Markt-Plus**: **{r['Produtos']} produtos**, "
                f"**{r['Lotes_Ativos']} lotes ativos**, **{r['Funcionarios_Ativos']} funcionários ativos**, "
                f"**{r['Vendas_Concluidas']} vendas concluídas** ({_moeda_br(r['Faturamento_Total_BRL'])}) e **{r['Pedidos_Compra']} pedidos de compra**. "
                f"Dica: pergunte sobre *assiduidade/quem nunca faltou*, *top vendas*, *lotes vencendo ou em promoção*, *estoque baixo*, *POs travados*, *setores*, *pagamentos*, *fornecedores* ou *cancelamentos*!"
            )
        else:
            resp = "Não foi possível obter indicadores do grafo."
        return self._montar_saida_local(resp, cypher, rows)

    def _montar_saida_local(self, resposta: str, cypher: str, rows: list[dict]) -> dict:
        colunas = list(rows[0].keys()) if rows else []
        return {
            "motor": "Motor Semântico Local (Offline · Read-Only)",
            "modo": "local",
            "resposta": resposta,
            "cypher": cypher,
            "colunas": colunas,
            "linhas": rows[:50],
            "total_linhas": len(rows),
        }

    # ------------------------------------------------------------------
    # LOOP DE APRENDIZADO DE TEMPLATES APROVADOS (kb/learned_templates.json)
    # ------------------------------------------------------------------

    def listar_templates_aprendidos(self) -> list[dict]:
        try:
            if not LEARNED_TEMPLATES_PATH.is_file():
                return []
            data = json.loads(LEARNED_TEMPLATES_PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _salvar_templates_aprendidos(self, lista: list[dict]) -> None:
        LEARNED_TEMPLATES_PATH.parent.mkdir(parents=True, exist_ok=True)
        LEARNED_TEMPLATES_PATH.write_text(json.dumps(lista, ensure_ascii=False, indent=2), encoding="utf-8")

    def aprovar_template_aprendido(self, pergunta: str, cypher: str, aprovado_por: str, titulo: str = "") -> dict:
        q = (pergunta or "").strip()
        c = (cypher or "").strip().rstrip(";")
        if not q:
            return {"erro": "Pergunta de exemplo obrigatória."}
        ok, motivo = validar_cypher_somente_leitura(c)
        if not ok:
            return {"erro": f"Template recusado pela trava Read-Only: {motivo}"}

        # Testa a consulta no grafo antes de aprovar
        try:
            self.executar_cypher_leitura(c)
        except Exception as exc:
            return {"erro": f"Consulta falhou na validação ao vivo no Neo4j: {exc}"}

        tokens = _tokens_significativos(q)
        if not tokens:
            return {"erro": "Pergunta curta demais para gerar assinatura semântica."}

        lista = self.listar_templates_aprendidos()
        chave_norm = _norm(q)
        agora = datetime.datetime.now().isoformat(timespec="seconds")

        for item in lista:
            if _norm(item.get("pergunta_exemplo", "")) == chave_norm:
                item["cypher"] = c
                item["tokens"] = tokens
                item["titulo"] = (titulo or item.get("titulo") or q[:80]).strip()
                item["aprovado_por"] = aprovado_por
                item["aprovado_em"] = agora
                item["ontology_version"] = ONTOLOGY_VERSION
                self._salvar_templates_aprendidos(lista)
                return item

        novo_id = f"LRN-{len(lista) + 1:03d}"
        ids_exist = {x.get("id") for x in lista}
        n = len(lista) + 1
        while novo_id in ids_exist:
            n += 1
            novo_id = f"LRN-{n:03d}"

        novo = {
            "id": novo_id,
            "titulo": (titulo or q[:80]).strip(),
            "pergunta_exemplo": q,
            "tokens": tokens,
            "cypher": c,
            "aprovado_por": aprovado_por,
            "aprovado_em": agora,
            "ontology_version": ONTOLOGY_VERSION,
            "usos": 0,
        }
        lista.insert(0, novo)
        self._salvar_templates_aprendidos(lista)
        return novo

    def remover_template_aprendido(self, template_id: str) -> bool:
        tid = (template_id or "").strip()
        lista = self.listar_templates_aprendidos()
        nova = [x for x in lista if x.get("id") != tid]
        if len(nova) == len(lista):
            return False
        self._salvar_templates_aprendidos(nova)
        return True

    def _buscar_template_aprendido(self, pergunta: str) -> dict | None:
        q_norm = _norm(pergunta)
        q_tokens = set(_tokens_significativos(pergunta))
        if not q_tokens:
            return None
        melhor = None
        melhor_score = 0.0
        for item in self.listar_templates_aprendidos():
            if _norm(item.get("pergunta_exemplo", "")) == q_norm:
                return item
            it_tokens = set(item.get("tokens") or _tokens_significativos(item.get("pergunta_exemplo", "")))
            if not it_tokens:
                continue
            inter = len(q_tokens & it_tokens)
            uniao = len(q_tokens | it_tokens)
            score = inter / uniao if uniao else 0.0
            if score >= 0.72 and score > melhor_score:
                melhor_score = score
                melhor = item
        return melhor

    def _responder_via_template_aprendido(self, tpl: dict) -> dict:
        rows = self.executar_cypher_leitura(tpl["cypher"])
        # Atualiza contador de uso
        lista = self.listar_templates_aprendidos()
        for it in lista:
            if it.get("id") == tpl.get("id"):
                it["usos"] = int(it.get("usos") or 0) + 1
                break
        self._salvar_templates_aprendidos(lista)

        colunas = list(rows[0].keys()) if rows else []
        if rows:
            amostra = []
            for k in colunas[:4]:
                v = rows[0].get(k)
                v_fmt = _moeda_br(v) if k.endswith("_BRL") else str(v)
                amostra.append(f"**{k.replace('_BRL', '').replace('_', ' ')}**: {v_fmt}")
            resp = (
                f"⚡ Respondido instantaneamente via **Template Aprendido `{tpl['id']}`** "
                f"(*aprovado por {tpl.get('aprovado_por', 'Gerente')}*): "
                f"**{len(rows)} registro(s)** encontrados. 1º resultado: {' · '.join(amostra)}."
            )
        else:
            resp = f"⚡ Template Aprendido **`{tpl['id']}`** executado com sucesso, mas retornou **0 registros** no estado atual do grafo."
        return {
            "motor": f"Template Aprendido ({tpl['id']} · Determinístico)",
            "modo": "template_aprendido",
            "template_aprendido_id": tpl["id"],
            "resposta": resp,
            "cypher": tpl["cypher"],
            "colunas": colunas,
            "linhas": rows[:50],
            "total_linhas": len(rows),
        }

    def perguntar(self, pergunta: str, historico: list[dict] | None = None) -> dict:
        q = (pergunta or "").strip()
        if not q:
            return {"erro": "Digite uma pergunta para consultar o grafo."}
        t0 = time.perf_counter()

        # 1. Verifica primeiro a biblioteca de Templates Aprendidos aprovados (quando pergunta independente)
        if not historico:
            tpl = self._buscar_template_aprendido(q)
            if tpl:
                try:
                    res = self._responder_via_template_aprendido(tpl)
                    res["tempo_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
                    return res
                except Exception:
                    pass

        status = self.obter_status_motor()
        if status["modo"] == "llm":
            try:
                res = self._responder_com_llm(q, historico=historico)
                res["tempo_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
                return res
            except Exception as exc:
                # Fallback gracioso para o motor local se API externa falhar
                res = self._responder_local(q)
                res["aviso_fallback"] = f"LLM indisponível ({exc}); respondido via Motor Semântico Local."
                res["tempo_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
                return res

        res = self._responder_local(q)
        res["tempo_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
        return res
