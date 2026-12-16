let imagens = [];
let idxImg = 0;
let intervaloMonitoramento = null;
let intervaloRelogioPonto = null;
let usuarioAtual = null;
let pontoSessaoAtual = null; // { matricula, senha, cartao_magnetico, sessao_autenticada }

async function iniciarCarrossel() {
  const resp = await fetch("/api/imagens-login");
  const data = await resp.json();
  imagens = data.imagens || [];
  if (imagens.length > 0) {
    trocarFundo();
    setInterval(trocarFundo, 4000);
  }
}

function trocarFundo() {
  const bg = document.getElementById("bg-carrossel");
  bg.style.backgroundImage = `url('${imagens[idxImg]}')`;
  idxImg = (idxImg + 1) % imagens.length;
}

document.getElementById("senha").addEventListener("keydown", (e) => {
  if (e.key === "Enter") fazerLogin();
});

async function fazerLogin() {
  const matricula = document.getElementById("matricula").value.trim();
  const senha = document.getElementById("senha").value.trim();
  const erroEl = document.getElementById("erro-login");
  erroEl.textContent = "";

  if (!matricula || !senha) {
    erroEl.textContent = "Preencha a matrícula e a senha.";
    return;
  }

  const resp = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ matricula, senha })
  });

  if (!resp.ok) {
    const err = await resp.json();
    erroEl.textContent = err.detail || "Falha ao autenticar.";
    return;
  }

  const usuario = await resp.json();
  sessionStorage.setItem("usuario", JSON.stringify(usuario));

  if (usuario.destino === "pdv") {
    window.location.href = "/web/pdv.html?v=8";
  } else {
    abrirDashboard(usuario);
  }
}

function abrirDashboard(usuario) {
  usuarioAtual = usuario;
  document.getElementById("tela-login").style.display = "none";
  document.getElementById("tela-dashboard").style.display = "flex";
  document.getElementById("info-usuario").textContent =
    `${usuario.nome} (${usuario.matricula}) — Permissão: ${usuario.cargo}`;

  const grid = document.getElementById("grid-botoes");
  grid.innerHTML = "";

  const modulos = [
    { key: "estoque", texto: "📦 Controle do Estoque", cor: "#2c3e50" },
    { key: "compras", texto: "🛒 Setor de Compras", cor: "#34495e" },
    { key: "rh", texto: "👥 RH-Registro de Funcionários", cor: "#c0392b" },
    { key: "vendas", texto: "📊 Histórico de Vendas", cor: "#c0392b" },
    { key: "fornecedores", texto: "🚚 Fornecedores", cor: "#9eb816" },
    { key: "liberacoes", texto: "📡 Cancelar Produto", cor: "#27ae60" },
    { key: "merito", texto: "🏆 Painel de Produção", cor: "#8e44ad" },
    { key: "meu_ponto", texto: "⏱️ Meu Ponto ", cor: "#16a085" }
  ];

  modulos.forEach((m) => {
    if (m.key === "meu_ponto" || usuario.permissoes[m.key]) {
      const btn = document.createElement("button");
      btn.className = "btn-modulo";
      btn.style.background = m.cor;
      btn.textContent = m.texto;
      btn.onclick = () => {
        if (m.key === "liberacoes") {
          abrirCentralLiberacoes();
        } else if (m.key === "meu_ponto") {
          abrirModalPonto(true);
        } else if (m.key === "estoque") {
          window.location.href = "/web/estoque.html?v=5";
        } else if (m.key === "rh") {
          window.location.href = "/web/rh.html?v=6";
        } else if (m.key === "compras") {
          window.location.href = "/web/compras.html?v=5";
        } else if (m.key === "vendas") {
          window.location.href = "/web/vendas.html?v=4";
        } else if (m.key === "fornecedores") {
          window.location.href = "/web/fornecedores.html?v=4";
        } else if (m.key === "merito") {
          window.location.href = "/web/merito.html?v=6";
        } else {
          alert(`Módulo '${m.texto}' será conectado no próximo passo!`);
        }
      };
      grid.appendChild(btn);
    }
  });

  atualizarBarraPontoDashboard();
}

async function atualizarBarraPontoDashboard() {
  if (!usuarioAtual) return;
  const barra = document.getElementById("barra-ponto-dash");
  if (!barra) return;
  const resp = await fetch(`/api/ponto/hoje/${encodeURIComponent(usuarioAtual.matricula)}`);
  if (!resp.ok) return;
  const { ponto } = await resp.json();
  if (!ponto) return;

  barra.style.display = "flex";
  if (!ponto.entrada_batida) {
    barra.className = "barra-ponto-dash alerta";
    barra.innerHTML = `
      <div>⏱️ <strong>Ponto de hoje ainda não iniciado</strong> · Previsto: ${ponto.horario_entrada_previsto} · Carga: ${ponto.carga_diaria_texto}</div>
      <div style="display:flex; gap:8px;">
        <button class="btn-ponto-rapido" onclick="registrarEntradaRapida()">🟢 Registrar Entrada Agora</button>
        <button class="btn-ponto-rapido sec" onclick="abrirModalPonto(true)">Ver Cartão</button>
      </div>
    `;
  } else {
    barra.className = "barra-ponto-dash";
    barra.innerHTML = `
      <div>⏱️ <strong>Jornada (${ponto.status_jornada}):</strong> Entrada ${ponto.hora_entrada} · Trabalhado <strong>${ponto.trabalhado_texto} / ${ponto.carga_diaria_texto}</strong> · Banco Mês: <strong>${ponto.banco_horas_mes_texto}</strong></div>
      <button class="btn-ponto-rapido sec" onclick="abrirModalPonto(true)">⏱️ Bater Próximo Ponto</button>
    `;
  }
}

async function registrarEntradaRapida() {
  if (!usuarioAtual) return;
  const resp = await fetch("/api/ponto/bater", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      matricula: usuarioAtual.matricula,
      sessao_autenticada: true,
      tipo_batida: "ENTRADA",
    }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao registrar entrada.");
  alert(data.mensagem);
  atualizarBarraPontoDashboard();
}

// --- RELÓGIO DE PONTO ELETRÔNICO (4 BATIDAS) ---
function atualizarRelogioPontoModal() {
  const agora = new Date();
  const h = document.getElementById("relogio-ponto-agora");
  const d = document.getElementById("relogio-ponto-data");
  if (h) h.textContent = agora.toLocaleTimeString("pt-BR");
  if (d) d.textContent = agora.toLocaleDateString("pt-BR", { weekday: "long", day: "2-digit", month: "long", year: "numeric" });
}

async function abrirModalPonto(usarSessaoLogada) {
  document.getElementById("modal-ponto").style.display = "flex";
  document.getElementById("ponto-erro").textContent = "";
  document.getElementById("ponto-feedback").textContent = "";
  document.getElementById("ponto-obs").value = "";
  atualizarRelogioPontoModal();
  clearInterval(intervaloRelogioPonto);
  intervaloRelogioPonto = setInterval(atualizarRelogioPontoModal, 1000);

  if (usarSessaoLogada && usuarioAtual) {
    document.getElementById("ponto-auth-box").style.display = "none";
    document.getElementById("ponto-painel-box").style.display = "block";
    pontoSessaoAtual = { matricula: usuarioAtual.matricula, sessao_autenticada: true };
    const resp = await fetch(`/api/ponto/hoje/${encodeURIComponent(usuarioAtual.matricula)}`);
    if (resp.ok) {
      const { ponto } = await resp.json();
      renderizarCartaoPonto(ponto);
    }
  } else {
    pontoSessaoAtual = null;
    document.getElementById("ponto-auth-box").style.display = "block";
    document.getElementById("ponto-painel-box").style.display = "none";
    document.getElementById("ponto-mat").value = "";
    document.getElementById("ponto-senha").value = "";
    document.getElementById("ponto-cartao").value = "";
    document.getElementById("ponto-mat").focus();
  }
}

function fecharModalPonto() {
  document.getElementById("modal-ponto").style.display = "none";
  clearInterval(intervaloRelogioPonto);
  intervaloRelogioPonto = null;
  if (usuarioAtual) atualizarBarraPontoDashboard();
}

async function identificarParaPonto() {
  const matricula = document.getElementById("ponto-mat").value.trim();
  const senha = document.getElementById("ponto-senha").value.trim();
  const cartao_magnetico = document.getElementById("ponto-cartao").value.trim();
  const errEl = document.getElementById("ponto-erro");
  errEl.textContent = "";

  if (!cartao_magnetico && (!matricula || !senha)) {
    errEl.textContent = "Informe Matrícula + Senha ou passe o Crachá/Cartão Magnético.";
    return;
  }

  const resp = await fetch("/api/ponto/consultar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ matricula, senha, cartao_magnetico }),
  });
  const data = await resp.json();
  if (!resp.ok) {
    errEl.textContent = data.detail || "Falha ao identificar funcionário.";
    return;
  }

  pontoSessaoAtual = { matricula: data.ponto.matricula, senha, cartao_magnetico, sessao_autenticada: false };
  document.getElementById("ponto-auth-box").style.display = "none";
  document.getElementById("ponto-painel-box").style.display = "block";
  renderizarCartaoPonto(data.ponto);
}

function renderizarCartaoPonto(p) {
  if (!p) return;
  document.getElementById("pt-nome").textContent = `${p.nome} (${p.matricula})`;
  document.getElementById("pt-cargo").textContent = `${p.cargo} · Previsto: ${p.horario_entrada_previsto}`;
  document.getElementById("pt-carga-info").textContent = `Carga contratual: ${p.carga_diaria_texto}/dia`;

  const bh = document.getElementById("pt-banco-mes");
  bh.textContent = `Banco Mês: ${p.banco_horas_mes_texto}`;
  bh.className = `pill-banco ${p.banco_horas_mes_min < 0 ? "neg" : ""}`;

  document.getElementById("pt-trab-txt").textContent = `Trabalhado hoje: ${p.trabalhado_texto} (${p.progresso_pct}%)`;
  document.getElementById("pt-rest-txt").textContent =
    p.minutos_restantes > 0 ? `Faltam: ${p.restantes_texto}` : `✅ Carga cumprida!`;
  document.getElementById("pt-progresso-fill").style.width = `${p.progresso_pct}%`;

  const setBat = (cardId, valId, val) => {
    document.getElementById(valId).textContent = val || "--:--";
    document.getElementById(cardId).classList.toggle("registrada", Boolean(val));
  };
  setBat("card-b1", "b-entrada", p.hora_entrada);
  setBat("card-b2", "b-sai-int", p.hora_saida_intervalo);
  setBat("card-b3", "b-ret-int", p.hora_retorno_intervalo);
  setBat("card-b4", "b-saida", p.hora_saida);

  const acoes = document.getElementById("ponto-acoes");
  if (p.proxima_batida === "ENTRADA") {
    acoes.innerHTML = `<button class="btn-batida" onclick="executarBatidaPonto('ENTRADA')">🟢 Registrar Entrada</button>`;
  } else if (p.proxima_batida === "SAIDA_INTERVALO") {
    acoes.innerHTML = `
      <button class="btn-batida intervalo" onclick="executarBatidaPonto('SAIDA_INTERVALO')">☕ Sair para Intervalo</button>
      ${p.pode_sair_direto ? `<button class="btn-batida sec" onclick="executarBatidaPonto('SAIDA')">🔴 Encerrar Sem Intervalo</button>` : ""}
    `;
  } else if (p.proxima_batida === "RETORNO_INTERVALO") {
    acoes.innerHTML = `<button class="btn-batida retorno" onclick="executarBatidaPonto('RETORNO_INTERVALO')">🔁 Retornar do Intervalo</button>`;
  } else if (p.proxima_batida === "SAIDA") {
    acoes.innerHTML = `<button class="btn-batida saida" onclick="executarBatidaPonto('SAIDA')">🔴 Registrar Saída Final</button>`;
  } else {
    acoes.innerHTML = `<div style="width:100%; text-align:center; color:#2ecc71; font-weight:bold; padding:8px;">✅ Jornada de hoje concluída (${p.trabalhado_texto} · Saldo: ${p.saldo_dia_texto})</div>`;
  }
}

async function executarBatidaPonto(tipoBatida, confirmarAntecipada = false) {
  if (!pontoSessaoAtual) return;
  const fb = document.getElementById("ponto-feedback");
  fb.textContent = "Gravando batida no Neo4j...";
  fb.style.color = "#cbd5e1";

  const resp = await fetch("/api/ponto/bater", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...pontoSessaoAtual,
      tipo_batida: tipoBatida,
      observacao: document.getElementById("ponto-obs").value.trim(),
      confirmar_saida_antecipada: confirmarAntecipada,
    }),
  });
  const data = await resp.json();
  if (!resp.ok) {
    fb.textContent = data.detail || "Erro ao registrar batida.";
    fb.style.color = "#ff6b6b";
    return;
  }

  if (data.aviso_antecipada) {
    fb.textContent = "";
    if (confirm(data.mensagem)) {
      await executarBatidaPonto(tipoBatida, true);
    }
    return;
  }

  fb.textContent = data.mensagem;
  fb.style.color = "#2ecc71";
  document.getElementById("ponto-obs").value = "";
  if (data.ponto) renderizarCartaoPonto(data.ponto);
}

["ponto-senha", "ponto-cartao"].forEach((id) => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("keydown", (e) => { if (e.key === "Enter") identificarParaPonto(); });
});

// --- CENTRAL DE LIBERAÇÕES ---
function abrirCentralLiberacoes() {
  document.getElementById("modal-liberacoes").style.display = "flex";
  verificarSolicitacoes();
  intervaloMonitoramento = setInterval(verificarSolicitacoes, 2000);
}

function fecharCentralLiberacoes() {
  document.getElementById("modal-liberacoes").style.display = "none";
  if (intervaloMonitoramento) {
    clearInterval(intervaloMonitoramento);
    intervaloMonitoramento = null;
  }
}

async function verificarSolicitacoes() {
  const resp = await fetch("/api/cancelamento/pendentes");
  const data = await resp.json();
  const lista = data.solicitacoes || [];

  const box = document.getElementById("box-pedido");

  // Oculta os botões antigos globais, caso ainda existam no HTML
  const btnAprovar = document.getElementById("btn-aprovar");
  const btnNegar = document.getElementById("btn-negar");
  if (btnAprovar) btnAprovar.style.display = "none";
  if (btnNegar) btnNegar.style.display = "none";

  if (lista.length > 0) {
    box.className = "box-pedido pendente";
    box.innerHTML = lista.map((pedido) => `
      <div class="item-cancelamento" style="border: 1px solid #f39c12; border-radius: 8px; padding: 12px; margin-bottom: 10px; width: 100%; text-align: left; box-sizing: border-box;">
        <strong style="color:#f39c12; display:block; margin-bottom:6px;">PEDIDO DE CANCELAMENTO</strong>
        <div><strong>Terminal:</strong> ${pedido.caixa}</div>
        <div><strong>Operador:</strong> ${pedido.nome_operador} (${pedido.matricula_operador})</div>
        <div><strong>Item Nº:</strong> ${String(pedido.item_seq).padStart(3, "0")} — <strong>Produto:</strong> ${pedido.produto}</div>
        <div style="display:flex; gap:8px; margin-top:10px;">
          <button onclick="responderPedido('${pedido.id}', 'APROVADO')" style="flex:1; background:#27ae60; color:#fff; border:none; padding:8px; border-radius:6px; cursor:pointer; font-weight:bold;">Aprovar</button>
          <button onclick="responderPedido('${pedido.id}', 'NEGADO')" style="flex:1; background:#c0392b; color:#fff; border:none; padding:8px; border-radius:6px; cursor:pointer; font-weight:bold;">Negar</button>
        </div>
      </div>
    `).join("");
  } else {
    box.className = "box-pedido";
    box.textContent = "Nenhuma solicitação pendente no momento.";
  }
}

async function responderPedido(reqId, decisao) {
  await fetch(`/api/cancelamento/responder/${reqId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      status: decisao,
      autorizado_por: usuarioAtual ? usuarioAtual.nome : "Admin"
    })
  });
  verificarSolicitacoes();
}

function fazerLogout() {
  sessionStorage.removeItem("usuario");
  window.location.reload();
}

// Restaura sessão se o usuário voltar de outra página
const sessaoSalva = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (sessaoSalva && sessaoSalva.destino === "dashboard") {
  abrirDashboard(sessaoSalva);
}

iniciarCarrossel();