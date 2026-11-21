const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.compras) {
  window.location.href = "/";
}

let produtoSelecionado = null;

async function carregarProdutos(termo = "") {
  const resp = await fetch(`/api/compras/produtos?busca=${encodeURIComponent(termo)}`);
  const data = await resp.json();
  const tbody = document.getElementById("tbody-compras");
  tbody.innerHTML = "";

  const produtos = data.produtos || [];
  if (produtos.length === 0) {
    tbody.innerHTML = `<tr><td colspan="5" class="centro" style="color:#aaa; padding:24px;">Nenhum produto encontrado.</td></tr>`;
    return;
  }

  produtos.forEach((p) => {
    const tr = document.createElement("tr");
    const emAlerta = Number(p.estoque) <= Number(p.estoque_minimo);
    if (emAlerta) tr.classList.add("alerta");
    if (produtoSelecionado && produtoSelecionado.codigo === p.codigo) {
      tr.classList.add("selecionada");
    }

    tr.innerHTML = `
      <td class="centro">${p.codigo}</td>
      <td>${p.nome}</td>
      <td class="centro">${p.setor}</td>
      <td class="centro">${p.estoque}</td>
      <td class="centro">${p.estoque_minimo}</td>
    `;

    tr.onclick = () => selecionarProduto(p, tr);
    tbody.appendChild(tr);
  });
}

function selecionarProduto(produto, linhaEl) {
  produtoSelecionado = produto;
  document.querySelectorAll("#tbody-compras tr").forEach((tr) => tr.classList.remove("selecionada"));
  linhaEl.classList.add("selecionada");

  document.getElementById("lbl-selecionado").innerHTML =
    `Selecionado: <strong>${produto.nome}</strong> (Cód: ${produto.codigo})`;
  document.getElementById("input-novo-minimo").value = produto.estoque_minimo;
  document.getElementById("btn-atualizar").disabled = false;
  document.getElementById("input-novo-minimo").focus();
}

async function atualizarEstoqueMinimo() {
  if (!produtoSelecionado) return;
  const valor = parseInt(document.getElementById("input-novo-minimo").value);

  if (isNaN(valor) || valor < 0) {
    alert("Digite um valor numérico válido.");
    return;
  }

  const resp = await fetch(`/api/compras/estoque-minimo/${encodeURIComponent(produtoSelecionado.codigo)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ novo_minimo: valor })
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Erro ao atualizar estoque mínimo.");
    return;
  }

  alert(data.mensagem);
  const termo = document.getElementById("input-busca").value.trim();
  carregarProdutos(termo);
}

document.getElementById("input-busca").addEventListener("input", (e) => {
  carregarProdutos(e.target.value.trim());
});

document.getElementById("input-novo-minimo").addEventListener("keydown", (e) => {
  if (e.key === "Enter") atualizarEstoqueMinimo();
});

carregarProdutos();