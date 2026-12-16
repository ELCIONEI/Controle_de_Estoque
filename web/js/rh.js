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

const PERM_KEYS = ["estoque", "compras", "rh", "fornecedores", "vendas", "liberacoes", "merito"];

function _permsPadraoCargo(nomeCargo) {
  const info = cargosMap[nomeCargo];
  if (!info) {
    return { estoque: false, compras: false, rh: false, fornecedores: false, vendas: false, liberacoes: false, merito: false };
  }
  return {
    estoque: Boolean(info.perm_estoque),
    compras: Boolean(info.perm_compras),
    rh: Boolean(info.perm_rh),
    fornecedores: Boolean(info.perm_fornecedores),
    vendas: Boolean(info.perm_vendas),
    liberacoes: Boolean(info.perm_liberacoes),
    merito: Boolean(info.perm_merito),
  };
}

function preencherPermsUI(prefixo, perms) {
  PERM_KEYS.forEach((k) => {
    const el = document.getElementById(`${prefixo}-perm-${k}`);
    if (el) el.checked = Boolean(perms?.[k]);
  });
  atualizarBadgePermUI(prefixo);
}

function lerPermsUI(prefixo) {
  const out = {};
  PERM_KEYS.forEach((k) => {
    const el = document.getElementById(`${prefixo}-perm-${k}`);
    out[k] = Boolean(el?.checked);
  });
  return out;
}

function atualizarBadgePermUI(prefixo) {
  const cargo = document.getElementById(`${prefixo}-cargo`)?.value || "";
  const padrao = _permsPadraoCargo(cargo);
  const atual = lerPermsUI(prefixo);
  const custom = Boolean(cargo) && PERM_KEYS.some((k) => atual[k] !== padrao[k]);
  const bdg = document.getElementById(`badge-perm-${prefixo}`);
  if (!bdg) return;
  if (custom) {
    bdg.textContent = "🟠 Customizado (exceção individual)";
    bdg.className = "badge badge-custom";
  } else {
    bdg.textContent = "🟢 Padrão do cargo";
    bdg.className = "badge badge-verde";
  }
}

function restaurarPermsUI(prefixo) {
  const cargo = document.getElementById(`${prefixo}-cargo`)?.value || "";
  preencherPermsUI(prefixo, _permsPadraoCargo(cargo));
}

document.getElementById("cad-cargo").addEventListener("change", () => {
  const cargo = document.getElementById("cad-cargo").value;
  document.getElementById("cad-matricula").value = cargo ? `${obterPrefixoCargo(cargo)}${numeroGerado}` : "";
  const selCarga = document.getElementById("cad-carga");
  if (selCarga && cargo) {
    selCarga.value = cargo.toLowerCase().includes("operador") ? "360" : "480";
  }
  preencherPermsUI("cad", _permsPadraoCargo(cargo));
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
  if (info.perm_merito) perms.push("Busca Avançada & Mérito");
  if (info.perm_pdv) perms.push("PDV");
  const lim = info.limite_aprovacao ? ` · Alçada ${info.nivel_aprovacao} até R$ ${Number(info.limite_aprovacao).toLocaleString("pt-BR")}` : "";
  box.innerHTML = `<strong>${info.nome}</strong>${lim} — Padrão do cargo: <em>${perms.join(", ") || "Nenhuma"}</em>`;
});

document.getElementById("edit-cargo").addEventListener("change", () => {
  atualizarBadgePermUI("edit");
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
    carga_horaria_diaria_min: parseInt(document.getElementById("cad-carga").value || "480"),
    horario_entrada_previsto: document.getElementById("cad-horario-ent").value || "08:00",
    data_nascimento: document.getElementById("cad-dn").value.trim(),
    genero: document.getElementById("cad-genero").value,
    estado_civil: document.getElementById("cad-estado-civil").value,
    naturalidade: document.getElementById("cad-naturalidade").value.trim(),
    permissoes: lerPermsUI("cad"),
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
  document.getElementById("edit-carga").value = String(f.carga_horaria_diaria_min || 480);
  document.getElementById("edit-horario-ent").value = f.horario_entrada_previsto || "08:00";
  document.getElementById("edit-dn").value = f.data_nascimento || "";
  document.getElementById("edit-genero").value = f.genero || "";
  document.getElementById("edit-estado-civil").value = f.estado_civil || "";
  document.getElementById("edit-naturalidade").value = f.naturalidade || "";
  preencherPermsUI("edit", f.permissoes || _permsPadraoCargo(f.cargo));

  const ulDep = document.getElementById("lista-dependentes");
  const deps = f.dependentes || [];
  if (deps.length) {
    ulDep.innerHTML = deps
      .map((d) => {
        const idadeTxt = d.idade !== null && d.idade !== undefined ? ` · <strong>${d.idade} ano(s)</strong>` : "";
        const dnTxt = d.data_nascimento ? ` (Nasc: ${d.data_nascimento})` : "";
        return `
          <li>
            <span><strong>${d.nome}</strong> — ${d.parentesco}${idadeTxt}${dnTxt}</span>
            <button type="button" class="btn-dep-del" onclick="removerDependenteUI('${d.id}')">Remover</button>
          </li>
        `;
      })
      .join("");
  } else {
    ulDep.innerHTML = `<li class="muted">Nenhum dependente cadastrado.</li>`;
  }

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
    carga_horaria_diaria_min: parseInt(document.getElementById("edit-carga").value || "480"),
    horario_entrada_previsto: document.getElementById("edit-horario-ent").value || "08:00",
    data_nascimento: document.getElementById("edit-dn").value.trim(),
    genero: document.getElementById("edit-genero").value,
    estado_civil: document.getElementById("edit-estado-civil").value,
    naturalidade: document.getElementById("edit-naturalidade").value.trim(),
    permissoes: lerPermsUI("edit"),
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

async function adicionarDependenteUI() {
  if (!matriculaAtualEdicao) return;
  const payload = {
    nome: document.getElementById("dep-nome").value.trim(),
    parentesco: document.getElementById("dep-parentesco").value,
    data_nascimento: document.getElementById("dep-dn").value.trim(),
    genero: document.getElementById("dep-genero").value,
  };
  if (!payload.nome) return alert("Informe o nome completo do dependente.");
  const resp = await fetch(`/api/rh/funcionario/${encodeURIComponent(matriculaAtualEdicao)}/dependentes`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await resp.json();
  if (!resp.ok) return alert(data.detail || "Falha ao adicionar dependente.");
  document.getElementById("dep-nome").value = "";
  document.getElementById("dep-dn").value = "";
  await abrirFichaFuncionario(matriculaAtualEdicao);
}

async function removerDependenteUI(depId) {
  if (!confirm("Remover este dependente do cadastro?")) return;
  const resp = await fetch(`/api/rh/dependentes/${encodeURIComponent(depId)}`, { method: "DELETE" });
  if (!resp.ok) return alert("Falha ao remover dependente.");
  await abrirFichaFuncionario(matriculaAtualEdicao);
}

document.getElementById("busca-matricula").addEventListener("input", carregarDiretorio);
document.getElementById("filtro-cargo").addEventListener("change", carregarDiretorio);
document.getElementById("filtro-estado-rh").addEventListener("change", carregarDiretorio);

carregarOpcoesRH();
