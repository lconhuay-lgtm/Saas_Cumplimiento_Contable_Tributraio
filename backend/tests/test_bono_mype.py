"""TEMPORAL -- BonoMYPE 2026: lista oficial de beneficiarias y cruce con las empresas visibles."""
import app.routers.bono_mype as bono_mype
from tests.test_rbac_miembro import _armar_tenant_con_miembro


def test_lista_oficial_completa():
    lista = bono_mype.lista_beneficiarias()
    assert len(lista) == 94035
    assert lista["10000015101"] == (1, 100)  # fila 1 del anexo
    assert all(monto == 100 * trabajadores for trabajadores, monto in lista.values())


def test_bono_mype_por_empresa_visible(client, db_session, monkeypatch):
    ctx = _armar_tenant_con_miembro(client, db_session)
    monkeypatch.setattr(bono_mype, "lista_beneficiarias", lambda: {"20111111111": (3, 300)})

    r = client.get("/bono-mype", headers=ctx["headers_admin"])
    assert r.status_code == 200, r.text
    por_id = {e["empresa_id"]: e for e in r.json()["empresas"]}
    assert por_id[ctx["empresa_asignada_id"]] == {
        "empresa_id": ctx["empresa_asignada_id"], "beneficiaria": True, "trabajadores": 3, "monto": 300,
    }
    assert por_id[ctx["empresa_ajena_id"]]["beneficiaria"] is False
    # El miembro solo ve la empresa que tiene asignada.
    r = client.get("/bono-mype", headers=ctx["headers_miembro"])
    assert [e["empresa_id"] for e in r.json()["empresas"]] == [ctx["empresa_asignada_id"]]
