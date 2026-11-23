import os
import uuid
import io
import base64
import qrcode
import shutil
from typing import List, Optional
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from database import ConexaoNeo4j

app = FastAPI(title="Sistema Administrativo Web")
db = ConexaoNeo4j()

# Garante que as pastas existam
os.makedirs("web", exist_ok=True)
os.makedirs("imagens_login", exist_ok=True)
os.makedirs("imagens_produtos", exist_ok=True)

# Disponibiliza arquivos estáticos e imagens para o navegador
app.mount("/web", StaticFiles(directory="web"), name="web")
app.mount("/imagens_login", StaticFiles(directory="imagens_login"), name="imagens_login")
app.mount("/imagens_produtos", StaticFiles(directory="imagens_produtos"), name="imagens_produtos")

# Estado em memória para solicitações de cancelamento remoto entre PDV e Central
solicitacoes_cancelamento = {}


# --- MODELOS DE DADOS ---
class LoginRequest(BaseModel):
    matricula: str
    senha: str

class ItemVenda(BaseModel):
    codigo_barras: str
    nome: str
    preco: float

class FinalizarVendaRequest(BaseModel):
    matricula_operador: str
    forma_pagamento: str
    total: float
    itens: List[ItemVenda]
    num_caixa: Optional[str] = "Caixa 01"

class ValidarGerenteRequest(BaseModel):
    senha: str

class SolicitacaoCancelamentoRequest(BaseModel):
    caixa: str
    item_seq: int
    produto: str
    matricula_operador: str
    nome_operador: Optional[str] = ""

class RespostaCancelamentoRequest(BaseModel):
    status: str  # "APROVADO" ou "NEGADO"
    autorizado_por: str


# --- ROTAS PRINCIPAIS E LOGIN ---
@app.get("/")
def abrir_sistema():
    return FileResponse("web/index.html")


@app.get("/api/imagens-login")
def listar_imagens_login():
    extensoes = (".png", ".jpg", ".jpeg", ".webp")
    arquivos = [
        f"/imagens_login/{arq}"
        for arq in os.listdir("imagens_login")
        if arq.lower().endswith(extensoes)
    ]
    return {"imagens": arquivos}


@app.post("/api/login")
def autenticar(dados: LoginRequest):
    usuario = db.buscar_funcionario(dados.matricula.strip())
    if not usuario or not db.verificar_senha(dados.senha.strip(), usuario["senha"]):
        raise HTTPException(status_code=401, detail="Matrícula ou senha incorretos.")

    cargo = usuario["cargo"] or ""
    cargo_lower = cargo.lower()

    eh_operador = "operador" in cargo_lower and "gerente" not in cargo_lower
    eh_admin = "administrador" in cargo_lower
    eh_gerente = "gerente" in cargo_lower or eh_admin
    eh_gerente_rh = ("gerente" in cargo_lower and "rh" in cargo_lower) or eh_admin
    eh_estoque = "estoque" in cargo_lower or eh_admin

    return {
        "matricula": usuario["matricula"],
        "nome": usuario["nome"],
        "cargo": cargo,
        "destino": "pdv" if eh_operador else "dashboard",
        "permissoes": {
            "estoque": eh_estoque,
            "compras": eh_gerente_rh,
            "rh": eh_gerente_rh,
            "fornecedores": eh_gerente_rh,
            "vendas": eh_gerente,
            "liberacoes": eh_gerente,
        },
    }


# --- ROTAS DO PDV ---
@app.get("/api/pdv/produto/{codigo_barras}")
def buscar_produto_pdv(codigo_barras: str):
    produto = db.buscar_produto_pdv(codigo_barras.strip())
    if not produto:
        raise HTTPException(status_code=404, detail=f"Produto {codigo_barras} não localizado.")
    return produto


@app.post("/api/pdv/validar-gerente")
def validar_gerente(dados: ValidarGerenteRequest):
    nome_gerente = db.validar_autorizacao_gerente(dados.senha.strip())
    if not nome_gerente:
        raise HTTPException(status_code=403, detail="Credencial inválida ou sem permissão de Gerente.")
    return {"autorizado": True, "nome_gerente": nome_gerente}


@app.get("/api/pdv/qrcode-pix")
def gerar_qrcode_pix(valor: float):
    payload_pix = f"00020126360014br.gov.bcb.pix0114+55119999999995204000053039865405{valor:.2f}5802BR5916Supermercado6008Brasilia62070503***6304"
    img = qrcode.make(payload_pix)
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    img_base64 = base64.b64encode(buffer.getvalue()).decode("utf-8")
    return {"qrcode": f"data:image/png;base64,{img_base64}"}


@app.post("/api/pdv/finalizar")
def finalizar_venda(dados: FinalizarVendaRequest):
    if not dados.itens or dados.total <= 0:
        raise HTTPException(status_code=400, detail="O carrinho está vazio.")

    lista_itens = [item.model_dump() for item in dados.itens]
    cupom = db.registrar_venda(
        dados.matricula_operador,
        dados.forma_pagamento,
        dados.total,
        lista_itens,
        dados.num_caixa,
    )
    if not cupom:
        raise HTTPException(status_code=500, detail="Falha ao gravar a venda no Neo4j.")

    return {"cupom": cupom, "mensagem": "Venda registrada e estoque atualizado."}


# --- ROTAS DE CANCELAMENTO REMOTO ---
@app.post("/api/cancelamento/solicitar")
def solicitar_cancelamento(dados: SolicitacaoCancelamentoRequest):
    req_id = str(uuid.uuid4())[:8]

    # Se o frontend não enviar o nome, busca automaticamente no Neo4j pela matrícula
    nome = (dados.nome_operador or "").strip()
    if not nome and dados.matricula_operador:
        func = db.buscar_funcionario(dados.matricula_operador.strip())
        if func:
            nome = func["nome"]

    pedido = {
        "id": req_id,
        "caixa": dados.caixa,
        "item_seq": dados.item_seq,
        "produto": dados.produto,
        "matricula_operador": dados.matricula_operador,
        "nome_operador": nome or "Não identificado",
        "status": "PENDENTE",
        "autorizado_por": "",
    }
    solicitacoes_cancelamento[req_id] = pedido
    return pedido


@app.get("/api/cancelamento/pendentes")
def listar_cancelamentos_pendentes():
    """Usado pela Central de Liberações para listar todos os pedidos em aberto"""
    pendentes = [
        p for p in solicitacoes_cancelamento.values()
        if p["status"] == "PENDENTE"
    ]
    return {"solicitacoes": pendentes}


@app.get("/api/cancelamento/status/{req_id}")
def status_cancelamento_por_id(req_id: str):
    """Usado por cada PDV para acompanhar apenas o seu próprio pedido"""
    pedido = solicitacoes_cancelamento.get(req_id)
    if not pedido:
        raise HTTPException(status_code=404, detail="Solicitação não encontrada.")
    return {"solicitacao": pedido}


@app.post("/api/cancelamento/responder/{req_id}")
def responder_cancelamento(req_id: str, dados: RespostaCancelamentoRequest):
    pedido = solicitacoes_cancelamento.get(req_id)
    if not pedido:
        raise HTTPException(status_code=404, detail="Solicitação não encontrada.")
    pedido["status"] = dados.status
    pedido["autorizado_por"] = dados.autorizado_por
    return pedido


@app.delete("/api/cancelamento/limpar/{req_id}")
def limpar_cancelamento(req_id: str):
    solicitacoes_cancelamento.pop(req_id, None)
    return {"limpo": True}

# --- ROTAS DE ESTOQUE ---
class AtualizarProdutoRequest(BaseModel):
    nome: str
    preco: float
    quantidade: int
    validade: Optional[str] = ""
    peso_ml: Optional[str] = ""
    fabricante: Optional[str] = ""


@app.post("/api/estoque/cadastrar")
async def cadastrar_produto_web(
    codigo_barras: str = Form(...),
    nome: str = Form(...),
    preco: str = Form(...),
    quantidade: int = Form(...),
    validade: str = Form(""),
    peso_ml: str = Form(""),
    fabricante: str = Form(""),
    setor: str = Form(...),
    imagem: Optional[UploadFile] = File(None),
):
    codigo = codigo_barras.strip()
    if db.buscar_produto_pdv(codigo):
        raise HTTPException(
            status_code=409,
            detail=f"O código de barras {codigo} já está cadastrado. Use a aba 'Pesquisar / Editar Produto'."
        )

    try:
        preco_float = float(preco.replace(",", "."))
    except ValueError:
        raise HTTPException(status_code=400, detail="Preço inválido.")

    caminho_final = ""
    if imagem and imagem.filename:
        extensao = os.path.splitext(imagem.filename)[1]
        caminho_final = os.path.join("imagens_produtos", f"{codigo}{extensao}")
        with open(caminho_final, "wb") as buffer:
            shutil.copyfileobj(imagem.file, buffer)

    resultado = db.cadastrar_produto(
        codigo, nome.strip(), preco_float, validade.strip(),
        peso_ml.strip(), fabricante.strip(), setor, quantidade, caminho_final
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao gravar produto no Neo4j.")

    return {"mensagem": f"Produto '{nome}' cadastrado com sucesso!"}


@app.get("/api/estoque/produto/{codigo_barras}")
def buscar_produto_estoque(codigo_barras: str):
    produto = db.buscar_produto_completo(codigo_barras.strip())
    if not produto:
        raise HTTPException(status_code=404, detail="Produto não cadastrado.")

    caminho = produto.get("caminho_imagem") or ""
    if caminho and os.path.exists(caminho):
        produto["imagem_url"] = "/" + caminho.replace("\\", "/")
    else:
        produto["imagem_url"] = ""
    return produto


@app.put("/api/estoque/produto/{codigo_barras}")
def atualizar_produto_estoque(codigo_barras: str, dados: AtualizarProdutoRequest):
    resultado = db.atualizar_produto_existente(
        codigo_barras.strip(),
        dados.nome.strip(),
        dados.preco,
        dados.validade.strip(),
        dados.peso_ml.strip(),
        dados.fabricante.strip(),
        dados.quantidade,
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao atualizar produto.")
    return {"mensagem": "Produto atualizado com sucesso!"}

# --- ROTAS DE RH (FUNCIONÁRIOS) ---
class CadastrarFuncionarioRequest(BaseModel):
    matricula: str
    nome: str
    cpf: str
    cargo: str
    senha: str

class EditarFuncionarioRequest(BaseModel):
    nome: str
    cargo: str
    nova_matricula: str

class ResetarSenhaRequest(BaseModel):
    nova_senha: str


@app.post("/api/rh/cadastrar")
def cadastrar_funcionario_web(dados: CadastrarFuncionarioRequest):
    if not db.validar_cpf(dados.cpf):
        raise HTTPException(status_code=400, detail="O CPF informado não é válido. Verifique os números.")

    existente = db.buscar_funcionario_por_cpf(dados.cpf)
    if existente:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Este CPF já está cadastrado para {existente['nome']} "
                f"(Matrícula: {existente['matricula']} | Cargo: {existente['cargo']}). "
                "Um funcionário não pode ter duas funções."
            )
        )

    resultado = db.cadastrar_funcionario(
        dados.matricula.strip(),
        dados.nome.strip(),
        dados.senha.strip(),
        dados.cargo.strip(),
        cpf=dados.cpf.strip()
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao gravar funcionário no banco.")

    return {
        "mensagem": f"Funcionário '{dados.nome.strip()}' registrado! Matrícula: {dados.matricula.strip()}"
    }


@app.get("/api/rh/funcionario/{matricula}")
def buscar_funcionario_web(matricula: str):
    func = db.buscar_funcionario(matricula.strip())
    if not func:
        raise HTTPException(status_code=404, detail="Nenhum funcionário encontrado com essa matrícula.")

    tem_cpf = bool(func.get("cpf_criptografado"))
    return {
        "matricula": func["matricula"],
        "nome": func["nome"],
        "cargo": func["cargo"],
        "tem_cpf": tem_cpf,
        "cpf_exibicao": "***.***.***-**" if tem_cpf else "Não cadastrado"
    }


@app.get("/api/rh/revelar-cpf/{matricula}")
def revelar_cpf_web(matricula: str):
    func = db.buscar_funcionario(matricula.strip())
    if not func or not func.get("cpf_criptografado"):
        raise HTTPException(status_code=404, detail="CPF não encontrado.")
    cpf_real = db.descriptografar_cpf(func["cpf_criptografado"])
    if not cpf_real:
        raise HTTPException(status_code=500, detail="Erro ao descriptografar o CPF.")
    return {"cpf": cpf_real}


@app.put("/api/rh/funcionario/{matricula_antiga}")
def editar_funcionario_web(matricula_antiga: str, dados: EditarFuncionarioRequest):
    resultado = db.cadastrar_funcionario(
        dados.nova_matricula.strip(),
        dados.nome.strip(),
        None,
        dados.cargo.strip(),
        matricula_antiga=matricula_antiga.strip()
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao atualizar funcionário.")

    msg = (
        f"Dados atualizados! Nova Matrícula: {dados.nova_matricula.strip()}"
        if dados.nova_matricula.strip() != matricula_antiga.strip()
        else "Dados do funcionário atualizados com sucesso!"
    )
    return {"mensagem": msg}


@app.post("/api/rh/resetar-senha/{matricula}")
def resetar_senha_web(matricula: str, dados: ResetarSenhaRequest):
    if not dados.nova_senha.strip():
        raise HTTPException(status_code=400, detail="A nova senha não pode ficar vazia.")
    resultado = db.resetar_senha_funcionario(matricula.strip(), dados.nova_senha.strip())
    if not resultado:
        raise HTTPException(status_code=500, detail="Não foi possível redefinir a senha.")
    return {"mensagem": "Senha redefinida com sucesso!"}


@app.delete("/api/rh/funcionario/{matricula}")
def excluir_funcionario_web(matricula: str):
    if matricula.strip().lower() == "admin":
        raise HTTPException(status_code=403, detail="O usuário 'admin' principal não pode ser excluído.")
    db.excluir_funcionario(matricula.strip())
    return {"mensagem": "Funcionário excluído do sistema."}

# --- ROTAS DE COMPRAS ---
class AtualizarMinimoRequest(BaseModel):
    novo_minimo: int


@app.get("/api/compras/produtos")
def listar_produtos_compras_web(busca: str = ""):
    produtos = db.listar_produtos_compras(busca.strip())
    return {"produtos": produtos}


@app.put("/api/compras/estoque-minimo/{codigo_barras}")
def atualizar_minimo_web(codigo_barras: str, dados: AtualizarMinimoRequest):
    if dados.novo_minimo < 0:
        raise HTTPException(status_code=400, detail="O estoque mínimo não pode ser negativo.")
    resultado = db.atualizar_estoque_minimo(codigo_barras.strip(), dados.novo_minimo)
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao atualizar o estoque mínimo no Neo4j.")
    return {"mensagem": "Estoque mínimo atualizado com sucesso!"}

# --- ROTAS DE HISTÓRICO DE VENDAS ---
@app.get("/api/vendas/historico")
def listar_vendas_web(busca: str = ""):
    vendas = db.listar_historico_vendas(busca.strip())
    return {"vendas": vendas}


@app.get("/api/vendas/cupom/{cupom}")
def listar_itens_cupom_web(cupom: str):
    itens = db.listar_itens_cupom(cupom.strip())
    if not itens:
        raise HTTPException(status_code=404, detail="Nenhum item encontrado para este cupom.")
    return {"itens": itens}

# --- ROTAS DE FORNECEDORES ---
class CadastrarFornecedorRequest(BaseModel):
    cnpj: str
    razao_social: Optional[str] = ""
    nome_fantasia: str
    telefone: Optional[str] = ""
    email: Optional[str] = ""
    setor: str


@app.post("/api/fornecedores/cadastrar")
def cadastrar_fornecedor_web(dados: CadastrarFornecedorRequest):
    if not dados.cnpj.strip() or not dados.nome_fantasia.strip() or not dados.setor.strip():
        raise HTTPException(
            status_code=400,
            detail="Preencha pelo menos o CNPJ, Nome Fantasia e Setor!"
        )

    resultado = db.cadastrar_fornecedor(
        dados.cnpj.strip(),
        dados.razao_social.strip(),
        dados.nome_fantasia.strip(),
        dados.telefone.strip(),
        dados.email.strip(),
        dados.setor.strip(),
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao gravar fornecedor no Neo4j.")

    return {
        "mensagem": f"Fornecedor '{dados.nome_fantasia.strip()}' cadastrado no setor {dados.setor.strip()}!"
    }


@app.get("/api/fornecedores/listar")
def listar_fornecedores_web(busca: str = "", setor: str = "Todos"):
    fornecedores = db.listar_fornecedores(busca.strip(), setor.strip())
    return {"fornecedores": fornecedores}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("web_server:app", host="0.0.0.0", port=8000, reload=True)