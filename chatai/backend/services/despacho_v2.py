"""
services/despacho_v2.py
-----------------------
Intranet reads and writes for despacho_v2_* catalogs and records.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import secrets
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from google.cloud import bigquery
from google.oauth2 import service_account
from psycopg2 import errors
from psycopg2.extras import Json, RealDictCursor

logger = logging.getLogger("services.despacho_v2")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ODOO_HEADERS = [
    "Vendedor",
    "Líneas del pedido/Producto/Nombre",
    "Líneas del pedido/Cantidad",
    "Líneas del pedido/Código de Distribución Analítica/Código",
    "Líneas del pedido/Precio un.",
    "",
    "partner_id",
    "order_line/product_id",
    "order_line/product_qty",
    "order_line/analytic_distribution",
    "order_line/price_unit",
]

_HARVEST_NAME = re.compile(
    r"pim\.|pim |piment|lechuga|alm[aá]cigo|bunching",
    re.IGNORECASE,
)
_SKIP_NAME = re.compile(
    r"semillero|carro|camioneta|servicio|proyecto",
    re.IGNORECASE,
)

_BQ_CC_QUERY = """
SELECT
  CAST(id AS STRING) AS id,
  code,
  COALESCE(
    JSON_VALUE(name, '$.es_CL'),
    JSON_VALUE(name, '$.en_US'),
    CAST(name AS STRING)
  ) AS nombre,
  active
FROM `ace-scarab-484515-v1.odoo_data.CC_analiticos`
"""


def new_id() -> str:
    return secrets.token_hex(4)


def parse_iso_date(value: str | None) -> date | None:
    text = (value or "").strip()
    if not text:
        return None
    if not _DATE_RE.match(text):
        raise ValueError("Fecha inválida")
    return date.fromisoformat(text)


def json_ready(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: json_ready(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_ready(v) for v in value]
    return value


def _cursor(conn):
    return conn.cursor(cursor_factory=RealDictCursor)


def list_campos(conn) -> list[dict]:
    with _cursor(conn) as cur:
        cur.execute(
            """
            SELECT "id_campo"::text AS id_campo, nombre
            FROM appsheet.tarjas_campo
            ORDER BY "id_campo"
            """
        )
        return [dict(row) for row in cur.fetchall()]


def campo_name(campos: list[dict], campo_id: str | None) -> str:
    if not campo_id:
        return "Sin campo"
    for row in campos:
        if row["id_campo"] == str(campo_id):
            return row["nombre"]
    return str(campo_id)


def list_registros(
    conn,
    date_from: date | None,
    date_to: date | None,
    campo_id: str | None,
) -> list[dict]:
    clauses = ["TRUE"]
    params: list[Any] = []
    if date_from:
        clauses.append("d.fecha >= %s")
        params.append(date_from)
    if date_to:
        clauses.append("d.fecha <= %s")
        params.append(date_to)
    if campo_id:
        clauses.append("d.campo_id = %s")
        params.append(campo_id)
    sql = f"""
        SELECT
          d.despacho_id,
          d.fecha,
          d.campo_id,
          d.chofer_id,
          d.vehiculo_id,
          d.usuario_id,
          c.nombre AS chofer,
          v.patente,
          u.nombre AS usuario,
          (
            SELECT COUNT(*) FROM appsheet.despacho_v2_pedidos p
            WHERE p.despacho_id = d.despacho_id
          )::int AS pedidos,
          (
            SELECT COUNT(*)
            FROM appsheet.despacho_v2_despacho_productos lp
            JOIN appsheet.despacho_v2_pedidos p ON p.pedido_id = lp.pedido_id
            WHERE p.despacho_id = d.despacho_id
          )::int AS lineas
        FROM appsheet.despacho_v2_despachos d
        LEFT JOIN appsheet.despacho_v2_choferes c ON c.chofer_id = d.chofer_id
        LEFT JOIN appsheet.despacho_v2_vehiculos v ON v.vehiculo_id = d.vehiculo_id
        LEFT JOIN appsheet.despacho_v2_usuarios u ON u.usuario_id = d.usuario_id
        WHERE {' AND '.join(clauses)}
        ORDER BY d.fecha DESC, d.despacho_id
    """
    campos = list_campos(conn)
    with _cursor(conn) as cur:
        cur.execute(sql, params)
        rows = []
        for row in cur.fetchall():
            item = dict(row)
            item["campo"] = campo_name(campos, item.get("campo_id"))
            rows.append(json_ready(item))
        return rows


def get_registro(conn, despacho_id: str) -> dict | None:
    campos = list_campos(conn)
    with _cursor(conn) as cur:
        cur.execute(
            """
            SELECT
              d.despacho_id, d.fecha, d.campo_id, d.chofer_id, d.vehiculo_id, d.usuario_id,
              c.nombre AS chofer, c.rut AS chofer_rut, v.patente, u.nombre AS usuario
            FROM appsheet.despacho_v2_despachos d
            LEFT JOIN appsheet.despacho_v2_choferes c ON c.chofer_id = d.chofer_id
            LEFT JOIN appsheet.despacho_v2_vehiculos v ON v.vehiculo_id = d.vehiculo_id
            LEFT JOIN appsheet.despacho_v2_usuarios u ON u.usuario_id = d.usuario_id
            WHERE d.despacho_id = %s
            """,
            (despacho_id,),
        )
        header = cur.fetchone()
        if not header:
            return None
        item = dict(header)
        item["campo"] = campo_name(campos, item.get("campo_id"))
        cur.execute(
            """
            SELECT
              p.pedido_id, p.cliente_id, p.destino, cl.nombre AS cliente
            FROM appsheet.despacho_v2_pedidos p
            JOIN appsheet.despacho_v2_clientes cl ON cl.cliente_id = p.cliente_id
            WHERE p.despacho_id = %s
            ORDER BY cl.nombre, p.destino
            """,
            (despacho_id,),
        )
        pedidos = []
        for pedido in cur.fetchall():
            block = dict(pedido)
            cur.execute(
                """
                SELECT
                  lp.despacho_productos_id, lp.cantidad, lp.fecha_cosecha,
                  pr.nombre AS producto, ca.nombre AS calidad, fv.nombre AS forma_venta
                FROM appsheet.despacho_v2_despacho_productos lp
                JOIN appsheet.despacho_v2_productos pr ON pr.producto_id = lp.producto_id
                LEFT JOIN appsheet.despacho_v2_calidades ca ON ca.calidad_id = lp.calidad_id
                JOIN appsheet.despacho_v2_formas_venta fv ON fv.forma_venta_id = lp.forma_venta_id
                WHERE lp.pedido_id = %s
                ORDER BY pr.nombre
                """,
                (block["pedido_id"],),
            )
            block["lineas"] = [json_ready(dict(line)) for line in cur.fetchall()]
            pedidos.append(json_ready(block))
        item["pedidos"] = pedidos
        return json_ready(item)


def _partner_name(client_name: str | None, odoo_data: Any) -> str:
    data = odoo_data
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            data = None
    if isinstance(data, dict):
        partner = (data.get("nombre_odoo") or "").strip()
        if partner:
            return partner
    return (client_name or "").strip()


def _analytic_json(odoo_data: Any) -> tuple[str, str]:
    analytic = _analytic_id(odoo_data)
    if not analytic:
        return "", ""
    data = odoo_data
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            data = {analytic: 100}
    if not isinstance(data, dict) or not data:
        data = {analytic: 100}
    return analytic, json.dumps(data)


def _line_price(
    cur,
    producto_id: str,
    calidad_id: str | None,
    forma_venta_id: str,
    cliente_id: str,
    on_date: date,
) -> Decimal | None:
    if not calidad_id:
        return None
    cur.execute(
        """
        SELECT precio
        FROM appsheet.despacho_v2_precios
        WHERE producto_id = %s
          AND calidad_id = %s
          AND forma_venta_id = %s
          AND fecha <= %s
          AND (cliente_id = %s OR cliente_id IS NULL)
        ORDER BY (cliente_id IS NOT NULL) DESC, fecha DESC
        LIMIT 1
        """,
        (producto_id, calidad_id, forma_venta_id, on_date, cliente_id),
    )
    row = cur.fetchone()
    if not row:
        return None
    return row["precio"]


def odoo_export_csv(conn, despacho_id: str) -> tuple[str, str]:
    header = get_registro(conn, despacho_id)
    if not header:
        raise KeyError("Despacho no encontrado")

    with _cursor(conn) as cur:
        cur.execute(
            """
            SELECT
              p.cliente_id, cl.nombre AS cliente, cl.odoo_data AS cliente_odoo,
              lp.producto_id, lp.calidad_id, lp.forma_venta_id, lp.cantidad,
              pr.nombre AS producto, pr.odoo_data AS producto_odoo
            FROM appsheet.despacho_v2_pedidos p
            JOIN appsheet.despacho_v2_clientes cl ON cl.cliente_id = p.cliente_id
            JOIN appsheet.despacho_v2_despacho_productos lp ON lp.pedido_id = p.pedido_id
            JOIN appsheet.despacho_v2_productos pr ON pr.producto_id = lp.producto_id
            WHERE p.despacho_id = %s
            ORDER BY cl.nombre, pr.nombre
            """,
            (despacho_id,),
        )
        lines = [dict(row) for row in cur.fetchall()]
        if not lines:
            raise ValueError("Este despacho no tiene productos para exportar")

        output = io.StringIO()
        writer = csv.writer(output, quoting=csv.QUOTE_MINIMAL)
        writer.writerow(_ODOO_HEADERS)
        prev_client = None
        fecha = date.fromisoformat(str(header["fecha"])[:10])
        for line in lines:
            partner = _partner_name(line.get("cliente"), line.get("cliente_odoo"))
            product_id, analytic = _analytic_json(line.get("producto_odoo"))
            price = _line_price(
                cur,
                line["producto_id"],
                line.get("calidad_id"),
                line["forma_venta_id"],
                line["cliente_id"],
                fecha,
            )
            qty = line.get("cantidad")
            qty_val = float(qty) if qty is not None else ""
            if isinstance(qty_val, float) and qty_val.is_integer():
                qty_val = int(qty_val)
            price_val = "" if price is None else str(price)
            first = line["cliente_id"] != prev_client
            prev_client = line["cliente_id"]
            writer.writerow(
                [
                    (line.get("cliente") or "") if first else "",
                    line.get("producto") or "",
                    qty_val,
                    product_id,
                    price_val,
                    "",
                    partner if first else "",
                    product_id,
                    qty_val,
                    analytic,
                    price_val,
                ]
            )

    filename = f"odoo_despacho_{header['fecha']}_{despacho_id}.csv"
    return filename, output.getvalue()


def list_productos(conn) -> list[dict]:
    with _cursor(conn) as cur:
        cur.execute(
            """
            SELECT producto_id, nombre, odoo_data, activo
            FROM appsheet.despacho_v2_productos
            ORDER BY nombre
            """
        )
        rows = []
        for row in cur.fetchall():
            item = dict(row)
            item["odoo_id"] = _analytic_id(item.get("odoo_data"))
            item["activo"] = bool(item.get("activo"))
            rows.append(json_ready(item))
        return rows


def set_productos_activo(conn, producto_ids: list[str], activo: bool) -> dict:
    ids = []
    for item in producto_ids:
        text = str(item or "").strip()
        if text and text not in ids:
            ids.append(text)
    if not ids:
        raise ValueError("Marca al menos un producto")
    with _cursor(conn) as cur:
        cur.execute(
            """
            UPDATE appsheet.despacho_v2_productos
            SET activo = %s
            WHERE producto_id = ANY(%s)
            RETURNING producto_id
            """,
            (bool(activo), ids),
        )
        updated = [row["producto_id"] for row in cur.fetchall()]
        if len(updated) != len(ids):
            raise KeyError("Hay un producto que no existe")
    conn.commit()
    return {"updated": len(updated), "activo": bool(activo), "producto_ids": updated}


def set_producto_activo(conn, producto_id: str, activo: bool) -> dict:
    with _cursor(conn) as cur:
        cur.execute(
            """
            UPDATE appsheet.despacho_v2_productos
            SET activo = %s
            WHERE producto_id = %s
            RETURNING producto_id, nombre, odoo_data, activo
            """,
            (bool(activo), producto_id),
        )
        row = cur.fetchone()
        if not row:
            raise KeyError("Producto no encontrado")
        item = dict(row)
        item["odoo_id"] = _analytic_id(item.get("odoo_data"))
        item["activo"] = bool(item.get("activo"))
    conn.commit()
    return json_ready(item)


def _require_active_products(cur, producto_ids: list[str]) -> None:
    if not producto_ids:
        return
    cur.execute(
        """
        SELECT producto_id, activo
        FROM appsheet.despacho_v2_productos
        WHERE producto_id = ANY(%s)
        """,
        (producto_ids,),
    )
    found = {row["producto_id"]: bool(row["activo"]) for row in cur.fetchall()}
    missing = [item for item in producto_ids if item not in found]
    if missing:
        raise ValueError("Hay un producto que no existe")
    inactive = [item for item in producto_ids if not found[item]]
    if inactive:
        raise ValueError("No se puede usar un producto inactivo")


def _analytic_id(odoo_data: Any) -> str | None:
    if not odoo_data:
        return None
    if isinstance(odoo_data, str):
        try:
            odoo_data = json.loads(odoo_data)
        except json.JSONDecodeError:
            return None
    if isinstance(odoo_data, dict) and odoo_data:
        return str(next(iter(odoo_data)))
    return None


def _bq_client():
    key_b64 = os.getenv("BIGQUERY_KEY_B64")
    if key_b64:
        import base64
        import tempfile

        key_json = base64.b64decode(key_b64)
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".json")
        tmp.write(key_json)
        tmp.close()
        key_path = tmp.name
    else:
        key_path = os.getenv("BQ_KEY_PATH")
    project = os.getenv("BQ_PROJECT", "ace-scarab-484515-v1")
    credentials = service_account.Credentials.from_service_account_file(key_path)
    return bigquery.Client(project=project, credentials=credentials)


def _is_harvest_cc(nombre: str, code: str | None = None) -> bool:
    text = f"{code or ''} {nombre or ''}"
    if _SKIP_NAME.search(text):
        return False
    return bool(_HARVEST_NAME.search(text))


def sync_productos_odoo(conn) -> dict:
    client = _bq_client()
    odoo_rows = [dict(row) for row in client.query(_BQ_CC_QUERY).result()]
    by_id = {str(row["id"]): row for row in odoo_rows}
    harvest = [
        row for row in odoo_rows
        if row.get("active") and _is_harvest_cc(row.get("nombre") or "", row.get("code"))
    ]

    created = 0
    updated = 0
    unchanged = 0
    with _cursor(conn) as cur:
        cur.execute("SELECT producto_id, nombre, odoo_data FROM appsheet.despacho_v2_productos")
        existing = [dict(row) for row in cur.fetchall()]
        used_analytics = set()
        existing_names = {row["nombre"] for row in existing}

        for product in existing:
            analytic = _analytic_id(product.get("odoo_data"))
            if analytic:
                used_analytics.add(analytic)
            source = by_id.get(analytic) if analytic else None
            if not source:
                unchanged += 1
                continue
            new_data = {str(source["id"]): 100}
            current = product.get("odoo_data") or {}
            if isinstance(current, str):
                try:
                    current = json.loads(current)
                except json.JSONDecodeError:
                    current = {}
            if current == new_data or (
                isinstance(current, dict)
                and list(current.keys()) == [str(source["id"])]
                and float(next(iter(current.values()))) == 100
            ):
                unchanged += 1
                continue
            cur.execute(
                """
                UPDATE appsheet.despacho_v2_productos
                SET odoo_data = %s
                WHERE producto_id = %s
                """,
                (Json(new_data), product["producto_id"]),
            )
            updated += 1

        for source in harvest:
            analytic = str(source["id"])
            if analytic in used_analytics:
                continue
            code = (source.get("code") or "").strip()
            nombre = (source.get("nombre") or "").strip()
            label = f"{code}-{nombre}" if code and not nombre.startswith(f"{code}-") else nombre
            if not label or label in existing_names:
                continue
            cur.execute(
                """
                INSERT INTO appsheet.despacho_v2_productos (producto_id, nombre, odoo_data, activo)
                VALUES (%s, %s, %s, TRUE)
                """,
                (new_id(), label, Json({analytic: 100})),
            )
            existing_names.add(label)
            used_analytics.add(analytic)
            created += 1

    conn.commit()
    return {
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "total": len(existing) + created,
    }


def list_precios(conn) -> dict:
    with _cursor(conn) as cur:
        cur.execute(
            """
            SELECT
              p.precio_id, p.producto_id, p.calidad_id, p.forma_venta_id, p.cliente_id,
              p.precio, p.fecha,
              pr.nombre AS producto, ca.nombre AS calidad, fv.nombre AS forma_venta,
              cl.nombre AS cliente
            FROM appsheet.despacho_v2_precios p
            JOIN appsheet.despacho_v2_productos pr ON pr.producto_id = p.producto_id
            JOIN appsheet.despacho_v2_calidades ca ON ca.calidad_id = p.calidad_id
            JOIN appsheet.despacho_v2_formas_venta fv ON fv.forma_venta_id = p.forma_venta_id
            LEFT JOIN appsheet.despacho_v2_clientes cl ON cl.cliente_id = p.cliente_id
            ORDER BY pr.nombre, ca.nombre, fv.nombre, cl.nombre NULLS FIRST, p.fecha DESC
            """
        )
        precios = [json_ready(dict(row)) for row in cur.fetchall()]
        cur.execute(
            """
            SELECT producto_id, nombre, activo
            FROM appsheet.despacho_v2_productos
            ORDER BY nombre
            """
        )
        productos = []
        for row in cur.fetchall():
            item = dict(row)
            item["activo"] = bool(item.get("activo"))
            productos.append(item)
        cur.execute("SELECT calidad_id, nombre FROM appsheet.despacho_v2_calidades ORDER BY nombre")
        calidades = [dict(row) for row in cur.fetchall()]
        cur.execute("SELECT forma_venta_id, nombre FROM appsheet.despacho_v2_formas_venta ORDER BY nombre")
        formas = [dict(row) for row in cur.fetchall()]
        cur.execute("SELECT cliente_id, nombre FROM appsheet.despacho_v2_clientes ORDER BY nombre")
        clientes = [dict(row) for row in cur.fetchall()]
    return {
        "precios": precios,
        "productos": productos,
        "calidades": calidades,
        "formas": formas,
        "clientes": clientes,
    }


def _id_list(payload: dict, many_key: str, one_key: str) -> list[str]:
    raw = payload.get(many_key)
    if raw is None:
        value = (payload.get(one_key) or "").strip()
        return [value] if value or one_key == "cliente_id" else []
    if not isinstance(raw, list):
        raise ValueError("La selección debe ser una lista")
    values = []
    for item in raw:
        text = "" if item is None else str(item).strip()
        if text not in values:
            values.append(text)
    return values


def _precio_amount(payload: dict) -> Decimal:
    try:
        precio = Decimal(str(payload.get("precio")))
    except Exception as exc:
        raise ValueError("Precio inválido") from exc
    if precio < 0:
        raise ValueError("El precio no puede ser negativo")
    return precio


def save_precio(conn, payload: dict, precio_id: str | None = None) -> dict:
    calidad_id = (payload.get("calidad_id") or "").strip()
    forma_venta_id = (payload.get("forma_venta_id") or "").strip()
    fecha = parse_iso_date(payload.get("fecha"))
    precio = _precio_amount(payload)
    if not calidad_id or not forma_venta_id or not fecha:
        raise ValueError("Calidad, forma de venta y fecha son obligatorios")

    if precio_id:
        producto_id = (payload.get("producto_id") or "").strip()
        cliente_id = (payload.get("cliente_id") or "").strip() or None
        if not producto_id:
            raise ValueError("El producto es obligatorio")
        with _cursor(conn) as cur:
            cur.execute(
                "SELECT producto_id FROM appsheet.despacho_v2_precios WHERE precio_id = %s",
                (precio_id,),
            )
            current = cur.fetchone()
            if not current:
                raise KeyError("Precio no encontrado")
            if producto_id != current["producto_id"]:
                _require_active_products(cur, [producto_id])
            cur.execute(
                """
                UPDATE appsheet.despacho_v2_precios
                SET producto_id = %s, calidad_id = %s, forma_venta_id = %s,
                    cliente_id = %s, precio = %s, fecha = %s
                WHERE precio_id = %s
                """,
                (producto_id, calidad_id, forma_venta_id, cliente_id, precio, fecha, precio_id),
            )
            if cur.rowcount == 0:
                raise KeyError("Precio no encontrado")
        conn.commit()
        return {"precio_id": precio_id}

    producto_ids = [item for item in _id_list(payload, "producto_ids", "producto_id") if item]
    cliente_ids = _id_list(payload, "cliente_ids", "cliente_id")
    if not producto_ids:
        raise ValueError("Marca al menos un producto")
    if not cliente_ids:
        raise ValueError("Marca al menos un cliente o el precio general")

    saved = []
    with _cursor(conn) as cur:
        _require_active_products(cur, producto_ids)
        for producto_id in producto_ids:
            for cliente_raw in cliente_ids:
                cliente_id = cliente_raw or None
                new_precio_id = new_id()
                cur.execute(
                    """
                    INSERT INTO appsheet.despacho_v2_precios (
                      precio_id, producto_id, calidad_id, forma_venta_id, cliente_id, precio, fecha
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (producto_id, calidad_id, forma_venta_id, (COALESCE(cliente_id, ''::text)), fecha)
                    DO UPDATE SET precio = EXCLUDED.precio
                    RETURNING precio_id
                    """,
                    (
                        new_precio_id,
                        producto_id,
                        calidad_id,
                        forma_venta_id,
                        cliente_id,
                        precio,
                        fecha,
                    ),
                )
                saved.append(cur.fetchone()["precio_id"])
    conn.commit()
    return {"precio_ids": saved, "saved": len(saved)}


def delete_precio(conn, precio_id: str) -> None:
    with _cursor(conn) as cur:
        cur.execute(
            "DELETE FROM appsheet.despacho_v2_precios WHERE precio_id = %s",
            (precio_id,),
        )
        if cur.rowcount == 0:
            raise KeyError("Precio no encontrado")
    conn.commit()


def list_choferes(conn) -> list[dict]:
    with _cursor(conn) as cur:
        cur.execute(
            """
            SELECT
              c.chofer_id, c.nombre, c.rut,
              (
                SELECT COUNT(*) FROM appsheet.despacho_v2_despachos d
                WHERE d.chofer_id = c.chofer_id
              )::int AS despachos
            FROM appsheet.despacho_v2_choferes c
            ORDER BY lower(c.nombre)
            """
        )
        return [dict(row) for row in cur.fetchall()]


def save_chofer(conn, payload: dict, chofer_id: str | None = None) -> dict:
    nombre = " ".join((payload.get("nombre") or "").split())
    rut = (payload.get("rut") or "").strip() or None
    if not nombre:
        raise ValueError("El nombre es obligatorio")
    with _cursor(conn) as cur:
        if chofer_id:
            cur.execute(
                """
                UPDATE appsheet.despacho_v2_choferes
                SET nombre = %s, rut = %s
                WHERE chofer_id = %s
                """,
                (nombre, rut, chofer_id),
            )
            if cur.rowcount == 0:
                raise KeyError("Chofer no encontrado")
        else:
            chofer_id = new_id()
            cur.execute(
                """
                INSERT INTO appsheet.despacho_v2_choferes (chofer_id, nombre, rut)
                VALUES (%s, %s, %s)
                """,
                (chofer_id, nombre, rut),
            )
    conn.commit()
    return {"chofer_id": chofer_id}


def delete_chofer(conn, chofer_id: str) -> None:
    with _cursor(conn) as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM appsheet.despacho_v2_despachos WHERE chofer_id = %s",
            (chofer_id,),
        )
        if cur.fetchone()["n"]:
            raise ValueError("No se puede borrar: el chofer tiene despachos")
        cur.execute(
            "DELETE FROM appsheet.despacho_v2_choferes WHERE chofer_id = %s",
            (chofer_id,),
        )
        if cur.rowcount == 0:
            raise KeyError("Chofer no encontrado")
    conn.commit()


def chofer_historial(conn, chofer_id: str) -> list[dict]:
    return list_registros_for(conn, "d.chofer_id = %s", [chofer_id])


def list_vehiculos(conn) -> list[dict]:
    with _cursor(conn) as cur:
        cur.execute(
            """
            SELECT
              v.vehiculo_id, v.patente,
              (
                SELECT COUNT(*) FROM appsheet.despacho_v2_despachos d
                WHERE d.vehiculo_id = v.vehiculo_id
              )::int AS despachos
            FROM appsheet.despacho_v2_vehiculos v
            ORDER BY v.patente
            """
        )
        return [dict(row) for row in cur.fetchall()]


def save_vehiculo(conn, payload: dict, vehiculo_id: str | None = None) -> dict:
    patente = " ".join((payload.get("patente") or "").split()).upper()
    if not patente:
        raise ValueError("La patente es obligatoria")
    with _cursor(conn) as cur:
        if vehiculo_id:
            cur.execute(
                """
                UPDATE appsheet.despacho_v2_vehiculos
                SET patente = %s
                WHERE vehiculo_id = %s
                """,
                (patente, vehiculo_id),
            )
            if cur.rowcount == 0:
                raise KeyError("Vehículo no encontrado")
        else:
            vehiculo_id = new_id()
            cur.execute(
                """
                INSERT INTO appsheet.despacho_v2_vehiculos (vehiculo_id, patente)
                VALUES (%s, %s)
                """,
                (vehiculo_id, patente),
            )
    conn.commit()
    return {"vehiculo_id": vehiculo_id}


def delete_vehiculo(conn, vehiculo_id: str) -> None:
    with _cursor(conn) as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM appsheet.despacho_v2_despachos WHERE vehiculo_id = %s",
            (vehiculo_id,),
        )
        if cur.fetchone()["n"]:
            raise ValueError("No se puede borrar: el vehículo tiene despachos")
        cur.execute(
            "DELETE FROM appsheet.despacho_v2_vehiculos WHERE vehiculo_id = %s",
            (vehiculo_id,),
        )
        if cur.rowcount == 0:
            raise KeyError("Vehículo no encontrado")
    conn.commit()


def vehiculo_historial(conn, vehiculo_id: str) -> list[dict]:
    return list_registros_for(conn, "d.vehiculo_id = %s", [vehiculo_id])


def list_registros_for(conn, clause: str, params: list[Any]) -> list[dict]:
    campos = list_campos(conn)
    with _cursor(conn) as cur:
        cur.execute(
            f"""
            SELECT
              d.despacho_id, d.fecha, d.campo_id, c.nombre AS chofer, v.patente,
              (
                SELECT COUNT(*) FROM appsheet.despacho_v2_pedidos p
                WHERE p.despacho_id = d.despacho_id
              )::int AS pedidos
            FROM appsheet.despacho_v2_despachos d
            LEFT JOIN appsheet.despacho_v2_choferes c ON c.chofer_id = d.chofer_id
            LEFT JOIN appsheet.despacho_v2_vehiculos v ON v.vehiculo_id = d.vehiculo_id
            WHERE {clause}
            ORDER BY d.fecha DESC, d.despacho_id
            """,
            params,
        )
        rows = []
        for row in cur.fetchall():
            item = dict(row)
            item["campo"] = campo_name(campos, item.get("campo_id"))
            rows.append(json_ready(item))
        return rows


def unique_error(exc: Exception) -> str | None:
    if isinstance(exc, errors.UniqueViolation):
        return "Ya existe un registro con esos datos"
    if isinstance(exc, errors.CheckViolation):
        return "El RUT no es válido"
    return None
