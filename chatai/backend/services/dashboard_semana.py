"""Running close week for the dashboard: Wednesday to Tuesday.

Tarjas money is Costo Empresa via tarjas_empresa.fold_costo_empresa.
Harvest money (piece rate and daily floor) comes from cosecha_rendimiento
and never passes through the tarjas factors.
"""

from __future__ import annotations

import datetime

from services.cosecha_rendimiento import fold, rut_key
from tarjas_empresa import fold_costo_empresa

WEDNESDAY = 2  # date.weekday(): Monday 0 … Wednesday 2
DAYS = 7
_DAY_LABELS = ("Mié", "Jue", "Vie", "Sáb", "Dom", "Lun", "Mar")


def close_week(anchor: datetime.date, today: datetime.date) -> dict:
    """The Wednesday–Tuesday week that holds `anchor`, filled up to `today`.

    Fri 11 Dec 2026 → 2026-12-09 .. 2026-12-15, three elapsed days.
    Tue 15 Dec 2026 → 2026-12-09 .. 2026-12-15, seven elapsed days.
    """
    start = anchor - datetime.timedelta(days=(anchor.weekday() - WEDNESDAY) % DAYS)
    end = start + datetime.timedelta(days=DAYS - 1)
    elapsed = max(0, min(DAYS, (today - start).days + 1))
    prev_start = start - datetime.timedelta(days=DAYS)
    return {
        "inicio": start,
        "termino": end,
        "transcurridos": elapsed,
        "ultimo_dia": start + datetime.timedelta(days=elapsed - 1) if elapsed else None,
        "anterior_inicio": prev_start,
        "anterior_termino": start - datetime.timedelta(days=1),
        "anterior_ventana_termino": (
            prev_start + datetime.timedelta(days=elapsed - 1) if elapsed else None
        ),
    }


def daily_columns(week: dict, rows) -> list[dict]:
    """Seven columns. rows: (fecha, tipo_pago, total_trabajado). Future days are None."""
    by_day: dict[datetime.date, list] = {}
    for fecha, tipo, trab in rows:
        by_day.setdefault(fecha, []).append((tipo, trab))
    out = []
    for i in range(DAYS):
        day = week["inicio"] + datetime.timedelta(days=i)
        elapsed = i < week["transcurridos"]
        out.append({
            "fecha": day.isoformat(),
            "dia": i + 1,
            "etiqueta": _DAY_LABELS[i],
            "futuro": not elapsed,
            "total": fold_costo_empresa(by_day.get(day, [])) if elapsed else None,
        })
    return out


def window_total(rows, first: datetime.date, last: datetime.date | None) -> float:
    """Costo Empresa of rows (fecha, tipo_pago, total_trabajado) between first and last."""
    if last is None:
        return 0.0
    return fold_costo_empresa(
        (tipo, trab) for fecha, tipo, trab in rows if first <= fecha <= last
    )


def projection(acumulado: float, prev_window: float, prev_total: float,
               elapsed: int) -> float | None:
    """Estimated Costo Empresa at Tuesday close.

    Uses last week's shape: acumulado × (previous full week / previous same
    window). Without a previous window, the daily average × 7. Tuesday is
    already the real total.
    """
    if elapsed <= 0:
        return None
    if elapsed >= DAYS:
        return float(acumulado)
    if prev_window > 0:
        return round(acumulado * prev_total / prev_window)
    return round(acumulado / elapsed * DAYS)


def _nest(rows) -> dict[str, dict[str, list]]:
    campos: dict[str, dict[str, list]] = {}
    for campo, contratista, tipo, trab in rows:
        campo = campo or "Sin campo"
        contratista = contratista or "Sin contratista"
        campos.setdefault(campo, {}).setdefault(contratista, []).append((tipo, trab))
    return campos


def by_campo(rows, previous=()) -> list[dict]:
    """rows: (nombre_campo, contratista, tipo_pago, total_trabajado) → campo → contratista.

    previous: same shape for the previous week's same window. Each campo and
    contratista carries `anterior` so the page can show ↑ / ↓.
    """
    prev = _nest(previous)
    out = []
    for campo, contratistas in _nest(rows).items():
        prev_campo = prev.get(campo, {})
        items = [
            {
                "contratista": name,
                "total": fold_costo_empresa(pairs),
                "anterior": fold_costo_empresa(prev_campo.get(name, [])),
            }
            for name, pairs in contratistas.items()
        ]
        items.sort(key=lambda r: (-r["total"], r["contratista"]))
        out.append({
            "campo": campo,
            "total": sum(r["total"] for r in items),
            "anterior": sum(fold_costo_empresa(p) for p in prev_campo.values()),
            "contratistas": items,
        })
    out.sort(key=lambda r: (-r["total"], r["campo"]))
    return out


def cosecha_by_predio(detalle: dict) -> list[dict]:
    """Per predio harvest totals from query_detalle rows (one row per person and day).

    The floor is already counted once per person and day in those rows.
    An empty list means the strip is not shown.
    """
    predios: dict[str, dict] = {}
    people: dict[str, set] = {}
    days: dict[str, int] = {}
    prices: dict[str, dict] = {}
    for row in detalle.get("rows") or []:
        name = row.get("predio") or "Sin predio"
        bucket = predios.setdefault(
            name, {"predio": name, "capachos": 0, "personas": 0, "trato": 0, "piso": 0}
        )
        days[name] = days.get(name, 0) + 1
        fecha = str(row.get("fecha") or "")
        latest = prices.setdefault(name, {"fecha": "", "precios": set()})
        if fecha > latest["fecha"]:
            latest["fecha"], latest["precios"] = fecha, set()
        if fecha == latest["fecha"] and row.get("precio") is not None:
            latest["precios"].add(int(row["precio"]))
        bucket["capachos"] += int(row.get("capachos") or 0)
        bucket["trato"] += int(row.get("trato") or 0)
        bucket["piso"] += int(row.get("piso") or 0)
        people.setdefault(name, set()).add(
            (row.get("trabajador") or "", rut_key(row.get("rut")))
        )
    out = []
    for name, bucket in predios.items():
        if bucket["capachos"] <= 0:
            continue
        bucket["personas"] = len(people[name])
        # One query_detalle row is one person on one day.
        bucket["capachos_persona_dia"] = round(bucket["capachos"] / days[name], 1)
        vigentes = sorted(prices[name]["precios"])
        bucket["precio_vigente"] = vigentes
        bucket["precio_fecha"] = prices[name]["fecha"] or None
        out.append(bucket)
    out.sort(key=lambda r: r["predio"])
    return out


ALERT_LOOKBACK_DAYS = 3


def _farm_workday(alert_config: dict | None, campo: str | None, day: datetime.date) -> bool:
    """True when the registration alert is on for this farm and weekday.

    `alert_config` is None only in unit tests that still check the old
    three-day rule. Production always passes the saved Alertas config.
    """
    if alert_config is None:
        return True
    if not alert_config.get("activo"):
        return False
    farm = (alert_config.get("campos") or {}).get(fold(campo))
    if not farm or not farm.get("activo"):
        return False
    days = farm.get("dias") or []
    index = day.weekday()
    return bool(days[index]) if index < len(days) else False


def calendar(week: dict, rows, alert_config: dict | None = None) -> dict:
    """Who has tarjas on each elapsed day, and who stopped.

    rows: (fecha, contratista[, campo]) with any estado, from
    ALERT_LOOKBACK_DAYS before the week start up to the last elapsed day.
    Registration is what matters here, not approval.

    A contratista gets an alert on day D when they have tarjas in any of the
    three days before D but none on D, and D is a work day of a farm they
    worked on in that lookback, according to the Alertas configuration.
    """
    by_day: dict[datetime.date, set] = {}
    farms_by_day: dict[datetime.date, dict[str, set]] = {}
    for row in rows:
        fecha, contratista = row[0], row[1]
        campo = row[2] if len(row) > 2 else None
        if not contratista:
            continue
        by_day.setdefault(fecha, set()).add(contratista)
        if campo:
            farms_by_day.setdefault(fecha, {}).setdefault(contratista, set()).add(campo)
    seen_in_week = set()
    days = []
    for i in range(DAYS):
        day = week["inicio"] + datetime.timedelta(days=i)
        elapsed = i < week["transcurridos"]
        present = sorted(by_day.get(day, set())) if elapsed else []
        alerts = []
        if elapsed:
            recent = set()
            for back in range(1, ALERT_LOOKBACK_DAYS + 1):
                recent |= by_day.get(day - datetime.timedelta(days=back), set())
            missing = sorted(recent - set(present))
            if alert_config is None:
                alerts = missing
            else:
                for name in missing:
                    farms = set()
                    for back in range(1, ALERT_LOOKBACK_DAYS + 1):
                        farms |= farms_by_day.get(
                            day - datetime.timedelta(days=back), {}
                        ).get(name, set())
                    if any(_farm_workday(alert_config, farm, day) for farm in farms):
                        alerts.append(name)
        seen_in_week |= set(present)
        days.append({
            "fecha": day.isoformat(),
            "futuro": not elapsed,
            "contratistas": present,
            "alertas": alerts,
            # An elapsed day with no tarjas at all, in any estado.
            "faltan_datos": elapsed and not present,
        })
    everyone = set(seen_in_week)
    for d in days:
        everyone |= set(d["alertas"])
    return {"contratistas": sorted(everyone), "dias": days}
