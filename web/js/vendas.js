const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.vendas) {
  window.location.href = "/";
}

let vendaSelecionada = null;

function formatarMoeda(v) {
  return "R$ " + Number(v || 0).toFixed(2).replace(".", ",");
}

function trocarAba(aba) {
  document.getElementById("btn-tab-vendas").classList.toggle("ativa", aba === "vendas");
  document.getElementById("btn-tab-cancs").classList.toggle("ativa", aba === "cancelamentos");
  document.getElementById("aba-vendas").classList.toggle("ativa", aba === "vendas");
  document.getElementById("aba-cancelamentos").classList.toggle("ativa", aba === "cancelamentos");
  if (aba === "cancelamentos") carregarAuditoriaCancelamentos();
  else carregarVendas();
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
  await carregarOpcoesEKpis();
  carregarVendas();
}

async function carregarOpcoesEKpis() {
  const resp = await fetch("/api/vendas/opcoes");
  if (!resp.ok) return;
  const data = await resp.json();

  const k = data.kpis || {};
  document.getElementById("kpi-concluidas").textContent = k.concluidas ?? 0;
  document.getElementById("kpi-faturamento").textContent = formatarMoeda(k.faturamento ?? 0);
  document.getElementById("kpi-ticket").textContent = formatarMoeda(k.ticket_medio ?? 0);
  document.getElementById("kpi-canceladas").textContent = k.canceladas ?? 0;
  document.getElementById("kpi-canc-item").textContent = k.cancelamentos_item ?? 0;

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

  const qs = new URLSearchParams({ busca, caixa, pagamento, estado });
  const resp = await fetch(`/api/vendas/historico?${qs.toString()}`);
  const data = await resp.json();
  const tbody = document.getElementById("tbody-vendas");
  const vendas = data.vendas || [];

  if (!vendas.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="centro muted">Nenhuma venda encontrada.</td></tr>`;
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
  await carregarOpcoesEKpis();
  carregarVendas();
}

function fecharDetalhes() {
  vendaSelecionada = null;
  document.getElementById("modal-detalhes").classList.remove("ativo");
}

async function carregarAuditoriaCancelamentos() {
  const estado = document.getElementById("filtro-estado-canc").value;
  const resp = await fetch(`/api/vendas/cancelamentos?estado=${encodeURIComponent(estado)}`);
  const data = await resp.json();
  const tbody = document.getElementById("tbody-cancelamentos");
  const lista = data.cancelamentos || [];

  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="centro muted">Nenhum cancelamento registrado.</td></tr>`;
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

document.getElementById("input-busca").addEventListener("input", carregarVendas);
document.getElementById("filtro-caixa").addEventListener("change", carregarVendas);
document.getElementById("filtro-pagamento").addEventListener("change", carregarVendas);
document.getElementById("filtro-estado-venda").addEventListener("change", carregarVendas);
document.getElementById("filtro-estado-canc").addEventListener("change", carregarAuditoriaCancelamentos);
