const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.compras) {
  window.location.href = "/";
}

const PODE_EDITAR_POLITICA = ["administrador", "gerente geral", "gerente de compras"].includes(
  (usuario?.cargo || "").trim().toLowerCase()
);
if (!PODE_EDITAR_POLITICA) {
  const btnPol = document.getElementById("btn-tab-pol");
  const secPol = document.getElementById("aba-politica");
  if (btnPol) btnPol.style.display = "none";
  if (secPol) secPol.style.display = "none";
}

let produtoSelecionado = null;
let faixasAtuais = { L1: { limite: 5000 }, L2: { limite: 12500 }, L3: { limite: 500000 } };
let recomendacoesCache = [];
let posCache = {};
let poResubAtual = null;

const ESTADOS_PROD = {
  ProdutoDisponiveL: { txt: "Disponível", cls: "badge-verde" },
  ProdutoEstoqueBaixO: { txt: "Estoque Baixo", cls: "badge-amarelo" },
  ProdutoEsgotadO: { txt: "Esgotado", cls: "badge-vermelho" },
  ProdutoDescontinuadO: { txt: "Descontinuado", cls: "badge-cinza" },
};

const ESTADOS_PO = {
  PriorityPoS: { txt: "PriorityPoS", cls: "badge-roxo" },
  NewPoS: { txt: "NewPoS", cls: "badge-azul" },
  ApprovedPoS: { txt: "ApprovedPoS", cls: "badge-verde" },
  SubmittedPoS: { txt: "SubmittedPoS", cls: "badge-ciano" },
  RejectedPoS: { txt: "RejectedPoS", cls: "badge-vermelho" },
  CancelledPoS: { txt: "CancelledPoS", cls: "badge-cinza" },
  ClosedPoS: { txt: "ClosedPoS", cls: "badge-fechado" },
};

function moeda(v) {
  return "R$ " + Number(v || 0).toFixed(2).replace(".", ",");
}

function calcularNivel(valor, prioritario = false) {
  const l1 = faixasAtuais?.L1?.limite ?? 5000;
  const l2 = faixasAtuais?.L2?.limite ?? 12500;
  if (prioritario || valor > l2) return "L3";
  if (valor > l1) return "L2";
  return "L1";
}

function trocarAba(aba) {
  if (aba === "politica" && !PODE_EDITAR_POLITICA) {
    return;
  }
  const mapa = {
    recomendacoes: ["btn-tab-rec", "aba-recomendacoes"],
    ruptura: ["btn-tab-rup", "aba-ruptura"],
    pos: ["btn-tab-pos", "aba-pos"],
    minimos: ["btn-tab-min", "aba-minimos"],
    politica: ["btn-tab-pol", "aba-politica"],
  };
  Object.entries(mapa).forEach(([k, [btnId, secId]]) => {
    document.getElementById(btnId).classList.toggle("ativa", k === aba);
    document.getElementById(secId).classList.toggle("ativa", k === aba);
  });
  if (aba === "recomendacoes") carregarRecomendacoes();
  if (aba === "ruptura") carregarRupturaDemanda();
  else if (aba === "pos") carregarPOs();
  else if (aba === "minimos") carregarProdutos();
  else if (aba === "politica") carregarPolitica();
}

async function carregarFaixas() {
  const resp = await fetch("/api/compras/faixas");
  if (!resp.ok) return;
  const data = await resp.json();
  faixasAtuais = data.faixas || faixasAtuais;
  const l1 = faixasAtuais?.L1?.limite ?? 5000;
  const l2 = faixasAtuais?.L2?.limite ?? 12500;
  const l3 = faixasAtuais?.L3?.limite ?? 500000;
  document.getElementById("lbl-faixas").textContent =
    `Regras no grafo (:Cargo) · L1 ≤ ${moeda(l1)} · L2 ≤ ${moeda(l2)} · L3 ≤ ${moeda(l3)} · Logado: ${usuario.nome} (${usuario.cargo})`;
}

// =========================================================================
// ABA 1: RECOMENDAÇÕES CONSOLIDADAS POR FORNECEDOR (1 PO / FORNECEDOR)
// =========================================================================
async function carregarRecomendacoes() {
  const resp = await fetch("/api/compras/recomendacoes");
  if (!resp.ok) return;
  const data = await resp.json();
  faixasAtuais = data.faixas || faixasAtuais;
  recomendacoesCache = data.fornecedores || [];

  const cont = document.getElementById("lista-recomendacoes");
  if (!recomendacoesCache.length) {
    cont.innerHTML = `<div class="vazio-box">🎉 Nenhum produto precisando de reposição agora (todos os itens em alerta já estão cobertos por POs ativos).</div>`;
    return;
  }

  cont.innerHTML = recomendacoesCache
    .map((card, cIdx) => {
      const linhas = card.itens
        .map(
          (it, iIdx) => `
          <tr>
            <td><strong>${it.nome}</strong> <small class="muted">(${it.setor})</small></td>
            <td class="centro">${it.estoque} / ${it.estoque_minimo} <small class="po-col">(+${it.em_pedido} PO)</small></td>
            <td class="centro"><strong>${it.qtd_recomendada}</strong></td>
            <td class="centro">
              <input type="number" min="0" value="${it.qtd_recomendada}"
                     id="rec-qtd-${cIdx}-${iIdx}"
                     class="input-qtd-mini"
                     oninput="recalcularCardFornecedor(${cIdx})" />
            </td>
            <td class="centro">${moeda(it.custo_unitario)}</td>
            <td class="centro" id="rec-sub-${cIdx}-${iIdx}">${moeda(it.subtotal)}</td>
          </tr>
        `
        )
        .join("");

      const justDefault = card.tem_esgotado
        ? `PRIORITY: Reposicao urgente ${card.fornecedor_nome} (item esgotado na gondola)`
        : `Reposicao consolidada ${card.fornecedor_nome} (${card.itens.length} produto(s) abaixo do minimo)`;

      return `
        <div class="po-card" id="rec-card-${cIdx}">
          <div class="po-head">
            <div class="po-head-left">
              <span class="po-num-tag">🚚 ${card.fornecedor_nome}</span>
              <span class="badge badge-origem">${card.fornecedor_id} · Prazo ${card.prazo_entrega}d</span>
              <span class="badge badge-nivel" id="rec-nivel-${cIdx}">Alçada: ${card.nivel_necessario}</span>
              ${card.tem_esgotado ? `<span class="badge badge-roxo">Contém item esgotado</span>` : ""}
            </div>
            <div class="po-valor" id="rec-total-${cIdx}">${moeda(card.valor_estimado)}</div>
          </div>

          <div class="tabela-wrapper mini-tbl">
            <table>
              <thead>
                <tr>
                  <th>PRODUTO</th>
                  <th class="centro">EST / MÍN (PO)</th>
                  <th class="centro">RECOMENDADA</th>
                  <th class="centro">PEDIR</th>
                  <th class="centro">CUSTO UN.</th>
                  <th class="centro">SUBTOTAL</th>
                </tr>
              </thead>
              <tbody>${linhas}</tbody>
            </table>
          </div>

          <div id="rec-desvio-${cIdx}" class="alerta-desvio oculto"></div>

          <div class="form-po-rapido" style="margin-top:10px;">
            <label class="check-label">
              <input type="checkbox" id="rec-prio-${cIdx}" ${card.tem_esgotado ? "checked" : ""} onchange="recalcularCardFornecedor(${cIdx})" />
              Criar como PO Prioritário (PriorityPoS → aprovação direta L3)
            </label>
            <input type="text" id="rec-just-${cIdx}" value="${justDefault}" placeholder="Justificativa obrigatória para este PO" />
            <div>
              <button class="btn-verde" onclick="criarPOConsolidado(${cIdx})">📝 Criar PO Consolidado para ${card.fornecedor_nome}</button>
            </div>
          </div>
        </div>
      `;
    })
    .join("");
}

function recalcularCardFornecedor(cIdx) {
  const card = recomendacoesCache[cIdx];
  const prio = document.getElementById(`rec-prio-${cIdx}`).checked;
  let total = 0;
  const desvios = [];

  card.itens.forEach((it, iIdx) => {
    const q = Math.max(0, parseInt(document.getElementById(`rec-qtd-${cIdx}-${iIdx}`).value || "0"));
    const sub = q * Number(it.custo_unitario);
    total += sub;
    document.getElementById(`rec-sub-${cIdx}-${iIdx}`).textContent = moeda(sub);
    if (q > 0 && it.qtd_recomendada > 0 && (q > it.qtd_recomendada * 3 || q < it.qtd_recomendada / 3)) {
      desvios.push(`${it.nome}: ${q} vs recomendado ${it.qtd_recomendada}`);
    }
  });

  document.getElementById(`rec-total-${cIdx}`).textContent = moeda(total);
  document.getElementById(`rec-nivel-${cIdx}`).textContent = `Alçada: ${calcularNivel(total, prio)}`;
  const boxDesv = document.getElementById(`rec-desvio-${cIdx}`);
  if (desvios.length) {
    boxDesv.textContent = `⚠️ Alerta de desvio (>3× ou <1/3 da recomendação): ${desvios.join(" | ")}`;
    boxDesv.classList.remove("oculto");
  } else {
    boxDesv.classList.add("oculto");
  }
}

async function criarPOConsolidado(cIdx) {
  const card = recomendacoesCache[cIdx];
  const prio = document.getElementById(`rec-prio-${cIdx}`).checked;
  const justificativa = document.getElementById(`rec-just-${cIdx}`).value.trim();
  if (!justificativa) return alert("Informe a justificativa do PO.");

  const itens = [];
  card.itens.forEach((it, iIdx) => {
    const q = parseInt(document.getElementById(`rec-qtd-${cIdx}-${iIdx}`).value || "0");
    if (q > 0) {
      itens.push({
        codigo_barras: it.codigo_barras,
        quantidade: q,
        recomendada: it.qtd_recomendada,
        custo_unitario: it.custo_unitario,
      });
    }
  });
  if (!itens.length) return alert("Informe quantidade maior que zero em pelo menos um item.");

  const resp = await fetch("/api/compras/pos", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      fornecedor_id: card.fornecedor_id,
      matricula_criador: usuario.matricula,
      justificativa,
      prioritario: prio,
      itens,
    }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao criar PO.");
  alert(data.mensagem);
  trocarAba("pos");
}

// =========================================================================
// ABA 2: CICLO COMPLETO DE POs (CASCATA L1->L2->L3, RESUBMISSÃO, RECEB., FIN.)
// =========================================================================
async function carregarPOs() {
  const estado = document.getElementById("filtro-estado-po").value;
  const busca = document.getElementById("input-busca-po").value.trim();
  const qs = new URLSearchParams({ estado, busca });
  const resp = await fetch(`/api/compras/pos?${qs.toString()}`);
  const data = await resp.json();
  faixasAtuais = data.faixas || faixasAtuais;
  const pos = data.pos || [];
  posCache = {};

  const cont = document.getElementById("lista-pos");
  if (!pos.length) {
    cont.innerHTML = `<div class="vazio-box">Nenhum Pedido de Compra encontrado para este filtro.</div>`;
    return;
  }

  cont.innerHTML = pos
    .map((po) => {
      posCache[po.po_number] = po;
      const meta = ESTADOS_PO[po.estado_grafo] || { txt: po.estado_grafo, cls: "badge-cinza" };
      const itensHtml = (po.itens || [])
        .map(
          (it) =>
            `<li><strong>${it.nome}</strong> · Qtd: ${it.quantidade} (Rec: ${it.recomendada}) · Custo: ${moeda(it.custo_unitario)} · Sub: ${moeda(it.subtotal)}</li>`
        )
        .join("");

      // Trilha visual de aprovacoes e etapas
      const trilha = [];
      if (po.l1_aprovador) trilha.push(`✅ L1: ${po.l1_aprovador}`);
      if (po.l2_aprovador) trilha.push(`✅ L2: ${po.l2_aprovador}`);
      if (po.l3_aprovador) trilha.push(`✅ L3: ${po.l3_aprovador}`);
      if (!trilha.length && po.legado_aprovador) trilha.push(`✅ ${po.legado_nivel || "Aprovado"}: ${po.legado_aprovador}`);
      if (po.comprador_nome) trilha.push(`🚚 Submetido por: ${po.comprador_nome}`);
      if (po.recebimento_nome) trilha.push(`📥 Recebido por: ${po.recebimento_nome}`);
      if (po.financeiro_nome) trilha.push(`💰 Pago por: ${po.financeiro_nome}`);

      let botoes = "";
      if (po.estado_grafo === "NewPoS" || po.estado_grafo === "PriorityPoS") {
        botoes = `
          <button class="btn-verde btn-sm" onclick="decidirPO('${po.po_number}', 'aprovar')">✅ Aprovar Etapa (${po.proximo_nivel})</button>
          <button class="btn-vermelho btn-sm" onclick="decidirPO('${po.po_number}', 'rejeitar')">❌ Rejeitar</button>
          <button class="btn-cinza btn-sm" onclick="decidirPO('${po.po_number}', 'cancelar')">⛔ Cancelar</button>
        `;
      } else if (po.estado_grafo === "ApprovedPoS") {
        botoes = `<button class="btn-azul btn-sm" onclick="decidirPO('${po.po_number}', 'submeter')">🚚 Submeter ao Fornecedor (Ger. Compras)</button>`;
      } else if (po.estado_grafo === "SubmittedPoS" && !po.entregue_estoque) {
        botoes = `<button class="btn-azul btn-sm" onclick="abrirModalReceb('${po.po_number}')">📥 Registrar Recebimento Físico &amp; Lotes (Estoque/Conferente)</button>`;
      } else if (po.estado_grafo === "SubmittedPoS" && po.entregue_estoque) {
        botoes = `<button class="btn-verde btn-sm" onclick="decidirPO('${po.po_number}', 'pagar')">💰 Registrar Pagamento &amp; Fechar PO (Financeiro)</button>`;
      } else if (po.estado_grafo === "RejectedPoS") {
        if (!po.resubmetido_em) {
          botoes = `
            <button class="btn-azul btn-sm" onclick="abrirModalResub('${po.po_number}')">🔁 Resubmeter PO (HAS_PREVIOUS_PO)</button>
            <button class="btn-cinza btn-sm" onclick="decidirPO('${po.po_number}', 'cancelar')">⛔ Cancelar (CancelledPoS)</button>
          `;
        }
      }

      const rejInfo = po.rejeicao
        ? `<div class="alerta-desvio">❌ Rejeitado por <strong>${po.rejeicao.nome}</strong> (${po.rejeicao.tipo}): "${po.rejeicao.motivo}"</div>`
        : "";
      const linhagem = po.po_anterior
        ? `<span class="badge badge-roxo">↩ Resubmissão de ${po.po_anterior}</span>`
        : po.resubmetido_em
        ? `<span class="badge badge-azul">↪ Resubmetido em ${po.resubmetido_em}</span>`
        : "";
      const desvHtml = (po.alertas_desvio || []).length
        ? `<div class="alerta-desvio">⚠️ Desvio >3× ou <1/3 da recomendação: ${po.alertas_desvio.join(" | ")}</div>`
        : "";

      return `
        <div class="po-card">
          <div class="po-head">
            <div class="po-head-left">
              <span class="po-num-tag">${po.po_number}</span>
              <span class="badge ${meta.cls}">${meta.txt}</span>
              <span class="badge badge-nivel">Alçada total: ${po.nivel_necessario}</span>
              <span class="badge badge-origem">${po.proxima_etapa}</span>
              ${linhagem}
            </div>
            <div class="po-valor">${moeda(po.valor_total)}</div>
          </div>
          <div class="po-meta">
            Fornecedor: <strong>${po.fornecedor_nome}</strong> · Transportadora: ${po.transportadora} · Criado por: ${po.criado_por} em ${po.data_criacao} (origem: ${po.origem})
          </div>
          <div class="po-just">Justificativa: "${po.justificativa}"</div>
          ${trilha.length ? `<div class="po-trilha">${trilha.join(" &nbsp;→&nbsp; ")}</div>` : ""}
          ${rejInfo}
          ${desvHtml}
          <ul class="po-itens">${itensHtml}</ul>
          ${botoes ? `<div class="po-acoes">${botoes}</div>` : ""}
        </div>
      `;
    })
    .join("");
}

async function decidirPO(poNumber, acao) {
  let motivo = "";
  if (acao === "rejeitar" || acao === "cancelar") {
    motivo = prompt(`Informe o motivo para ${acao} ${poNumber}:`);
    if (motivo === null) return;
  }
  const resp = await fetch(`/api/compras/pos/${encodeURIComponent(poNumber)}/decidir`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ acao, matricula_usuario: usuario.matricula, motivo }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Ação recusada pela governança do grafo.");
  alert(data.mensagem);
  carregarPOs();
}

function abrirModalResub(poNumber) {
  const po = posCache[poNumber];
  if (!po) return;
  poResubAtual = po;
  document.getElementById("resub-po-num").textContent = po.po_number;
  document.getElementById("resub-motivo-ant").textContent = po.rejeicao
    ? `Motivo da rejeição anterior (${po.rejeicao.nome}): "${po.rejeicao.motivo}"`
    : "Ajuste as quantidades e informe a justificativa para resubmissão.";

  document.getElementById("resub-itens-box").innerHTML = (po.itens || [])
    .map(
      (it, idx) => `
      <div class="resub-item-row">
        <span><strong>${it.nome}</strong> <small class="muted">(Rec: ${it.recomendada} · Custo: ${moeda(it.custo_unitario)})</small></span>
        <input type="number" min="1" value="${it.recomendada}" id="resub-qtd-${idx}" class="input-qtd-mini" />
      </div>
    `
    )
    .join("");
  document.getElementById("resub-just").value = `Ajustado conforme parecer da rejeicao de ${po.po_number}`;
  document.getElementById("modal-resub").classList.add("ativo");
}

function fecharModalResub() {
  poResubAtual = null;
  document.getElementById("modal-resub").classList.remove("ativo");
}

async function confirmarResubmissao() {
  if (!poResubAtual) return;
  const just = document.getElementById("resub-just").value.trim();
  if (!just) return alert("Informe a justificativa da resubmissão.");
  const itens = (poResubAtual.itens || []).map((it, idx) => ({
    codigo_barras: it.codigo_barras,
    quantidade: parseInt(document.getElementById(`resub-qtd-${idx}`).value || "1"),
    recomendada: it.recomendada,
    custo_unitario: it.custo_unitario,
  }));

  const resp = await fetch(`/api/compras/pos/${encodeURIComponent(poResubAtual.po_number)}/resubmeter`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ matricula_criador: usuario.matricula, justificativa: just, itens }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao resubmeter PO.");
  alert(data.mensagem);
  fecharModalResub();
  carregarPOs();
}

let poRecebAtual = null;

function _dataHojeBR(diasExtras = 0) {
  const d = new Date();
  d.setDate(d.getDate() + diasExtras);
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  return `${dd}/${mm}/${d.getFullYear()}`;
}

function abrirModalReceb(poNumber) {
  const po = posCache[poNumber];
  if (!po) return;
  poRecebAtual = po;
  document.getElementById("receb-po-num").textContent = po.po_number;
  const hoje = _dataHojeBR(0);
  const valDefault = _dataHojeBR(180);
  const pref = `L${new Date().toISOString().slice(2, 7).replace("-", "")}-${po.po_number}`;

  document.getElementById("receb-itens-box").innerHTML = (po.itens || [])
    .map(
      (it, idx) => `
      <div class="receb-item-card">
        <div class="receb-item-head">
          <strong>${it.nome}</strong>
          <span class="muted">EAN: ${it.codigo_barras} · Qtd: <strong>${it.quantidade}</strong> · Compra: <strong>${moeda(it.custo_unitario)}</strong></span>
        </div>
        <div class="receb-grid" style="grid-template-columns: 1.2fr 1fr 1fr 0.9fr;">
          <div>
            <label>Nº do Lote</label>
            <input type="text" id="receb-lote-${idx}" value="${pref}-${idx + 1}" />
          </div>
          <div>
            <label>Fabricação (DD/MM/AAAA)</label>
            <input type="text" id="receb-fab-${idx}" value="${hoje}" />
          </div>
          <div>
            <label>Validade (DD/MM/AAAA)</label>
            <input type="text" id="receb-val-${idx}" value="${valDefault}" />
          </div>
          <div>
            <label>Preço Venda Lote (R$)</label>
            <input type="text" id="receb-pv-${idx}" placeholder="Padrão prod." />
          </div>
        </div>
      </div>
    `
    )
    .join("");
  document.getElementById("modal-receb").classList.add("ativo");
}

function fecharModalReceb() {
  poRecebAtual = null;
  document.getElementById("modal-receb").classList.remove("ativo");
}

async function confirmarRecebimento() {
  if (!poRecebAtual) return;
  const lotes = (poRecebAtual.itens || []).map((it, idx) => {
    const pvTxt = document.getElementById(`receb-pv-${idx}`).value.trim().replace(",", ".");
    const pvNum = pvTxt ? parseFloat(pvTxt) : null;
    return {
      codigo_barras: it.codigo_barras,
      numero_lote: document.getElementById(`receb-lote-${idx}`).value.trim(),
      data_fabricacao: document.getElementById(`receb-fab-${idx}`).value.trim(),
      data_validade: document.getElementById(`receb-val-${idx}`).value.trim(),
      preco_venda: pvNum !== null && !isNaN(pvNum) ? pvNum : null,
    };
  });

  const resp = await fetch(`/api/compras/pos/${encodeURIComponent(poRecebAtual.po_number)}/decidir`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      acao: "receber",
      matricula_usuario: usuario.matricula,
      motivo: "Conferência física com lotes e validades reais",
      lotes,
    }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao registrar recebimento físico.");
  alert(data.mensagem);
  fecharModalReceb();
  carregarPOs();
}

// =========================================================================
// ABA 3: ESTOQUE MÍNIMO (:NivelReposicao)
// =========================================================================
async function carregarProdutos() {
  const termo = document.getElementById("input-busca").value.trim();
  const estado = document.getElementById("filtro-estado-prod").value;
  const qs = new URLSearchParams({ busca: termo, estado });
  const resp = await fetch(`/api/compras/produtos?${qs.toString()}`);
  const data = await resp.json();
  const tbody = document.getElementById("tbody-compras");
  tbody.innerHTML = "";
  const produtos = data.produtos || [];

  if (!produtos.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="centro muted">Nenhum produto encontrado.</td></tr>`;
    return;
  }

  produtos.forEach((p) => {
    const tr = document.createElement("tr");
    if (p.estado_grafo === "ProdutoEstoqueBaixO" || p.estado_grafo === "ProdutoEsgotadO") tr.classList.add("alerta");
    if (produtoSelecionado && produtoSelecionado.codigo === p.codigo) tr.classList.add("selecionada");
    const meta = ESTADOS_PROD[p.estado_grafo] || { txt: p.estado_grafo, cls: "badge-cinza" };
    tr.innerHTML = `
      <td class="centro mono">${p.codigo}</td>
      <td><strong>${p.nome}</strong> <small class="muted">(${p.setor})</small></td>
      <td>${p.fornecedor_nome || '<span class="muted">--</span>'}</td>
      <td class="centro"><strong>${p.estoque}</strong></td>
      <td class="centro po-col">${p.em_pedido}</td>
      <td class="centro">${p.estoque_minimo}</td>
      <td class="centro">${p.qtd_sugerida > 0 ? `<strong class="sug-col">+${p.qtd_sugerida}</strong>` : "--"}</td>
      <td class="centro"><span class="badge ${meta.cls}">${meta.txt}</span></td>
    `;
    tr.onclick = () => {
      produtoSelecionado = p;
      document.querySelectorAll("#tbody-compras tr").forEach((x) => x.classList.remove("selecionada"));
      tr.classList.add("selecionada");
      document.getElementById("lbl-selecionado").innerHTML = `<strong>${p.nome}</strong> · EAN ${p.codigo}`;
      document.getElementById("input-novo-minimo").value = p.estoque_minimo;
      document.getElementById("btn-atualizar").disabled = false;
    };
    tbody.appendChild(tr);
  });
}

async function atualizarEstoqueMinimo() {
  if (!produtoSelecionado) return;
  const valor = parseInt(document.getElementById("input-novo-minimo").value);
  if (isNaN(valor) || valor < 0) return alert("Digite um valor válido.");
  const resp = await fetch(`/api/compras/estoque-minimo/${encodeURIComponent(produtoSelecionado.codigo)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ novo_minimo: valor }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Erro ao atualizar mínimo.");
  alert(data.mensagem);
  carregarProdutos();
}

// =========================================================================
// ABA 4: POLÍTICA DE FAIXAS (:PolicyChange)
// =========================================================================
async function carregarPolitica() {
  const resp = await fetch("/api/compras/faixas");
  if (!resp.ok) return;
  const data = await resp.json();
  faixasAtuais = data.faixas || faixasAtuais;

  document.getElementById("pol-l1").value = faixasAtuais?.L1?.limite ?? 5000;
  document.getElementById("pol-l2").value = faixasAtuais?.L2?.limite ?? 12500;
  document.getElementById("pol-l3").value = faixasAtuais?.L3?.limite ?? 500000;

  const hist = data.historico || [];
  const box = document.getElementById("lista-politicas");
  if (!hist.length) {
    box.innerHTML = `<div class="muted" style="font-size:13px;">Nenhuma alteração de política registrada ainda.</div>`;
    return;
  }
  box.innerHTML = hist
    .map(
      (h) => `
      <div class="pol-hist-item">
        <strong>${h.id}</strong> · ${h.data} · por <strong>${h.solicitante}</strong><br>
        L1: ${moeda(h.l1_antes)} → <strong>${moeda(h.l1_depois)}</strong> ·
        L2: ${moeda(h.l2_antes)} → <strong>${moeda(h.l2_depois)}</strong> ·
        L3: ${moeda(h.l3_antes)} → <strong>${moeda(h.l3_depois)}</strong><br>
        <small class="muted">Justificativa: "${h.justificativa}"</small>
      </div>
    `
    )
    .join("");
}

async function ensaiarWhatIfFaixas() {
  const l1 = parseFloat(document.getElementById("pol-l1").value);
  const l2 = parseFloat(document.getElementById("pol-l2").value);
  const l3 = parseFloat(document.getElementById("pol-l3").value);
  const box = document.getElementById("whatif-box");
  box.style.display = "block";
  box.innerHTML = `<span class="muted">Simulando What-If em cópia somente leitura...</span>`;

  const resp = await fetch("/api/compras/faixas/what-if", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ l1, l2, l3, dias_historico: 90 }),
  });
  const d = await resp.json();
  if (!resp.ok) {
    box.innerHTML = `<strong style="color:#ec7063;">⚠️ ${d.detail || "Parâmetros inválidos para simulação."}</strong>`;
    return;
  }

  const da = d.distribuicao_atual || {};
  const dp = d.distribuicao_proposta || {};
  const imp = d.pos_impactados || [];
  const avisosHtml = (d.avisos || []).map((a) => `<li style="color:#fad7a0;">${a}</li>`).join("");
  const premHtml = (d.premissas || []).map((p) => `<li class="muted">${p}</li>`).join("");
  const impRows = imp.length
    ? `<div style="margin-top:10px; overflow-x:auto;"><table style="width:100%; font-size:12px;"><thead><tr><th>PO</th><th>Fornecedor</th><th>Estado</th><th>Valor</th><th>Alçada Atual → Proposta</th></tr></thead><tbody>${imp
        .map(
          (x) =>
            `<tr><td class="mono"><strong>${x.po_number}</strong></td><td>${x.fornecedor}</td><td>${x.estado_grafo}</td><td>${moeda(x.valor_total)}</td><td><strong>${x.alcada_atual}</strong> → <strong style="color:#5dade2;">${x.alcada_proposta}</strong></td></tr>`
        )
        .join("")}</tbody></table></div>`
    : "";

  box.innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
      <strong style="color:#85c1e9;">🔮 Resultado do Ensaio What-If (Read-Only · 0 gravações no grafo)</strong>
      <span class="badge badge-azul">${d.total_pos_analisados} POs analisados · ${d.total_pos_impactados} mudariam de faixa</span>
    </div>
    <div style="margin-top:10px; display:grid; grid-template-columns:1fr 1fr; gap:10px; font-size:13px;">
      <div style="background:#1c202c; padding:10px; border-radius:8px;">
        <strong>Distribuição Atual:</strong><br>
        L1: <strong>${da.L1 || 0}</strong> · L2: <strong>${da.L2 || 0}</strong> · L3: <strong>${da.L3 || 0}</strong> · Acima L3: <strong>${da.ACIMA_L3 || 0}</strong>
      </div>
      <div style="background:#1c202c; padding:10px; border-radius:8px;">
        <strong>Distribuição Proposta:</strong><br>
        L1: <strong>${dp.L1 || 0}</strong> · L2: <strong>${dp.L2 || 0}</strong> · L3: <strong>${dp.L3 || 0}</strong> · Acima L3: <strong style="color:${dp.ACIMA_L3 ? "#ec7063" : "#2ecc71"};">${dp.ACIMA_L3 || 0}</strong>
      </div>
    </div>
    ${impRows}
    <ul style="margin:10px 0 0 18px; font-size:12px;">${avisosHtml}${premHtml}</ul>
  `;
}

async function salvarPoliticaFaixas() {
  const l1 = parseFloat(document.getElementById("pol-l1").value);
  const l2 = parseFloat(document.getElementById("pol-l2").value);
  const l3 = parseFloat(document.getElementById("pol-l3").value);
  const justificativa = document.getElementById("pol-just").value.trim();
  if (!justificativa) return alert("Informe a justificativa da alteração.");
  if (!confirm(`Confirmar alteração governada das faixas para L1=${moeda(l1)}, L2=${moeda(l2)}, L3=${moeda(l3)}?\nUm nó imutável (:PolicyChange) será gravado no grafo.`)) {
    return;
  }

  const resp = await fetch("/api/compras/faixas", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ matricula_usuario: usuario.matricula, l1, l2, l3, justificativa }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Alteração recusada.");
  alert(data.mensagem);
  document.getElementById("pol-just").value = "";
  document.getElementById("whatif-box").style.display = "none";
  await carregarFaixas();
  carregarPolitica();
}

let rupturaGruposCache = [];

async function carregarRupturaDemanda() {
  const dias = document.getElementById("rup-janela").value || "30";
  const extra = document.getElementById("rup-extra").value || "7";
  const resp = await fetch(`/api/compras/ruptura-demanda?dias=${encodeURIComponent(dias)}&cobertura_extra=${encodeURIComponent(extra)}`);
  if (!resp.ok) return;
  const d = await resp.json();
  const r = d.resumo || {};
  rupturaGruposCache = d.grupos_fornecedor || [];

  document.getElementById("rup-resumo-cards").innerHTML = `
    <div class="card-acao" style="margin:0; border-left:4px solid #e74c3c;">
      <small class="muted">🚨 CRÍTICOS (ZERAM ANTES DA ENTREGA)</small>
      <div style="font-size:24px; font-weight:bold; color:#ec7063; margin-top:4px;">${r.CRITICO ?? 0}</div>
    </div>
    <div class="card-acao" style="margin:0; border-left:4px solid #f39c12;">
      <small class="muted">⚠️ EM ALERTA (COBERTURA CURTA)</small>
      <div style="font-size:24px; font-weight:bold; color:#f5b041; margin-top:4px;">${r.ALERTA ?? 0}</div>
    </div>
    <div class="card-acao" style="margin:0; border-left:4px solid #27ae60;">
      <small class="muted">✅ COBERTURA SEGURA</small>
      <div style="font-size:24px; font-weight:bold; color:#2ecc71; margin-top:4px;">${r.SEGURO ?? 0}</div>
    </div>
  `;

  const grpBox = document.getElementById("rup-grupos-box");
  if (!rupturaGruposCache.length) {
    grpBox.innerHTML = `<div class="card-acao muted">✅ Nenhum fornecedor com risco de ruptura na janela atual.</div>`;
  } else {
    grpBox.innerHTML = rupturaGruposCache
      .map(
        (g, idx) => `
      <div class="po-card" style="border-left:4px solid ${g.tem_critico ? "#e74c3c" : "#f39c12"};">
        <div class="po-head">
          <div>
            <strong>${g.fornecedor_nome}</strong>
            <span class="muted"> · Prazo entrega: ${g.prazo_entrega_dias} dia(s) · ${g.itens.length} item(ns) em risco</span>
          </div>
          <div style="display:flex; align-items:center; gap:10px;">
            <span class="badge ${g.tem_critico ? "badge-vermelho" : "badge-amarelo"}">${g.tem_critico ? "🚨 CRÍTICO" : "⚠️ ALERTA"}</span>
            <strong>${moeda(g.total_estimado)}</strong>
            <button class="${g.tem_critico ? "btn-vermelho" : "btn-azul"}" style="padding:7px 12px; font-size:12px;" onclick="criarPoRuptura(${idx}, ${g.tem_critico})">
              ${g.tem_critico ? "⚡ Gerar PriorityPoS (Demanda Real)" : "📦 Gerar PO (Demanda Real)"}
            </button>
          </div>
        </div>
        <div class="muted" style="font-size:12px; margin-top:6px;">
          Itens: ${g.itens.map((x) => `${x.nome} (est: ${x.estoque}, +${x.qtd_sugerida_demanda} un.)`).join(" · ")}
        </div>
      </div>
    `
      )
      .join("");
  }

  const tbody = document.getElementById("tbody-ruptura");
  const prods = d.produtos || [];
  tbody.innerHTML = prods
    .map((p) => {
      const badgeCls = p.risco === "CRITICO" ? "badge-vermelho" : p.risco === "ALERTA" ? "badge-amarelo" : "badge-verde";
      const cobTxt = p.dias_cobertura === null ? "∞" : `${p.dias_cobertura} d`;
      return `
        <tr class="${p.risco === "CRITICO" ? "alerta" : ""}">
          <td><strong>${p.nome}</strong> <small class="muted">(${p.setor})</small></td>
          <td>${p.fornecedor_nome} <small class="muted">(${p.prazo_entrega_dias}d)</small></td>
          <td class="centro"><strong>${p.estoque}</strong> <small class="muted">/ PO: ${p.em_pedido}</small></td>
          <td class="centro">${p.vendas_periodo} un. <small class="muted">(${p.media_diaria}/dia)</small></td>
          <td class="centro"><strong>${cobTxt}</strong></td>
          <td class="centro">${p.qtd_sugerida_demanda > 0 ? `<strong class="sug-col">+${p.qtd_sugerida_demanda}</strong>` : "--"}</td>
          <td class="centro"><span class="badge ${badgeCls}">${p.risco}</span></td>
        </tr>
      `;
    })
    .join("");
}

async function criarPoRuptura(idxGrupo, prioritario) {
  const g = rupturaGruposCache[idxGrupo];
  if (!g || !g.itens.length) return;
  const resumoCrit = g.itens
    .slice(0, 3)
    .map((x) => `${x.nome} (est:${x.estoque}, ${x.media_diaria}/dia)`)
    .join("; ");
  const justPadrao = prioritario
    ? `PRIORITY: Risco de ruptura antes da entrega (${g.prazo_entrega_dias}d) — ${resumoCrit}`
    : `Reposicao orientada por demanda real PDV (${g.prazo_entrega_dias}d) — ${resumoCrit}`;
  if (!confirm(`Criar ${prioritario ? "PriorityPoS (direto L3)" : "Pedido de Compra"} para ${g.fornecedor_nome} (${g.itens.length} itens · ${moeda(g.total_estimado)})?`)) {
    return;
  }
  const resp = await fetch("/api/compras/pos", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      fornecedor_id: g.fornecedor_id,
      matricula_usuario: usuario.matricula,
      justificativa: justPadrao,
      prioritario: Boolean(prioritario),
      itens: g.itens.map((x) => ({
        codigo_barras: x.codigo,
        quantidade: x.qtd_sugerida_demanda,
        quantidade_recomendada: x.qtd_sugerida_demanda,
        custo_unitario: x.custo_unitario,
      })),
    }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao criar PO por demanda.");
  alert(data.mensagem || "Pedido de compra criado com sucesso!");
  carregarRupturaDemanda();
}

document.getElementById("input-busca").addEventListener("input", carregarProdutos);
document.getElementById("filtro-estado-prod").addEventListener("change", carregarProdutos);
document.getElementById("input-busca-po").addEventListener("input", carregarPOs);
document.getElementById("filtro-estado-po").addEventListener("change", carregarPOs);

carregarFaixas().then(carregarRecomendacoes);
