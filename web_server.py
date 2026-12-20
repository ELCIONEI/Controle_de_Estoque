import os
import uuid
import io
import csv
import asyncio
import base64
import qrcode
import shutil
from contextlib import asynccontextmanager
from typing import List, Optional
from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from database import ConexaoNeo4j, RETENCAO_PDV_MESES
from agente_grafo import AgenteGrafoMarktPlus

db = ConexaoNeo4j()
agente_ia = AgenteGrafoMarktPlus(db)


async def _rotina_retencao_pdv_loop():
    """Executa expurgo automatico de 12 meses dos PDVs uma vez a cada 24h."""
    while True:
        try:
            res = await asyncio.to_thread(
                db.executar_expurgo_retencao_pdv,
                RETENCAO_PDV_MESES,
                "AUTOMATICO",
                "Sistema (Retencao 12M)",
            )
            if res.get("executado"):
                print(f"[RETENCAO 12M] {res['mensagem']}")
        except Exception as e:
            print(f"[RETENCAO 12M] Aviso na verificacao automatica: {e}")
        await asyncio.sleep(86400)


@asynccontextmanager
async def _lifespan(app_instance: FastAPI):
    os.makedirs("arquivos_expurgados_pdv", exist_ok=True)
    task = asyncio.create_task(_rotina_retencao_pdv_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Markt-Plus — Sistema de Gestão", lifespan=_lifespan)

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
    desconto: Optional[float] = 0.0

class CadastrarClienteClubeRequest(BaseModel):
    nome: str
    documento: str
    nivel_fidelidade: Optional[str] = "Bronze"
    desconto_pct: Optional[float] = None
    telefone: Optional[str] = ""
    email: Optional[str] = ""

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
            "merito": bool(usuario.get("perm_merito")),
            "pdv": eh_operador,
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
            "merito": eh_gerente,
        }

    return {
        "matricula": usuario["matricula"],
        "nome": usuario["nome"],
        "cargo": cargo,
        "destino": "pdv" if eh_operador else "dashboard",
        "permissoes": permissoes,
        "ponto_hoje": db.consultar_ponto_hoje(usuario["matricula"]),
    }

# --- ROTAS DO RELÓGIO DE PONTO ELETRÔNICO (4 BATIDAS + CARGA HORÁRIA + BANCO DE HORAS) ---
class ConsultarPontoRequest(BaseModel):
    matricula: Optional[str] = ""
    senha: Optional[str] = ""
    cartao_magnetico: Optional[str] = ""

class BaterPontoRequest(BaseModel):
    matricula: Optional[str] = ""
    senha: Optional[str] = ""
    cartao_magnetico: Optional[str] = ""
    sessao_autenticada: Optional[bool] = False
    tipo_batida: Optional[str] = ""  # ENTRADA | SAIDA_INTERVALO | RETORNO_INTERVALO | SAIDA
    observacao: Optional[str] = ""
    confirmar_saida_antecipada: Optional[bool] = False

@app.post("/api/ponto/consultar")
def consultar_ponto_totem_web(dados: ConsultarPontoRequest):
    aut = db.autenticar_para_ponto(
        matricula=(dados.matricula or "").strip(),
        senha=(dados.senha or "").strip(),
        cartao_magnetico=(dados.cartao_magnetico or "").strip(),
    )
    if not aut:
        raise HTTPException(status_code=401, detail="Matrícula/senha ou cartão magnético inválido, ou funcionário desligado.")
    ponto = db.consultar_ponto_hoje(aut["matricula"])
    return {"autenticado": True, "metodo": aut["metodo"], "ponto": ponto}

@app.get("/api/ponto/hoje/{matricula}")
def consultar_ponto_sessao_web(matricula: str):
    ponto = db.consultar_ponto_hoje(matricula.strip())
    if not ponto:
        raise HTTPException(status_code=404, detail="Funcionário ativo não localizado.")
    return {"ponto": ponto}

@app.post("/api/ponto/bater")
def bater_ponto_web(dados: BaterPontoRequest):
    if dados.sessao_autenticada and (dados.matricula or "").strip():
        mat_alvo = dados.matricula.strip()
    else:
        aut = db.autenticar_para_ponto(
            matricula=(dados.matricula or "").strip(),
            senha=(dados.senha or "").strip(),
            cartao_magnetico=(dados.cartao_magnetico or "").strip(),
        )
        if not aut:
            raise HTTPException(status_code=401, detail="Matrícula/senha ou cartão magnético inválido para bater ponto.")
        mat_alvo = aut["matricula"]

    res = db.registrar_batida_ponto(
        mat_alvo,
        tipo_batida=(dados.tipo_batida or "").strip(),
        observacao=(dados.observacao or "").strip(),
        confirmar_saida_antecipada=bool(dados.confirmar_saida_antecipada),
    )
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return res

# --- ROTAS DO PDV ---
@app.get("/api/pdv/opcoes")
def opcoes_pdv_web():
    dados = db.listar_opcoes_pdv()
    dados["limite_qtd_sem_gerente"] = int(os.getenv("PDV_LIMITE_QTD_SEM_GERENTE", "10"))
    return dados

@app.post("/api/pdv/clientes")
def cadastrar_cliente_clube_web(dados: CadastrarClienteClubeRequest):
    res = db.cadastrar_cliente_clube(
        dados.nome,
        dados.documento,
        nivel_fidelidade=dados.nivel_fidelidade or "Bronze",
        desconto_pct=dados.desconto_pct,
        telefone=dados.telefone or "",
        email=dados.email or "",
    )
    if "erro" in res:
        status = 409 if "cliente_existente" in res else 400
        raise HTTPException(status_code=status, detail=res["erro"])
    return {
        "mensagem": f"Cliente Clube '{res['nome']}' ({res['fidelidade']} · {res['desconto_pct']:.0f}% de desconto) cadastrado com sucesso!",
        "cliente": res,
    }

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

    ok_pdv, _, motivo_pdv = db.verificar_permissao_pdv(dados.matricula_operador.strip())
    if not ok_pdv:
        raise HTTPException(status_code=403, detail=motivo_pdv)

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
    matricula_usuario: Optional[str] = ""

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
    matricula_usuario: str = Form(""),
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
        matricula_usuario=matricula_usuario.strip(),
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
        matricula_usuario=(dados.matricula_usuario or "").strip(),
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
    return {"mensagem": "Produto atualizado com sucesso!"}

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
    carga_horaria_diaria_min: Optional[int] = None
    horario_entrada_previsto: Optional[str] = ""
    genero: Optional[str] = ""
    estado_civil: Optional[str] = ""
    naturalidade: Optional[str] = ""
    data_nascimento: Optional[str] = ""
    permissoes: Optional[dict] = None
    restaurar_permissoes_cargo: Optional[bool] = False

class EditarFuncionarioRequest(BaseModel):
    nome: str
    cargo: str
    nova_matricula: str
    email: Optional[str] = ""
    telefone: Optional[str] = ""
    supervisor_id: Optional[str] = ""
    carga_horaria_diaria_min: Optional[int] = None
    horario_entrada_previsto: Optional[str] = ""
    genero: Optional[str] = ""
    estado_civil: Optional[str] = ""
    naturalidade: Optional[str] = ""
    data_nascimento: Optional[str] = ""
    permissoes: Optional[dict] = None
    restaurar_permissoes_cargo: Optional[bool] = False

class DependenteRequest(BaseModel):
    nome: str
    parentesco: str
    data_nascimento: Optional[str] = ""
    genero: Optional[str] = ""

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
        carga_horaria_diaria_min=dados.carga_horaria_diaria_min,
        horario_entrada_previsto=(dados.horario_entrada_previsto or "").strip(),
        genero=(dados.genero or "").strip(),
        estado_civil=(dados.estado_civil or "").strip(),
        naturalidade=(dados.naturalidade or "").strip(),
        data_nascimento=(dados.data_nascimento or "").strip(),
        permissoes=dados.permissoes,
        restaurar_permissoes_cargo=bool(dados.restaurar_permissoes_cargo),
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
        "data_nascimento": func.get("data_nascimento", ""),
        "genero": func.get("genero", ""),
        "estado_civil": func.get("estado_civil", ""),
        "naturalidade": func.get("naturalidade", ""),
        "cargo": func["cargo"],
        "nivel_aprovacao": func["nivel_aprovacao"],
        "cargo_desde": func["cargo_desde"],
        "email": func["email"],
        "telefone": func["telefone"],
        "carga_horaria_diaria_min": func.get("carga_horaria_diaria_min", 480),
        "horario_entrada_previsto": func.get("horario_entrada_previsto", "08:00"),
        "data_admissao": func["data_admissao"],
        "supervisor_id": func["supervisor_id"],
        "supervisor_nome": func["supervisor_nome"],
        "estado_grafo": func["estado_grafo"],
        "historico_cargos": func["historico_cargos"],
        "permissoes": func.get("permissoes", {}),
        "permissoes_cargo": func.get("permissoes_cargo", {}),
        "permissoes_customizadas": bool(func.get("permissoes_customizadas", False)),
        "dependentes": func.get("dependentes", []),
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
        carga_horaria_diaria_min=dados.carga_horaria_diaria_min,
        horario_entrada_previsto=(dados.horario_entrada_previsto or "").strip(),
        genero=(dados.genero or "").strip(),
        estado_civil=(dados.estado_civil or "").strip(),
        naturalidade=(dados.naturalidade or "").strip(),
        data_nascimento=(dados.data_nascimento or "").strip(),
        permissoes=dados.permissoes,
        restaurar_permissoes_cargo=bool(dados.restaurar_permissoes_cargo),
    )
    if not resultado:
        raise HTTPException(status_code=500, detail="Falha ao atualizar funcionário.")

    msg = (
        f"Dados atualizados! Nova Matrícula: {dados.nova_matricula.strip()}"
        if dados.nova_matricula.strip() != matricula_antiga.strip()
        else "Dados e histórico de cargo atualizados com sucesso!"
    )
    return {"mensagem": msg}

@app.post("/api/rh/funcionario/{matricula}/dependentes")
def adicionar_dependente_web(matricula: str, dados: DependenteRequest):
    res = db.adicionar_dependente(
        matricula.strip(),
        dados.nome,
        dados.parentesco,
        data_nascimento=dados.data_nascimento or "",
        genero=dados.genero or "",
    )
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return {"mensagem": f"Dependente '{res['nome']}' ({res['parentesco']}) vinculado no grafo!", "dependente": res}

@app.delete("/api/rh/dependentes/{dependente_id}")
def remover_dependente_web(dependente_id: str):
    if not db.remover_dependente(dependente_id.strip()):
        raise HTTPException(status_code=404, detail="Dependente não encontrado.")
    return {"mensagem": "Dependente removido com sucesso."}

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

class WhatIfFaixasRequest(BaseModel):
    l1: float
    l2: float
    l3: float
    dias_historico: Optional[int] = 90


@app.get("/api/compras/ruptura-demanda")
def ruptura_demanda_web(dias: int = 30, cobertura_extra: int = 7):
    return db.analisar_risco_ruptura_demanda(dias_janela=dias, dias_cobertura_extra=cobertura_extra)

@app.get("/api/pdv/recomendacoes")
def recomendacoes_pdv_web(codigos: str = "", cliente_id: str = "CLI-000", limite: int = 4):
    lista = [c.strip() for c in (codigos or "").split(",") if c.strip()]
    return {"recomendacoes": db.recomendar_cross_sell_pdv(lista, cliente_id=cliente_id, limite=limite)}

@app.get("/api/compras/faixas")
def faixas_aprovacao_web():
    return {
        "faixas": db.obter_faixas_aprovacao(),
        "historico": db.listar_historico_politicas(),
    }

@app.post("/api/compras/faixas/what-if")
def what_if_faixas_web(dados: WhatIfFaixasRequest):
    res = db.simular_what_if_faixas_aprovacao(dados.l1, dados.l2, dados.l3, dados.dias_historico or 90)
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return res

@app.get("/api/governanca/templates")
def listar_templates_governanca_web():
    from template_loader import carregar_templates, ONTOLOGY_VERSION
    return {"ontology_version": ONTOLOGY_VERSION, "templates": carregar_templates()}

@app.get("/api/governanca/readiness")
def readiness_check_web():
    from tests.readiness_check import executar_readiness_check
    return executar_readiness_check(verbose=False)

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
class ExecutarRetencaoRequest(BaseModel):
    matricula: str
    simulacao: Optional[bool] = False


def _exigir_gerente_retencao(matricula: str):
    func = db.buscar_funcionario((matricula or "").strip())
    if not func:
        raise HTTPException(status_code=403, detail="Matrícula não encontrada ou inativa.")
    cargo = (func.get("cargo") or "").lower()
    if not ("administrador" in cargo or "gerente geral" in cargo or "gerente de loja" in cargo):
        raise HTTPException(
            status_code=403,
            detail="Somente Gerente Geral ou Administrador pode executar o expurgo manual de retenção.",
        )
    return func


@app.get("/api/vendas/opcoes")
def opcoes_e_kpis_vendas_web(
    modo: str = "ultimos_12m",
    data_dia: str = "",
    mes: Optional[int] = None,
    ano: Optional[int] = None,
    data_inicio: str = "",
    data_fim: str = "",
):
    return db.obter_opcoes_e_kpis_vendas(
        modo_periodo=modo,
        data_dia=data_dia,
        mes=mes,
        ano=ano,
        data_inicio=data_inicio,
        data_fim=data_fim,
    )

@app.get("/api/vendas/historico")
def listar_vendas_web(
    busca: str = "",
    caixa: str = "Todos",
    pagamento: str = "Todos",
    estado: str = "Todos",
    modo: str = "ultimos_12m",
    data_dia: str = "",
    mes: Optional[int] = None,
    ano: Optional[int] = None,
    data_inicio: str = "",
    data_fim: str = "",
):
    vendas = db.listar_historico_vendas(
        busca.strip(),
        caixa.strip(),
        pagamento.strip(),
        estado.strip(),
        modo_periodo=modo,
        data_dia=data_dia,
        mes=mes,
        ano=ano,
        data_inicio=data_inicio,
        data_fim=data_fim,
    )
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
def listar_auditoria_cancelamentos_web(
    estado: str = "Todos",
    busca: str = "",
    modo: str = "ultimos_12m",
    data_dia: str = "",
    mes: Optional[int] = None,
    ano: Optional[int] = None,
    data_inicio: str = "",
    data_fim: str = "",
):
    return {
        "cancelamentos": db.listar_auditoria_cancelamentos(
            estado.strip(),
            termo_busca=busca.strip(),
            modo_periodo=modo,
            data_dia=data_dia,
            mes=mes,
            ano=ano,
            data_inicio=data_inicio,
            data_fim=data_fim,
        )
    }

@app.get("/api/vendas/exportar-csv")
def exportar_csv_auditoria_web(
    tipo: str = "vendas",
    busca: str = "",
    caixa: str = "Todos",
    pagamento: str = "Todos",
    estado: str = "Todos",
    modo: str = "ultimos_12m",
    data_dia: str = "",
    mes: Optional[int] = None,
    ano: Optional[int] = None,
    data_inicio: str = "",
    data_fim: str = "",
):
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    if tipo.strip().lower() == "cancelamentos":
        linhas = db.listar_auditoria_cancelamentos(
            estado.strip(),
            termo_busca=busca.strip(),
            modo_periodo=modo,
            data_dia=data_dia,
            mes=mes,
            ano=ano,
            data_inicio=data_inicio,
            data_fim=data_fim,
        )
        writer.writerow(["ID", "DataHora", "Cupom", "Caixa", "ItemSeq", "Produto", "Operador", "DecididoPor", "Tipo", "Motivo", "Estado"])
        for c in linhas:
            writer.writerow([
                c.get("id", ""), c.get("data", ""), c.get("cupom", ""), c.get("caixa", ""),
                c.get("item_seq", ""), c.get("produto", ""), c.get("operador", ""),
                c.get("decisor", ""), c.get("tipo", ""), c.get("motivo", ""), c.get("estado_grafo", ""),
            ])
        nome_csv = f"auditoria_cancelamentos_{modo}.csv"
    else:
        linhas = db.listar_historico_vendas(
            busca.strip(), caixa.strip(), pagamento.strip(), estado.strip(),
            modo_periodo=modo, data_dia=data_dia, mes=mes, ano=ano,
            data_inicio=data_inicio, data_fim=data_fim,
        )
        writer.writerow(["Cupom", "DataHora", "Operador", "Cliente", "Caixa", "Pagamento", "Estado", "Total_BRL"])
        for v in linhas:
            writer.writerow([
                v.get("cupom", ""), v.get("data", ""), v.get("operador", ""),
                v.get("cliente", ""), v.get("caixa", ""), v.get("pagamento", ""),
                v.get("estado_grafo", ""), f"{float(v.get('total') or 0):.2f}".replace(".", ","),
            ])
        nome_csv = f"auditoria_vendas_{modo}.csv"

    conteudo = "\ufeff" + buf.getvalue()
    return Response(
        content=conteudo.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{nome_csv}"'},
    )

@app.get("/api/vendas/retencao")
def status_retencao_pdv_web():
    return db.obter_status_retencao_pdv(RETENCAO_PDV_MESES)

@app.post("/api/vendas/retencao/executar")
def executar_retencao_pdv_web(dados: ExecutarRetencaoRequest):
    func = _exigir_gerente_retencao(dados.matricula)
    nome_resp = f"{func.get('nome', dados.matricula)} ({func.get('matricula', dados.matricula)})"
    return db.executar_expurgo_retencao_pdv(
        retencao_meses=RETENCAO_PDV_MESES,
        origem="MANUAL",
        responsavel=nome_resp,
        matricula_responsavel=func.get("matricula", ""),
        simulacao=bool(dados.simulacao),
    )

@app.get("/api/vendas/retencao/arquivo/{nome}")
def baixar_arquivo_expurgo_web(nome: str):
    seguro = os.path.basename(nome)
    if not seguro.endswith(".json") or seguro != nome:
        raise HTTPException(status_code=400, detail="Nome de arquivo inválido.")
    caminho = os.path.join("arquivos_expurgados_pdv", seguro)
    if not os.path.isfile(caminho):
        raise HTTPException(status_code=404, detail="Arquivo morto não encontrado.")
    return FileResponse(caminho, media_type="application/json", filename=seguro)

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

# --- ROTAS DE BUSCA AVANCADA, ASSIDUIDADE E PREMIACOES (EXCLUSIVO GERENTES) ---
class RegistrarPontoRequest(BaseModel):
    matricula_solicitante: str
    matricula_alvo: str
    data: Optional[str] = ""
    tipo: str  # Presente | Atraso | FaltaJustificada | FaltaInjustificada
    minutos_atraso: Optional[int] = 0
    observacao: Optional[str] = ""

class ConcederPremiacaoRequest(BaseModel):
    matricula_solicitante: str
    matricula_premiado: str
    categoria: str
    descricao: str
    valor_bonus: Optional[float] = 0.0

class PerguntarGrafoRequest(BaseModel):
    matricula_solicitante: str
    pergunta: str
    historico: Optional[List[dict]] = []

def _exigir_gerente_merito(matricula_solicitante: str):
    if not matricula_solicitante or not db.usuario_tem_permissao_merito(matricula_solicitante):
        raise HTTPException(
            status_code=403,
            detail="Acesso negado: a Busca Avançada & Mérito é exclusiva para Gerentes e Administrador."
        )

@app.get("/api/merito/ranking")
def ranking_merito_web(
    matricula_solicitante: str,
    dias: int = 30,
    cargo: str = "Todos",
    busca: str = "",
    preset: str = "score",
    min_vendas: int = 0,
    max_faltas: Optional[int] = None,
    min_assiduidade: float = 0.0,
    min_pontualidade: float = 0.0,
):
    _exigir_gerente_merito(matricula_solicitante)
    return db.buscar_ranking_merito(
        dias=dias,
        cargo=cargo,
        busca=busca,
        preset=preset,
        min_vendas=min_vendas,
        max_faltas=max_faltas,
        min_assiduidade=min_assiduidade,
        min_pontualidade=min_pontualidade,
    )

@app.get("/api/merito/ponto")
def listar_ponto_web(matricula_solicitante: str, matricula: str = "", limite: int = 80):
    _exigir_gerente_merito(matricula_solicitante)
    return {
        "registros": db.listar_historico_ponto(matricula=matricula, limite=limite),
        "banco_horas": db.obter_resumo_banco_horas(dias=30),
    }

@app.post("/api/merito/ponto")
def registrar_ponto_web(dados: RegistrarPontoRequest):
    _exigir_gerente_merito(dados.matricula_solicitante)
    res = db.registrar_ponto_funcionario(
        dados.matricula_alvo.strip(),
        (dados.data or "").strip(),
        dados.tipo.strip(),
        dados.minutos_atraso or 0,
        (dados.observacao or "").strip(),
    )
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return {"mensagem": f"Ponto registrado para {res['nome']} ({res['data']} · {res['tipo']})!", **res}

@app.get("/api/merito/premiacoes")
def listar_premiacoes_web(matricula_solicitante: str, ano: Optional[int] = None):
    _exigir_gerente_merito(matricula_solicitante)
    return {"premiacoes": db.listar_premiacoes(ano=ano)}

@app.post("/api/merito/premiar")
def conceder_premiacao_web(dados: ConcederPremiacaoRequest):
    _exigir_gerente_merito(dados.matricula_solicitante)
    res = db.conceder_premiacao(
        dados.matricula_premiado.strip(),
        dados.matricula_solicitante.strip(),
        dados.categoria.strip(),
        dados.descricao.strip(),
        dados.valor_bonus or 0.0,
    )
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return {"mensagem": f"Premiação {res['id']} concedida a {res['premiado']} por {res['gerente']}!", **res}

@app.get("/api/merito/ia/status")
def status_ia_grafo_web(matricula_solicitante: str):
    _exigir_gerente_merito(matricula_solicitante)
    return agente_ia.obter_status_motor()

class AprovarTemplateIARequest(BaseModel):
    matricula_solicitante: str
    pergunta: str
    cypher: str
    titulo: Optional[str] = ""


@app.post("/api/merito/perguntar")
def perguntar_ia_grafo_web(dados: PerguntarGrafoRequest):
    _exigir_gerente_merito(dados.matricula_solicitante)
    res = agente_ia.perguntar(dados.pergunta, historico=dados.historico)
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return res

@app.get("/api/merito/ia/templates-aprendidos")
def listar_templates_aprendidos_web(matricula_solicitante: str):
    _exigir_gerente_merito(matricula_solicitante)
    return {"templates": agente_ia.listar_templates_aprendidos()}

@app.post("/api/merito/ia/aprovar-template")
def aprovar_template_ia_web(dados: AprovarTemplateIARequest):
    _exigir_gerente_merito(dados.matricula_solicitante)
    func = db.buscar_funcionario(dados.matricula_solicitante.strip())
    aprovador = f"{func['nome']} ({func['matricula']})" if func else dados.matricula_solicitante.strip()
    res = agente_ia.aprovar_template_aprendido(dados.pergunta, dados.cypher, aprovador, dados.titulo or "")
    if "erro" in res:
        raise HTTPException(status_code=400, detail=res["erro"])
    return {"mensagem": f"Consulta aprovada como Template Aprendido {res['id']}!", "template": res}

@app.delete("/api/merito/ia/templates-aprendidos/{tid}")
def remover_template_aprendido_web(tid: str, matricula_solicitante: str):
    _exigir_gerente_merito(matricula_solicitante)
    if not agente_ia.remover_template_aprendido(tid):
        raise HTTPException(status_code=404, detail="Template aprendido não encontrado.")
    return {"mensagem": f"Template {tid} removido."}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("web_server:app", host="0.0.0.0", port=8000, reload=True)