const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.fornecedores) {
  window.location.href = "/";
}

function trocarAba(aba) {
  document.getElementById("btn-tab-cad").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("btn-tab-lista").classList.toggle("ativa", aba === "lista");
  document.getElementById("aba-cadastro").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("aba-lista").classList.toggle("ativa", aba === "lista");
  if (aba === "lista") carregarFornecedores();
}

async function salvarFornecedor(e) {
  e.preventDefault();
  const payload = {
    cnpj: document.getElementById("cad-cnpj").value.trim(),
    razao_social: document.getElementById("cad-razao").value.trim(),
    nome_fantasia: document.getElementById("cad-fantasia").value.trim(),
    telefone: document.getElementById("cad-telefone").value.trim(),
    email: document.getElementById("cad-email").value.trim(),
    setor: document.getElementById("cad-setor").value
  };

  const resp = await fetch("/api/fornecedores/cadastrar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Falha ao cadastrar fornecedor.");
    return;
  }

  alert(data.mensagem);
  document.getElementById("form-fornecedor").reset();
  carregarFornecedores();
}

async function carregarFornecedores() {
  const termo = document.getElementById("input-busca").value.trim();
  const setor = document.getElementById("select-filtro-setor").value;

  const url = `/api/fornecedores/listar?busca=${encodeURIComponent(termo)}&setor=${encodeURIComponent(setor)}`;
  const resp = await fetch(url);
  const data = await resp.json();

  const tbody = document.getElementById("tbody-fornecedores");
  tbody.innerHTML = "";

  const lista = data.fornecedores || [];
  if (lista.length === 0) {
    tbody.innerHTML = `<tr><td colspan="5" class="centro" style="color:#aaa; padding:24px;">Nenhum fornecedor encontrado.</td></tr>`;
    return;
  }

  lista.forEach((f) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="centro">${f.cnpj}</td>
      <td>${f.nome_fantasia}</td>
      <td class="centro">${f.telefone || "--"}</td>
      <td>${f.email || "--"}</td>
      <td class="centro">${f.setor}</td>
    `;
    tbody.appendChild(tr);
  });
}

document.getElementById("input-busca").addEventListener("input", carregarFornecedores);
document.getElementById("select-filtro-setor").addEventListener("change", carregarFornecedores);

carregarFornecedores();