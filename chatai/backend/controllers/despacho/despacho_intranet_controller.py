"""
controllers/despacho/despacho_intranet_controller.py
-------------------------------------------
Intranet screens for despacho_v2 records and catalogs.

Routes:
  GET    /despacho/registros
  GET    /despacho/productos
  GET    /despacho/precios
  GET    /despacho/choferes
  GET    /despacho/vehiculos
  GET    /api/despacho/v2/...
"""

import logging

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from auth import require_auth, require_utilidades
from db import get_connection
from services import despacho_v2 as store

logger = logging.getLogger("controllers.despacho_intranet")

router = APIRouter(dependencies=[Depends(require_auth)])

_templates: Jinja2Templates = None


def init(templates: Jinja2Templates) -> None:
    global _templates
    _templates = templates


def _connect():
    try:
        return get_connection()
    except Exception:
        raise HTTPException(status_code=503, detail="Error de conexión a la base de datos")


def _page(request: Request, template: str):
    return _templates.TemplateResponse(request, template)


def _fail(exc: Exception):
    message = store.unique_error(exc)
    if message:
        raise HTTPException(status_code=409, detail=message)
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, KeyError):
        raise HTTPException(status_code=404, detail=str(exc))
    logger.exception("despacho v2 request failed")
    raise HTTPException(status_code=500, detail="No se pudo completar la operación")


@router.get("/despacho/registros", response_class=HTMLResponse)
async def registros_page(request: Request):
    return _page(request, "despacho_registros.html")


@router.get("/despacho/productos", response_class=HTMLResponse)
async def productos_page(request: Request):
    return _page(request, "despacho_productos.html")


@router.get("/despacho/precios", response_class=HTMLResponse)
async def precios_page(request: Request):
    return _page(request, "despacho_precios.html")


@router.get("/despacho/choferes", response_class=HTMLResponse)
async def choferes_page(request: Request):
    return _page(request, "despacho_choferes.html")


@router.get("/despacho/vehiculos", response_class=HTMLResponse)
async def vehiculos_page(request: Request):
    return _page(request, "despacho_vehiculos.html")


@router.get("/api/despacho/v2/campos")
async def api_campos():
    conn = _connect()
    try:
        return {"campos": store.list_campos(conn)}
    finally:
        conn.close()


@router.get("/api/despacho/v2/registros")
async def api_registros(
    date_from: str | None = Query(None, alias="from"),
    date_to: str | None = Query(None, alias="to"),
    campo_id: str | None = Query(None),
):
    conn = _connect()
    try:
        return {
            "registros": store.list_registros(
                conn,
                store.parse_iso_date(date_from),
                store.parse_iso_date(date_to),
                (campo_id or "").strip() or None,
            )
        }
    except Exception as exc:
        _fail(exc)
    finally:
        conn.close()


@router.get("/api/despacho/v2/registros/{despacho_id}")
async def api_registro(despacho_id: str):
    conn = _connect()
    try:
        item = store.get_registro(conn, despacho_id)
        if not item:
            raise HTTPException(status_code=404, detail="Despacho no encontrado")
        return item
    finally:
        conn.close()


@router.get("/api/despacho/v2/registros/{despacho_id}/odoo")
async def api_registro_odoo(despacho_id: str):
    conn = _connect()
    try:
        filename, content = store.odoo_export_csv(conn, despacho_id)
    except Exception as exc:
        _fail(exc)
    finally:
        conn.close()
    return StreamingResponse(
        iter([content]),
        media_type="text/csv; charset=utf-8-sig",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/despacho/v2/productos")
async def api_productos():
    conn = _connect()
    try:
        return {"productos": store.list_productos(conn)}
    finally:
        conn.close()


@router.patch("/api/despacho/v2/productos")
async def api_productos_update(payload: dict = Body(...), _user=Depends(require_utilidades)):
    if "activo" not in payload:
        raise HTTPException(status_code=422, detail="El estado activo es obligatorio")
    activo = payload.get("activo")
    if not isinstance(activo, bool):
        raise HTTPException(status_code=422, detail="El estado activo debe ser verdadero o falso")
    producto_ids = payload.get("producto_ids")
    if not isinstance(producto_ids, list):
        raise HTTPException(status_code=422, detail="Marca al menos un producto")
    conn = _connect()
    try:
        return store.set_productos_activo(conn, producto_ids, activo)
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.patch("/api/despacho/v2/productos/{producto_id}")
async def api_producto_update(
    producto_id: str, payload: dict = Body(...), _user=Depends(require_utilidades)
):
    if "activo" not in payload:
        raise HTTPException(status_code=422, detail="El estado activo es obligatorio")
    activo = payload.get("activo")
    if not isinstance(activo, bool):
        raise HTTPException(status_code=422, detail="El estado activo debe ser verdadero o falso")
    conn = _connect()
    try:
        return store.set_producto_activo(conn, producto_id, activo)
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.post("/api/despacho/v2/productos/sync")
async def api_productos_sync(_user=Depends(require_utilidades)):
    conn = _connect()
    try:
        return store.sync_productos_odoo(conn)
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        logger.exception("product sync failed")
        raise HTTPException(status_code=502, detail="No se pudo sincronizar con Odoo") from exc
    finally:
        conn.close()


@router.get("/api/despacho/v2/precios")
async def api_precios():
    conn = _connect()
    try:
        return store.list_precios(conn)
    finally:
        conn.close()


@router.post("/api/despacho/v2/precios")
async def api_precio_create(payload: dict = Body(...), _user=Depends(require_utilidades)):
    conn = _connect()
    try:
        return store.save_precio(conn, payload)
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.patch("/api/despacho/v2/precios/{precio_id}")
async def api_precio_update(
    precio_id: str, payload: dict = Body(...), _user=Depends(require_utilidades)
):
    conn = _connect()
    try:
        return store.save_precio(conn, payload, precio_id)
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.delete("/api/despacho/v2/precios/{precio_id}")
async def api_precio_delete(precio_id: str, _user=Depends(require_utilidades)):
    conn = _connect()
    try:
        store.delete_precio(conn, precio_id)
        return {"ok": True}
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.get("/api/despacho/v2/choferes")
async def api_choferes():
    conn = _connect()
    try:
        return {"choferes": store.list_choferes(conn)}
    finally:
        conn.close()


@router.post("/api/despacho/v2/choferes")
async def api_chofer_create(payload: dict = Body(...), _user=Depends(require_utilidades)):
    conn = _connect()
    try:
        return store.save_chofer(conn, payload)
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.patch("/api/despacho/v2/choferes/{chofer_id}")
async def api_chofer_update(
    chofer_id: str, payload: dict = Body(...), _user=Depends(require_utilidades)
):
    conn = _connect()
    try:
        return store.save_chofer(conn, payload, chofer_id)
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.delete("/api/despacho/v2/choferes/{chofer_id}")
async def api_chofer_delete(chofer_id: str, _user=Depends(require_utilidades)):
    conn = _connect()
    try:
        store.delete_chofer(conn, chofer_id)
        return {"ok": True}
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.get("/api/despacho/v2/choferes/{chofer_id}/historial")
async def api_chofer_historial(chofer_id: str):
    conn = _connect()
    try:
        return {"registros": store.chofer_historial(conn, chofer_id)}
    finally:
        conn.close()


@router.get("/api/despacho/v2/vehiculos")
async def api_vehiculos():
    conn = _connect()
    try:
        return {"vehiculos": store.list_vehiculos(conn)}
    finally:
        conn.close()


@router.post("/api/despacho/v2/vehiculos")
async def api_vehiculo_create(payload: dict = Body(...), _user=Depends(require_utilidades)):
    conn = _connect()
    try:
        return store.save_vehiculo(conn, payload)
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.patch("/api/despacho/v2/vehiculos/{vehiculo_id}")
async def api_vehiculo_update(
    vehiculo_id: str, payload: dict = Body(...), _user=Depends(require_utilidades)
):
    conn = _connect()
    try:
        return store.save_vehiculo(conn, payload, vehiculo_id)
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.delete("/api/despacho/v2/vehiculos/{vehiculo_id}")
async def api_vehiculo_delete(vehiculo_id: str, _user=Depends(require_utilidades)):
    conn = _connect()
    try:
        store.delete_vehiculo(conn, vehiculo_id)
        return {"ok": True}
    except Exception as exc:
        conn.rollback()
        _fail(exc)
    finally:
        conn.close()


@router.get("/api/despacho/v2/vehiculos/{vehiculo_id}/historial")
async def api_vehiculo_historial(vehiculo_id: str):
    conn = _connect()
    try:
        return {"registros": store.vehiculo_historial(conn, vehiculo_id)}
    finally:
        conn.close()
