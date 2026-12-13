import os
import uuid
import io
import base64
import qrcode
import shutil
from typing import List, Optional
from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from database import ConexaoNeo4j

app = FastAPI(title="Markt-Plus — Sistema de Gestão")
db = ConexaoNeo4j()

@app.middleware("http")
async def desabilitar_cache_web(request: Request, call_next):
    """Impede o navegador de segurar telas HTML/CSS/JS antigas no cache."""
    response = await call_next(request)
    path = request.url.path
    if path == "/" or (path.startswith("/web/") and path.endswith((".html", ".css", ".js"))):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

# Garante que as pastas existam
os.makedirs("web", exist_ok=True)
os.makedirs("imagens_login", exist_ok=True)
os.makedirs("imagens_produtos", exist_ok=True)

# Disponibiliza arquivos estáticos e imagens para o navegador
app.mount("/web", StaticFiles(directory="web"), name="web")
app.mount("/imagens_login", StaticFiles(directory="imagens_login"), name="imagens_login")
app.mount("/imagens_produtos", StaticFiles(directory="imagens_produtos"), name="imagens_produtos")

# --- MODELOS DE DADOS ---
class LoginRequest(BaseModel):
    matricula: str
    senha: str

class ItemVenda(BaseModel):
    codigo_barras: str
    nome: str
    preco: float
    quantidade: Optional[int] = 1

class FinalizarVendaRequest(BaseModel):
    matricula_operador: str
    forma_pagamento: str
    total: float
    itens: List[ItemVenda]
    num_caixa: Optional[str] = "Caixa 01"
    cliente_id: Optional[str] = "CLI-000"

class ValidarGerenteRequest(BaseModel):
    senha: Optional[str] = ""
    cartao_magnetico: Optional[str] = ""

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

    # Regras como dados: le permissoes direto do no (:Cargo) no Neo4j, com fallback por nome do cargo
    eh_admin = "administrador" in cargo_lower
    eh_operador = (
        bool(usuario.get("perm_pdv"))
        and not bool(usuario.get("perm_liberacoes"))
        and not bool(usuario.get("perm_estoque"))
        and not eh_admin
    )
    if usuario.get("perm_estoque") is not None:
        permissoes = {
            "estoque": bool(usuario.get("perm_estoque")),
            "compras": bool(usuario.get("perm_compras")),
            "rh": bool(usuario.get("perm_rh")),
            "fornecedores": bool(usuario.get("perm_fornecedores")),
            "vendas": bool(usuario.get("perm_vendas")),
            "liberacoes": bool(usuario.get("perm_liberacoes")),
        }
    else:
        eh_gerente = "gerente" in cargo_lower or eh_admin
        eh_gerente_rh = ("gerente" in cargo_lower and "rh" in cargo_lower) or eh_admin
        eh_estoque = "estoque" in cargo_lower or eh_admin
        permissoes = {
            "estoque": eh_estoque,
            "compras": eh_gerente_rh,
            "rh": eh_gerente_rh,
            "fornecedores": eh_gerente_rh,
            "vendas": eh_gerente,
            "liberacoes": eh_gerente,
        }

    return {
        "matricula": usuario["matricula"],
        "nome": usuario["nome"],
        "cargo": cargo,
        "destino": "pdv" if eh_operador else "dashboard",
        "permissoes": permissoes,
    }

# --- ROTAS DO PDV ---
@app.get("/api/pdv/opcoes")
def opcoes_pdv_web():
    dados = db.listar_opcoes_pdv()
    dados["limite_qtd_sem_gerente"] = int(os.getenv("PDV_LIMITE_QTD_SEM_GERENTE", "10"))
    return dados

@app.get("/api/pdv/buscar")
def buscar_produtos_pdv_web(q: str = ""):
    produtos = db.pesquisar_produtos_pdv(q.strip())
    for p in produtos:
        caminho = p.get("caminho_imagem") or ""
        p["imagem_url"] = ("/" + caminho.replace("\\", "/")) if (caminho and os.path.exists(caminho)) else ""
    return {"produtos": produtos}

@app.get("/api/pdv/produto/{codigo_barras}")
def buscar_produto_pdv(codigo_barras: str):
    produto = db.buscar_produto_pdv(codigo_barras.strip())
    if not produto:
        raise HTTPException(status_code=404, detail=f"Produto {codigo_barras} não localizado.")
    caminho = produto.get("caminho_imagem") or ""
    produto["imagem_url"] = ("/" + caminho.replace("\\", "/")) if (caminho and os.path.exists(caminho)) else ""
    return produto

@app.post("/api/pdv/validar-gerente")
def validar_gerente(dados: ValidarGerenteRequest):
    aut = db.validar_autorizacao_gerente(
        senha_gerente=(dados.senha or "").strip(),
        cartao_magnetico=(dados.cartao_magnetico or "").strip(),
    )
    if not aut:
        raise HTTPException(
            status_code=403,
            detail="Credencial ou cartão magnético inválido, ou funcionário sem permissão de Gerente/Supervisor."
        )
    return {
        "autorizado": True,
        "nome_gerente": aut["nome"],
        "matricula_gerente": aut["matricula"],
        "cargo_gerente": aut["cargo"],
        "metodo": aut["metodo"],
    }

@app.get("/api/pdv/qrcode-pix")
def gerar_qrcode_pix(valor: float):
    payload_pix = f"00020126360014br.gov.bcb.pix0114+55119999999995204000053039865405{valor:.2f}5802BR5910Markt-Plus6008Brasilia62070503***6304"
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
        cliente_id=dados.cliente_id or "CLI-000",
    )
    if not cupom:
        raise HTTPException(status_code=500, detail="Falha ao gravar a venda no Neo4j.")

    return {"cupom": cupom, "mensagem": "Venda registrada e estoque atualizado."}

# --- ROTAS DE CANCELAMENTO REMOTO (Persistido no Grafo Neo4j com Auditoria) ---
@app.post("/api/cancelamento/solicitar")
def solicitar_cancelamento(dados: SolicitacaoCancelamentoRequest):
    pedido = db.solicitar_cancelamento_item(
        dados.caixa,
        dados.item_seq,
        dados.produto,
        dados.matricula_operador.strip(),
        (dados.nome_operador or "").strip(),
    )
    if not pedido:
        raise HTTPException(status_code=500, detail="Falha ao registrar solicitacao no Neo4j.")
    return pedido

@app.get("/api/cancelamento/pendentes")
def listar_cancelamentos_pendentes():
    """Usado pela Central de Liberacoes para listar todos os pedidos em aberto no grafo"""
    return {"solicitacoes": db.listar_cancelamentos_pendentes()}

@app.get("/api/cancelamento/status/{req_id}")
def status_cancelamento_por_id(req_id: str):
    """Usado por cada PDV para acompanhar o estado do seu pedido no grafo"""
    pedido = db.buscar_cancelamento_por_id(req_id)
    if not pedido:
        raise HTTPException(status_code=404, detail="Solicitação não encontrada.")
    return {"solicitacao": pedido}

@app.post("/api/cancelamento/responder/{req_id}")
def responder_cancelamento(req_id: str, dados: RespostaCancelamentoRequest):
    pedido = db.responder_cancelamento_item(req_id, dados.status, dados.autorizado_por)
    if not pedido:
        raise HTTPException(status_code=404, detail="Solicitação não encontrada.")
    return pedido

@app.delete("/api/cancelamento/limpar/{req_id}")
def limpar_cancelamento(req_id: str):
    """Never Delete Nodes: mantem o registro auditavel no grafo apos a decisao."""
    return {"limpo": True}

# --- ROTAS DE ESTOQUE (Normalizadas no padrao Markt-Plus) ---
class AtualizarProdutoRequest(BaseModel):
    nome: str
    preco: float
    quantidade: int
    validade: Optional[str] = ""
    peso_ml: Optional[str] = ""
    fabricante: Optional[str] = ""
    custo_unitario: Optional[float] = None
    estoque_minimo: Optional[int] = None
    setor: Optional[str] = None
    fornecedor_id: Optional[str] = None

class AlterarStatusProdutoRequest(BaseModel):
    descontinuar: bool

class AdicionarLoteRequest(BaseModel):
    numero_lote: Optional[str] = ""
    quantidade: int
    data_fabricacao: Optional[str] = ""
    data_validade: Optional[str] = ""
    preco_compra: Optional[float] = None
    preco_venda: Optional[float] = None

class IniciarPromocaoLoteRequest(BaseModel):
    preco_promocional: float
    motivo: Optional[str] = ""

@app.get("/api/estoque/opcoes")
def opcoes_catalogo_estoque():
    return db.listar_opcoes_catalogo()

@app.get("/api/estoque/produtos")
def pesquisar_produtos_estoque(busca: str = "", setor: str = "Todos", estado: str = "Todos"):
    produtos = db.pesquisar_produtos_catalogo(busca.strip(), setor.strip(), estado.strip())
    for p in produtos:
        caminho = p.get("caminho_imagem") or ""
        p["imagem_url"] = ("/" + caminho.replace("\\", "/")) if (caminho and os.path.exists(caminho)) else ""
    return {"produtos": produtos}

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
    custo_unitario: str = Form("0"),
    estoque_minimo: int = Form(15),
    fornecedor_id: str = Form(""),
    numero_lote: str = Form(""),
    data_fabricacao: str = Form(""),
    imagem: Optional[UploadFile] = File(None),
):
    codigo = codigo_barras.strip()
    if not fornecedor_id or not fornecedor_id.strip():
        raise HTTPException(
            status_code=400,
            detail="Fornecedor Principal é obrigatório para vincular o produto à reposição consolidada (1 PO/Fornecedor)."
        )
    if db.buscar_produto_pdv(codigo):
        raise HTTPException(
            status_code=409,
            detail=f"O código de barras {codigo} já está cadastrado. Use a aba 'Pesquisar / Editar Produto'."
        )

    try:
        preco_float = float(preco.replace(",", "."))
        custo_float = float((custo_unitario or "0").replace(",", "."))
    except ValueError:
        raise HTTPException(status_code=400, detail="Preço ou custo unitário inválido.")

    caminho_final = ""
    if imagem and imagem.filename:
        extensao = os.path.splitext(imagem.filename)[1]
        caminho_final = os.path.join("imagens_produtos", f"{codigo}{extensao}")
        with open(caminho_final, "wb") as buffer:
            shutil.copyfileobj(imagem.file, buffer)

    resultado = db.cadastrar_produto(
        codigo,
        nome.strip(),
        preco_float,
        validade.strip(),
        peso_ml.strip(),
        fabricante.strip(),
        setor,
        quantidade,
        caminho_final,
        custo_unitario=custo_float,
        estoque_minimo=estoque_minimo,
        fornecedor_id=fornecedor_id.strip(),
        numero_lote=numero_lote.strip(),
        data_fabricacao=data_fabricacao.strip(),
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao gravar produto no Neo4j.")

    lote_gerado = resultado[0].get("numero_lote") or ""
    return {
        "mensagem": f"Produto '{nome}' cadastrado no grafo com isótopos de estoque e lote {lote_gerado}!",
        "produto_id": resultado[0].get("produto_id"),
        "numero_lote": lote_gerado,
    }

@app.post("/api/estoque/produto/{codigo_barras}/lotes")
def adicionar_lote_web(codigo_barras: str, dados: AdicionarLoteRequest):
    res = db.adicionar_lote_produto(
        codigo_barras.strip(),
        (dados.numero_lote or "").strip(),
        dados.quantidade,
        (dados.data_fabricacao or "").strip(),
        (dados.data_validade or "").strip(),
        preco_compra=dados.preco_compra,
        preco_venda=dados.preco_venda,
    )
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return {"mensagem": f"Lote {res['numero_lote']} adicionado! Estoque atualizado para {res['novo_estoque']}.", **res}

@app.post("/api/estoque/lote/{lote_id}/promocao/iniciar")
def iniciar_promocao_lote_web(lote_id: str, dados: IniciarPromocaoLoteRequest):
    res = db.iniciar_promocao_lote(lote_id.strip(), dados.preco_promocional, (dados.motivo or "").strip())
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return res

@app.post("/api/estoque/lote/{lote_id}/promocao/encerrar")
def encerrar_promocao_lote_web(lote_id: str):
    res = db.encerrar_promocao_lote(lote_id.strip())
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return res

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
        custo_unitario=dados.custo_unitario,
        estoque_minimo=dados.estoque_minimo,
        setor=dados.setor,
        fornecedor_id=dados.fornecedor_id,
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao atualizar produto.")
    return {"mensagem": "Produto e isótopos de estoque atualizados com sucesso!"}

@app.patch("/api/estoque/produto/{codigo_barras}/status")
def alterar_status_produto_web(codigo_barras: str, dados: AlterarStatusProdutoRequest):
    res = db.alterar_status_produto(codigo_barras.strip(), dados.descontinuar)
    if not res:
        raise HTTPException(status_code=404, detail="Produto não localizado.")
    acao = "descontinuado" if dados.descontinuar else "reativado"
    return {"mensagem": f"Produto {acao} com sucesso (estado: {res['estado_grafo']}).", **res}

# --- ROTAS DE RH (FUNCIONÁRIOS — Never Delete + Histórico de Cargos) ---
class CadastrarFuncionarioRequest(BaseModel):
    matricula: str
    nome: str
    cpf: str
    cargo: str
    senha: str
    email: Optional[str] = ""
    telefone: Optional[str] = ""
    supervisor_id: Optional[str] = ""

class EditarFuncionarioRequest(BaseModel):
    nome: str
    cargo: str
    nova_matricula: str
    email: Optional[str] = ""
    telefone: Optional[str] = ""
    supervisor_id: Optional[str] = ""

class ResetarSenhaRequest(BaseModel):
    nova_senha: str

class ReativarFuncionarioRequest(BaseModel):
    cargo: Optional[str] = ""

@app.get("/api/rh/opcoes")
def opcoes_rh_web():
    return db.listar_cargos_e_supervisores()

@app.get("/api/rh/funcionarios")
def listar_funcionarios_web(busca: str = "", estado: str = "Ativo", cargo: str = "Todos"):
    return {"funcionarios": db.listar_funcionarios(busca.strip(), estado.strip(), cargo.strip())}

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
        cpf=dados.cpf.strip(),
        email=(dados.email or "").strip(),
        telefone=(dados.telefone or "").strip(),
        supervisor_id=(dados.supervisor_id or "").strip(),
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao gravar funcionário no banco.")

    return {
        "mensagem": f"Funcionário '{dados.nome.strip()}' registrado no grafo! Matrícula: {dados.matricula.strip()}"
    }

@app.get("/api/rh/funcionario/{matricula}")
def buscar_funcionario_web(matricula: str):
    func = db.buscar_funcionario_detalhado(matricula.strip())
    if not func:
        raise HTTPException(status_code=404, detail="Nenhum funcionário encontrado com essa matrícula.")

    tem_cpf = bool(func.get("cpf_criptografado"))
    return {
        "funcionario_id": func["funcionario_id"],
        "matricula": func["matricula"],
        "nome": func["nome"],
        "cargo": func["cargo"],
        "nivel_aprovacao": func["nivel_aprovacao"],
        "cargo_desde": func["cargo_desde"],
        "email": func["email"],
        "telefone": func["telefone"],
        "data_admissao": func["data_admissao"],
        "supervisor_id": func["supervisor_id"],
        "supervisor_nome": func["supervisor_nome"],
        "estado_grafo": func["estado_grafo"],
        "historico_cargos": func["historico_cargos"],
        "qtd_vendas": func["qtd_vendas"],
        "qtd_pos": func["qtd_pos"],
        "tem_cpf": tem_cpf,
        "cpf_exibicao": "***.***.***-**" if tem_cpf else "Não cadastrado",
    }

@app.get("/api/rh/revelar-cpf/{matricula}")
def revelar_cpf_web(matricula: str):
    func = db.buscar_funcionario_detalhado(matricula.strip())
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
        matricula_antiga=matricula_antiga.strip(),
        email=(dados.email or "").strip(),
        telefone=(dados.telefone or "").strip(),
        supervisor_id=(dados.supervisor_id or "").strip(),
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao atualizar funcionário.")

    msg = (
        f"Dados atualizados! Nova Matrícula: {dados.nova_matricula.strip()}"
        if dados.nova_matricula.strip() != matricula_antiga.strip()
        else "Dados e histórico de cargo atualizados com sucesso!"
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
        raise HTTPException(status_code=403, detail="O usuário 'admin' principal não pode ser desligado.")
    db.excluir_funcionario(matricula.strip())
    return {"mensagem": "Funcionário desligado (movido para FuncionarioDesligadO, histórico preservado)."}

@app.post("/api/rh/reativar/{matricula}")
def reativar_funcionario_web(matricula: str, dados: ReativarFuncionarioRequest):
    res = db.reativar_funcionario(matricula.strip(), (dados.cargo or "").strip())
    if not res:
        raise HTTPException(status_code=404, detail="Funcionário desligado não encontrado.")
    return {"mensagem": "Funcionário reativado em FuncionarioAtivO!", **res}

# --- ROTAS DE COMPRAS & PEDIDOS DE COMPRA (Ciclo Markt-Plus L1/L2/L3) ---
class AtualizarMinimoRequest(BaseModel):
    novo_minimo: int

class ItemPORequest(BaseModel):
    codigo_barras: str
    quantidade: int
    recomendada: Optional[int] = None
    custo_unitario: float

class CriarPORequest(BaseModel):
    fornecedor_id: str
    matricula_criador: str
    justificativa: str
    prioritario: Optional[bool] = False
    itens: List[ItemPORequest]

class LoteRecebimentoRequest(BaseModel):
    codigo_barras: str
    numero_lote: Optional[str] = ""
    data_fabricacao: Optional[str] = ""
    data_validade: Optional[str] = ""
    preco_venda: Optional[float] = None

class DecidirPORequest(BaseModel):
    acao: str  # aprovar | rejeitar | submeter | receber | pagar | cancelar
    matricula_usuario: str
    motivo: Optional[str] = ""
    lotes: Optional[List[LoteRecebimentoRequest]] = None

class ResubmeterPORequest(BaseModel):
    matricula_criador: str
    justificativa: str
    itens: List[ItemPORequest]

class AlterarFaixasRequest(BaseModel):
    matricula_usuario: str
    l1: float
    l2: float
    l3: float
    justificativa: str

@app.get("/api/compras/produtos")
def listar_produtos_compras_web(busca: str = "", estado: str = "Todos"):
    produtos = db.listar_produtos_compras(busca.strip(), estado.strip())
    return {"produtos": produtos}

@app.get("/api/compras/recomendacoes")
def recomendar_reposicao_web():
    return {
        "fornecedores": db.recomendar_reposicao_por_fornecedor(),
        "faixas": db.obter_faixas_aprovacao(),
    }

@app.put("/api/compras/estoque-minimo/{codigo_barras}")
def atualizar_minimo_web(codigo_barras: str, dados: AtualizarMinimoRequest):
    if dados.novo_minimo < 0:
        raise HTTPException(status_code=400, detail="O estoque mínimo não pode ser negativo.")
    resultado = db.atualizar_estoque_minimo(codigo_barras.strip(), dados.novo_minimo)
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao atualizar o estoque mínimo no Neo4j.")
    return {"mensagem": "Estoque mínimo atualizado e estado do produto recalculado!"}

@app.get("/api/compras/faixas")
def faixas_aprovacao_web():
    return {
        "faixas": db.obter_faixas_aprovacao(),
        "historico": db.listar_historico_politicas(),
    }

@app.put("/api/compras/faixas")
def alterar_faixas_web(dados: AlterarFaixasRequest):
    res = db.alterar_faixas_aprovacao(
        dados.matricula_usuario.strip(),
        dados.l1,
        dados.l2,
        dados.l3,
        dados.justificativa.strip(),
    )
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return res

@app.get("/api/compras/pos")
def listar_pos_web(estado: str = "Todos", busca: str = ""):
    return {
        "pos": db.listar_pedidos_compra(estado.strip(), busca.strip()),
        "faixas": db.obter_faixas_aprovacao(),
    }

@app.post("/api/compras/pos")
def criar_po_web(dados: CriarPORequest):
    itens = [it.model_dump() for it in dados.itens]
    res = db.criar_pedido_compra(
        dados.fornecedor_id.strip(),
        dados.matricula_criador.strip(),
        dados.justificativa.strip(),
        itens,
        prioritario=bool(dados.prioritario),
    )
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return {"mensagem": f"Pedido {res['po_number']} criado em {res['estado']}!", **res}

@app.post("/api/compras/pos/{po_number}/resubmeter")
def resubmeter_po_web(po_number: str, dados: ResubmeterPORequest):
    itens = [it.model_dump() for it in dados.itens]
    res = db.resubmeter_pedido_compra(
        po_number.strip(),
        dados.matricula_criador.strip(),
        dados.justificativa.strip(),
        itens,
    )
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return {"mensagem": f"Novo pedido {res['po_number']} criado como resubmissão de {po_number} (HAS_PREVIOUS_PO)!", **res}

@app.post("/api/compras/pos/{po_number}/decidir")
def decidir_po_web(po_number: str, dados: DecidirPORequest):
    lotes_list = [lt.model_dump() for lt in dados.lotes] if dados.lotes else None
    res = db.decidir_pedido_compra(
        po_number.strip(),
        dados.acao.strip(),
        dados.matricula_usuario.strip(),
        (dados.motivo or "").strip(),
        lotes=lotes_list,
    )
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return res

# --- ROTAS DE HISTÓRICO DE VENDAS & AUDITORIA DE CANCELAMENTOS ---
@app.get("/api/vendas/opcoes")
def opcoes_e_kpis_vendas_web():
    return db.obter_opcoes_e_kpis_vendas()

@app.get("/api/vendas/historico")
def listar_vendas_web(busca: str = "", caixa: str = "Todos", pagamento: str = "Todos", estado: str = "Todos"):
    vendas = db.listar_historico_vendas(busca.strip(), caixa.strip(), pagamento.strip(), estado.strip())
    return {"vendas": vendas}

@app.get("/api/vendas/cupom/{cupom}")
def listar_itens_cupom_web(cupom: str):
    itens = db.listar_itens_cupom(cupom.strip())
    if not itens:
        raise HTTPException(status_code=404, detail="Nenhum item encontrado para este cupom.")
    return {"itens": itens}

@app.patch("/api/vendas/cupom/{cupom}/cancelar")
def cancelar_venda_web(cupom: str):
    res = db.cancelar_venda(cupom.strip())
    if not res:
        raise HTTPException(status_code=404, detail="Venda concluída não encontrada para cancelamento.")
    return {"mensagem": f"Venda {cupom} movida para VendaCanceladA (Never Delete).", **res}

@app.get("/api/vendas/cancelamentos")
def listar_auditoria_cancelamentos_web(estado: str = "Todos"):
    return {"cancelamentos": db.listar_auditoria_cancelamentos(estado.strip())}

# --- ROTAS DE FORNECEDORES (Normalizados: Contato + Endereço + Ativo/Inativo) ---
class CadastrarFornecedorRequest(BaseModel):
    cnpj: str
    razao_social: Optional[str] = ""
    nome_fantasia: str
    telefone: Optional[str] = ""
    email: Optional[str] = ""
    setor: str
    contato_nome: Optional[str] = ""
    contato_cargo: Optional[str] = ""
    site: Optional[str] = ""
    prazo_entrega: Optional[int] = 3
    logradouro: Optional[str] = ""
    cidade: Optional[str] = ""
    uf: Optional[str] = ""
    cep: Optional[str] = ""

class AlterarStatusFornecedorRequest(BaseModel):
    ativar: bool

@app.post("/api/fornecedores/cadastrar")
def cadastrar_fornecedor_web(dados: CadastrarFornecedorRequest):
    if not dados.cnpj.strip() or not dados.nome_fantasia.strip() or not dados.setor.strip():
        raise HTTPException(
            status_code=400,
            detail="Preencha pelo menos o CNPJ, Nome Fantasia e Setor!"
        )

    resultado = db.cadastrar_fornecedor(
        dados.cnpj.strip(),
        (dados.razao_social or "").strip(),
        dados.nome_fantasia.strip(),
        (dados.telefone or "").strip(),
        (dados.email or "").strip(),
        dados.setor.strip(),
        contato_nome=(dados.contato_nome or "").strip(),
        contato_cargo=(dados.contato_cargo or "").strip(),
        site=(dados.site or "").strip(),
        prazo_entrega=dados.prazo_entrega or 3,
        logradouro=(dados.logradouro or "").strip(),
        cidade=(dados.cidade or "").strip(),
        uf=(dados.uf or "").strip(),
        cep=(dados.cep or "").strip(),
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao gravar fornecedor no Neo4j.")

    return {
        "mensagem": f"Fornecedor '{dados.nome_fantasia.strip()}' salvo no grafo (Contato + Endereço + Setor)!"
    }

@app.get("/api/fornecedores/listar")
def listar_fornecedores_web(busca: str = "", setor: str = "Todos", estado: str = "Ativo"):
    fornecedores = db.listar_fornecedores(busca.strip(), setor.strip(), estado.strip())
    return {"fornecedores": fornecedores}

@app.get("/api/fornecedores/{fornecedor_id}")
def buscar_fornecedor_web(fornecedor_id: str):
    f = db.buscar_fornecedor_detalhado(fornecedor_id.strip())
    if not f:
        raise HTTPException(status_code=404, detail="Fornecedor não encontrado.")
    return f

@app.patch("/api/fornecedores/{fornecedor_id}/status")
def alterar_status_fornecedor_web(fornecedor_id: str, dados: AlterarStatusFornecedorRequest):
    res = db.alterar_status_fornecedor(fornecedor_id.strip(), dados.ativar)
    if not res:
        raise HTTPException(status_code=404, detail="Fornecedor não encontrado.")
    acao = "reativado" if dados.ativar else "inativado"
    return {"mensagem": f"Fornecedor {acao} ({res['estado_grafo']}).", **res}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("web_server:app", host="0.0.0.0", port=8000, reload=True)