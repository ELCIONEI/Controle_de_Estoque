let imagens = [];
let idxImg = 0;
let intervaloMonitoramento = null;
let usuarioAtual = null;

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
    window.location.href = "/web/pdv.html?v=6";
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
    { key: "liberacoes", texto: "📡 Cancelar Produto", cor: "#27ae60" }
  ];

  modulos.forEach((m) => {
    if (usuario.permissoes[m.key]) {
      const btn = document.createElement("button");
      btn.className = "btn-modulo";
      btn.style.background = m.cor;
      btn.textContent = m.texto;
      btn.onclick = () => {
        if (m.key === "liberacoes") {
          abrirCentralLiberacoes();
        } else if (m.key === "estoque") {
          window.location.href = "/web/estoque.html?v=4";
        } else if (m.key === "rh") {
          window.location.href = "/web/rh.html?v=4";
        } else if (m.key === "compras") {
          window.location.href = "/web/compras.html?v=4";
        } else if (m.key === "vendas") {
          window.location.href = "/web/vendas.html?v=4";
        } else if (m.key === "fornecedores") {
          window.location.href = "/web/fornecedores.html?v=4";
        } else {
          alert(`Módulo '${m.texto}' será conectado no próximo passo!`);
        }
      };
      grid.appendChild(btn);
    }
  });
}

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