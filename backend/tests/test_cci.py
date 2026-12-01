"""CCI Unico de SUNAT: lector (normalizacion), pedir/ver la lectura y el trabajo del worker. Datos ficticios."""
from sqlalchemy.orm import sessionmaker

import app.jobs_cci as jobs_cci
import app.queue_conn as queue_conn
from app.models import EmpresaCci
from lector_cci import es_valida, normalizar_cuenta
from tests.test_rbac_miembro import _armar_tenant_con_miembro

# Forma real de una fila de obtenerCCI (BASCAT, 30/11/2026), con el CCI inventado.
FILA_SUNAT = {
    "estadoActual": "Válido", "convenioCCE": "Si", "indicadorCciOficio": False, "codigoCCI": "00212300123456789012",
    "motivoRechazo": "-", "fechaRegistro": "21/11/2021", "fuente": "Drawback", "banco": "Banco Financiero del Perú     ",
}


def test_normalizar_cuenta():
    c = normalizar_cuenta(FILA_SUNAT)
    assert c == {
        "banco": "Banco Financiero del Perú", "cci": "00212300123456789012", "fuente": "Drawback", "estado": "Válido",
        "motivo_rechazo": "", "fecha_registro": "21/11/2021", "convenio_cce": "Si", "devolucion_de_oficio": False,
    }
    assert es_valida(c)
    assert not es_valida(normalizar_cuenta({**FILA_SUNAT, "estadoActual": "Rechazado"}))


def test_pedir_y_ver_cci(client, db_session, monkeypatch):
    encolados = []
    monkeypatch.setattr(queue_conn.cola_consultas, "enqueue",
                        lambda f, *a, **kw: encolados.append(a) if f is jobs_cci.ejecutar_lectura_cci else None)
    ctx = _armar_tenant_con_miembro(client, db_session)
    propia, ajena = ctx["empresa_asignada_id"], ctx["empresa_ajena_id"]

    assert client.get("/cci", headers=ctx["headers_miembro"]).json() == []
    # Un miembro no puede pedir el CCI de una empresa que no le asignaron.
    r = client.post("/cci/leer", json={"empresa_ids": [propia, ajena]}, headers=ctx["headers_miembro"])
    assert r.status_code == 404 and encolados == []

    r = client.post("/cci/leer", json={"empresa_ids": [propia]}, headers=ctx["headers_miembro"])
    assert r.status_code == 202, r.text
    assert r.json()[0]["estado"] == "pendiente" and r.json()[0]["en_curso"] is True
    assert encolados == [(propia,)]
    # Mientras esta en curso no se vuelve a encolar.
    client.post("/cci/leer", json={"empresa_ids": [propia]}, headers=ctx["headers_miembro"])
    assert len(encolados) == 1

    # El worker la lee: se guarda el CCI completo y la API solo muestra los ultimos 4 digitos.
    monkeypatch.setattr(jobs_cci, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    monkeypatch.setattr(jobs_cci, "adquirir_slot_global", lambda **kw: "token")
    monkeypatch.setattr(jobs_cci, "liberar_slot_global", lambda token: None)
    import lector_cci
    monkeypatch.setattr(lector_cci, "leer_cci_unico", lambda **kw: {
        "ok": True, "error": None, "credenciales_rechazadas": False, "cuentas": [normalizar_cuenta(FILA_SUNAT)],
    })
    jobs_cci.ejecutar_lectura_cci(propia)
    db_session.expire_all()
    assert db_session.get(EmpresaCci, propia).cuentas[0]["cci"] == "00212300123456789012"

    (vista,) = client.get("/cci", headers=ctx["headers_miembro"]).json()
    assert vista["estado"] == "ok" and vista["en_curso"] is False and vista["leido_en"]
    assert vista["cuentas"][0]["cci_ultimos"] == "9012" and "cci" not in vista["cuentas"][0]
    assert vista["cuentas"][0]["estado"] == "Válido"

    # Si SUNAT falla, queda el error y se conservan las cuentas de la lectura anterior.
    client.post("/cci/leer", json={"empresa_ids": [propia]}, headers=ctx["headers_miembro"])
    monkeypatch.setattr(lector_cci, "leer_cci_unico", lambda **kw: {
        "ok": False, "error": "SUNAT no devolvio los CCI (HTTP 500)", "credenciales_rechazadas": False, "cuentas": [],
    })
    jobs_cci.ejecutar_lectura_cci(propia)
    (vista,) = client.get("/cci", headers=ctx["headers_miembro"]).json()
    assert vista["estado"] == "error" and "HTTP 500" in vista["error"] and len(vista["cuentas"]) == 1
