const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario) {
  window.location.href = "/";
} else {
  document.getElementById("info-operador").textContent = `Operador: ${usuario.nome} (${usuario.matricula})`;
}

let listaItens = [];
let sequenciaAtual = 0;
let valorTotal = 0;
let pollingInterval = null;

const inputCodigo = document.getElementById("input-codigo");
inputCodigo.addEventListener("keydown", (e) => {
  if (e.key === "Enter") processarLeitura();
});

function formatarMoeda(v) {
  return "R$ " + Number(v).toFixed(2).replace(".", ",");
}

async function processarLeitura() {
  const codigo = inputCodigo.value.trim();
  if (!codigo) return;

  const resp = await fetch(`/api/pdv/produto/${encodeURIComponent(codigo)}`);
  if (!resp.ok) {
    alert(`Produto com código ${codigo} não localizado.`);
  } else {
    const produto = await resp.json();
    sequenciaAtual++;
    listaItens.unshift({ seq: sequenciaAtual, produto });
    desenharCarrinho();
  }
  inputCodigo.value = "";
  inputCodigo.focus();
}

function desenharCarrinho() {
  const tbody = document.getElementById("tbody-carrinho");
  tbody.innerHTML = "";
  valorTotal = 0;

  listaItens.forEach((item) => {
    const preco = parseFloat(item.produto.preco);
    valorTotal += preco;
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${String(item.seq).padStart(3, "0")}</td>
      <td>${item.produto.codigo_barras}</td>
      <td>${item.produto.nome}</td>
      <td>${formatarMoeda(preco)}</td>
    `;
    tbody.appendChild(tr);
  });

  document.getElementById("lbl-total").textContent = formatarMoeda(valorTotal);
}

function abrirModalCancelamento() {
  if (listaItens.length === 0) {
    alert("O carrinho está vazio.");
    return;
  }
  document.getElementById("canc-num").value = "";
  document.getElementById("canc-senha").value = "";
  document.getElementById("canc-status").textContent = "";
  document.getElementById("modal-cancelar").style.display = "flex";
  document.getElementById("canc-num").focus();
}

function fecharModal(id) {
  document.getElementById(id).style.display = "none";
  if (pollingInterval) {
    clearInterval(pollingInterval);
    pollingInterval = null;
  }
  inputCodigo.focus();
}

function removerItemPorSeq(seq) {
  const idx = listaItens.findIndex((i) => i.seq === seq);
  if (idx === -1) return false;
  listaItens.splice(idx, 1);
  desenharCarrinho();
  return true;
}

async function cancelarLocal() {
  const alvo = parseInt(document.getElementById("canc-num").value);
  const senha = document.getElementById("canc-senha").value.trim();
  if (!alvo || !senha) {
    alert("Informe o número do item e a senha do gerente.");
    return;
  }

  const resp = await fetch("/api/pdv/validar-gerente", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ senha })
  });

  if (!resp.ok) {
    alert("Credencial inválida ou sem permissão de Gerente.");
    return;
  }
  const data = await resp.json();
  if (removerItemPorSeq(alvo)) {
    fecharModal("modal-cancelar");
    alert(`Item cancelado com autorização de: ${data.nome_gerente}`);
  } else {
    alert("Item não encontrado na lista.");
  }
}

async function solicitarCentral() {
  const alvo = parseInt(document.getElementById("canc-num").value);
  const item = listaItens.find((i) => i.seq === alvo);
  if (!item) {
    alert("Número do item inválido.");
    return;
  }

  // Evita múltiplos intervalos rodando ao mesmo tempo se clicar duas vezes
  if (pollingInterval) {
    clearInterval(pollingInterval);
    pollingInterval = null;
  }

  const respSolic = await fetch("/api/cancelamento/solicitar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      caixa: `Caixa Web - Opr: ${usuario.matricula}`,
      item_seq: alvo,
      produto: item.produto.nome,
      matricula_operador: usuario.matricula,
      nome_operador: usuario.nome
    })
  });

  if (!respSolic.ok) {
    alert("Erro ao enviar solicitação de cancelamento para a central.");
    return;
  }

  const pedidoCriado = await respSolic.json();
  const reqId = pedidoCriado.id;

  const statusEl = document.getElementById("canc-status");
  statusEl.textContent = "Aguardando liberação da central...";

  pollingInterval = setInterval(async () => {
    const resp = await fetch(`/api/cancelamento/status/${reqId}`);
    if (!resp.ok) return;

    const data = await resp.json();
    const sol = data.solicitacao;

    if (sol && sol.status === "APROVADO") {
      removerItemPorSeq(alvo);
      await fetch(`/api/cancelamento/limpar/${reqId}`, { method: "DELETE" });
      fecharModal("modal-cancelar");
      alert(`Cancelamento autorizado por: ${sol.autorizado_por}`);
    } else if (sol && sol.status === "NEGADO") {
      statusEl.textContent = "Solicitação Negada pela Central.";
      await fetch(`/api/cancelamento/limpar/${reqId}`, { method: "DELETE" });
      clearInterval(pollingInterval);
      pollingInterval = null;
    }
  }, 2000);
}

async function iniciarPagamento() {
  if (valorTotal <= 0) {
    alert("O carrinho está vazio.");
    return;
  }
  const forma = document.getElementById("select-pagamento").value;

  if (forma === "PIX") {
    const resp = await fetch(`/api/pdv/qrcode-pix?valor=${valorTotal.toFixed(2)}`);
    const data = await resp.json();
    document.getElementById("pix-valor").textContent = `Valor PIX: ${formatarMoeda(valorTotal)}`;
    document.getElementById("pix-img").src = data.qrcode;
    document.getElementById("modal-pix").style.display = "flex";
  } else if (forma !== "Dinheiro") {
    simularTEF(forma);
  } else {
    confirmarVenda(forma);
  }
}

function simularTEF(forma) {
  document.getElementById("modal-tef").style.display = "flex";
  const status = document.getElementById("tef-status");
  const barra = document.getElementById("tef-barra");
  status.textContent = "Aguardando Cartão...";
  barra.style.width = "10%";

  setTimeout(() => { status.textContent = "Comunicando com o Banco..."; barra.style.width = "60%"; }, 900);
  setTimeout(() => { status.textContent = "Transação Aprovada!"; barra.style.width = "100%"; }, 2000);
  setTimeout(() => {
    fecharModal("modal-tef");
    confirmarVenda(forma);
  }, 2800);
}

async function confirmarVenda(forma) {
  fecharModal("modal-pix");
  const itensPayload = listaItens.map((i) => ({
    codigo_barras: i.produto.codigo_barras,
    nome: i.produto.nome,
    preco: parseFloat(i.produto.preco)
  }));

  const resp = await fetch("/api/pdv/finalizar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      matricula_operador: usuario.matricula,
      forma_pagamento: forma,
      total: valorTotal,
      itens: itensPayload
    })
  });

  if (!resp.ok) {
    alert("Falha ao registrar venda no banco Neo4j.");
    return;
  }

  const data = await resp.json();
  alert(`Pagamento Aprovado!\n\nCupom Fiscal: ${data.cupom}\nOperador: ${usuario.matricula}\n\nO estoque foi deduzido automaticamente.`);
  listaItens = [];
  sequenciaAtual = 0;
  desenharCarrinho();
  document.getElementById("select-pagamento").value = "Dinheiro";
  inputCodigo.focus();
}

function fecharCaixa() {
  sessionStorage.removeItem("usuario");
  window.location.href = "/";
}