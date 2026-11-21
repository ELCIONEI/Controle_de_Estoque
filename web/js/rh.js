const usuario = JSON.parse(sessionStorage.getItem("usuario") || "null");
if (!usuario || !usuario.permissoes?.rh) {
  window.location.href = "/";
}

const cargoLogado = (usuario.cargo || "").toLowerCase();
const podeVerCpf = cargoLogado.includes("rh") || cargoLogado.includes("recursos humanos");

if (!podeVerCpf) {
  document.getElementById("btn-revelar-cpf").style.display = "none";
}

let numeroGerado = Math.floor(1000 + Math.random() * 9000);
let matriculaAtualEdicao = "";
let cpfVisivel = false;
let temCpfAtual = false;

function trocarAba(aba) {
  document.getElementById("btn-tab-cad").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("btn-tab-edit").classList.toggle("ativa", aba === "edicao");
  document.getElementById("aba-cadastro").classList.toggle("ativa", aba === "cadastro");
  document.getElementById("aba-edicao").classList.toggle("ativa", aba === "edicao");
}

function obterPrefixoCargo(cargo) {
  const c = cargo.trim().toLowerCase();
  if (!c) return "F";
  if (c.includes("gerente")) return "G";
  if (c.includes("admin")) return "A";
  if (c.includes("estoque")) return "E";
  if (c.includes("operador") || c.includes("caixa")) return "O";
  return c[0].toUpperCase();
}

document.getElementById("cad-cargo").addEventListener("input", () => {
  const cargo = document.getElementById("cad-cargo").value.trim();
  const campoMat = document.getElementById("cad-matricula");
  campoMat.value = cargo ? `${obterPrefixoCargo(cargo)}${numeroGerado}` : "";
});

async function cadastrarFuncionario(e) {
  e.preventDefault();
  const nome = document.getElementById("cad-nome").value.trim();
  const cpf = document.getElementById("cad-cpf").value.trim();
  const cargo = document.getElementById("cad-cargo").value.trim();
  const senha = document.getElementById("cad-senha").value.trim();
  const matricula = document.getElementById("cad-matricula").value.trim() || `${obterPrefixoCargo(cargo)}${numeroGerado}`;

  const resp = await fetch("/api/rh/cadastrar", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ matricula, nome, cpf, cargo, senha })
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Erro ao cadastrar funcionário.");
    return;
  }

  alert(data.mensagem);
  document.getElementById("form-cadastro-rh").reset();
  numeroGerado = Math.floor(1000 + Math.random() * 9000);
  document.getElementById("cad-matricula").value = "";
}

document.getElementById("busca-matricula").addEventListener("keydown", (e) => {
  if (e.key === "Enter") pesquisarFuncionario();
});

async function pesquisarFuncionario() {
  const mat = document.getElementById("busca-matricula").value.trim();
  if (!mat) return;

  const resp = await fetch(`/api/rh/funcionario/${encodeURIComponent(mat)}`);
  if (!resp.ok) {
    alert("Nenhum funcionário encontrado com essa matrícula.");
    bloquearEdicao();
    return;
  }

  const f = await resp.json();
  matriculaAtualEdicao = f.matricula;
  temCpfAtual = f.tem_cpf;
  cpfVisivel = false;

  document.getElementById("edit-nome").disabled = false;
  document.getElementById("edit-cargo").disabled = false;
  document.getElementById("edit-nome").value = f.nome || "";
  document.getElementById("edit-cargo").value = f.cargo || "";
  document.getElementById("edit-cpf").value = f.cpf_exibicao;

  if (podeVerCpf) {
    const btnRev = document.getElementById("btn-revelar-cpf");
    btnRev.disabled = !temCpfAtual;
    btnRev.textContent = "Revelar";
  }

  document.getElementById("btn-salvar-edicao").disabled = false;
  document.getElementById("btn-resetar-senha").disabled = false;
  document.getElementById("btn-excluir").disabled = false;
}

async function alternarCpf() {
  if (!podeVerCpf || !temCpfAtual || !matriculaAtualEdicao) return;
  const campoCpf = document.getElementById("edit-cpf");
  const btnRev = document.getElementById("btn-revelar-cpf");

  if (!cpfVisivel) {
    const resp = await fetch(`/api/rh/revelar-cpf/${encodeURIComponent(matriculaAtualEdicao)}`);
    if (!resp.ok) {
      alert("Erro ao descriptografar CPF.");
      return;
    }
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
  const nome = document.getElementById("edit-nome").value.trim();
  const cargo = document.getElementById("edit-cargo").value.trim();

  if (!nome || !cargo) {
    alert("Nome e Cargo não podem ficar vazios.");
    return;
  }

  let novaMatricula = "admin";
  if (matriculaAtualEdicao.toLowerCase() !== "admin") {
    const digitos = matriculaAtualEdicao.replace(/\D/g, "") || String(Math.floor(1000 + Math.random() * 9000));
    novaMatricula = `${obterPrefixoCargo(cargo)}${digitos}`;
  }

  const resp = await fetch(`/api/rh/funcionario/${encodeURIComponent(matriculaAtualEdicao)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ nome, cargo, nova_matricula: novaMatricula })
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Falha ao atualizar funcionário.");
    return;
  }

  alert(data.mensagem);
  bloquearEdicao();
}

async function resetarSenha() {
  if (!matriculaAtualEdicao) return;
  const nome = document.getElementById("edit-nome").value.trim();
  const novaSenha = prompt(`Digite a nova senha para ${nome} (${matriculaAtualEdicao}):`);
  if (novaSenha === null) return;
  if (!novaSenha.trim()) {
    alert("A nova senha não pode ficar vazia.");
    return;
  }

  const resp = await fetch(`/api/rh/resetar-senha/${encodeURIComponent(matriculaAtualEdicao)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ nova_senha: novaSenha.trim() })
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Erro ao redefinir senha.");
    return;
  }
  alert(data.mensagem);
}

async function excluirFuncionario() {
  if (!matriculaAtualEdicao) return;
  const nome = document.getElementById("edit-nome").value.trim();
  if (!confirm(`Tem certeza que deseja excluir o registro de ${nome} (${matriculaAtualEdicao})?\nEsta ação não pode ser desfeita.`)) {
    return;
  }

  const resp = await fetch(`/api/rh/funcionario/${encodeURIComponent(matriculaAtualEdicao)}`, {
    method: "DELETE"
  });

  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Falha ao excluir funcionário.");
    return;
  }
  alert(data.mensagem);
  bloquearEdicao();
}

function bloquearEdicao() {
  matriculaAtualEdicao = "";
  temCpfAtual = false;
  cpfVisivel = false;
  document.getElementById("busca-matricula").value = "";
  ["edit-nome", "edit-cpf", "edit-cargo"].forEach((id) => {
    const el = document.getElementById(id);
    el.value = "";
    el.disabled = true;
  });
  if (podeVerCpf) {
    const btnRev = document.getElementById("btn-revelar-cpf");
    btnRev.disabled = true;
    btnRev.textContent = "Revelar";
  }
  document.getElementById("btn-salvar-edicao").disabled = true;
  document.getElementById("btn-resetar-senha").disabled = true;
  document.getElementById("btn-excluir").disabled = true;
  document.getElementById("busca-matricula").focus();
}