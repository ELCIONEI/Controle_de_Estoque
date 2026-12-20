const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.merito) {
  alert("Acesso restrito: somente Gerentes e Administrador podem acessar a Busca Avançada & Mérito.");
  window.location.href = "/";
}

document.getElementById("lbl-gerente-logado").textContent =
  `Gerente logado: ${usuario.nome} (${usuario.cargo}) · Acesso exclusivo gerencial`;

let presetAtual = "score";
let premiadoAtual = null;
let cargosCarregados = false;
let funcionariosAtivosCache = [];
let conversaIA = [];

function moeda(v) {
  return "R$ " + Number(v || 0).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function atualizarBadgeConversaIA() {
  const el = document.getElementById("badge-sessao-ia");
  if (!el) return;
  if (!conversaIA.length) {
    el.textContent = "💬 Nova conversa";
  } else {
    const n = conversaIA.length;
    el.textContent = `💬 Conversa ativa · ${n} ${n === 1 ? "turno" : "turnos"}`;
  }
}

function novaConversaIA() {
  conversaIA = [];
  atualizarBadgeConversaIA();
  const inp = document.getElementById("input-pergunta-ia");
  if (inp) {
    inp.value = "";
    inp.placeholder = "Ex: Quem nunca faltou e vendeu mais nos últimos 30 dias?";
    inp.focus();
  }
  const hist = document.getElementById("historico-ia");
  if (hist) {
    hist.innerHTML = `<div class="ia-vazio">Nova conversa iniciada — faça sua primeira pergunta acima. O contexto será mantido até você clicar em <strong>➕ Nova Conversa</strong>.</div>`;
  }
}

function trocarAba(aba) {
  ["ia", "ranking", "ponto", "mural"].forEach((k) => {
    document.getElementById(`btn-tab-${k}`).classList.toggle("ativa", k === aba);
    document.getElementById(`aba-${k}`).classList.toggle("ativa", k === aba);
  });
  if (aba === "ia") {
    carregarStatusIA();
    atualizarBadgeConversaIA();
    document.getElementById("input-pergunta-ia").focus();
  }
  if (aba === "ranking") carregarRanking();
  if (aba === "ponto") carregarHistoricoPonto();
  if (aba === "mural") carregarPremiacoes();
}

// --- ABA 0: IA DO GRAFO (TEXT-TO-CYPHER READ-ONLY) ---
async function carregarStatusIA() {
  const qs = new URLSearchParams({ matricula_solicitante: usuario.matricula });
  const resp = await fetch(`/api/merito/ia/status?${qs.toString()}`);
  if (!resp.ok) return;
  const st = await resp.json();
  const el = document.getElementById("badge-motor-ia");
  el.textContent = st.modo === "llm" ? `🤖 ${st.provedor} (${st.modelo})` : `⚡ ${st.provedor}`;
}

function usarSugestaoIA(texto) {
  document.getElementById("input-pergunta-ia").value = texto;
  enviarPerguntaIA();
}

function _formatarMarkdownBasico(txt) {
  return String(txt || "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>")
    .replace(/`([^`]+)`/g, "<code style='background:#23283b;padding:1px 5px;border-radius:4px;color:#f8c471;'>$1</code>")
    .replace(/\n/g, "<br/>");
}

function _formatarCelulaIA(col, val) {
  if (val === null || val === undefined) return "--";
  if (col.endsWith("_BRL") && !isNaN(Number(val))) return moeda(val);
  return String(val).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

async function enviarPerguntaIA() {
  const inp = document.getElementById("input-pergunta-ia");
  const pergunta = inp.value.trim();
  if (!pergunta) return;

  const btn = document.getElementById("btn-perguntar-ia");
  btn.disabled = true;
  btn.textContent = "⏳ Consultando grafo...";

  try {
    const resp = await fetch("/api/merito/perguntar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        matricula_solicitante: usuario.matricula,
        pergunta,
        historico: conversaIA.slice(-8),
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      alert(data.detail || "Falha ao consultar a IA do grafo.");
      return;
    }

    // Registra turno na memória da conversa ativa (só zera ao clicar em "Nova Conversa")
    conversaIA.push({
      pergunta,
      resposta: data.resposta || "",
      dados: (data.linhas || []).slice(0, 5),
    });
    atualizarBadgeConversaIA();
    const numTurno = conversaIA.length;

    const hist = document.getElementById("historico-ia");
    const vazio = hist.querySelector(".ia-vazio");
    if (vazio) vazio.remove();

    let tabelaHtml = "";
    if (data.colunas && data.colunas.length && data.linhas && data.linhas.length) {
      const ths = data.colunas.map((c) => `<th>${c.replace(/_BRL$/, " (R$)").replace(/_/g, " ")}</th>`).join("");
      const trs = data.linhas
        .map((row) => `<tr>${data.colunas.map((c) => `<td>${_formatarCelulaIA(c, row[c])}</td>`).join("")}</tr>`)
        .join("");
      tabelaHtml = `
        <div class="tabela-wrapper" style="max-height:280px; margin-bottom:8px;">
          <table><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>
        </div>
      `;
    }

    const avisoFb = data.aviso_fallback
      ? `<div class="muted" style="font-size:11px; color:#f8c471; margin-bottom:8px;">⚠️ ${data.aviso_fallback}</div>`
      : "";

    const card = document.createElement("div");
    card.className = "ia-msg-card";
    const podeAprovar =
      data.cypher &&
      !String(data.cypher).startsWith("//") &&
      data.modo !== "template_aprendido";
    const btnAprovarId = `btn-aprov-tpl-${Date.now()}-${Math.floor(Math.random() * 1000)}`;
    card.innerHTML = `
      <div class="ia-pergunta-titulo">💬 Turno #${numTurno} — "${pergunta.replace(/</g, "&lt;")}"</div>
      ${avisoFb}
      <div class="ia-resposta-texto">${_formatarMarkdownBasico(data.resposta)}</div>
      ${tabelaHtml}
      <details class="ia-cypher-details">
        <summary>&lt;/&gt; Ver consulta Cypher executada no Neo4j (Read-Only)</summary>
        <pre class="ia-cypher-code">${(data.cypher || "").replace(/</g, "&lt;")}</pre>
      </details>
      <div class="ia-meta-bar">
        <span>Motor: <strong>${data.motor}</strong></span>
        <span style="display:flex; align-items:center; gap:8px;">
          ${podeAprovar ? `<button id="${btnAprovarId}" type="button" class="chip-sug" style="border-color:#27ae60; color:#abebc6;">⭐ Aprovar como Template</button>` : ""}
          <span>${data.total_linhas} registro(s) · ${data.tempo_ms} ms</span>
        </span>
      </div>
    `;
    hist.prepend(card);
    if (podeAprovar) {
      const btnA = document.getElementById(btnAprovarId);
      if (btnA) {
        btnA.onclick = () => aprovarTemplateAprendido(pergunta, data.cypher, btnA);
      }
    }
    if (data.modo === "template_aprendido") {
      carregarTemplatesAprendidos();
    }
    inp.value = "";
    inp.placeholder = "Continue a conversa (ex: 'e qual o cargo dele?', 'ele mora em qual bairro?') ou clique em ➕ Nova Conversa...";
  } finally {
    btn.disabled = false;
    btn.textContent = "✨ Perguntar ao Grafo";
    inp.focus();
  }
}

document.getElementById("input-pergunta-ia").addEventListener("keydown", (e) => {
  if (e.key === "Enter") enviarPerguntaIA();
});

async function carregarTemplatesAprendidos() {
  const box = document.getElementById("lista-templates-aprendidos");
  const qtdEl = document.getElementById("qtd-tpl-aprendidos");
  if (!box) return;
  try {
    const resp = await fetch(`/api/merito/ia/templates-aprendidos?matricula_solicitante=${encodeURIComponent(usuario.matricula)}`);
    if (!resp.ok) return;
    const data = await resp.json();
    const lista = data.templates || [];
    if (qtdEl) qtdEl.textContent = String(lista.length);
    if (!lista.length) {
      box.innerHTML = `<div class="muted" style="font-size:12px;">Nenhum template aprovado ainda. Faça uma pergunta e clique em <strong>⭐ Aprovar como Template</strong> na resposta.</div>`;
      return;
    }
    box.innerHTML = lista
      .map(
        (t) => `
      <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; background:#151824; border:1px solid #2b3248; border-radius:8px; padding:7px 10px; font-size:12px;">
        <div>
          <strong style="color:#85c1e9;">${t.id}</strong> · "${(t.pergunta_exemplo || "").replace(/</g, "&lt;")}"
          <small class="muted"> · ${t.usos || 0} uso(s) · por ${t.aprovado_por || "Gerente"}</small>
        </div>
        <div style="display:flex; gap:6px; flex-shrink:0;">
          <button type="button" class="chip-sug" onclick="usarSugestaoIA('${(t.pergunta_exemplo || "").replace(/'/g, "\\'")}')">▶ Executar</button>
          <button type="button" class="chip-sug" style="border-color:#c0392b; color:#f1948a;" onclick="removerTemplateAprendido('${t.id}')">✕</button>
        </div>
      </div>
    `
      )
      .join("");
  } catch (_) {}
}

async function aprovarTemplateAprendido(pergunta, cypher, btnEl) {
  btnEl.disabled = true;
  btnEl.textContent = "⏳ Salvando...";
  const resp = await fetch("/api/merito/ia/aprovar-template", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      matricula_solicitante: usuario.matricula,
      pergunta,
      cypher,
    }),
  });
  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Não foi possível aprovar este template.");
    btnEl.disabled = false;
    btnEl.textContent = "⭐ Aprovar como Template";
    return;
  }
  btnEl.textContent = `✅ Aprovado (${data.template?.id || "OK"})`;
  carregarTemplatesAprendidos();
}

async function removerTemplateAprendido(tid) {
  if (!confirm(`Remover o template aprendido ${tid}?`)) return;
  const resp = await fetch(`/api/merito/ia/templates-aprendidos/${encodeURIComponent(tid)}?matricula_solicitante=${encodeURIComponent(usuario.matricula)}`, {
    method: "DELETE",
  });
  if (resp.ok) carregarTemplatesAprendidos();
}

carregarTemplatesAprendidos();

function limparFiltros() {
  document.getElementById("f-busca").value = "";
  document.getElementById("f-cargo").value = "Todos";
  document.getElementById("f-dias").value = "30";
  document.getElementById("f-min-vendas").value = "0";
  document.getElementById("f-max-faltas").value = "";
  document.getElementById("f-min-assid").value = "0";
  carregarRanking();
}

async function carregarRanking() {
  const qs = new URLSearchParams({
    matricula_solicitante: usuario.matricula,
    dias: document.getElementById("f-dias").value,
    cargo: document.getElementById("f-cargo").value,
    busca: document.getElementById("f-busca").value.trim(),
    preset: "score",
    min_vendas: document.getElementById("f-min-vendas").value || "0",
    min_pontualidade: document.getElementById("f-min-assid").value || "0",
  });
  const maxFaltas = document.getElementById("f-max-faltas").value.trim();
  if (maxFaltas !== "") qs.set("max_faltas", maxFaltas);

  const resp = await fetch(`/api/merito/ranking?${qs.toString()}`);
  if (resp.status === 403) {
    alert("Acesso negado pela governança RBAC do grafo.");
    window.location.href = "/";
    return;
  }
  const data = await resp.json();
  const lista = data.ranking || [];

  if (!cargosCarregados && data.cargos) {
    cargosCarregados = true;
    const sel = document.getElementById("f-cargo");
    sel.innerHTML = `<option value="Todos">Todos os Cargos</option>` +
      data.cargos.map((c) => `<option value="${c}">${c}</option>`).join("");
  }

  document.getElementById("lbl-resumo-busca").textContent =
    `${lista.length} funcionário(s) ativo(s) encontrado(s) para os critérios selecionados`;

  renderizarPodio(lista.slice(0, 3));
  renderizarTabela(lista);
}

function renderizarPodio(top3) {
  const box = document.getElementById("podio-grid");
  if (!top3.length) {
    box.innerHTML = `<div class="muted" style="grid-column:1/-1;text-align:center;padding:18px;">Nenhum funcionário atingiu todos os critérios deste filtro.</div>`;
    return;
  }
  const classes = ["ouro", "prata", "bronze"];
  const medalhas = ["🥇", "🥈", "🥉"];
  box.innerHTML = top3
    .map((f, idx) => `
      <div class="podio-card ${classes[idx]}">
        <div class="podio-topo">
          <span class="podio-medalha">${medalhas[idx]}</span>
          <span class="podio-score">${f.score_merito.toFixed(1)} pts</span>
        </div>
        <div>
          <div class="podio-nome">${f.nome}</div>
          <div class="podio-cargo">${f.cargo} · <span class="mono">${f.matricula}</span></div>
        </div>
        <div class="podio-kpis">
          <div>⏰ Pontualidade: <strong>${f.pontualidade_pct ?? f.assiduidade_pct}%</strong></div>
          <div>❌ Faltas / Atrasos: <strong>${f.total_faltas} / ${f.atrasos}</strong></div>
          ${
            f.qtd_vendas > 0
              ? `<div>💰 Vendas: <strong>${f.qtd_vendas}</strong> (${moeda(f.faturamento)})</div>`
              : f.equipe_tamanho > 0 && f.equipe_faturamento > 0
                ? `<div>👥 Equipe (${f.equipe_tamanho}): <strong>${f.equipe_vendas}</strong> (${moeda(f.equipe_faturamento)})</div>`
                : `<div>📋 Ações PO / Lib.: <strong>${f.acoes_po} / ${f.liberacoes_decididas || 0}</strong></div>`
          }
          <div>🏅 Prêmios: <strong>${f.qtd_premiacoes}</strong></div>
        </div>
        <div class="badges-wrap">
          ${(f.badges || []).map((b) => `<span class="badge-merito">${b}</span>`).join("")}
        </div>
        <div style="margin-top:auto; padding-top:8px;">
          <button class="btn-premiar" style="width:100%;" onclick="abrirModalPremiar('${f.matricula}', '${f.nome.replace(/'/g, "")}', '${f.cargo}')">🏆 Premiar ${f.nome.split(" ")[0]}</button>
        </div>
      </div>
    `)
    .join("");
}

function renderizarTabela(lista) {
  const tbody = document.getElementById("tbody-ranking");
  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="centro muted" style="padding:24px;">Nenhum funcionário encontrado.</td></tr>`;
    return;
  }
  tbody.innerHTML = lista
    .map((f, idx) => {
      const pontPct = f.pontualidade_pct ?? f.assiduidade_pct;
      const diasPont = f.dias_pontuais ?? f.dias_presentes;
      const clsPont = pontPct >= 98 ? "pill-verde" : pontPct >= 90 ? "pill-amarelo" : "pill-vermelho";
      const badges = (f.badges || []).map((b) => `<span class="badge-merito">${b}</span>`).join(" ");
      return `
        <tr>
          <td class="centro mono"><strong>${idx + 1}º</strong></td>
          <td>
            <div><strong>${f.nome}</strong> <small class="muted mono">(${f.matricula})</small></div>
            <div class="muted" style="font-size:11px;">${f.cargo} · Adm: ${f.data_admissao || "--"} · 🏅 ${f.qtd_premiacoes}</div>
            ${badges ? `<div class="badges-wrap" style="margin-top:4px;">${badges}</div>` : ""}
          </td>
          <td class="centro"><span class="${clsPont}">${pontPct}%</span><div class="muted" style="font-size:11px;">${diasPont}/${f.dias_registrados}d</div></td>
          <td class="centro">
            <strong>${f.total_faltas}</strong> falta(s)
            <div class="muted" style="font-size:11px;">${f.atrasos} atraso(s)${f.minutos_atraso ? ` (${f.minutos_atraso}m)` : ""}</div>
          </td>
          <td class="centro">
            ${
              f.qtd_vendas > 0
                ? `<strong>${f.qtd_vendas}</strong> vendas
                   <div style="font-size:11px; color:#2ecc71;">${moeda(f.faturamento)}</div>
                   <div class="muted" style="font-size:10px;">Ticket: ${moeda(f.ticket_medio)}</div>`
                : f.equipe_tamanho > 0 && f.equipe_faturamento > 0
                  ? `<strong style="color:#8ec5ff;">Equipe (${f.equipe_tamanho} op.)</strong>
                     <div style="font-size:11px; color:#2ecc71;">${f.equipe_vendas} v. · ${moeda(f.equipe_faturamento)}</div>
                     <div class="muted" style="font-size:10px;">🛡️ ${f.liberacoes_decididas || 0} liberação(ões)</div>`
                  : `<span class="muted">Não opera PDV</span>`
            }
          </td>
          <td class="centro mono">${f.qtd_cancelamentos}</td>
          <td class="centro mono">${f.acoes_po}</td>
          <td class="centro"><strong style="color:#2ecc71; font-size:15px;">${f.score_merito.toFixed(1)}</strong></td>
          <td class="centro">
            <button class="btn-premiar" onclick="abrirModalPremiar('${f.matricula}', '${f.nome.replace(/'/g, "")}', '${f.cargo}')">🏆 Premiar</button>
          </td>
        </tr>
      `;
    })
    .join("");
}

// --- ABA 2: PONTO ---
async function carregarFuncionariosSelect() {
  const resp = await fetch("/api/rh/funcionarios?estado=Ativo");
  if (!resp.ok) return;
  const data = await resp.json();
  funcionariosAtivosCache = data.funcionarios || [];
  const opts = funcionariosAtivosCache
    .map((f) => `<option value="${f.matricula}">${f.nome} (${f.matricula} · ${f.cargo})</option>`)
    .join("");
  document.getElementById("pt-func").innerHTML = opts;
  document.getElementById("pt-filtro-func").innerHTML = `<option value="">Todos os Funcionários</option>` + opts;
}

function alternarMinutosAtraso() {
  const tipo = document.getElementById("pt-tipo").value;
  document.getElementById("box-min-atraso").style.display = tipo === "Atraso" ? "block" : "none";
}

async function salvarPonto() {
  const payload = {
    matricula_solicitante: usuario.matricula,
    matricula_alvo: document.getElementById("pt-func").value,
    data: document.getElementById("pt-data").value.trim(),
    tipo: document.getElementById("pt-tipo").value,
    minutos_atraso: parseInt(document.getElementById("pt-mins").value || "0"),
    observacao: document.getElementById("pt-obs").value.trim(),
  };
  const resp = await fetch("/api/merito/ponto", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao registrar ponto.");
  alert(data.mensagem);
  document.getElementById("pt-obs").value = "";
  carregarHistoricoPonto();
}

async function carregarHistoricoPonto() {
  const mat = document.getElementById("pt-filtro-func").value || "";
  const qs = new URLSearchParams({ matricula_solicitante: usuario.matricula, matricula: mat, limite: "80" });
  const resp = await fetch(`/api/merito/ponto?${qs.toString()}`);
  if (!resp.ok) return;
  const data = await resp.json();

  // Resumo de Banco de Horas (30 dias)
  const tbodyBh = document.getElementById("tbody-banco-horas");
  if (tbodyBh) {
    const bhLista = data.banco_horas || [];
    if (!bhLista.length) {
      tbodyBh.innerHTML = `<tr><td colspan="5" class="centro muted">Sem registros no período.</td></tr>`;
    } else {
      tbodyBh.innerHTML = bhLista
        .map((b) => {
          const cls = b.saldo_minutos > 0 ? "pill-verde" : b.saldo_minutos < 0 ? "pill-vermelho" : "pill-amarelo";
          return `
            <tr>
              <td><strong>${b.nome}</strong> <small class="muted mono">(${b.matricula})</small></td>
              <td class="muted">${b.cargo}</td>
              <td class="centro mono">${b.carga_texto}/dia (${b.horario_entrada_previsto})</td>
              <td class="centro mono"><strong>${b.trabalhado_texto}</strong> <small class="muted">(${b.dias_registrados}d)</small></td>
              <td class="centro"><span class="${cls} mono">${b.saldo_texto}</span></td>
            </tr>
          `;
        })
        .join("");
    }
  }

  const regs = data.registros || [];
  const tbody = document.getElementById("tbody-ponto");
  if (!regs.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="centro muted">Nenhum registro encontrado.</td></tr>`;
    return;
  }
  const metaTipo = {
    Presente: { cls: "pill-verde", txt: "✅ Presente" },
    Atraso: { cls: "pill-amarelo", txt: "⏰ Atraso" },
    FaltaJustificada: { cls: "pill-amarelo", txt: "📄 Falta Just." },
    FaltaInjustificada: { cls: "pill-vermelho", txt: "❌ Falta Injust." },
  };
  tbody.innerHTML = regs
    .map((r) => {
      const m = metaTipo[r.tipo] || { cls: "pill-amarelo", txt: r.tipo };
      const clsSaldo = r.saldo_minutos > 0 ? "pill-verde" : r.saldo_minutos < 0 ? "pill-vermelho" : "muted";
      const atrasoTag = r.minutos_atraso ? `<div class="muted" style="font-size:10px;">+${r.minutos_atraso}m atraso</div>` : "";
      return `
        <tr>
          <td class="mono">${r.data}</td>
          <td><strong>${r.nome}</strong> <small class="muted mono">(${r.matricula})</small></td>
          <td class="centro"><span class="${m.cls}">${m.txt}</span>${atrasoTag}</td>
          <td class="centro mono">${r.hora_entrada || "--"}</td>
          <td class="centro mono">${r.hora_saida_intervalo || "--"}</td>
          <td class="centro mono">${r.hora_retorno_intervalo || "--"}</td>
          <td class="centro mono">${r.hora_saida || "--"}</td>
          <td class="centro mono"><strong>${r.trabalhado_texto}</strong> / ${r.carga_texto}</td>
          <td class="centro"><span class="${clsSaldo} mono">${r.saldo_texto}</span></td>
          <td class="muted">${r.observacao || "--"}</td>
        </tr>
      `;
    })
    .join("");
}

// --- ABA 3: PREMIAÇÕES ---
function abrirModalPremiar(mat, nome, cargo) {
  premiadoAtual = { mat, nome, cargo };
  document.getElementById("prem-alvo-info").textContent = `Premiando: ${nome} (${mat} · ${cargo})`;
  document.getElementById("prem-desc").value = "";
  document.getElementById("modal-premiar").classList.add("ativo");
  document.getElementById("prem-desc").focus();
}

function fecharModalPremiar() {
  premiadoAtual = null;
  document.getElementById("modal-premiar").classList.remove("ativo");
}

async function confirmarPremiacao() {
  if (!premiadoAtual) return;
  const desc = document.getElementById("prem-desc").value.trim();
  if (!desc) return alert("Informe o motivo da premiação.");
  const resp = await fetch("/api/merito/premiar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      matricula_solicitante: usuario.matricula,
      matricula_premiado: premiadoAtual.mat,
      categoria: document.getElementById("prem-cat").value,
      descricao: desc,
      valor_bonus: parseFloat(document.getElementById("prem-bonus").value || "0"),
    }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao conceder premiação.");
  alert(data.mensagem);
  fecharModalPremiar();
  carregarRanking();
  carregarPremiacoes();
}

async function carregarPremiacoes() {
  const anoAtual = new Date().getFullYear();
  const qs = new URLSearchParams({ matricula_solicitante: usuario.matricula, ano: String(anoAtual) });
  const resp = await fetch(`/api/merito/premiacoes?${qs.toString()}`);
  if (!resp.ok) return;
  const data = await resp.json();
  const lista = data.premiacoes || [];
  const box = document.getElementById("lista-premiacoes");
  if (!lista.length) {
    box.innerHTML = `<div class="muted">Nenhuma premiação registrada em ${anoAtual} ainda.</div>`;
    return;
  }
  box.innerHTML = lista
    .map(
      (pm) => `
      <div class="premio-card">
        <div class="premio-head">
          <span class="badge-merito">${pm.categoria} · ${pm.id}</span>
          <span class="premio-bonus">${pm.valor_bonus > 0 ? moeda(pm.valor_bonus) : "Honra ao Mérito"}</span>
        </div>
        <div style="font-size:15px; font-weight:800; color:#fff;">🏆 ${pm.nome_premiado} <small class="muted">(${pm.cargo_premiado})</small></div>
        <div style="font-size:13px; color:#e2e8f0; margin:6px 0;">"${pm.descricao}"</div>
        <div class="muted" style="font-size:11px;">Concedido por <strong>${pm.nome_gerente}</strong> em ${pm.data_hora}</div>
      </div>
    `
    )
    .join("");
}

// Eventos de filtro rápido
["f-cargo", "f-dias"].forEach((id) => document.getElementById(id).addEventListener("change", carregarRanking));
["f-busca", "f-min-vendas", "f-max-faltas", "f-min-assid"].forEach((id) => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("keydown", (e) => { if (e.key === "Enter") carregarRanking(); });
});

// Inicialização
carregarStatusIA();
carregarFuncionariosSelect();
carregarRanking();
