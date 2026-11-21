const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.estoque) {
  window.location.href = "/";
}

let tamanhoZoom = 220;
let codigoAtualEdicao = "";

function trocarAba(aba) {
  document.getElementById("btn-tab-cad").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("btn-tab-edit").classList.toggle("ativa", aba === "edicao");
  document.getElementById("aba-cadastro").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("aba-edicao").classList.toggle("ativa", aba === "edicao");
}

async function salvarProduto(e) {
  e.preventDefault();
  const formData = new FormData();
  formData.append("codigo_barras", document.getElementById("cad-codigo").value.trim());
  formData.append("nome", document.getElementById("cad-nome").value.trim());
  formData.append("preco", document.getElementById("cad-preco").value.trim());
  formData.append("quantidade", document.getElementById("cad-qtd").value.trim() || "0");
  formData.append("validade", document.getElementById("cad-validade").value.trim());
  formData.append("peso_ml", document.getElementById("cad-peso").value.trim());
  formData.append("fabricante", document.getElementById("cad-fab").value.trim());
  formData.append("setor", document.getElementById("cad-setor").value);

  const arqImagem = document.getElementById("cad-imagem").files[0];
  if (arqImagem) {
    formData.append("imagem", arqImagem);
  }

  const resp = await fetch("/api/estoque/cadastrar", {
    method: "POST",
    body: formData
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Erro ao cadastrar produto.");
    return;
  }

  alert(data.mensagem);
  document.getElementById("form-cadastro").reset();
  document.getElementById("cad-codigo").focus();
}

document.getElementById("busca-codigo").addEventListener("keydown", (e) => {
  if (e.key === "Enter") pesquisarProduto();
});

async function pesquisarProduto() {
  const codigo = document.getElementById("busca-codigo").value.trim();
  if (!codigo) return;

  const resp = await fetch(`/api/estoque/produto/${encodeURIComponent(codigo)}`);
  if (!resp.ok) {
    alert("Produto não cadastrado.");
    limparEdicao();
    return;
  }

  const p = await resp.json();
  codigoAtualEdicao = p.codigo_barras;

  const campos = ["edit-nome", "edit-preco", "edit-qtd", "edit-validade", "edit-peso", "edit-fab"];
  campos.forEach((id) => (document.getElementById(id).disabled = false));

  document.getElementById("edit-nome").value = p.nome || "";
  document.getElementById("edit-preco").value = p.preco ?? "";
  document.getElementById("edit-qtd").value = p.quantidade ?? 0;
  document.getElementById("edit-validade").value = p.validade || "";
  document.getElementById("edit-peso").value = p.peso_ml || "";
  document.getElementById("edit-fab").value = p.fabricante || "";
  document.getElementById("lbl-setor").textContent = `Setor Atual: ${p.setor || "--"}`;
  document.getElementById("btn-salvar-edicao").disabled = false;

  const boxImg = document.getElementById("preview-imagem");
  if (p.imagem_url) {
    tamanhoZoom = 220;
    boxImg.innerHTML = `<img id="img-produto" src="${p.imagem_url}" style="width:${tamanhoZoom}px; height:${tamanhoZoom}px;" />`;
    document.getElementById("btn-zoom-in").disabled = false;
    document.getElementById("btn-zoom-out").disabled = false;
  } else {
    boxImg.innerHTML = "Sem Imagem";
    document.getElementById("btn-zoom-in").disabled = true;
    document.getElementById("btn-zoom-out").disabled = true;
  }
}

function alterarZoom(delta) {
  const img = document.getElementById("img-produto");
  if (!img) return;
  const novo = tamanhoZoom + delta;
  if (novo >= 100 && novo <= 380) {
    tamanhoZoom = novo;
    img.style.width = `${tamanhoZoom}px`;
    img.style.height = `${tamanhoZoom}px`;
  }
}

async function gravarEdicao() {
  if (!codigoAtualEdicao) return;

  const payload = {
    nome: document.getElementById("edit-nome").value.trim(),
    preco: parseFloat(document.getElementById("edit-preco").value.replace(",", ".")),
    quantidade: parseInt(document.getElementById("edit-qtd").value),
    validade: document.getElementById("edit-validade").value.trim(),
    peso_ml: document.getElementById("edit-peso").value.trim(),
    fabricante: document.getElementById("edit-fab").value.trim()
  };

  if (isNaN(payload.preco) || isNaN(payload.quantidade)) {
    alert("Preço ou quantidade inválidos.");
    return;
  }

  const resp = await fetch(`/api/estoque/produto/${encodeURIComponent(codigoAtualEdicao)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Falha ao atualizar produto.");
    return;
  }

  alert(data.mensagem);
  limparEdicao();
  document.getElementById("busca-codigo").value = "";
  document.getElementById("busca-codigo").focus();
}

function limparEdicao() {
  codigoAtualEdicao = "";
  const campos = ["edit-nome", "edit-preco", "edit-qtd", "edit-validade", "edit-peso", "edit-fab"];
  campos.forEach((id) => {
    const el = document.getElementById(id);
    el.value = "";
    el.disabled = true;
  });
  document.getElementById("btn-salvar-edicao").disabled = true;
  document.getElementById("lbl-setor").textContent = "Setor: --";
  document.getElementById("preview-imagem").innerHTML = "Sem Imagem";
  document.getElementById("btn-zoom-in").disabled = true;
  document.getElementById("btn-zoom-out").disabled = true;
}