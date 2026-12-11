"""Claves SOL de mas de 12 caracteres: el login de SUNAT solo acepta 12 (maxlength del campo).

Caso real (11/12/2026): una clave guardada de 13 caracteres entraba por el robot
con Chrome (el campo la corta a 12) y SUNAT la rechazaba en "Ingresar a SUNAT",
que la enviaba entera en un formulario oculto.
"""
from app.security import clave_para_sunat, usuario_para_sunat
from tests.test_rbac_miembro import _armar_tenant_con_miembro


def test_clave_y_usuario_como_los_envia_sunat():
    assert clave_para_sunat("Abcdefghijk1*") == "Abcdefghijk1"
    assert clave_para_sunat("corta*") == "corta*"
    assert clave_para_sunat("Exactamente1") == "Exactamente1"
    assert clave_para_sunat(None) == ""
    assert usuario_para_sunat(" sanjoses ") == "SANJOSES"


def test_ingreso_directo_envia_doce_caracteres(client, db_session):
    ctx = _armar_tenant_con_miembro(client, db_session)
    propia = ctx["empresa_asignada_id"]
    r = client.patch(f"/empresas/{propia}/credenciales", headers=ctx["headers_miembro"],
                     json={"usuario_sol": "sanjoses", "clave_sol": "Abcdefghijk1*"})
    assert r.status_code == 200, r.text

    for boton in ("ingreso-directo-remype",):
        token = client.post(f"/empresas/{propia}/{boton}/token", headers=ctx["headers_miembro"]).json()["token"]
        html = client.get(f"/empresas/{propia}/{boton}", params={"token": token}).text
        assert 'name="j_password" value="Abcdefghijk1"' in html
        assert "Abcdefghijk1*" not in html
        assert 'name="j_username" value="SANJOSES"' in html
