const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.vendas) {
  window.location.href = "/";
}

function formatarMoeda(v) {
  return "R$ " + Number(v || 0).toFixed(2).replace(".", ",");
}

// --- AUTENTICAÇÃO DE GERENTE/ADMIN ---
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
    body: JSON.stringify({ senha })
  });

  if (!resp.ok) {
    erroEl.textContent = "Credencial inválida ou sem permissão.";
    document.getElementById("input-senha-gerente").value = "";
    document.getElementById("input-senha-gerente").focus();
    return;
  }

  document.getElementById("modal-auth").classList.remove("ativo");
  document.getElementById("conteudo-vendas").style.display = "flex";
  carregarVendas();
}

// --- LISTAGEM DE VENDAS ---
async function carregarVendas(termo = "") {
  const resp = await fetch(`/api/vendas/historico?busca=${encodeURIComponent(termo)}`);
  const data = await resp.json();
  const tbody = document.getElementById("tbody-vendas");
  tbody.innerHTML = "";

  const vendas = data.vendas || [];
  if (vendas.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="centro" style="color:#aaa; padding:24px;">Nenhuma venda encontrada.</td></tr>`;
    return;
  }

  vendas.forEach((v) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="centro"><strong>${v.cupom}</strong></td>
      <td class="centro">${v.data}</td>
      <td>${v.operador}</td>
      <td class="centro">${v.caixa}</td>
      <td class="centro">${v.pagamento}</td>
      <td class="direita valor-verde">${formatarMoeda(v.total)}</td>
    `;
    tr.onclick = () => abrirDetalhesCupom(v);
    tbody.appendChild(tr);
  });
}

document.getElementById("input-busca").addEventListener("input", (e) => {
  carregarVendas(e.target.value.trim());
});

// --- DETALHES DO CUPOM ---
async function abrirDetalhesCupom(venda) {
  const resp = await fetch(`/api/vendas/cupom/${encodeURIComponent(venda.cupom)}`);
  if (!resp.ok) {
    alert("Nenhum item encontrado para este cupom.");
    return;
  }

  const data = await resp.json();
  document.getElementById("det-cupom").textContent = venda.cupom;
  document.getElementById("det-operador").textContent = venda.operador;
  document.getElementById("det-data").textContent = venda.data;
  document.getElementById("det-total").textContent = formatarMoeda(venda.total);

  const tbodyItens = document.getElementById("tbody-itens-cupom");
  tbodyItens.innerHTML = "";

  (data.itens || []).forEach((item) => {
    const subtotal = Number(item.quantidade) * Number(item.preco);
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="centro">${item.codigo}</td>
      <td>${item.nome}</td>
      <td class="centro">${item.quantidade}</td>
      <td class="direita">${formatarMoeda(item.preco)}</td>
      <td class="direita">${formatarMoeda(subtotal)}</td>
    `;
    tbodyItens.appendChild(tr);
  });

  document.getElementById("modal-detalhes").classList.add("ativo");
}

function fecharDetalhes() {
  document.getElementById("modal-detalhes").classList.remove("ativo");
}