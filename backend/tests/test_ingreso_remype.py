"""Boton "REMYPE": token de un solo uso y pagina que se autoenvia al login OAuth de SUNAT del REMYPE."""
from app.routers.empresas import ACCION_LOGIN_REMYPE, ORIGINAL_URL_REMYPE, STATE_REMYPE
from app.security import crear_token_ingreso_directo
from tests.test_rbac_miembro import _armar_tenant_con_miembro


def test_ingreso_directo_remype(client, db_session):
    ctx = _armar_tenant_con_miembro(client, db_session)
    propia, ajena = ctx["empresa_asignada_id"], ctx["empresa_ajena_id"]

    # Un miembro no puede pedir el ingreso de una empresa que no le asignaron.
    assert client.post(f"/empresas/{ajena}/ingreso-directo-remype/token", headers=ctx["headers_miembro"]).status_code == 404

    r = client.post(f"/empresas/{propia}/ingreso-directo-remype/token", headers=ctx["headers_miembro"])
    assert r.status_code == 200, r.text
    token = r.json()["token"]

    pagina = client.get(f"/empresas/{propia}/ingreso-directo-remype", params={"token": token})
    assert pagina.status_code == 200
    html = pagina.text
    assert f'action="{ACCION_LOGIN_REMYPE}"' in html
    assert f'name="originalUrl" value="{ORIGINAL_URL_REMYPE}"' in html
    assert f'name="state" value="{STATE_REMYPE}"' in html
    assert 'name="custom_ruc" value="20111111111"' in html
    assert "Entrando al REMYPE" in html

    # El token de otra empresa o de otro boton no sirve.
    assert client.get(f"/empresas/{ajena}/ingreso-directo-remype", params={"token": token}).status_code == 400
    otro = crear_token_ingreso_directo(ctx["miembro"].id, ctx["miembro"].tenant_id, propia, scope="ingreso_directo_renta_anual")
    assert client.get(f"/empresas/{propia}/ingreso-directo-remype", params={"token": otro}).status_code == 400
    assert client.get(f"/empresas/{propia}/ingreso-directo-remype", params={"token": "basura"}).status_code == 400
