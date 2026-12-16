const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.vendas) {
  window.location.href = "/";
}

let vendaSelecionada = null;
let abaAtual = "vendas";
let anosCarregados = false;

function formatarMoeda(v) {
  return "R$ " + Number(v || 0).toFixed(2).replace(".", ",");
}

function dataIsoLocal(d = new Date()) {
  const ano = d.getFullYear();
  const mes = String(d.getMonth() + 1).padStart(2, "0");
  const dia = String(d.getDate()).padStart(2, "0");
  return `${ano}-${mes}-${dia}`;
}

function inicializarControlesData() {
  const hoje = new Date();
  const isoHoje = dataIsoLocal(hoje);
  const trintaDias = new Date(hoje.getTime() - 29 * 86400000);
  document.getElementById("filtro-dia").value = isoHoje;
  document.getElementById("filtro-mes").value = String(hoje.getMonth() + 1);
  document.getElementById("filtro-data-inicio").value = dataIsoLocal(trintaDias);
  document.getElementById("filtro-data-fim").value = isoHoje;

  const cargo = (usuario?.cargo || "").toLowerCase();
  const podeExecutarRetencao =
    cargo.includes("administrador") || cargo.includes("gerente geral") || cargo.includes("gerente de loja");
  document.getElementById("ret-acoes-gerente").style.display = podeExecutarRetencao ? "flex" : "none";
}

function montarParametrosPeriodo() {
  const modo = document.getElementById("filtro-modo-periodo").value;
  const params = { modo };
  if (modo === "dia") {
    params.data_dia = document.getElementById("filtro-dia").value;
  } else if (modo === "mes") {
    params.mes = document.getElementById("filtro-mes").value;
    params.ano = document.getElementById("filtro-ano-mes").value;
  } else if (modo === "ano") {
    params.ano = document.getElementById("filtro-ano").value;
  } else if (modo === "periodo") {
    params.data_inicio = document.getElementById("filtro-data-inicio").value;
    params.data_fim = document.getElementById("filtro-data-fim").value;
  }
  return params;
}

function atualizarVisibilidadePeriodo() {
  const modo = document.getElementById("filtro-modo-periodo").value;
  document.getElementById("ctrl-dia").style.display = modo === "dia" ? "inline-flex" : "none";
  document.getElementById("ctrl-mes").style.display = modo === "mes" ? "inline-flex" : "none";
  document.getElementById("ctrl-ano").style.display = modo === "ano" ? "inline-flex" : "none";
  document.getElementById("ctrl-intervalo").style.display = modo === "periodo" ? "inline-flex" : "none";
}

function aoMudarModoPeriodo() {
  atualizarVisibilidadePeriodo();
  atualizarAuditoriaCompleta();
}

function aplicarAtalho(atalho) {
  const hoje = new Date();
  const selModo = document.getElementById("filtro-modo-periodo");
  if (atalho === "hoje") {
    selModo.value = "dia";
    document.getElementById("filtro-dia").value = dataIsoLocal(hoje);
  } else if (atalho === "ontem") {
    const ontem = new Date(hoje.getTime() - 86400000);
    selModo.value = "dia";
    document.getElementById("filtro-dia").value = dataIsoLocal(ontem);
  } else if (atalho === "mes_atual") {
    selModo.value = "mes";
    document.getElementById("filtro-mes").value = String(hoje.getMonth() + 1);
    const selAnoMes = document.getElementById("filtro-ano-mes");
    if (selAnoMes.options.length) selAnoMes.value = String(hoje.getFullYear());
  } else if (atalho === "ultimos_30d") {
    const d30 = new Date(hoje.getTime() - 29 * 86400000);
    selModo.value = "periodo";
    document.getElementById("filtro-data-inicio").value = dataIsoLocal(d30);
    document.getElementById("filtro-data-fim").value = dataIsoLocal(hoje);
  } else {
    selModo.value = "ultimos_12m";
  }
  atualizarVisibilidadePeriodo();
  atualizarAuditoriaCompleta();
}

function trocarAba(aba) {
  abaAtual = aba;
  document.getElementById("btn-tab-vendas").classList.toggle("ativa", aba === "vendas");
  document.getElementById("btn-tab-cancs").classList.toggle("ativa", aba === "cancelamentos");
  document.getElementById("btn-tab-retencao").classList.toggle("ativa", aba === "retencao");
  document.getElementById("aba-vendas").classList.toggle("ativa", aba === "vendas");
  document.getElementById("aba-cancelamentos").classList.toggle("ativa", aba === "cancelamentos");
  document.getElementById("aba-retencao").classList.toggle("ativa", aba === "retencao");

  if (aba === "cancelamentos") carregarAuditoriaCancelamentos();
  else if (aba === "retencao") carregarPainelRetencao();
  else carregarVendas();
}

async function atualizarAuditoriaCompleta() {
  await carregarOpcoesEKpis();
  if (abaAtual === "cancelamentos") await carregarAuditoriaCancelamentos();
  else if (abaAtual === "retencao") await carregarPainelRetencao();
  else await carregarVendas();
}

document.getElementById("input-senha-gerente").addEventListener("keydown", (e) => {
  if (e.key === "Enter") validarAcessoVendas();
});

async function validarAcessoVendas() {
  const senha = document.getElementById("input-senha-gerente").value.trim();
  const erroEl = document.getElementById("erro-auth");
  erroEl.textContent = "";
  if (!senha) {
    erroEl.textContent = "Informe a senha de Gerente ou Administrador.";
    return;
  }

  const resp = await fetch("/api/pdv/validar-gerente", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ senha }),
  });

  if (!resp.ok) {
    erroEl.textContent = "Credencial inválida ou sem permissão.";
    document.getElementById("input-senha-gerente").value = "";
    document.getElementById("input-senha-gerente").focus();
    return;
  }

  document.getElementById("modal-auth").classList.remove("ativo");
  document.getElementById("conteudo-vendas").style.display = "block";
  inicializarControlesData();
  await atualizarAuditoriaCompleta();
}

async function carregarOpcoesEKpis() {
  const qs = new URLSearchParams(montarParametrosPeriodo());
  const resp = await fetch(`/api/vendas/opcoes?${qs.toString()}`);
  if (!resp.ok) return;
  const data = await resp.json();

  const k = data.kpis || {};
  document.getElementById("kpi-concluidas").textContent = k.concluidas ?? 0;
  document.getElementById("kpi-faturamento").textContent = formatarMoeda(k.faturamento ?? 0);
  document.getElementById("kpi-ticket").textContent = formatarMoeda(k.ticket_medio ?? 0);
  document.getElementById("kpi-canceladas").textContent = k.canceladas ?? 0;
  document.getElementById("kpi-canc-item").textContent = k.cancelamentos_item ?? 0;

  document.getElementById("badge-periodo-ativo").textContent = `📌 ${data.periodo_descricao || "Últimos 12 meses"}`;
  const ret = data.retencao || {};
  const venc = ret.vencidos_12m || 0;
  document.getElementById("badge-retencao-info").textContent =
    venc > 0
      ? `⏳ Retenção ${ret.meses || 12}m · ${venc} vencido(s)`
      : `⏳ Retenção ${ret.meses || 12}m (corte ${ret.data_corte || "--"})`;

  if (!anosCarregados) {
    const anos = data.anos_disponiveis || [new Date().getFullYear()];
    const selAno = document.getElementById("filtro-ano");
    const selAnoMes = document.getElementById("filtro-ano-mes");
    selAno.innerHTML = anos.map((a) => `<option value="${a}">${a}</option>`).join("");
    selAnoMes.innerHTML = anos.map((a) => `<option value="${a}">${a}</option>`).join("");
    anosCarregados = true;
  }

  const selCx = document.getElementById("filtro-caixa");
  const cxAtual = selCx.value;
  selCx.innerHTML = `<option value="Todos">Caixa: Todos</option>`;
  (data.caixas || []).forEach((c) => (selCx.innerHTML += `<option value="${c}">${c}</option>`));
  selCx.value = cxAtual || "Todos";

  const selPg = document.getElementById("filtro-pagamento");
  const pgAtual = selPg.value;
  selPg.innerHTML = `<option value="Todos">Pagamento: Todos</option>`;
  (data.formas_pagamento || []).forEach((f) => (selPg.innerHTML += `<option value="${f}">${f}</option>`));
  selPg.value = pgAtual || "Todos";
}

async function carregarVendas() {
  const busca = document.getElementById("input-busca").value.trim();
  const caixa = document.getElementById("filtro-caixa").value;
  const pagamento = document.getElementById("filtro-pagamento").value;
  const estado = document.getElementById("filtro-estado-venda").value;

  const qs = new URLSearchParams({
    busca,
    caixa,
    pagamento,
    estado,
    ...montarParametrosPeriodo(),
  });
  const resp = await fetch(`/api/vendas/historico?${qs.toString()}`);
  const data = await resp.json();
  const tbody = document.getElementById("tbody-vendas");
  const vendas = data.vendas || [];

  if (!vendas.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="centro muted">Nenhuma venda encontrada no período selecionado.</td></tr>`;
    return;
  }

  tbody.innerHTML = "";
  vendas.forEach((v) => {
    const conc = v.estado_grafo === "VendaConcluidA";
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="centro mono"><strong>${v.cupom}</strong></td>
      <td class="centro">${v.data}</td>
      <td>${v.operador}</td>
      <td>${v.cliente || "Consumidor Final"}</td>
      <td class="centro">${v.caixa}</td>
      <td class="centro">${v.pagamento}</td>
      <td class="centro"><span class="badge ${conc ? "badge-verde" : "badge-vermelho"}">${conc ? "Concluída" : "Cancelada"}</span></td>
      <td class="direita valor-verde">${formatarMoeda(v.total)}</td>
    `;
    tr.onclick = () => abrirDetalhesCupom(v);
    tbody.appendChild(tr);
  });
}

async function abrirDetalhesCupom(venda) {
  const resp = await fetch(`/api/vendas/cupom/${encodeURIComponent(venda.cupom)}`);
  if (!resp.ok) return alert("Nenhum item encontrado para este cupom.");
  const data = await resp.json();
  vendaSelecionada = venda;

  const conc = venda.estado_grafo === "VendaConcluidA";
  document.getElementById("det-cupom").textContent = venda.cupom;
  const detEst = document.getElementById("det-estado");
  detEst.textContent = conc ? "VendaConcluidA" : "VendaCanceladA";
  detEst.className = `badge ${conc ? "badge-verde" : "badge-vermelho"}`;

  document.getElementById("det-operador").textContent = venda.operador;
  document.getElementById("det-cliente").textContent = venda.cliente || "Consumidor Final";
  document.getElementById("det-caixa-pg").textContent = `${venda.caixa} · ${venda.pagamento}`;
  document.getElementById("det-data").textContent = venda.data;
  document.getElementById("det-total").textContent = formatarMoeda(venda.total);
  document.getElementById("btn-cancelar-venda").style.display = conc ? "inline-block" : "none";

  const tbodyItens = document.getElementById("tbody-itens-cupom");
  tbodyItens.innerHTML = (data.itens || [])
    .map((item) => {
      const subtotal = Number(item.quantidade) * Number(item.preco);
      return `
        <tr>
          <td class="centro mono">${item.codigo}</td>
          <td>${item.nome}</td>
          <td class="centro">${item.quantidade}</td>
          <td class="direita">${formatarMoeda(item.preco)}</td>
          <td class="direita">${formatarMoeda(subtotal)}</td>
        </tr>
      `;
    })
    .join("");

  document.getElementById("modal-detalhes").classList.add("ativo");
}

async function cancelarVendaAtual() {
  if (!vendaSelecionada) return;
  if (!confirm(`Mover cupom ${vendaSelecionada.cupom} para VendaCanceladA? (Never Delete: o registro fica auditável no grafo.)`)) {
    return;
  }
  const resp = await fetch(`/api/vendas/cupom/${encodeURIComponent(vendaSelecionada.cupom)}/cancelar`, {
    method: "PATCH",
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao cancelar venda.");
  alert(data.mensagem);
  fecharDetalhes();
  await atualizarAuditoriaCompleta();
}

function fecharDetalhes() {
  vendaSelecionada = null;
  document.getElementById("modal-detalhes").classList.remove("ativo");
}

async function carregarAuditoriaCancelamentos() {
  const estado = document.getElementById("filtro-estado-canc").value;
  const busca = document.getElementById("input-busca-canc").value.trim();
  const qs = new URLSearchParams({
    estado,
    busca,
    ...montarParametrosPeriodo(),
  });
  const resp = await fetch(`/api/vendas/cancelamentos?${qs.toString()}`);
  const data = await resp.json();
  const tbody = document.getElementById("tbody-cancelamentos");
  const lista = data.cancelamentos || [];

  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="centro muted">Nenhum cancelamento registrado no período selecionado.</td></tr>`;
    return;
  }

  const mapa = {
    CancelamentoPendentE: { txt: "Pendente", cls: "badge-amarelo" },
    CancelamentoAprovadO: { txt: "Aprovado", cls: "badge-verde" },
    CancelamentoNegadO: { txt: "Negado", cls: "badge-vermelho" },
  };

  tbody.innerHTML = lista
    .map((c) => {
      const m = mapa[c.estado_grafo] || { txt: c.estado_grafo, cls: "badge-amarelo" };
      return `
        <tr>
          <td class="mono"><strong>${c.id}</strong></td>
          <td class="centro">${c.data}</td>
          <td class="centro">${c.cupom} · ${c.caixa}</td>
          <td>${c.produto} <small class="muted">(item #${c.item_seq})</small></td>
          <td>${c.operador}</td>
          <td>${c.decisor}</td>
          <td class="centro">${c.tipo}</td>
          <td>${c.motivo || "--"}</td>
          <td class="centro"><span class="badge ${m.cls}">${m.txt}</span></td>
        </tr>
      `;
    })
    .join("");
}

function exportarCsvAtual() {
  const tipo = abaAtual === "cancelamentos" ? "cancelamentos" : "vendas";
  const params = { tipo, ...montarParametrosPeriodo() };
  if (tipo === "cancelamentos") {
    params.estado = document.getElementById("filtro-estado-canc").value;
    params.busca = document.getElementById("input-busca-canc").value.trim();
  } else {
    params.busca = document.getElementById("input-busca").value.trim();
    params.caixa = document.getElementById("filtro-caixa").value;
    params.pagamento = document.getElementById("filtro-pagamento").value;
    params.estado = document.getElementById("filtro-estado-venda").value;
  }
  const qs = new URLSearchParams(params);
  window.location.href = `/api/vendas/exportar-csv?${qs.toString()}`;
}

async function carregarPainelRetencao() {
  const resp = await fetch("/api/vendas/retencao");
  if (!resp.ok) return;
  const d = await resp.json();

  document.getElementById("ret-data-corte").textContent = d.data_corte || "--";
  document.getElementById("ret-vendas-ativas").textContent = d.vendas_ativas ?? 0;
  document.getElementById("ret-cancs-ativos").textContent = d.cancelamentos_ativos ?? 0;
  document.getElementById("ret-expirando").textContent = d.expirando_30d ?? 0;
  document.getElementById("ret-vencidos").textContent = (d.vendas_vencidas || 0) + (d.cancelamentos_vencidos || 0);
  document.getElementById("ret-mais-antiga").textContent = d.venda_mais_antiga || "--";
  document.getElementById("ret-mais-recente").textContent = d.venda_mais_recente || "--";

  const tbResumos = document.getElementById("tbody-resumos-mensais");
  const resumos = d.resumos_mensais || [];
  if (!resumos.length) {
    tbResumos.innerHTML = `<tr><td colspan="8" class="centro muted">Nenhum mês consolidado ainda — todos os registros atuais estão dentro da janela ativa de 12 meses.</td></tr>`;
  } else {
    tbResumos.innerHTML = resumos
      .map(
        (r) => `
      <tr>
        <td class="centro mono"><strong>${r.ano_mes}</strong></td>
        <td class="centro">${r.concluidas}</td>
        <td class="centro">${r.canceladas}</td>
        <td class="direita valor-verde">${formatarMoeda(r.faturamento)}</td>
        <td class="direita">${formatarMoeda(r.ticket_medio)}</td>
        <td class="centro">${r.cancelamentos_item}</td>
        <td class="centro">${r.consolidado_em}</td>
        <td class="centro">${
          r.arquivo_morto
            ? `<a class="link-arquivo" href="/api/vendas/retencao/arquivo/${encodeURIComponent(r.arquivo_morto)}">⬇️ JSON</a>`
            : "--"
        }</td>
      </tr>
    `
      )
      .join("");
  }

  const tbHist = document.getElementById("tbody-historico-expurgos");
  const hist = d.historico_expurgos || [];
  if (!hist.length) {
    tbHist.innerHTML = `<tr><td colspan="8" class="centro muted">Nenhum expurgo executado até o momento.</td></tr>`;
  } else {
    tbHist.innerHTML = hist
      .map(
        (h) => `
      <tr>
        <td class="mono"><strong>${h.id}</strong></td>
        <td class="centro">${h.data_hora}</td>
        <td class="centro">${h.data_corte}</td>
        <td class="centro">${h.vendas_removidas}</td>
        <td class="centro">${h.cancelamentos_removidos}</td>
        <td class="centro"><span class="badge ${h.origem === "AUTOMATICO" ? "badge-azul" : "badge-amarelo"}">${h.origem}</span></td>
        <td>${h.responsavel}</td>
        <td class="centro">${
          h.arquivo_morto
            ? `<a class="link-arquivo" href="/api/vendas/retencao/arquivo/${encodeURIComponent(h.arquivo_morto)}">⬇️ JSON</a>`
            : "--"
        }</td>
      </tr>
    `
      )
      .join("");
  }
}

async function executarRetencao(simulacao) {
  if (!simulacao) {
    const ok = confirm(
      "Executar expurgo dos registros de PDV com mais de 12 meses agora?\n\n" +
        "Os registros vencidos serão salvos em arquivo morto JSON, consolidados em :ResumoMensalPDV e removidos do grafo operacional."
    );
    if (!ok) return;
  }

  const resp = await fetch("/api/vendas/retencao/executar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ matricula: usuario.matricula, simulacao }),
  });
  const data = await resp.json();
  const fb = document.getElementById("ret-feedback");
  if (!resp.ok) {
    fb.className = "ret-feedback aviso";
    fb.textContent = data.detail || "Falha ao executar política de retenção.";
    fb.style.display = "block";
    return;
  }
  fb.className = simulacao ? "ret-feedback aviso" : "ret-feedback";
  fb.textContent = data.mensagem;
  fb.style.display = "block";
  await carregarOpcoesEKpis();
  await carregarPainelRetencao();
}

document.getElementById("input-busca").addEventListener("input", carregarVendas);
document.getElementById("filtro-caixa").addEventListener("change", carregarVendas);
document.getElementById("filtro-pagamento").addEventListener("change", carregarVendas);
document.getElementById("filtro-estado-venda").addEventListener("change", carregarVendas);
document.getElementById("filtro-estado-canc").addEventListener("change", carregarAuditoriaCancelamentos);
document.getElementById("input-busca-canc").addEventListener("input", carregarAuditoriaCancelamentos);
