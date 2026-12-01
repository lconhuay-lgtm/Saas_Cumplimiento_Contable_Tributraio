"""
Ingreso directo a SUNAT sin Chrome (app/ingreso_sunat.py): se lee la pantalla
de login con una peticion web simple y no se ocupa un cupo de SUNAT. Chrome
queda solo de respaldo. Las respuestas de SUNAT son de mentira (copiadas de
lo que devolvio SUNAT el 01/12/2026): las pruebas no salen a internet.
"""
import sys
import types

import requests

from app import ingreso_sunat
from app.rate_limit import LimiteExcedido
from app.security import crear_token_ingreso_directo
from tests.test_rbac_miembro import _armar_tenant_con_miembro

STATE = "rO0ABXNyABFqYXZhLnV0aWwuSGFzaE1hcAUH2sHDFmDRAwACRgAKbG9hZEZhY3Rvcg=="
AUTHEN = (
    "https://api-seguridad.sunat.gob.pe/v1/clientessol/4f3b88b3-d9d6-402a-b85d-6a0bc857746a/oauth2/authen"
    f"?redirect_uri=https://e-menu.sunat.gob.pe/cl-ti-itmenu/AutenticaMenuInternet.htm&state={STATE}"
    "&client_id=4f3b88b3-d9d6-402a-b85d-6a0bc857746a&response_type=code"
)
LOGIN = (
    "https://api-seguridad.sunat.gob.pe/v1/clientessol/4f3b88b3-d9d6-402a-b85d-6a0bc857746a/oauth2/loginMenuSol"
    "?lang=es-PE&showDni=true&showLanguages=false"
    f"&originalUrl=https://e-menu.sunat.gob.pe/cl-ti-itmenu/AutenticaMenuInternet.htm&state={STATE}"
)
PAGINA_MENU = f'<script>$(document).ready(function(){{ redirect("{AUTHEN}"); }});</script>'
PAGINA_LOGIN = '<form id="formLogin" action="j_security_check" method="post"><input name="state" /></form>'


class _Respuesta:
    def __init__(self, url, texto, codigo=200):
        self.url, self.text, self.status_code = url, texto, codigo

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


def _sunat_falso(monkeypatch, paginas):
    def get(self, url, timeout=None):
        if url not in paginas:
            raise requests.ConnectionError("sin red en las pruebas")
        final, texto = paginas[url]
        return _Respuesta(final, texto)

    monkeypatch.setattr(requests.Session, "get", get)


def test_lee_la_pantalla_de_login_sin_chrome(monkeypatch):
    _sunat_falso(monkeypatch, {
        ingreso_sunat.PAGINAS_INICIO["clasico"]: (ingreso_sunat.PAGINAS_INICIO["clasico"], PAGINA_MENU),
        AUTHEN: (LOGIN, PAGINA_LOGIN),
    })
    r = ingreso_sunat.descubrir_login("clasico")
    assert r["ok"] is True, r
    assert r["accion_url"] == (
        "https://api-seguridad.sunat.gob.pe/v1/clientessol/4f3b88b3-d9d6-402a-b85d-6a0bc857746a/oauth2/j_security_check"
    )
    assert r["state"] == STATE
    assert r["original_url"] == "https://e-menu.sunat.gob.pe/cl-ti-itmenu/AutenticaMenuInternet.htm"
    assert r["lang"] == "es-PE"


def test_dj_anual_con_state_null_y_errores(monkeypatch):
    inicio = ingreso_sunat.PAGINAS_INICIO["renta_anual"]
    authen = "https://api-seguridad.sunat.gob.pe/v1/clientessol/0359/oauth2/authen?response_type=code&client_id=0359"
    login = (
        "https://api-seguridad.sunat.gob.pe/v1/clientessol/0359/oauth2/login"
        "?originalUrl=https://e-renta.sunat.gob.pe/loader/recaudaciontributaria/declaracionpago/formularios&state=null"
    )
    _sunat_falso(monkeypatch, {inicio: (inicio, f'var responseURL = "{authen}";'), authen: (login, PAGINA_LOGIN)})
    r = ingreso_sunat.descubrir_login("renta_anual")
    assert r["ok"] is True and r["state"] == "null" and r["accion_url"].endswith("/oauth2/j_security_check")

    # Sin enlace de login, o si SUNAT no responde: ok False con el motivo (el endpoint cae a Chrome).
    _sunat_falso(monkeypatch, {inicio: (inicio, "<html>mantenimiento</html>")})
    assert ingreso_sunat.descubrir_login("renta_anual")["ok"] is False
    _sunat_falso(monkeypatch, {})
    sin_red = ingreso_sunat.descubrir_login("declaraciones")
    assert sin_red["ok"] is False and "no respondió" in sin_red["error"]


def _token(ctx, scope):
    return crear_token_ingreso_directo(ctx["miembro"].id, ctx["miembro"].tenant_id, ctx["empresa_asignada_id"], scope=scope)


def test_ir_a_sunat_no_ocupa_cupo(client, db_session, monkeypatch):
    ctx = _armar_tenant_con_miembro(client, db_session)
    propia = ctx["empresa_asignada_id"]
    monkeypatch.setattr("app.routers.empresas.descubrir_login", lambda tipo: {
        "ok": True, "accion_url": f"https://api-seguridad.sunat.gob.pe/{tipo}/oauth2/j_security_check",
        "state": STATE, "original_url": f"https://destino/{tipo}", "lang": "es-PE", "error": None,
    })

    def sin_cupo(**_):
        raise AssertionError("no debe pedir cupo de SUNAT")

    monkeypatch.setattr("app.routers.empresas.adquirir_slot_global", sin_cupo)

    for ruta, scope, tipo in (
        ("ingreso-directo", "ingreso_directo", "clasico"),
        ("ingreso-directo-declaraciones", "ingreso_directo_declaraciones", "declaraciones"),
        ("ingreso-directo-renta-anual", "ingreso_directo_renta_anual", "renta_anual"),
    ):
        r = client.get(f"/empresas/{propia}/{ruta}", params={"token": _token(ctx, scope)})
        assert r.status_code == 200, r.text
        assert f'action="https://api-seguridad.sunat.gob.pe/{tipo}/oauth2/j_security_check"' in r.text
        assert f'name="originalUrl" value="https://destino/{tipo}"' in r.text
        assert 'name="custom_ruc" value="20111111111"' in r.text
    # El token de un boton no sirve para otro.
    otro = _token(ctx, "ingreso_directo")
    assert client.get(f"/empresas/{propia}/ingreso-directo-declaraciones", params={"token": otro}).status_code == 400
    # El pre-calentado ya no encola nada.
    assert client.post("/empresas/ingreso-directo/prewarm", headers=ctx["headers_miembro"]).json() == {"encolado": False}


def test_si_sunat_cambia_su_pagina_se_usa_chrome_de_respaldo(client, db_session, monkeypatch):
    ctx = _armar_tenant_con_miembro(client, db_session)
    propia = ctx["empresa_asignada_id"]
    monkeypatch.setattr("app.routers.empresas.descubrir_login", lambda tipo: {"ok": False, "error": "cambio la pagina"})
    monkeypatch.setenv("DISPLAY", ":99")  # sin pantalla virtual en las pruebas
    adapter_falso = types.ModuleType("adapter")
    adapter_falso.preparar_ingreso_directo_declaraciones = lambda ruc: {
        "ok": True, "accion_url": "https://api-seguridad.sunat.gob.pe/chrome/oauth2/j_security_check",
        "state": "desde-chrome", "original_url": "https://destino/chrome", "lang": "es-PE", "error": None,
    }
    monkeypatch.setitem(sys.modules, "adapter", adapter_falso)

    r = client.get(f"/empresas/{propia}/ingreso-directo-declaraciones", params={"token": _token(ctx, "ingreso_directo_declaraciones")})
    assert r.status_code == 200, r.text
    assert 'name="state" value="desde-chrome"' in r.text

    # Y si ademas no hay cupo, el aviso de siempre.
    def lleno(**_):
        raise LimiteExcedido("No hay cupo para consultar SUNAT ahora mismo (maximo 3 en paralelo).")

    monkeypatch.setattr("app.routers.empresas.adquirir_slot_global", lleno)
    r = client.get(f"/empresas/{propia}/ingreso-directo-declaraciones", params={"token": _token(ctx, "ingreso_directo_declaraciones")})
    assert r.status_code == 503 and "No hay cupo" in r.text
