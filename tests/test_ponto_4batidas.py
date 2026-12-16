"""
Testes do Relogio de Ponto Eletronico (4 Batidas), Carga Horaria Contratual e Banco de Horas.
"""
import datetime


def test_relogio_ponto_4_batidas_e_banco_horas(client, db):
    mat = "EST-001"
    hoje_pid = f"PNT-{mat}-{datetime.date.today().strftime('%Y%m%d')}"
    data_sim = datetime.date(2099, 1, 15)
    sim_pid = f"PNT-{mat}-{data_sim.strftime('%Y%m%d')}"

    try:
        # 1. RH retorna carga contratual (6h para Operador, 8h para Estoquista/Gerente)
        r_op = client.get("/api/rh/funcionario/OP-001")
        assert r_op.status_code == 200 and r_op.json()["carga_horaria_diaria_min"] == 360
        r_ger = client.get("/api/rh/funcionario/GER-001")
        assert r_ger.status_code == 200 and r_ger.json()["carga_horaria_diaria_min"] == 480

        # 2. Totem: identificacao por cartao magnetico funciona; desligado (OP-004) e bloqueado
        r_card = client.post("/api/ponto/consultar", json={"cartao_magnetico": ";EST-001?"})
        assert r_card.status_code == 200 and r_card.json()["metodo"] == "cartao_magnetico"
        r_des = client.post("/api/ponto/consultar", json={"cartao_magnetico": "OP-004"})
        assert r_des.status_code == 401

        # 3. Fluxo real de 4 batidas via API (hoje) com aviso de saida antecipada + confirmacao
        db.executar_query("MATCH (rp:RegistroPonto {PontoID: $pid}) DETACH DELETE rp", {"pid": hoje_pid})

        r1 = client.post("/api/ponto/bater", json={"cartao_magnetico": "EST-001", "tipo_batida": "ENTRADA"})
        assert r1.status_code == 200 and r1.json()["ponto"]["status_jornada"] == "Aberta"

        r2 = client.post("/api/ponto/bater", json={"cartao_magnetico": "EST-001", "tipo_batida": "SAIDA_INTERVALO"})
        assert r2.status_code == 200 and r2.json()["ponto"]["status_jornada"] == "EmIntervalo"

        # Nao pode bater SAIDA sem retornar do intervalo
        r_err = client.post("/api/ponto/bater", json={"cartao_magnetico": "EST-001", "tipo_batida": "SAIDA"})
        assert r_err.status_code == 400

        r3 = client.post("/api/ponto/bater", json={"cartao_magnetico": "EST-001", "tipo_batida": "RETORNO_INTERVALO"})
        assert r3.status_code == 200 and r3.json()["ponto"]["status_jornada"] == "Retornou"

        # Saida antes de completar 8h dispara aviso_antecipada sem fechar a jornada
        r4_aviso = client.post("/api/ponto/bater", json={"cartao_magnetico": "EST-001", "tipo_batida": "SAIDA"})
        assert r4_aviso.status_code == 200 and r4_aviso.json().get("aviso_antecipada") is True

        # Confirmando saida antecipada fecha a jornada e grava saldo negativo
        r4_ok = client.post("/api/ponto/bater", json={
            "cartao_magnetico": "EST-001", "tipo_batida": "SAIDA", "confirmar_saida_antecipada": True,
        })
        assert r4_ok.status_code == 200 and r4_ok.json()["ponto"]["status_jornada"] == "Concluida"
        assert r4_ok.json()["ponto"]["saldo_dia_min"] < 0

        # 4. Simulacao exata de jornada completa com +15 min de hora extra (08:00-12:00 / 13:00-17:15 = 495 min vs 480 min)
        db.registrar_batida_ponto(mat, "ENTRADA", agora_override=datetime.datetime(2099, 1, 15, 8, 0, 0))
        db.registrar_batida_ponto(mat, "SAIDA_INTERVALO", agora_override=datetime.datetime(2099, 1, 15, 12, 0, 0))
        db.registrar_batida_ponto(mat, "RETORNO_INTERVALO", agora_override=datetime.datetime(2099, 1, 15, 13, 0, 0))
        res_fim = db.registrar_batida_ponto(mat, "SAIDA", agora_override=datetime.datetime(2099, 1, 15, 17, 15, 0))
        assert res_fim["ponto"]["minutos_trabalhados"] == 495
        assert res_fim["ponto"]["minutos_intervalo"] == 60
        assert res_fim["ponto"]["saldo_dia_min"] == 15

        # 5. Rota gerencial /api/merito/ponto retorna 4 batidas e resumo de banco de horas
        r_ger_pt = client.get("/api/merito/ponto", params={"matricula_solicitante": "GER-001"})
        assert r_ger_pt.status_code == 200
        d = r_ger_pt.json()
        assert len(d["registros"]) > 0 and "hora_entrada" in d["registros"][0] and "saldo_texto" in d["registros"][0]
        assert len(d["banco_horas"]) > 0 and "saldo_minutos" in d["banco_horas"][0]
    finally:
        db.executar_query(
            "MATCH (rp:RegistroPonto) WHERE rp.PontoID IN [$p1, $p2] DETACH DELETE rp",
            {"p1": hoje_pid, "p2": sim_pid},
        )
