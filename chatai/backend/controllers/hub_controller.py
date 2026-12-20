"""
controllers/hub_controller.py
-----------------------------
Intranet launcher and module landing pages.

Routes:
  GET  /               → post-login hub (four modules)
  GET  /tarjas         → Tarjas report catalog
  GET  /sensores       → Sensores module landing
  GET  /configuracion  → editable utilities list
  GET  /despacho       → Despacho construction placeholder
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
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


@router.get("/tarjas", response_class=HTMLResponse)
async def tarjas_landing(request: Request, _user=Depends(require_auth)):
    return _templates.TemplateResponse(request, "tarjas_landing.html")


@router.get("/sensores", response_class=HTMLResponse)
async def sensors_landing(request: Request, _user=Depends(require_auth)):
    return _templates.TemplateResponse(request, "sensors_landing.html")


@router.get("/configuracion", response_class=HTMLResponse)
async def config_landing(request: Request, _user=Depends(require_utilidades)):
    return _templates.TemplateResponse(request, "config_landing.html")


@router.get("/despacho", response_class=HTMLResponse)
async def despacho_construction(request: Request, _user=Depends(require_auth)):
    return _templates.TemplateResponse(request, "despacho_construction.html")
