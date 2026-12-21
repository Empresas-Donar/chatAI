"""In-memory cache for dashboard payloads.

The dashboard opens on every Tarjas visit and each load runs several
Cloud SQL round trips. A cached payload stays valid while the source
tables have the same insert, update and delete counts. Keys include the
Santiago date so a week payload cannot cross midnight.
"""

from __future__ import annotations

import copy
import threading

_MAX_ENTRIES = 256

# Tables the dashboard reads. A write to any of them changes the stamp.
_SOURCE_TABLES = (
    ("appsheet", "tarjas_pagos"),
    ("appsheet", "cosecha_zuniga_escaneo"),
    ("appsheet", "cosecha_zuniga_salidas_trabajador"),
    ("appsheet", "cosecha_zuniga_contratistas"),
    ("appsheet", "cosecha_zuniga_cuarteles"),
    ("appsheet", "cosecha_app_escaneo"),
    ("appsheet", "cosecha_app_salidas_trabajador"),
    ("appsheet", "cosecha_app_contratistas"),
    ("appsheet", "cosecha_app_cuarteles"),
    ("public", "sensor_inventory"),
    ("intranet", "alerta"),
    ("intranet", "campos"),
)

_lock = threading.Lock()
_store: dict[tuple, tuple[str, object]] = {}


def make_key(*parts) -> tuple:
    return tuple("" if part is None else str(part) for part in parts)


def read_fingerprint(cur) -> str:
    """Insert, update and delete counts of the dashboard source tables."""
    cur.execute(
        """
        SELECT schemaname, relname, n_tup_ins, n_tup_upd, n_tup_del
        FROM pg_stat_user_tables
        WHERE (schemaname, relname) IN %s
        ORDER BY 1, 2
        """,
        (_SOURCE_TABLES,),
    )
    return "|".join(
        f"{schema}.{name}:{inserted}:{updated}:{deleted}"
        for schema, name, inserted, updated, deleted in cur.fetchall()
    )


def get(key: tuple, fingerprint: str):
    with _lock:
        hit = _store.get(key)
        if hit is None or hit[0] != fingerprint:
            return None
        return copy.deepcopy(hit[1])


def put(key: tuple, fingerprint: str, value) -> None:
    with _lock:
        _store[key] = (fingerprint, copy.deepcopy(value))
        while len(_store) > _MAX_ENTRIES:
            oldest = next(iter(_store))
            _store.pop(oldest, None)


def clear() -> None:
    with _lock:
        _store.clear()
