"""
Testes de RH (RBAC, LGPD, Never Delete), Fornecedores e Auditoria de Vendas.
"""


def test_rbac_login_destinos_e_desligado_bloqueado(client):
    # Admin -> dashboard com todas permissoes gerenciais e PDV bloqueado (Segregacao de Funcoes)
    r_adm = client.post("/api/login", json={"matricula": "admin", "senha": "123456"})
    assert r_adm.status_code == 200
    d_adm = r_adm.json()
    assert d_adm["destino"] == "dashboard"
    for mod in ("estoque", "compras", "rh", "fornecedores", "vendas", "liberacoes", "merito"):
        assert d_adm["permissoes"][mod] is True
    assert d_adm["permissoes"]["pdv"] is False

    # Operador -> direto PDV
    r_op = client.post("/api/login", json={"matricula": "OP-001", "senha": "123456"})
    assert r_op.status_code == 200 and r_op.json()["destino"] == "pdv" and r_op.json()["permissoes"]["pdv"] is True

    # Desligado (OP-004) -> bloqueado (401)
    r_des = client.post("/api/login", json={"matricula": "OP-004", "senha": "123456"})
    assert r_des.status_code == 401


def test_lgpd_cpf_mascarado_e_revelacao_fernet(client):
    r_f = client.get("/api/rh/funcionario/GER-001")
    assert r_f.status_code == 200
    d = r_f.json()
    assert d["cpf_exibicao"] == "***.***.***-**" and d["tem_cpf"] is True

    r_cpf = client.get("/api/rh/revelar-cpf/GER-001")
    assert r_cpf.status_code == 200
    cpf = r_cpf.json()["cpf"]
    assert len("".join(c for c in cpf if c.isdigit())) == 11


def test_fornecedores_e_auditoria_vendas(client):
    r_forn = client.get("/api/fornecedores/listar", params={"estado": "Ativo"})
    assert r_forn.status_code == 200
    forns = r_forn.json()["fornecedores"]
    assert len(forns) >= 1

    r_det = client.get(f"/api/fornecedores/{forns[0]['fornecedor_id']}")
    assert r_det.status_code == 200 and r_det.json()["cnpj"]

    r_v = client.get("/api/vendas/historico")
    assert r_v.status_code == 200 and len(r_v.json()["vendas"]) >= 1

    r_op = client.get("/api/vendas/opcoes")
    assert r_op.status_code == 200 and "kpis" in r_op.json()


def test_rh_perfil_pessoal_e_dependentes(client, db):
    dep_id = None
    try:
        r_f = client.get("/api/rh/funcionario/GER-001")
        assert r_f.status_code == 200
        d = r_f.json()
        assert d["genero"] == "Feminino"
        assert d["estado_civil"] == "Casado"
        assert bool(d["naturalidade"])
        assert len(d["dependentes"]) >= 2

        r_add = client.post("/api/rh/funcionario/OP-002/dependentes", json={
            "nome": "Dependente Pytest", "parentesco": "Filho", "data_nascimento": "10/05/2022", "genero": "Masculino",
        })
        assert r_add.status_code == 200
        dep_id = r_add.json()["dependente"]["id"]
        assert r_add.json()["dependente"]["idade"] >= 3

        r_del = client.delete(f"/api/rh/dependentes/{dep_id}")
        assert r_del.status_code == 200
        dep_id = None
    finally:
        if dep_id:
            db.executar_query("MATCH (d:Dependente {DependenteID: $id}) DETACH DELETE d", {"id": dep_id})


def test_rh_permissoes_individuais_e_assistente_sem_estoque(client, db):
    try:
        # 1. Padrao do Assistente de Compras (ACO-001): SEM Estoque, COM Compras e Fornecedores
        r_log1 = client.post("/api/login", json={"matricula": "ACO-001", "senha": "123456"})
        assert r_log1.status_code == 200
        p1 = r_log1.json()["permissoes"]
        assert p1["estoque"] is False and p1["compras"] is True and p1["fornecedores"] is True

        # 2. RH libera Estoque individualmente para ACO-001 (override no no :Funcionario)
        det = client.get("/api/rh/funcionario/ACO-001").json()
        assert det["permissoes_customizadas"] is False
        perms_custom = {**det["permissoes"], "estoque": True}
        r_upd = client.put("/api/rh/funcionario/ACO-001", json={
            "nome": det["nome"], "cargo": det["cargo"], "nova_matricula": "ACO-001",
            "email": det["email"], "telefone": det["telefone"], "supervisor_id": det["supervisor_id"],
            "permissoes": perms_custom,
        })
        assert r_upd.status_code == 200

        # Login agora traz estoque=True e ficha indica permissoes_customizadas=True
        r_log2 = client.post("/api/login", json={"matricula": "ACO-001", "senha": "123456"})
        assert r_log2.json()["permissoes"]["estoque"] is True
        det2 = client.get("/api/rh/funcionario/ACO-001").json()
        assert det2["permissoes_customizadas"] is True and det2["permissoes_cargo"]["estoque"] is False

        # 3. Restaurar padrao do cargo remove a excecao e volta estoque=False
        r_rest = client.put("/api/rh/funcionario/ACO-001", json={
            "nome": det["nome"], "cargo": det["cargo"], "nova_matricula": "ACO-001",
            "email": det["email"], "telefone": det["telefone"], "supervisor_id": det["supervisor_id"],
            "restaurar_permissoes_cargo": True,
        })
        assert r_rest.status_code == 200
        r_log3 = client.post("/api/login", json={"matricula": "ACO-001", "senha": "123456"})
        assert r_log3.json()["permissoes"]["estoque"] is False
        assert client.get("/api/rh/funcionario/ACO-001").json()["permissoes_customizadas"] is False
    finally:
        db.atualizar_permissoes_funcionario("ACO-001", restaurar_padrao_cargo=True)
