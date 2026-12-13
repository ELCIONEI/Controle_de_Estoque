const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.rh) {
  window.location.href = "/";
}

const cargoLogado = (usuario.cargo || "").toLowerCase();
const podeVerCpf = cargoLogado.includes("rh") || cargoLogado.includes("recursos humanos") || cargoLogado.includes("administrador");
if (!podeVerCpf) {
  document.getElementById("btn-revelar-cpf").style.display = "none";
}

let numeroGerado = Math.floor(1000 + Math.random() * 9000);
let matriculaAtualEdicao = "";
let estadoAtualEdicao = "FuncionarioAtivO";
let cpfVisivel = false;
let temCpfAtual = false;
let cargosMap = {};

function trocarAba(aba) {
  document.getElementById("btn-tab-cad").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("btn-tab-edit").classList.toggle("ativa", aba === "edicao");
  document.getElementById("aba-cadastro").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("aba-edicao").classList.toggle("ativa", aba === "edicao");
  if (aba === "edicao") carregarDiretorio();
}

function obterPrefixoCargo(cargo) {
  const c = (cargo || "").trim().toLowerCase();
  if (!c) return "F";
  if (c.includes("admin")) return "ADM-";
  if (c.includes("gerente") && c.includes("rh")) return "RH-";
  if (c.includes("gerente") && c.includes("compra")) return "COM-";
  if (c.includes("gerente")) return "GER-";
  if (c.includes("supervisor")) return "SUP-";
  if (c.includes("assistente")) return "ACO-";
  if (c.includes("comprador")) return "BUY-";
  if (c.includes("estoqu")) return "EST-";
  if (c.includes("conferente")) return "REC-";
  if (c.includes("financeiro")) return "FIN-";
  if (c.includes("operador") || c.includes("caixa")) return "OP-";
  return c[0].toUpperCase() + "-";
}

async function carregarOpcoesRH() {
  const resp = await fetch("/api/rh/opcoes");
  if (!resp.ok) return;
  const { cargos, supervisores } = await resp.json();
  cargosMap = {};

  const selCadCargo = document.getElementById("cad-cargo");
  const selFilCargo = document.getElementById("filtro-cargo");
  const selEditCargo = document.getElementById("edit-cargo");

  selCadCargo.innerHTML = `<option value="">Selecione o Cargo</option>`;
  selFilCargo.innerHTML = `<option value="Todos">Cargo: Todos</option>`;
  selEditCargo.innerHTML = "";

  (cargos || []).forEach((c) => {
    cargosMap[c.nome] = c;
    const tag = c.nivel_aprovacao && c.nivel_aprovacao !== "Nenhum" ? ` (${c.nivel_aprovacao})` : "";
    selCadCargo.innerHTML += `<option value="${c.nome}">${c.nome}${tag}</option>`;
    selFilCargo.innerHTML += `<option value="${c.nome}">${c.nome}</option>`;
    selEditCargo.innerHTML += `<option value="${c.nome}">${c.nome}${tag}</option>`;
  });

  const selCadSup = document.getElementById("cad-supervisor");
  const selEditSup = document.getElementById("edit-supervisor");
  selCadSup.innerHTML = `<option value="">(Opcional) Sem supervisor direto</option>`;
  selEditSup.innerHTML = `<option value="">(Sem supervisor direto)</option>`;

  (supervisores || []).forEach((s) => {
    const label = `${s.nome} (${s.matricula} · ${s.cargo})`;
    selCadSup.innerHTML += `<option value="${s.id}">${label}</option>`;
    selEditSup.innerHTML += `<option value="${s.id}">${label}</option>`;
  });
}

document.getElementById("cad-cargo").addEventListener("change", () => {
  const cargo = document.getElementById("cad-cargo").value;
  document.getElementById("cad-matricula").value = cargo ? `${obterPrefixoCargo(cargo)}${numeroGerado}` : "";
  const info = cargosMap[cargo];
  const box = document.getElementById("info-cargo-cad");
  if (!info) {
    box.textContent = "Selecione um cargo para ver o nível de aprovação L1/L2/L3 e permissões RBAC.";
    return;
  }
  const perms = [];
  if (info.perm_estoque) perms.push("Estoque");
  if (info.perm_compras) perms.push("Compras");
  if (info.perm_rh) perms.push("RH");
  if (info.perm_fornecedores) perms.push("Fornecedores");
  if (info.perm_vendas) perms.push("Vendas");
  if (info.perm_liberacoes) perms.push("Liberações");
  if (info.perm_pdv) perms.push("PDV");
  const lim = info.limite_aprovacao ? ` · Alçada ${info.nivel_aprovacao} até R$ ${Number(info.limite_aprovacao).toLocaleString("pt-BR")}` : "";
  box.innerHTML = `<strong>${info.nome}</strong>${lim} — Permissões RBAC: <em>${perms.join(", ") || "Nenhuma"}</em>`;
});

async function cadastrarFuncionario(e) {
  e.preventDefault();
  const payload = {
    nome: document.getElementById("cad-nome").value.trim(),
    cpf: document.getElementById("cad-cpf").value.trim(),
    cargo: document.getElementById("cad-cargo").value,
    supervisor_id: document.getElementById("cad-supervisor").value,
    email: document.getElementById("cad-email").value.trim(),
    telefone: document.getElementById("cad-telefone").value.trim(),
    senha: document.getElementById("cad-senha").value.trim(),
    matricula: document.getElementById("cad-matricula").value.trim(),
  };

  const resp = await fetch("/api/rh/cadastrar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Erro ao cadastrar funcionário.");

  alert(data.mensagem);
  document.getElementById("form-cadastro-rh").reset();
  numeroGerado = Math.floor(1000 + Math.random() * 9000);
  document.getElementById("cad-matricula").value = "";
  carregarOpcoesRH();
}

async function carregarDiretorio() {
  const busca = document.getElementById("busca-matricula").value.trim();
  const cargo = document.getElementById("filtro-cargo").value;
  const estado = document.getElementById("filtro-estado-rh").value;
  const qs = new URLSearchParams({ busca, cargo, estado });

  const resp = await fetch(`/api/rh/funcionarios?${qs.toString()}`);
  const data = await resp.json();
  const tbody = document.getElementById("tbody-funcionarios");
  const lista = data.funcionarios || [];

  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="centro muted">Nenhum funcionário encontrado.</td></tr>`;
    return;
  }

  tbody.innerHTML = lista
    .map((f) => {
      const ativo = f.estado_grafo === "FuncionarioAtivO";
      return `
        <tr class="${f.matricula === matriculaAtualEdicao ? "selecionada" : ""}" onclick="abrirFichaFuncionario('${f.matricula}')">
          <td class="mono"><strong>${f.matricula}</strong></td>
          <td><strong>${f.nome}</strong><br><small class="muted">${f.email || ""}</small></td>
          <td>${f.cargo}</td>
          <td class="centro">${f.nivel_aprovacao !== "Nenhum" ? `<span class="badge badge-nivel">${f.nivel_aprovacao}</span>` : "--"}</td>
          <td>${f.supervisor}</td>
          <td class="centro">${f.data_admissao || "--"}</td>
          <td class="centro"><span class="badge ${ativo ? "badge-verde" : "badge-cinza"}">${ativo ? "Ativo" : "Desligado"}</span></td>
        </tr>
      `;
    })
    .join("");
}

async function abrirFichaFuncionario(mat) {
  const resp = await fetch(`/api/rh/funcionario/${encodeURIComponent(mat)}`);
  if (!resp.ok) return alert("Funcionário não encontrado.");
  const f = await resp.json();

  matriculaAtualEdicao = f.matricula;
  estadoAtualEdicao = f.estado_grafo;
  temCpfAtual = f.tem_cpf;
  cpfVisivel = false;

  document.getElementById("ficha-funcionario").classList.remove("oculto");
  document.getElementById("fr-id").textContent = f.funcionario_id;
  document.getElementById("fr-mat").textContent = `Matrícula: ${f.matricula}`;
  const ativo = f.estado_grafo === "FuncionarioAtivO";
  const bdg = document.getElementById("fr-estado");
  bdg.textContent = f.estado_grafo;
  bdg.className = `badge ${ativo ? "badge-verde" : "badge-cinza"}`;
  document.getElementById("fr-auditoria").textContent =
    `Admissão: ${f.data_admissao || "--"} · Vendas operadas: ${f.qtd_vendas} · POs criados: ${f.qtd_pos}`;

  document.getElementById("edit-nome").value = f.nome || "";
  document.getElementById("edit-cpf").value = f.cpf_exibicao;
  document.getElementById("edit-cargo").value = f.cargo || "";
  document.getElementById("edit-supervisor").value = f.supervisor_id || "";
  document.getElementById("edit-email").value = f.email || "";
  document.getElementById("edit-telefone").value = f.telefone || "";

  if (podeVerCpf) {
    const btnRev = document.getElementById("btn-revelar-cpf");
    btnRev.disabled = !temCpfAtual;
    btnRev.textContent = "Revelar";
  }

  document.getElementById("btn-excluir").classList.toggle("oculto", !ativo || f.matricula === "admin");
  document.getElementById("btn-reativar").classList.toggle("oculto", ativo);
  document.getElementById("btn-salvar-edicao").disabled = !ativo;
  document.getElementById("btn-resetar-senha").disabled = !ativo;

  const ulHist = document.getElementById("lista-historico-cargos");
  const hist = f.historico_cargos || [];
  if (hist.length) {
    ulHist.innerHTML = hist
      .map((h) => `<li><strong>${h.cargo}</strong> — de ${h.desde || "?"} até ${h.ate || "?"}</li>`)
      .join("");
  } else {
    ulHist.innerHTML = `<li class="muted">Sem mudanças de cargo anteriores registradas.</li>`;
  }
  carregarDiretorio();
}

async function alternarCpf() {
  if (!podeVerCpf || !temCpfAtual || !matriculaAtualEdicao) return;
  const campoCpf = document.getElementById("edit-cpf");
  const btnRev = document.getElementById("btn-revelar-cpf");
  if (!cpfVisivel) {
    const resp = await fetch(`/api/rh/revelar-cpf/${encodeURIComponent(matriculaAtualEdicao)}`);
    if (!resp.ok) return alert("Erro ao descriptografar CPF.");
    const data = await resp.json();
    campoCpf.value = data.cpf;
    btnRev.textContent = "Ocultar";
    cpfVisivel = true;
  } else {
    campoCpf.value = "***.***.***-**";
    btnRev.textContent = "Revelar";
    cpfVisivel = false;
  }
}

async function salvarEdicao() {
  if (!matriculaAtualEdicao) return;
  const payload = {
    nome: document.getElementById("edit-nome").value.trim(),
    cargo: document.getElementById("edit-cargo").value,
    nova_matricula: matriculaAtualEdicao,
    email: document.getElementById("edit-email").value.trim(),
    telefone: document.getElementById("edit-telefone").value.trim(),
    supervisor_id: document.getElementById("edit-supervisor").value,
  };
  if (!payload.nome || !payload.cargo) return alert("Nome e Cargo são obrigatórios.");

  const resp = await fetch(`/api/rh/funcionario/${encodeURIComponent(matriculaAtualEdicao)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao atualizar funcionário.");
  alert(data.mensagem);
  await abrirFichaFuncionario(matriculaAtualEdicao);
}

async function resetarSenha() {
  if (!matriculaAtualEdicao) return;
  const novaSenha = prompt(`Digite a nova senha para ${matriculaAtualEdicao}:`);
  if (novaSenha === null || !novaSenha.trim()) return;
  const resp = await fetch(`/api/rh/resetar-senha/${encodeURIComponent(matriculaAtualEdicao)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ nova_senha: novaSenha.trim() }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Erro ao redefinir senha.");
  alert(data.mensagem);
}

async function excluirFuncionario() {
  if (!matriculaAtualEdicao) return;
  if (!confirm(`Desligar ${matriculaAtualEdicao}? (Never Delete: o histórico de vendas e cargos será preservado no grafo.)`)) {
    return;
  }
  const resp = await fetch(`/api/rh/funcionario/${encodeURIComponent(matriculaAtualEdicao)}`, { method: "DELETE" });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao desligar.");
  alert(data.mensagem);
  await abrirFichaFuncionario(matriculaAtualEdicao);
}

async function reativarFuncionario() {
  if (!matriculaAtualEdicao) return;
  const cargo = document.getElementById("edit-cargo").value;
  const resp = await fetch(`/api/rh/reativar/${encodeURIComponent(matriculaAtualEdicao)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cargo }),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao reativar.");
  alert(data.mensagem);
  await abrirFichaFuncionario(matriculaAtualEdicao);
}

function bloquearEdicao() {
  matriculaAtualEdicao = "";
  document.getElementById("ficha-funcionario").classList.add("oculto");
  carregarDiretorio();
}

document.getElementById("busca-matricula").addEventListener("input", carregarDiretorio);
document.getElementById("filtro-cargo").addEventListener("change", carregarDiretorio);
document.getElementById("filtro-estado-rh").addEventListener("change", carregarDiretorio);

carregarOpcoesRH();
