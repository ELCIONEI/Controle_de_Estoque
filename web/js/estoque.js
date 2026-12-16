const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.estoque) {
  window.location.href = "/";
}

let tamanhoZoom = 220;
let codigoAtualEdicao = "";
let produtoAtualDescontinuado = false;
let opcoesCatalogo = { setores: [], fabricantes: [], fornecedores: [] };
let debounceBusca = null;

const ESTADOS_META = {
  ProdutoDisponiveL: { texto: "Disponível", classe: "estado-disponivel" },
  ProdutoEstoqueBaixO: { texto: "Estoque Baixo", classe: "estado-baixo" },
  ProdutoEsgotadO: { texto: "Esgotado", classe: "estado-esgotado" },
  ProdutoDescontinuadO: { texto: "Descontinuado", classe: "estado-descontinuado" },
};

function badgeHtml(estado) {
  const meta = ESTADOS_META[estado] || { texto: estado || "--", classe: "estado-disponivel" };
  return `<span class="badge-estado ${meta.classe}">${meta.texto}</span>`;
}

function trocarAba(aba) {
  document.getElementById("btn-tab-cad").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("btn-tab-edit").classList.toggle("ativa", aba === "edicao");
  document.getElementById("aba-cadastro").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("aba-edicao").classList.toggle("ativa", aba === "edicao");
  if (aba === "edicao") {
    carregarCatalogo();
  }
}

async function carregarOpcoes() {
  const resp = await fetch("/api/estoque/opcoes");
  if (!resp.ok) return;
  opcoesCatalogo = await resp.json();

  // Setores (cadastro, filtro e edição)
  const selCadSetor = document.getElementById("cad-setor");
  const selFiltroSetor = document.getElementById("filtro-setor");
  const selEditSetor = document.getElementById("edit-setor");

  selCadSetor.innerHTML = `<option value="">Selecione o Setor</option>`;
  selFiltroSetor.innerHTML = `<option value="Todos">Setor: Todos</option>`;
  selEditSetor.innerHTML = "";

  opcoesCatalogo.setores.forEach((s) => {
    const label = s.corredor ? `${s.nome} (${s.corredor})` : s.nome;
    selCadSetor.innerHTML += `<option value="${s.nome}">${label}</option>`;
    selFiltroSetor.innerHTML += `<option value="${s.nome}">${s.nome}</option>`;
    selEditSetor.innerHTML += `<option value="${s.nome}">${s.nome}</option>`;
  });

  // Fabricantes (datalist compartilhado)
  const dlFab = document.getElementById("lista-fabricantes");
  dlFab.innerHTML = opcoesCatalogo.fabricantes
    .map((f) => `<option value="${f.nome}"></option>`)
    .join("");

  // Fornecedores ativos (cadastro e edição)
  const selCadForn = document.getElementById("cad-fornecedor");
  const selEditForn = document.getElementById("edit-fornecedor");
  selCadForn.innerHTML = `<option value="">Selecione o Fornecedor Principal *</option>`;
  selEditForn.innerHTML = `<option value="">(Sem fornecedor principal)</option>`;

  opcoesCatalogo.fornecedores.forEach((f) => {
    const txt = f.setor ? `${f.nome} — ${f.setor}` : f.nome;
    selCadForn.innerHTML += `<option value="${f.id}">${txt}</option>`;
    selEditForn.innerHTML += `<option value="${f.id}">${txt}</option>`;
  });
}

async function salvarProduto(e) {
  e.preventDefault();
  const formData = new FormData();
  formData.append("codigo_barras", document.getElementById("cad-codigo").value.trim());
  formData.append("nome", document.getElementById("cad-nome").value.trim());
  formData.append("preco", document.getElementById("cad-preco").value.trim());
  formData.append("custo_unitario", document.getElementById("cad-custo").value.trim() || "0");
  formData.append("quantidade", document.getElementById("cad-qtd").value.trim() || "0");
  formData.append("estoque_minimo", document.getElementById("cad-minimo").value.trim() || "15");
  formData.append("numero_lote", document.getElementById("cad-lote").value.trim());
  formData.append("data_fabricacao", document.getElementById("cad-fab-data").value.trim());
  formData.append("validade", document.getElementById("cad-validade").value.trim());
  formData.append("peso_ml", document.getElementById("cad-peso").value.trim());
  formData.append("fabricante", document.getElementById("cad-fab").value.trim());
  formData.append("setor", document.getElementById("cad-setor").value);
  formData.append("fornecedor_id", document.getElementById("cad-fornecedor").value);
  formData.append("matricula_usuario", usuario?.matricula || "");

  const arqImagem = document.getElementById("cad-imagem").files[0];
  if (arqImagem) {
    formData.append("imagem", arqImagem);
  }

  const resp = await fetch("/api/estoque/cadastrar", {
    method: "POST",
    body: formData,
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Erro ao cadastrar produto.");
    return;
  }

  alert(data.mensagem);
  document.getElementById("form-cadastro").reset();
  document.getElementById("cad-minimo").value = "15";
  document.getElementById("cad-codigo").focus();
  carregarOpcoes();
}

async function carregarCatalogo() {
  const busca = document.getElementById("busca-codigo").value.trim();
  const setor = document.getElementById("filtro-setor").value;
  const estado = document.getElementById("filtro-estado").value;

  const qs = new URLSearchParams({ busca, setor, estado });
  const resp = await fetch(`/api/estoque/produtos?${qs.toString()}`);
  if (!resp.ok) return;
  const data = await resp.json();
  const lista = data.produtos || [];

  document.getElementById("lbl-contagem").textContent =
    `${lista.length} produto(s) encontrado(s) no grafo`;

  const tbody = document.getElementById("tbody-catalogo");
  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="centro texto-muted">Nenhum produto encontrado para este filtro.</td></tr>`;
    return;
  }

  tbody.innerHTML = lista
    .map(
      (p) => `
      <tr class="${p.codigo_barras === codigoAtualEdicao ? "selecionada" : ""}" onclick="abrirFichaProduto('${p.codigo_barras}')">
        <td><strong>${p.produto_id}</strong></td>
        <td class="mono">${p.codigo_barras}</td>
        <td>${p.nome} ${p.peso_ml ? `<small class="texto-muted">(${p.peso_ml})</small>` : ""}</td>
        <td>${p.setor}</td>
        <td>${p.fornecedor || '<span class="texto-muted">--</span>'}</td>
        <td class="centro">R$ ${Number(p.preco || 0).toFixed(2)}</td>
        <td class="centro"><strong>${p.estoque}</strong> / ${p.estoque_minimo} / <span class="po-num">${p.em_pedido}</span></td>
        <td class="centro">${badgeHtml(p.estado_grafo)}</td>
      </tr>
    `
    )
    .join("");
}

document.getElementById("busca-codigo").addEventListener("input", () => {
  clearTimeout(debounceBusca);
  debounceBusca = setTimeout(carregarCatalogo, 220);
});

document.getElementById("busca-codigo").addEventListener("keydown", async (e) => {
  if (e.key !== "Enter") return;
  const termo = document.getElementById("busca-codigo").value.trim();
  // Se digitou/bipou um EAN numérico, abre direto a ficha do produto
  if (/^\d{8,14}$/.test(termo)) {
    await abrirFichaProduto(termo);
  } else {
    await carregarCatalogo();
  }
});

document.getElementById("filtro-setor").addEventListener("change", carregarCatalogo);
document.getElementById("filtro-estado").addEventListener("change", carregarCatalogo);

async function abrirFichaProduto(codigo) {
  const resp = await fetch(`/api/estoque/produto/${encodeURIComponent(codigo)}`);
  if (!resp.ok) {
    alert("Produto não cadastrado.");
    limparEdicao();
    return;
  }

  const p = await resp.json();
  codigoAtualEdicao = p.codigo_barras;
  produtoAtualDescontinuado = Boolean(p.descontinuado);

  document.getElementById("ficha-produto").classList.remove("oculto");
  document.getElementById("ficha-pid").textContent = p.produto_id || "PRD---";
  document.getElementById("ficha-ean").textContent = `EAN: ${p.codigo_barras}`;
  document.getElementById("ficha-atualizacao").textContent =
    `Última atualização do isótopo NivelEstoque: ${p.ultima_atualizacao || "--"}`;

  const meta = ESTADOS_META[p.estado_grafo] || { texto: p.estado_grafo, classe: "estado-disponivel" };
  const badgeEl = document.getElementById("ficha-estado-badge");
  badgeEl.textContent = meta.texto;
  badgeEl.className = `badge-estado ${meta.classe}`;

  const btnStatus = document.getElementById("btn-toggle-status");
  if (produtoAtualDescontinuado) {
    btnStatus.textContent = "♻️ Reativar Produto";
    btnStatus.className = "btn-status reativar";
  } else {
    btnStatus.textContent = "⛔ Descontinuar (Never Delete)";
    btnStatus.className = "btn-status descontinuar";
  }

  document.getElementById("edit-nome").value = p.nome || "";
  document.getElementById("edit-peso").value = p.peso_ml || "";
  document.getElementById("edit-preco").value = Number(p.preco ?? 0).toFixed(2);
  document.getElementById("edit-custo").value = Number(p.custo_unitario ?? 0).toFixed(2);
  document.getElementById("edit-setor").value = p.setor || "";
  document.getElementById("edit-fab").value = p.fabricante || "";
  document.getElementById("edit-fornecedor").value = p.fornecedor_id || "";
  document.getElementById("edit-qtd").value = p.quantidade ?? 0;
  document.getElementById("edit-minimo").value = p.estoque_minimo ?? 15;
  document.getElementById("edit-em-pedido").value = p.em_pedido ?? 0;
  document.getElementById("edit-validade").value = p.validade || "";
  document.getElementById("novo-lote-pc").value = Number(p.custo_unitario ?? 0).toFixed(2);
  document.getElementById("novo-lote-pv").value = Number(p.preco ?? 0).toFixed(2);

  document.getElementById("lbl-setor").textContent = `Setor: ${p.setor || "--"}`;
  atualizarMargemPreview(p.preco, p.custo_unitario);

  // Lotes Inteligentes (ordem FEFO + Ciclo de Vida + Promocoes + Permanencia)
  const boxLotes = document.getElementById("lista-lotes");
  if (p.lotes && p.lotes.length) {
    boxLotes.innerHTML = p.lotes
      .map((l) => {
        const estG = l.estado_grafo || "LoteAtivO";
        let clsBadge = "lote-badge-ativo";
        let txtBadge = "🟢 Ativo";
        if (estG === "LoteEmPromocaO" || l.em_promocao) {
          clsBadge = "lote-badge-promo";
          txtBadge = "🏷️ Em Promoção";
        } else if (estG === "LoteEsgotadO" || Number(l.quantidade || 0) <= 0) {
          clsBadge = "lote-badge-esgotado";
          txtBadge = "⚫ Esgotado";
        } else if (estG === "LoteVencidO") {
          clsBadge = "lote-badge-vencido";
          txtBadge = "🔴 Vencido";
        }

        const poTag = l.po_origem ? `<span class="lote-badge-po">PO: ${l.po_origem}</span>` : "";
        const precoVendaHtml = l.em_promocao && l.promocao_ativa
          ? `<s class="texto-muted">R$ ${Number(l.preco_venda || 0).toFixed(2)}</s> <strong style="color:#f39c12;">R$ ${Number(l.preco_efetivo || 0).toFixed(2)}</strong>`
          : `<strong>R$ ${Number(l.preco_venda || 0).toFixed(2)}</strong>`;

        const esgHtml = l.data_esgotamento
          ? ` · Esgotado em: <strong>${l.data_esgotamento}</strong>`
          : "";

        const finHtml = l.qtd_vendida_rastreada > 0
          ? `<div class="lote-fin">💰 Vendas rastreadas: <strong>${l.qtd_vendida_rastreada} un.</strong> (${l.qtd_vendida_promo} em promo) · Receita: R$ ${Number(l.receita_realizada).toFixed(2)} · Lucro real: <strong style="color:${l.lucro_realizado >= 0 ? "#2ecc71" : "#e74c3c"};">R$ ${Number(l.lucro_realizado).toFixed(2)} (${l.margem_real_pct}%)</strong></div>`
          : "";

        const histPromos = (l.promocoes || []).length
          ? `<div class="lote-promos-hist">${l.promocoes
              .map(
                (pr) =>
                  `<span>🏷️ ${pr.promocao_id}: R$ ${Number(pr.preco_promocional).toFixed(2)} (${pr.duracao_texto}${pr.ativa ? " · ATIVA" : ""}) — ${pr.motivo}</span>`
              )
              .join("")}</div>`
          : "";

        let btnPromo = "";
        if (Number(l.quantidade || 0) > 0 && estG !== "LoteEsgotadO") {
          if (l.em_promocao) {
            btnPromo = `<button type="button" class="btn-lote-fim-promo" onclick="encerrarPromocaoLote('${l.lote_id}', '${l.numero_lote}')">⏹️ Encerrar Promoção</button>`;
          } else {
            btnPromo = `<button type="button" class="btn-lote-promo" onclick="iniciarPromocaoLote('${l.lote_id}', '${l.numero_lote}', ${Number(l.preco_venda || 0)})">🏷️ Colocar em Promoção</button>`;
          }
        }

        const autorHtml = l.cadastrado_por
          ? `<div>👤 Cadastrado por: <strong>${l.cadastrado_por}</strong>${l.cadastrado_por_matricula ? ` <small class="texto-muted">(${l.cadastrado_por_matricula})</small>` : ""}</div>`
          : "";

        return `
          <div class="lote-card ${l.em_promocao ? "lote-card-promo" : ""}">
            <div class="lote-card-head">
              <div>
                <strong>${l.numero_lote}</strong>
                <span class="${clsBadge}">${txtBadge}</span>
                ${poTag}
              </div>
              <div>${btnPromo}</div>
            </div>
            <div class="lote-card-grid">
              <div>📦 Qtd: <strong>${l.quantidade}</strong> / ${l.quantidade_inicial} <small class="texto-muted">(${l.vendido} vend.)</small></div>
              <div>💵 Compra: <strong>R$ ${Number(l.preco_compra || 0).toFixed(2)}</strong> · Venda: ${precoVendaHtml}</div>
              <div>📅 Fab: ${l.data_fabricacao || "--"} · Val: <strong>${l.data_validade || "--"}</strong></div>
              <div>⏱️ No estoque: <strong>${l.tempo_estoque_texto}</strong>${l.data_esgotamento ? " (esgotado)" : " (em curso)"}</div>
              <div>🏷️ Em promoção: <strong>${l.tempo_promocao_texto}</strong></div>
              <div>📥 Entrada: ${l.data_entrada || "--"}${esgHtml}</div>
              ${autorHtml}
            </div>
            ${finHtml}
            ${histPromos}
          </div>
        `;
      })
      .join("");
  } else {
    boxLotes.innerHTML = `<div class="texto-muted" style="font-size:12px;">Nenhum lote cadastrado</div>`;
  }

  // Imagem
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

  document.getElementById("ficha-produto").scrollIntoView({ behavior: "smooth", block: "nearest" });
  carregarCatalogo();
}

function atualizarMargemPreview(preco, custo) {
  const p = Number(preco || 0);
  const c = Number(custo || 0);
  const el = document.getElementById("lbl-margem");
  if (p > 0 && c > 0) {
    const margem = ((p - c) / p) * 100;
    el.textContent = `Margem Bruta: ${margem.toFixed(1)}% (Lucro R$ ${(p - c).toFixed(2)})`;
  } else {
    el.textContent = "Margem: informe custo unitário";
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
    custo_unitario: parseFloat((document.getElementById("edit-custo").value || "0").replace(",", ".")),
    quantidade: parseInt(document.getElementById("edit-qtd").value),
    estoque_minimo: parseInt(document.getElementById("edit-minimo").value),
    validade: document.getElementById("edit-validade").value.trim(),
    peso_ml: document.getElementById("edit-peso").value.trim(),
    fabricante: document.getElementById("edit-fab").value.trim(),
    setor: document.getElementById("edit-setor").value,
    fornecedor_id: document.getElementById("edit-fornecedor").value,
  };

  if (isNaN(payload.preco) || isNaN(payload.quantidade) || isNaN(payload.estoque_minimo)) {
    alert("Preço, quantidade ou estoque mínimo inválidos.");
    return;
  }

  const resp = await fetch(`/api/estoque/produto/${encodeURIComponent(codigoAtualEdicao)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Falha ao atualizar produto.");
    return;
  }

  alert(data.mensagem);
  await abrirFichaProduto(codigoAtualEdicao);
}

async function alternarStatusProduto() {
  if (!codigoAtualEdicao) return;
  const acao = produtoAtualDescontinuado ? "reativar" : "descontinuar";
  if (!confirm(`Confirma ${acao} este produto no grafo? (O nó nunca é excluído; apenas muda de coleção de estado.)`)) {
    return;
  }

  const resp = await fetch(`/api/estoque/produto/${encodeURIComponent(codigoAtualEdicao)}/status`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ descontinuar: !produtoAtualDescontinuado }),
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Falha ao alterar estado do produto.");
    return;
  }

  alert(data.mensagem);
  await abrirFichaProduto(codigoAtualEdicao);
}

async function adicionarNovoLote() {
  if (!codigoAtualEdicao) return;
  const qtd = parseInt(document.getElementById("novo-lote-qtd").value);
  if (isNaN(qtd) || qtd <= 0) {
    alert("Informe uma quantidade válida (> 0) para o novo lote.");
    return;
  }
  const pcTxt = document.getElementById("novo-lote-pc").value.trim().replace(",", ".");
  const pvTxt = document.getElementById("novo-lote-pv").value.trim().replace(",", ".");
  const payload = {
    numero_lote: document.getElementById("novo-lote-num").value.trim(),
    quantidade: qtd,
    data_fabricacao: document.getElementById("novo-lote-fab").value.trim(),
    data_validade: document.getElementById("novo-lote-val").value.trim(),
    preco_compra: pcTxt ? parseFloat(pcTxt) : null,
    preco_venda: pvTxt ? parseFloat(pvTxt) : null,
    matricula_usuario: usuario?.matricula || "",
  };
  const resp = await fetch(`/api/estoque/produto/${encodeURIComponent(codigoAtualEdicao)}/lotes`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Falha ao adicionar lote.");
    return;
  }
  alert(data.mensagem);
  document.getElementById("novo-lote-num").value = "";
  document.getElementById("novo-lote-qtd").value = "";
  document.getElementById("novo-lote-fab").value = "";
  document.getElementById("novo-lote-val").value = "";
  await abrirFichaProduto(codigoAtualEdicao);
}

async function iniciarPromocaoLote(loteId, numeroLote, precoAtual) {
  const sugestao = (Number(precoAtual || 10) * 0.85).toFixed(2);
  const precoStr = prompt(`Preço promocional (R$) para o lote ${numeroLote} (atual: R$ ${Number(precoAtual || 0).toFixed(2)}):`, sugestao);
  if (precoStr === null) return;
  const precoNum = parseFloat(precoStr.replace(",", "."));
  if (isNaN(precoNum) || precoNum <= 0) return alert("Preço promocional inválido.");
  const motivo = prompt("Motivo da promoção (ex: Validade próxima / Queima de giro):", "Validade próxima / Promoção de giro");
  if (motivo === null) return;

  const resp = await fetch(`/api/estoque/lote/${encodeURIComponent(loteId)}/promocao/iniciar`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ preco_promocional: precoNum, motivo }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao iniciar promoção.");
  alert(data.mensagem);
  await abrirFichaProduto(codigoAtualEdicao);
}

async function encerrarPromocaoLote(loteId, numeroLote) {
  if (!confirm(`Encerrar a promoção ativa do lote ${numeroLote}? O tempo total em promoção ficará registrado no grafo.`)) return;
  const resp = await fetch(`/api/estoque/lote/${encodeURIComponent(loteId)}/promocao/encerrar`, {
    method: "POST",
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao encerrar promoção.");
  alert(data.mensagem);
  await abrirFichaProduto(codigoAtualEdicao);
}

function limparEdicao() {
  codigoAtualEdicao = "";
  produtoAtualDescontinuado = false;
  document.getElementById("ficha-produto").classList.add("oculto");
  carregarCatalogo();
}

// Inicialização
carregarOpcoes();
