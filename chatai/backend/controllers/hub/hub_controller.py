"""
controllers/hub/hub_controller.py
-----------------------------
Intranet launcher and module landing pages.

Routes:
  GET  /               → post-login hub (four modules)
  GET  /tarjas         → Tarjas home, redirects to /tarjas/dashboard
  GET  /tarjas/reportes → Tarjas report catalog
  GET  /sensores       → Sensores module landing
  GET  /configuracion  → editable utilities list
  GET  /despacho       → Despacho module landing
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from auth import require_auth, require_utilidades

router = APIRouter()

_templates: Jinja2Templates = None


def init(templates: Jinja2Templates) -> None:
    global _templates
    _templates = templates


@router.get("/", response_class=HTMLResponse)
async def hub_page(request: Request, _user=Depends(require_auth)):
    return _templates.TemplateResponse(request, "hub.html")


@router.get("/tarjas")
async def tarjas_home(request: Request, _user=Depends(require_auth)):
    query = request.url.query
    target = "/tarjas/dashboard"
    return RedirectResponse(url=f"{target}?{query}" if query else target, status_code=302)


@router.get("/tarjas/reportes", response_class=HTMLResponse)
async def tarjas_landing(request: Request, _user=Depends(require_auth)):
    return _templates.TemplateResponse(request, "tarjas_landing.html")


@router.get("/sensores", response_class=HTMLResponse)
async def sensors_landing(request: Request, _user=Depends(require_auth)):
    return _templates.TemplateResponse(request, "sensors_landing.html")


@router.get("/configuracion", response_class=HTMLResponse)
async def config_landing(request: Request, _user=Depends(require_utilidades)):
    return _templates.TemplateResponse(request, "config_landing.html")


@router.get("/despacho", response_class=HTMLResponse)
async def despacho_landing(request: Request, _user=Depends(require_auth)):
    return _templates.TemplateResponse(request, "despacho_landing.html")
