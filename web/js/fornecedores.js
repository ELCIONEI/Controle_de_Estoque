const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.fornecedores) {
  window.location.href = "/";
}

let fornecedorAtual = null;

function trocarAba(aba) {
  document.getElementById("btn-tab-cad").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("btn-tab-lista").classList.toggle("ativa", aba === "lista");
  document.getElementById("aba-cadastro").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("aba-lista").classList.toggle("ativa", aba === "lista");
  if (aba === "lista") carregarFornecedores();
}

async function carregarSetores() {
  const resp = await fetch("/api/estoque/opcoes");
  if (!resp.ok) return;
  const { setores } = await resp.json();
  const selCad = document.getElementById("cad-setor");
  const selFil = document.getElementById("select-filtro-setor");
  selCad.innerHTML = `<option value="">Selecione o Setor Principal</option>`;
  selFil.innerHTML = `<option value="Todos">Setor: Todos</option>`;
  (setores || []).forEach((s) => {
    selCad.innerHTML += `<option value="${s.nome}">${s.nome}</option>`;
    selFil.innerHTML += `<option value="${s.nome}">${s.nome}</option>`;
  });
}

async function salvarFornecedor(e) {
  e.preventDefault();
  const payload = {
    cnpj: document.getElementById("cad-cnpj").value.trim(),
    razao_social: document.getElementById("cad-razao").value.trim(),
    nome_fantasia: document.getElementById("cad-fantasia").value.trim(),
    setor: document.getElementById("cad-setor").value,
    prazo_entrega: parseInt(document.getElementById("cad-prazo").value || "3"),
    site: document.getElementById("cad-site").value.trim(),
    contato_nome: document.getElementById("cad-contato-nome").value.trim(),
    contato_cargo: document.getElementById("cad-contato-cargo").value.trim(),
    telefone: document.getElementById("cad-telefone").value.trim(),
    email: document.getElementById("cad-email").value.trim(),
    logradouro: document.getElementById("cad-logradouro").value.trim(),
    cidade: document.getElementById("cad-cidade").value.trim(),
    uf: document.getElementById("cad-uf").value.trim(),
    cep: document.getElementById("cad-cep").value.trim(),
  };

  const resp = await fetch("/api/fornecedores/cadastrar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao salvar fornecedor.");

  alert(data.mensagem);
  document.getElementById("form-fornecedor").reset();
  document.getElementById("cad-prazo").value = "3";
  carregarFornecedores();
}

async function carregarFornecedores() {
  const termo = document.getElementById("input-busca").value.trim();
  const setor = document.getElementById("select-filtro-setor").value;
  const estado = document.getElementById("select-filtro-estado").value;

  const qs = new URLSearchParams({ busca: termo, setor, estado });
  const resp = await fetch(`/api/fornecedores/listar?${qs.toString()}`);
  const data = await resp.json();
  const tbody = document.getElementById("tbody-fornecedores");
  const lista = data.fornecedores || [];

  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="centro muted">Nenhum fornecedor encontrado.</td></tr>`;
    return;
  }

  tbody.innerHTML = lista
    .map((f) => {
      const ativo = f.estado_grafo === "FornecedorAtivO";
      return `
        <tr onclick="abrirFichaFornecedor('${f.fornecedor_id}')">
          <td class="mono"><strong>${f.fornecedor_id}</strong></td>
          <td><strong>${f.nome_fantasia}</strong><br><small class="muted">${f.cidade ? `${f.cidade}/${f.uf}` : ""}</small></td>
          <td class="centro mono">${f.cnpj}</td>
          <td class="centro">${f.setor}</td>
          <td>${f.contato_nome || "--"}<br><small class="muted">${f.telefone || ""} ${f.email || ""}</small></td>
          <td class="centro">${f.prazo_entrega}d</td>
          <td class="centro">${f.qtd_produtos} / ${f.qtd_pos}</td>
          <td class="centro"><span class="badge ${ativo ? "badge-verde" : "badge-cinza"}">${ativo ? "Ativo" : "Inativo"}</span></td>
        </tr>
      `;
    })
    .join("");
}

async function abrirFichaFornecedor(fid) {
  const resp = await fetch(`/api/fornecedores/${encodeURIComponent(fid)}`);
  if (!resp.ok) return;
  const f = await resp.json();
  fornecedorAtual = f;

  document.getElementById("ficha-fornecedor").classList.remove("oculto");
  document.getElementById("ff-id").textContent = f.fornecedor_id;
  document.getElementById("ff-nome").textContent = `${f.nome_fantasia} (${f.razao_social || "--"})`;

  const ativo = f.estado_grafo === "FornecedorAtivO";
  const badge = document.getElementById("ff-estado");
  badge.textContent = ativo ? "FornecedorAtivO" : "FornecedorInativO";
  badge.className = `badge ${ativo ? "badge-verde" : "badge-cinza"}`;

  const btn = document.getElementById("btn-toggle-forn");
  btn.textContent = ativo ? "⛔ Inativar (Never Delete)" : "♻️ Reativar";

  document.getElementById("ff-detalhes").innerHTML = `
    <div><strong>CNPJ:</strong> ${f.cnpj}</div>
    <div><strong>Setor:</strong> ${f.setor}</div>
    <div><strong>Prazo Entrega:</strong> ${f.prazo_entrega} dia(s)</div>
    <div><strong>Contato:</strong> ${f.contato_nome || "--"} ${f.contato_cargo ? `(${f.contato_cargo})` : ""}</div>
    <div><strong>Telefone / E-mail:</strong> ${f.telefone || "--"} · ${f.email || "--"}</div>
    <div><strong>Endereço:</strong> ${f.logradouro || "--"}, ${f.cidade || "--"}/${f.uf || "--"} · CEP ${f.cep || "--"}</div>
  `;

  const ul = document.getElementById("ff-produtos");
  if (f.produtos && f.produtos.length) {
    ul.innerHTML = f.produtos
      .map((p) => `<li><strong>${p.produto_id}</strong> — ${p.nome} (${p.codigo_barras}) · Estoque: ${p.estoque} · Custo: R$ ${Number(p.custo || 0).toFixed(2)}</li>`)
      .join("");
  } else {
    ul.innerHTML = `<li class="muted">Nenhum produto principal vinculado ainda.</li>`;
  }
}

function carregarParaEdicao() {
  if (!fornecedorAtual) return;
  const f = fornecedorAtual;
  document.getElementById("cad-cnpj").value = f.cnpj || "";
  document.getElementById("cad-razao").value = f.razao_social || "";
  document.getElementById("cad-fantasia").value = f.nome_fantasia || "";
  document.getElementById("cad-setor").value = f.setor || "";
  document.getElementById("cad-prazo").value = f.prazo_entrega || 3;
  document.getElementById("cad-site").value = f.site || "";
  document.getElementById("cad-contato-nome").value = f.contato_nome || "";
  document.getElementById("cad-contato-cargo").value = f.contato_cargo || "";
  document.getElementById("cad-telefone").value = f.telefone || "";
  document.getElementById("cad-email").value = f.email || "";
  document.getElementById("cad-logradouro").value = f.logradouro || "";
  document.getElementById("cad-cidade").value = f.cidade || "";
  document.getElementById("cad-uf").value = f.uf || "";
  document.getElementById("cad-cep").value = f.cep || "";
  trocarAba("cadastro");
}

async function alternarStatusFornecedor() {
  if (!fornecedorAtual) return;
  const ativar = fornecedorAtual.estado_grafo !== "FornecedorAtivO";
  const resp = await fetch(`/api/fornecedores/${encodeURIComponent(fornecedorAtual.fornecedor_id)}/status`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ativar }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao alterar estado.");
  alert(data.mensagem);
  await abrirFichaFornecedor(fornecedorAtual.fornecedor_id);
  carregarFornecedores();
}

function fecharFichaFornecedor() {
  fornecedorAtual = null;
  document.getElementById("ficha-fornecedor").classList.add("oculto");
}

document.getElementById("input-busca").addEventListener("input", carregarFornecedores);
document.getElementById("select-filtro-setor").addEventListener("change", carregarFornecedores);
document.getElementById("select-filtro-estado").addEventListener("change", carregarFornecedores);

carregarSetores().then(carregarFornecedores);
