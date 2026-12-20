const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || usuario.destino !== "pdv") {
  if (usuario) {
    alert("Segregação de funções: somente Operadores de Caixa podem operar o PDV para realizar vendas.");
  }
  window.location.href = "/";
} else {
  document.getElementById("info-operador").textContent = `Operador: ${usuario.nome} (${usuario.matricula})`;
  verificarPontoEntradaPdv();
}

async function verificarPontoEntradaPdv() {
  try {
    const resp = await fetch(`/api/ponto/hoje/${encodeURIComponent(usuario.matricula)}`);
    if (!resp.ok) return;
    const { ponto } = await resp.json();
    if (ponto && !ponto.entrada_batida) {
      if (confirm(`⏱️ Olá ${usuario.nome}! Você ainda não registrou o ponto de ENTRADA hoje (carga: ${ponto.carga_diaria_texto}). Deseja registrar sua Entrada agora?`)) {
        const r = await fetch("/api/ponto/bater", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ matricula: usuario.matricula, sessao_autenticada: true, tipo_batida: "ENTRADA" }),
        });
        const d = await r.json();
        if (r.ok && d.mensagem) mostrarMsgLeitura(d.mensagem, false);
      }
    }
  } catch (_) {}
}

let listaItens = []; // [{ seq, quantidade, produto, autorizadoPor }]
let sequenciaAtual = 0;
let valorTotal = 0;
let valorSubtotalItens = 0;
let valorBruto = 0;
let descontoClubeTotal = 0;
let economiaTotal = 0;
let formaPagamentoAtual = "Dinheiro";
let clienteAtual = { id: "CLI-000", nome: "Consumidor Final", documento: "", fidelidade: "Padrao", desconto_pct: 0 };
let clientesCache = [];
let limiteQtdSemGerente = 10;
let cancelamentosPendentes = {}; // { [seq]: { reqId, timer } }
let acaoGerentePendente = null; // callback(dadosGerente)
let debounceBuscaPdv = null;

const inputCodigo = document.getElementById("input-codigo");

// Relógio ao vivo
function atualizarRelogio() {
  const agora = new Date();
  document.getElementById("relogio-pdv").textContent = agora.toLocaleTimeString("pt-BR");
}
atualizarRelogio();
setInterval(atualizarRelogio, 1000);

function formatarMoeda(v) {
  return "R$ " + Number(v || 0).toFixed(2).replace(".", ",");
}

function mostrarMsgLeitura(texto, erro = false) {
  const el = document.getElementById("msg-leitura");
  el.textContent = texto;
  el.style.color = erro ? "#e74c3c" : "#2ecc71";
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.textContent = ""; }, 3500);
}

// Carrega Caixas e Clientes do grafo mercadoplus
async function carregarOpcoesPDV() {
  try {
    const resp = await fetch("/api/pdv/opcoes");
    if (!resp.ok) return;
    const data = await resp.json();
    const selCaixa = document.getElementById("select-caixa");
    if (data.caixas && data.caixas.length) {
      selCaixa.innerHTML = data.caixas
        .map((c) => `<option value="${c.nome}">${c.nome} (${c.tipo})</option>`)
        .join("");
    }
    clientesCache = data.clientes || [];
    if (data.limite_qtd_sem_gerente) {
      limiteQtdSemGerente = parseInt(data.limite_qtd_sem_gerente) || 10;
      const lblLim = document.getElementById("lbl-limite-qtd");
      if (lblLim) lblLim.textContent = `Limite s/ gerente: ${limiteQtdSemGerente} un.`;
    }
  } catch (e) {
    console.warn("Falha ao carregar opções do PDV:", e);
  }
}

// Leitura de Código de Barras (suporta multiplicador Qtd*EAN, ex: 5*7891000358764)
inputCodigo.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    processarLeitura();
  }
});

async function processarLeitura(codigoParam = null, qtdParam = null) {
  const bruto = (codigoParam !== null ? String(codigoParam) : inputCodigo.value).trim();
  if (!bruto) return;

  let quantidade = qtdParam ? parseInt(qtdParam) : 1;
  let codigo = bruto;
  const multMatch = bruto.match(/^(\d+)\s*[*xX]\s*(.+)$/);
  if (multMatch) {
    quantidade = Math.max(1, parseInt(multMatch[1]));
    codigo = multMatch[2].trim();
  }

  const resp = await fetch(`/api/pdv/produto/${encodeURIComponent(codigo)}`);
  if (!resp.ok) {
    mostrarMsgLeitura(`Produto '${codigo}' não encontrado no catálogo.`, true);
  } else {
    const produto = await resp.json();
    tentarAdicionarProduto(produto, quantidade);
  }
  inputCodigo.value = "";
  inputCodigo.focus();
}

function quantidadeAcumuladaNoCarrinho(codigoBarras) {
  return listaItens
    .filter((i) => i.produto.codigo_barras === codigoBarras)
    .reduce((acc, i) => acc + Number(i.quantidade || 0), 0);
}

function tentarAdicionarProduto(produto, quantidade = 1) {
  const qtd = Math.max(1, parseInt(quantidade || 1));
  const acumulada = quantidadeAcumuladaNoCarrinho(produto.codigo_barras);
  const totalPrevisto = acumulada + qtd;

  if (qtd > limiteQtdSemGerente || totalPrevisto > limiteQtdSemGerente) {
    abrirModalGerente(
      "⚠️ Autorização de Quantidade Elevada",
      `O lançamento de <strong>${qtd} un.</strong> de <strong>${produto.nome}</strong>` +
        (acumulada > 0 ? ` (total no cupom: <strong>${totalPrevisto} un.</strong>)` : "") +
        ` ultrapassa o limite de <strong>${limiteQtdSemGerente} unidades</strong> sem gerente.<br/>Passe o cartão magnético ou digite a senha do Gerente/Supervisor de Caixa para liberar.`,
      (aut) => {
        adicionarProdutoAoCarrinho(produto, qtd, aut.nome_gerente);
        mostrarMsgLeitura(`+${qtd}× ${produto.nome} liberado por ${aut.nome_gerente}!`, false);
      }
    );
    return;
  }

  adicionarProdutoAoCarrinho(produto, qtd);
  mostrarMsgLeitura(`+${qtd}× ${produto.nome} (${formatarMoeda(produto.preco)})`, false);
}

function adicionarProdutoAoCarrinho(produto, quantidade = 1, autorizadoPor = "") {
  sequenciaAtual++;
  const item = {
    seq: sequenciaAtual,
    quantidade: Math.max(1, parseInt(quantidade || 1)),
    produto,
    autorizadoPor: autorizadoPor || "",
  };
  listaItens.unshift(item);
  atualizarHeroItem(item);
  desenharCarrinho();
}

function atualizarHeroItem(item) {
  const hero = document.getElementById("hero-item");
  if (!item) {
    hero.className = "hero-card hero-vazio";
    hero.innerHTML = `
      <div class="hero-boas-vindas">
        <img src="/web/assets/markt-plus-icon.webp" alt="Markt-Plus" class="hero-logo-idle" />
        <div>
          <h2>Caixa Livre — Pronto para atender</h2>
          <p>Bipe o código de barras, digite <code>5*EAN</code> para multiplicar ou pressione <code>F2</code> para buscar por nome.</p>
        </div>
      </div>
    `;
    return;
  }

  const p = item.produto;
  const unit = Number(p.preco || 0);
  const orig = Number(p.preco_original || unit);
  const sub = unit * item.quantidade;
  hero.className = `hero-card ${p.em_promocao ? "hero-promo" : ""}`;

  const fotoHtml = p.imagem_url
    ? `<img src="${p.imagem_url}" alt="${p.nome}" />`
    : `<span>🛒</span>`;
  const loteChip = p.lote_fefo
    ? `<span class="hero-chip">Lote FEFO: <strong>${p.lote_fefo}</strong>${p.validade_fefo ? ` · Val ${p.validade_fefo}` : ""}</span>`
    : "";
  const promoChip = p.em_promocao
    ? `<span class="hero-chip-promo">🏷️ PROMOÇÃO · De ${formatarMoeda(orig)} por ${formatarMoeda(unit)}</span>`
    : "";

  hero.innerHTML = `
    <div class="hero-conteudo">
      <div class="hero-foto">${fotoHtml}</div>
      <div>
        <div class="hero-nome">${p.nome} ${p.peso_volume ? `<small style="color:#94a3b8;font-weight:500;">(${p.peso_volume})</small>` : ""}</div>
        <div class="hero-meta">
          <span class="hero-chip">EAN ${p.codigo_barras}</span>
          ${p.setor ? `<span class="hero-chip">${p.setor}</span>` : ""}
          ${loteChip}
          ${promoChip}
        </div>
      </div>
      <div class="hero-valores">
        <div class="hero-calc">${item.quantidade} × ${formatarMoeda(unit)}</div>
        <div class="hero-subtotal">${formatarMoeda(sub)}</div>
      </div>
    </div>
  `;
}

function desenharCarrinho() {
  const tbody = document.getElementById("tbody-carrinho");
  tbody.innerHTML = "";
  valorSubtotalItens = 0;
  valorTotal = 0;
  valorBruto = 0;
  descontoClubeTotal = 0;
  let totalUnidades = 0;

  const pillStatus = document.getElementById("badge-status-caixa");
  if (!listaItens.length) {
    pillStatus.textContent = "● CAIXA LIVRE";
    pillStatus.className = "status-pill livre";
    tbody.innerHTML = `<tr><td colspan="6" class="centro" style="padding:36px;color:#64748b;">Nenhum item lançado neste cupom ainda.</td></tr>`;
    atualizarHeroItem(null);
  } else {
    pillStatus.textContent = "● VENDA EM ANDAMENTO";
    pillStatus.className = "status-pill vendendo";

    listaItens.forEach((item, idx) => {
      const p = item.produto;
      const unit = parseFloat(p.preco || 0);
      const orig = parseFloat(p.preco_original || unit);
      const sub = unit * item.quantidade;
      valorSubtotalItens += sub;
      valorBruto += orig * item.quantidade;
      totalUnidades += item.quantidade;

      const promoTag = p.em_promocao
        ? `<span class="tag-promo">🏷️ PROMO</span>`
        : "";
      const pendCancel = Boolean(cancelamentosPendentes[item.seq]);
      const cancelTag = pendCancel
        ? `<span class="tag-cancelamento-pendente">⏳ CANCELAMENTO PENDENTE</span>`
        : "";
      const autTag = item.autorizadoPor
        ? `<span class="tag-aut-gerente">✓ Aut: ${item.autorizadoPor}</span>`
        : "";
      const loteInfo = p.lote_fefo ? ` · Lote ${p.lote_fefo}` : "";

      const tr = document.createElement("tr");
      if (pendCancel) {
        tr.className = "linha-cancelamento-pendente";
      } else if (idx === 0) {
        tr.className = "linha-ultima";
      }
      tr.innerHTML = `
        <td class="mono" style="color:${pendCancel ? "#ff8b80" : "#94a3b8"};">${String(item.seq).padStart(3, "0")}</td>
        <td>
          <div><strong>${p.nome}</strong>${promoTag}${cancelTag}${autTag}</div>
          <div class="prod-sub mono">${p.codigo_barras}${loteInfo}</div>
        </td>
        <td class="centro mono"><strong>${item.quantidade}</strong></td>
        <td class="dir mono">${p.em_promocao ? `<small style="color:#94a3b8;text-decoration:line-through;display:block;">${formatarMoeda(orig)}</small>` : ""}${formatarMoeda(unit)}</td>
        <td class="dir mono"><strong>${formatarMoeda(sub)}</strong></td>
        <td class="centro"><button type="button" class="btn-del-linha" title="Cancelar este item" onclick="abrirModalCancelamento(${item.seq})">✕</button></td>
      `;
      tbody.appendChild(tr);
    });
  }

  const pctClube = Number(clienteAtual?.desconto_pct || 0);
  descontoClubeTotal = pctClube > 0 ? Number((valorSubtotalItens * (pctClube / 100)).toFixed(2)) : 0;
  valorTotal = Number(Math.max(0, valorSubtotalItens - descontoClubeTotal).toFixed(2));
  economiaTotal = Math.max(0, valorBruto - valorTotal);

  document.getElementById("lbl-total").textContent = formatarMoeda(valorTotal);
  document.getElementById("lbl-qtd-itens").textContent = `${listaItens.length} item(ns) · ${totalUnidades} un.`;

  const econEl = document.getElementById("lbl-economia");
  const brutoEl = document.getElementById("lbl-bruto-desconto");
  if (economiaTotal > 0.009) {
    const tagClube = descontoClubeTotal > 0.009 ? ` (incl. ⭐ Clube -${pctClube}%: ${formatarMoeda(descontoClubeTotal)})` : "";
    econEl.textContent = `🏷️ Economia: ${formatarMoeda(economiaTotal)}${tagClube}`;
    econEl.classList.remove("oculto");
    brutoEl.textContent = `Bruto ${formatarMoeda(valorBruto)} · Desc. -${formatarMoeda(economiaTotal)}`;
  } else if (pctClube > 0) {
    econEl.textContent = `⭐ Clube ${clienteAtual.fidelidade} ativo (-${pctClube}% no total)`;
    econEl.classList.remove("oculto");
    brutoEl.textContent = "";
  } else {
    econEl.classList.add("oculto");
    brutoEl.textContent = "";
  }
  agendarRecomendacoesPdv();
}

let _timerRecPdv = null;
function agendarRecomendacoesPdv() {
  clearTimeout(_timerRecPdv);
  _timerRecPdv = setTimeout(carregarRecomendacoesPdv, 220);
}

async function carregarRecomendacoesPdv() {
  const grid = document.getElementById("grid-recomendacoes-pdv");
  const st = document.getElementById("lbl-rec-status");
  if (!grid) return;
  const codigos = [...new Set(listaItens.map((i) => i.produto.codigo_barras))].join(",");
  const cliId = clienteAtual?.id || "CLI-000";
  try {
    const resp = await fetch(`/api/pdv/recomendacoes?codigos=${encodeURIComponent(codigos)}&cliente_id=${encodeURIComponent(cliId)}&limite=4`);
    if (!resp.ok) return;
    const data = await resp.json();
    const lista = data.recomendacoes || [];
    if (st) st.textContent = codigos ? "Baseado na cesta atual" : "Ofertas & Mais vendidos";
    if (!lista.length) {
      grid.innerHTML = `<div class="muted" style="grid-column:1/-1; font-size:12px;">Sem sugestões no momento.</div>`;
      return;
    }
    grid.innerHTML = lista
      .map(
        (r) => `
      <div class="rec-item ${r.em_promocao ? "promo" : ""}">
        <div>
          <div class="rec-nome">${r.nome}</div>
          <div class="rec-motivo">${r.motivo}</div>
        </div>
        <div class="rec-foot">
          <span class="rec-preco">${formatarMoeda(r.preco)}</span>
          <button type="button" class="btn-rec-add" onclick="adicionarRecomendadoPdv('${r.codigo}')">+ Add</button>
        </div>
      </div>
    `
      )
      .join("");
  } catch (_) {}
}

async function adicionarRecomendadoPdv(codigo) {
  const resp = await fetch(`/api/pdv/produto/${encodeURIComponent(codigo)}`);
  if (!resp.ok) {
    mostrarMsgLeitura("Produto indisponível no estoque.", true);
    return;
  }
  const prod = await resp.json();
  tentarAdicionarProduto(prod, 1);
  inputCodigo.focus();
}

// Seleção visual da Forma de Pagamento
function selecionarPagamento(forma) {
  formaPagamentoAtual = forma;
  document.getElementById("lbl-pag-selecionada").textContent = forma;
  document.querySelectorAll("#grid-pagamentos .pg-btn").forEach((b) => {
    b.classList.toggle("ativo", b.dataset.forma === forma);
  });
}

// --- MODAL F2: BUSCAR PRODUTO ---
async function abrirModalBuscar() {
  document.getElementById("modal-buscar").style.display = "flex";
  document.getElementById("input-qtd-busca").value = "1";
  const inp = document.getElementById("input-busca-pdv");
  inp.value = "";
  inp.focus();
  await executarBuscaPdv("");
}

document.getElementById("input-busca-pdv").addEventListener("input", (e) => {
  clearTimeout(debounceBuscaPdv);
  debounceBuscaPdv = setTimeout(() => executarBuscaPdv(e.target.value), 180);
});

async function executarBuscaPdv(termo) {
  const resp = await fetch(`/api/pdv/buscar?q=${encodeURIComponent(termo || "")}`);
  const data = resp.ok ? await resp.json() : { produtos: [] };
  const lista = data.produtos || [];
  const box = document.getElementById("lista-busca-pdv");
  if (!lista.length) {
    box.innerHTML = `<div style="grid-column:1/-1;text-align:center;color:#94a3b8;padding:24px;">Nenhum produto encontrado.</div>`;
    return;
  }
  window._buscaPdvCache = lista;
  box.innerHTML = lista
    .map((p, i) => `
      <div class="busca-item" onclick="selecionarProdutoBusca(${i})">
        <div class="busca-thumb">${p.imagem_url ? `<img src="${p.imagem_url}" alt="${p.nome}" />` : "🛒"}</div>
        <div>
          <div class="busca-nome">${p.nome} ${p.em_promocao ? '<span class="tag-promo">PROMO</span>' : ""}</div>
          <div class="busca-meta">${p.setor} · EAN ${p.codigo_barras} · Est: ${p.estoque}</div>
        </div>
        <div class="busca-preco">
          ${p.em_promocao ? `<small style="display:block;color:#94a3b8;text-decoration:line-through;font-size:11px;">${formatarMoeda(p.preco_original)}</small>` : ""}
          ${formatarMoeda(p.preco)}
        </div>
      </div>
    `)
    .join("");
}

function selecionarProdutoBusca(idx) {
  const p = (window._buscaPdvCache || [])[idx];
  if (!p) return;
  const qtd = Math.max(1, parseInt(document.getElementById("input-qtd-busca").value || "1"));
  fecharModal("modal-buscar");
  tentarAdicionarProduto(p, qtd);
}

// --- MODAL F8: CLIENTE / CLUBE MARKT-PLUS ---
function _soDigitos(s) {
  return String(s || "").replace(/\D/g, "");
}

function abrirModalCliente() {
  document.getElementById("modal-cliente").style.display = "flex";
  voltarBuscaCliente();
  const inp = document.getElementById("input-busca-cliente");
  inp.value = "";
  renderizarClientes("");
  inp.focus();
}

function voltarBuscaCliente() {
  document.getElementById("box-cad-cliente").classList.add("oculto");
  document.getElementById("box-busca-cliente").classList.remove("oculto");
  document.getElementById("cad-cli-erro").textContent = "";
}

function sincronizarDescontoNivelClube() {
  const mapa = { Bronze: 3, Prata: 5, Ouro: 8 };
  const nv = document.getElementById("cad-cli-nivel").value;
  document.getElementById("cad-cli-desc").value = mapa[nv] ?? 3;
}

function abrirFormNovoClienteClube(termoPre = "") {
  const termo = (termoPre || document.getElementById("input-busca-cliente").value || "").trim();
  const dig = _soDigitos(termo);
  document.getElementById("box-busca-cliente").classList.add("oculto");
  document.getElementById("box-cad-cliente").classList.remove("oculto");
  document.getElementById("cad-cli-erro").textContent = "";
  document.getElementById("cad-cli-doc").value = dig.length >= 6 ? termo : "";
  document.getElementById("cad-cli-nome").value = dig.length < 6 ? termo : "";
  document.getElementById("cad-cli-tel").value = "";
  document.getElementById("cad-cli-nivel").value = "Bronze";
  sincronizarDescontoNivelClube();
  if (dig.length >= 6) {
    document.getElementById("cad-cli-nome").focus();
  } else {
    document.getElementById("cad-cli-doc").focus();
  }
}

async function salvarNovoClienteClube() {
  const errEl = document.getElementById("cad-cli-erro");
  errEl.textContent = "";
  const payload = {
    documento: document.getElementById("cad-cli-doc").value.trim(),
    nome: document.getElementById("cad-cli-nome").value.trim(),
    nivel_fidelidade: document.getElementById("cad-cli-nivel").value,
    desconto_pct: parseFloat(document.getElementById("cad-cli-desc").value || "0"),
    telefone: document.getElementById("cad-cli-tel").value.trim(),
  };
  if (!payload.documento || !payload.nome) {
    errEl.textContent = "Preencha o CPF/CNPJ e o Nome Completo.";
    return;
  }

  const resp = await fetch("/api/pdv/clientes", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok) {
    errEl.textContent = data.detail || "Não foi possível cadastrar o cliente.";
    return;
  }

  const novoCli = data.cliente;
  clientesCache.push(novoCli);
  selecionarCliente(novoCli.id);
  mostrarMsgLeitura(`⭐ ${data.mensagem}`, false);
}

document.getElementById("input-busca-cliente").addEventListener("input", (e) => {
  renderizarClientes(e.target.value);
});

document.getElementById("input-busca-cliente").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    const primeiro = document.querySelector("#lista-clientes-pdv .cli-item");
    if (primeiro) {
      primeiro.click();
    } else {
      abrirFormNovoClienteClube(e.target.value);
    }
  }
});

function renderizarClientes(filtro) {
  const raw = (filtro || "").trim();
  const f = raw.toLowerCase();
  const fDig = _soDigitos(raw);
  const filtrados = clientesCache.filter((c) => {
    if (!f) return true;
    const nomeOk = (c.nome || "").toLowerCase().includes(f);
    const docRawOk = (c.documento || "").toLowerCase().includes(f);
    const docDigOk = fDig.length >= 3 && _soDigitos(c.documento).includes(fDig);
    return nomeOk || docRawOk || docDigOk;
  });
  const box = document.getElementById("lista-clientes-pdv");
  if (!filtrados.length) {
    const labelTermo = raw.replace(/</g, "&lt;");
    box.innerHTML = `
      <div style="text-align:center;color:#94a3b8;padding:18px;">
        <div style="margin-bottom:12px;">Nenhum cliente encontrado para <strong>"${labelTermo}"</strong>.</div>
        <button type="button" class="btn-verde" style="max-width:340px;margin:0 auto;" onclick="abrirFormNovoClienteClube()">
          ➕ Cadastrar no Clube Markt-Plus agora
        </button>
      </div>
    `;
    return;
  }
  box.innerHTML = filtrados
    .map((c) => {
      const desc = Number(c.desconto_pct || 0);
      const badge = desc > 0
        ? `<span class="cli-badge-desc">⭐ ${c.fidelidade} · -${desc}%</span>`
        : `<span class="cli-badge">${c.fidelidade}</span>`;
      return `
        <div class="cli-item" onclick="selecionarCliente('${c.id}')">
          <div>
            <strong>${c.nome}</strong>
            <div style="font-size:11px;color:#94a3b8;">${c.documento || "Sem documento"} · ${c.id}</div>
          </div>
          ${badge}
        </div>
      `;
    })
    .join("");
}

function selecionarCliente(cliId) {
  const encontrado = clientesCache.find((c) => c.id === cliId) || {
    id: "CLI-000", nome: "Consumidor Final", documento: "", fidelidade: "Padrao", desconto_pct: 0,
  };
  clienteAtual = encontrado;
  const pct = Number(encontrado.desconto_pct || 0);
  document.getElementById("lbl-cliente-topo").textContent =
    pct > 0 ? `${encontrado.nome} (⭐ -${pct}%)` : encontrado.nome;
  document.querySelector(".chip-cliente").classList.toggle("identificado", encontrado.id !== "CLI-000");
  desenharCarrinho();
  if (document.getElementById("modal-cliente").style.display === "flex") {
    fecharModal("modal-cliente");
  }
}

// --- MODAL F4: CANCELAR ITEM ---
function abrirModalCancelamento(seqPre = null) {
  if (listaItens.length === 0) {
    mostrarMsgLeitura("O carrinho está vazio.", true);
    return;
  }
  const alvoSeq = seqPre || listaItens[0].seq;
  document.getElementById("canc-num").value = alvoSeq;
  document.getElementById("canc-cartao").value = "";
  document.getElementById("canc-senha").value = "";
  document.getElementById("canc-status").textContent = cancelamentosPendentes[alvoSeq]
    ? "⏳ Este item já possui um pedido de cancelamento aguardando a Central."
    : "";
  document.getElementById("modal-cancelar").style.display = "flex";
  document.getElementById("canc-cartao").focus();
}

function fecharModal(id) {
  document.getElementById(id).style.display = "none";
  inputCodigo.focus();
}

function fecharTodosModais() {
  ["modal-buscar", "modal-cliente", "modal-dinheiro", "modal-cancelar", "modal-gerente", "modal-pix", "modal-tef", "modal-cupom"].forEach((id) => {
    const el = document.getElementById(id);
    if (el && el.style.display === "flex") fecharModal(id);
  });
  acaoGerentePendente = null;
}

function limparCancelamentoPendente(seq) {
  const pend = cancelamentosPendentes[seq];
  if (pend && pend.timer) clearInterval(pend.timer);
  delete cancelamentosPendentes[seq];
}

function removerItemPorSeq(seq) {
  limparCancelamentoPendente(seq);
  const idx = listaItens.findIndex((i) => i.seq === seq);
  if (idx === -1) return false;
  listaItens.splice(idx, 1);
  atualizarHeroItem(listaItens[0] || null);
  desenharCarrinho();
  return true;
}

async function cancelarLocal() {
  const alvo = parseInt(document.getElementById("canc-num").value);
  const cartao = document.getElementById("canc-cartao").value.trim();
  const senha = document.getElementById("canc-senha").value.trim();
  if (!alvo || (!cartao && !senha)) {
    return alert("Informe o número do item e passe o cartão magnético ou digite a senha do gerente.");
  }

  const resp = await fetch("/api/pdv/validar-gerente", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ senha, cartao_magnetico: cartao }),
  });
  if (!resp.ok) return alert("Cartão/credencial inválida ou sem permissão de Gerente/Supervisor.");
  const data = await resp.json();
  if (removerItemPorSeq(alvo)) {
    fecharModal("modal-cancelar");
    mostrarMsgLeitura(`Item #${alvo} cancelado (autorizado por ${data.nome_gerente}).`, false);
  } else {
    alert("Item não encontrado no cupom.");
  }
}

async function solicitarCentral() {
  const alvo = parseInt(document.getElementById("canc-num").value);
  const item = listaItens.find((i) => i.seq === alvo);
  if (!item) return alert("Número do item inválido.");

  if (cancelamentosPendentes[alvo]) {
    fecharModal("modal-cancelar");
    mostrarMsgLeitura(`Item #${alvo} já está aguardando liberação da Central.`, true);
    return;
  }

  const caixaSel = document.getElementById("select-caixa").value || "Caixa 01";
  const respSolic = await fetch("/api/cancelamento/solicitar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      caixa: `${caixaSel} - Opr: ${usuario.matricula}`,
      item_seq: alvo,
      produto: item.produto.nome,
      matricula_operador: usuario.matricula,
      nome_operador: usuario.nome,
    }),
  });
  if (!respSolic.ok) return alert("Erro ao enviar solicitação para a central.");

  const pedidoCriado = await respSolic.json();
  const reqId = pedidoCriado.id;

  // Destaca imediatamente a linha no cupom e acompanha em segundo plano
  const timer = setInterval(async () => {
    try {
      const resp = await fetch(`/api/cancelamento/status/${reqId}`);
      if (!resp.ok) return;
      const data = await resp.json();
      const sol = data.solicitacao;
      if (sol && sol.status === "APROVADO") {
        limparCancelamentoPendente(alvo);
        removerItemPorSeq(alvo);
        await fetch(`/api/cancelamento/limpar/${reqId}`, { method: "DELETE" });
        mostrarMsgLeitura(`✅ Cancelamento do item #${String(alvo).padStart(3, "0")} aprovado por ${sol.autorizado_por}!`, false);
      } else if (sol && sol.status === "NEGADO") {
        limparCancelamentoPendente(alvo);
        desenharCarrinho();
        await fetch(`/api/cancelamento/limpar/${reqId}`, { method: "DELETE" });
        mostrarMsgLeitura(`❌ Cancelamento do item #${String(alvo).padStart(3, "0")} NEGADO pela central.`, true);
      }
    } catch (e) {
      console.warn("Erro ao consultar status de cancelamento:", e);
    }
  }, 1500);

  cancelamentosPendentes[alvo] = { reqId, timer };
  fecharModal("modal-cancelar");
  desenharCarrinho();
  mostrarMsgLeitura(`⏳ Pedido de cancelamento do item #${String(alvo).padStart(3, "0")} enviado à Central!`, true);
}

// --- MODAL DE AUTORIZAÇÃO DO GERENTE (CARTÃO MAGNÉTICO OU SENHA) ---
function abrirModalGerente(titulo, descricaoHtml, callbackAutorizado) {
  acaoGerentePendente = callbackAutorizado;
  document.getElementById("ger-titulo").textContent = titulo;
  document.getElementById("ger-descricao").innerHTML = descricaoHtml;
  document.getElementById("ger-cartao").value = "";
  document.getElementById("ger-senha").value = "";
  document.getElementById("ger-erro").textContent = "";
  document.getElementById("modal-gerente").style.display = "flex";
  document.getElementById("ger-cartao").focus();
}

function fecharModalGerente() {
  acaoGerentePendente = null;
  fecharModal("modal-gerente");
}

async function confirmarAutorizacaoGerente() {
  const cartao = document.getElementById("ger-cartao").value.trim();
  const senha = document.getElementById("ger-senha").value.trim();
  const errEl = document.getElementById("ger-erro");
  errEl.textContent = "";

  if (!cartao && !senha) {
    errEl.textContent = "Passe o cartão magnético ou informe a senha do Gerente/Supervisor.";
    return;
  }

  const resp = await fetch("/api/pdv/validar-gerente", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ senha, cartao_magnetico: cartao }),
  });
  const data = await resp.json();
  if (!resp.ok) {
    errEl.textContent = data.detail || "Autorização recusada. Verifique o cartão ou a senha.";
    return;
  }

  const cb = acaoGerentePendente;
  acaoGerentePendente = null;
  fecharModal("modal-gerente");
  if (typeof cb === "function") cb(data);
}

document.getElementById("ger-cartao").addEventListener("keydown", (e) => {
  if (e.key === "Enter") confirmarAutorizacaoGerente();
});
document.getElementById("ger-senha").addEventListener("keydown", (e) => {
  if (e.key === "Enter") confirmarAutorizacaoGerente();
});
document.getElementById("canc-cartao").addEventListener("keydown", (e) => {
  if (e.key === "Enter") cancelarLocal();
});
document.getElementById("canc-senha").addEventListener("keydown", (e) => {
  if (e.key === "Enter") cancelarLocal();
});

// --- PAGAMENTO & DINHEIRO / TROCO ---
async function iniciarPagamento() {
  if (listaItens.length === 0) {
    mostrarMsgLeitura("Adicione pelo menos um produto antes de finalizar.", true);
    return;
  }
  if (Object.keys(cancelamentosPendentes).length > 0) {
    alert("Existe um pedido de cancelamento pendente na Central! Aguarde a decisão (ou cancele localmente) antes de finalizar a venda.");
    return;
  }
  if (formaPagamentoAtual === "Dinheiro") {
    abrirModalDinheiro();
  } else if (formaPagamentoAtual === "PIX") {
    const resp = await fetch(`/api/pdv/qrcode-pix?valor=${valorTotal.toFixed(2)}`);
    const data = await resp.json();
    document.getElementById("pix-valor").textContent = formatarMoeda(valorTotal);
    document.getElementById("pix-img").src = data.qrcode;
    document.getElementById("modal-pix").style.display = "flex";
  } else {
    simularTEF(formaPagamentoAtual);
  }
}

function abrirModalDinheiro() {
  document.getElementById("din-total").textContent = formatarMoeda(valorTotal);
  const inp = document.getElementById("input-valor-recebido");
  inp.value = valorTotal.toFixed(2).replace(".", ",");
  calcularTroco();
  document.getElementById("modal-dinheiro").style.display = "flex";
  inp.select();
}

function definirValorRecebido(val) {
  const num = val === "exato" ? valorTotal : Number(val);
  document.getElementById("input-valor-recebido").value = num.toFixed(2).replace(".", ",");
  calcularTroco();
}

function _lerValorRecebido() {
  let raw = (document.getElementById("input-valor-recebido").value || "0").trim();
  if (raw.includes(",")) {
    raw = raw.replace(/\./g, "").replace(",", ".");
  }
  const n = parseFloat(raw);
  return isNaN(n) ? 0 : n;
}

function calcularTroco() {
  const recebido = _lerValorRecebido();
  const diff = recebido - valorTotal;
  const box = document.getElementById("box-troco");
  const lbl = document.getElementById("lbl-troco");
  const btn = document.getElementById("btn-confirmar-dinheiro");
  if (diff < -0.005) {
    box.classList.add("insuficiente");
    lbl.textContent = `Falta ${formatarMoeda(Math.abs(diff))}`;
    btn.disabled = true;
    btn.style.opacity = "0.5";
  } else {
    box.classList.remove("insuficiente");
    lbl.textContent = formatarMoeda(Math.max(0, diff));
    btn.disabled = false;
    btn.style.opacity = "1";
  }
}

document.getElementById("input-valor-recebido").addEventListener("input", calcularTroco);
document.getElementById("input-valor-recebido").addEventListener("keydown", (e) => {
  if (e.key === "Enter") confirmarVendaDinheiro();
});

async function confirmarVendaDinheiro() {
  const recebido = _lerValorRecebido();
  if (recebido < valorTotal - 0.005) return;
  const troco = Math.max(0, recebido - valorTotal);
  fecharModal("modal-dinheiro");
  await confirmarVenda("Dinheiro", { recebido, troco });
}

function simularTEF(forma) {
  document.getElementById("modal-tef").style.display = "flex";
  const statusEl = document.getElementById("tef-status");
  const barra = document.getElementById("tef-barra");
  const passos = [
    { p: 25, txt: `Aproxime ou insira o cartão (${forma})...` },
    { p: 55, txt: "Lendo chip e comunicando com adquirente..." },
    { p: 85, txt: "Autorizando transação..." },
    { p: 100, txt: "Transação APROVADA!" },
  ];
  let idx = 0;
  barra.style.width = "0%";
  const timer = setInterval(async () => {
    if (idx < passos.length) {
      barra.style.width = passos[idx].p + "%";
      statusEl.textContent = passos[idx].txt;
      idx++;
    } else {
      clearInterval(timer);
      fecharModal("modal-tef");
      await confirmarVenda(forma);
    }
  }, 500);
}

async function confirmarVenda(forma, infoDinheiro = null) {
  fecharModal("modal-pix");
  const caixaSel = document.getElementById("select-caixa").value || "Caixa 01";
  const snapshotItens = [...listaItens].reverse();
  const snapshotTotal = valorTotal;
  const snapshotEconomia = economiaTotal;
  const snapshotDescontoClube = descontoClubeTotal;
  const snapshotCliente = { ...clienteAtual };
  const pctClube = Number(snapshotCliente.desconto_pct || 0);

  const itensPayload = snapshotItens.map((i) => {
    const precoItem = parseFloat(i.produto.preco);
    const subItem = precoItem * i.quantidade;
    const descClubeItem = pctClube > 0 ? Number((subItem * (pctClube / 100)).toFixed(2)) : 0.0;
    return {
      codigo_barras: i.produto.codigo_barras,
      nome: i.produto.nome,
      preco: precoItem,
      quantidade: i.quantidade,
      desconto: descClubeItem,
    };
  });

  const resp = await fetch("/api/pdv/finalizar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      matricula_operador: usuario.matricula,
      forma_pagamento: forma,
      total: Number(snapshotTotal.toFixed(2)),
      itens: itensPayload,
      num_caixa: caixaSel,
      cliente_id: snapshotCliente.id,
    }),
  });

  if (!resp.ok) {
    const err = await resp.json();
    alert(err.detail || "Erro ao registrar venda no banco.");
    return;
  }

  const data = await resp.json();
  exibirCupomPosVenda({
    cupom: data.cupom,
    caixa: caixaSel,
    cliente: snapshotCliente,
    forma,
    itens: snapshotItens,
    total: snapshotTotal,
    economia: snapshotEconomia,
    descontoClube: snapshotDescontoClube,
    dinheiro: infoDinheiro,
  });

  // Limpa carrinho e cliente para a próxima venda
  listaItens = [];
  sequenciaAtual = 0;
  selecionarCliente("CLI-000");
  desenharCarrinho();
}

function exibirCupomPosVenda(info) {
  const agora = new Date().toLocaleString("pt-BR");
  const linhasItens = info.itens
    .map((it) => {
      const sub = Number(it.produto.preco) * it.quantidade;
      return `
        <div><strong>${it.produto.nome}</strong>${it.produto.em_promocao ? " [PROMO]" : ""}</div>
        <div class="cupom-linha">
          <span>${it.quantidade} × ${formatarMoeda(it.produto.preco)}</span>
          <strong>${formatarMoeda(sub)}</strong>
        </div>
      `;
    })
    .join("");

  const blocoDin = info.dinheiro
    ? `
      <div class="cupom-linha"><span>Valor Recebido:</span><span>${formatarMoeda(info.dinheiro.recebido)}</span></div>
      <div class="cupom-linha"><strong>TROCO:</strong><strong>${formatarMoeda(info.dinheiro.troco)}</strong></div>
    `
    : "";

  const blocoClube = info.descontoClube > 0.009
    ? `<div class="cupom-linha" style="color:#1e8449;"><span>⭐ Clube ${info.cliente.fidelidade} (-${Number(info.cliente.desconto_pct || 0)}%):</span><strong>-${formatarMoeda(info.descontoClube)}</strong></div>`
    : "";

  const blocoEcon = info.economia > 0.009
    ? `<div class="cupom-linha" style="color:#1e8449;"><strong>VOCÊ ECONOMIZOU:</strong><strong>${formatarMoeda(info.economia)}</strong></div>`
    : "";

  document.getElementById("cupom-visual").innerHTML = `
    <div class="cupom-centro">
      <strong style="font-size:15px;">MARKT-PLUS SUPERMERCADO</strong><br/>
      CUPOM NÃO-FISCAL · NEO4J GRAPH-NATIVE<br/>
      Cupom: <strong>${info.cupom}</strong> · ${agora}
    </div>
    <div class="cupom-sep"></div>
    <div>Caixa: ${info.caixa} · Operador: ${usuario.nome} (${usuario.matricula})</div>
    <div>Cliente: ${info.cliente.nome}${info.cliente.documento ? ` (${info.cliente.documento})` : ""}${Number(info.cliente.desconto_pct || 0) > 0 ? ` · ⭐ ${info.cliente.fidelidade}` : ""}</div>
    <div class="cupom-sep"></div>
    ${linhasItens}
    <div class="cupom-sep"></div>
    ${blocoClube}
    <div class="cupom-linha" style="font-size:14px;"><strong>TOTAL:</strong><strong>${formatarMoeda(info.total)}</strong></div>
    <div class="cupom-linha"><span>Pagamento:</span><strong>${info.forma}</strong></div>
    ${blocoDin}
    ${blocoEcon}
    <div class="cupom-sep"></div>
    <div class="cupom-centro">Obrigado pela preferência! Volte sempre.</div>
  `;
  document.getElementById("modal-cupom").style.display = "flex";
}

function novaVendaAposCupom() {
  fecharModal("modal-cupom");
  inputCodigo.focus();
}

function fecharCaixa() {
  if (listaItens.length > 0) {
    alert("⛔ Não é possível fechar o caixa com produtos bipados no cupom!\n\nFinalize a venda ou cancele todos os itens com autorização do gerente primeiro.");
    mostrarMsgLeitura("⛔ Fechamento bloqueado: existem itens bipados no cupom.", true);
    return;
  }
  abrirModalGerente(
    "🔒 Fechamento de Caixa",
    "Somente um <strong>Gerente</strong> ou <strong>Supervisor de Caixa</strong> pode autorizar o fechamento deste terminal.<br/>Passe o cartão magnético ou informe a senha.",
    (aut) => {
      alert(`✅ Caixa fechado com autorização de ${aut.nome_gerente} (${aut.cargo_gerente}).`);
      sessionStorage.removeItem("usuario");
      window.location.href = "/";
    }
  );
}

// Atalhos globais de teclado (F2, F4, F8, F9, ESC)
document.addEventListener("keydown", (e) => {
  if (e.key === "F2") {
    e.preventDefault();
    abrirModalBuscar();
  } else if (e.key === "F4") {
    e.preventDefault();
    abrirModalCancelamento();
  } else if (e.key === "F8") {
    e.preventDefault();
    abrirModalCliente();
  } else if (e.key === "F9") {
    e.preventDefault();
    iniciarPagamento();
  } else if (e.key === "Escape") {
    fecharTodosModais();
  }
});

// Inicialização
carregarOpcoesPDV();
desenharCarrinho();
