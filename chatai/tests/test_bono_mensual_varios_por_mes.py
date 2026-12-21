"""Two monthly bonuses for the same worker in the same month both fan out."""

import os
import sys

import psycopg2
import pytest
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"), interpolate=False)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import controllers.tarjas.tarjas_controller as tc  # noqa: E402


@pytest.fixture
def conn():
    c = psycopg2.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "5432")),
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )
    yield c
    c.rollback()
    c.close()


def test_two_bonuses_same_worker_month_both_fan_out(conn):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_bono_mensual (
            id_bono, trabajador, rut_trabajador, contratista,
            nombre_campo, id_cc, mes, monto, estado
        ) VALUES
            (
                't-bono-dos-a', 'Persona Dos Bonos Mes', '3-5',
                'TEST DOS BONOS SPA', 'ZUÑIGA', '883',
                DATE '2099-06-02', 40000, 'Pendiente'
            ),
            (
                't-bono-dos-b', 'Persona Dos Bonos Mes', '3-5',
                'TEST DOS BONOS SPA', 'ZUÑIGA', '883',
                DATE '2099-06-18', 15000, 'Pendiente'
            )
        RETURNING id_bono, mes, id_resumen_pagos
        """
    )
    inserted = cur.fetchall()
    assert len(inserted) == 2
    assert {row[1].isoformat() for row in inserted} == {"2099-06-02", "2099-06-18"}
    resumen_ids = [row[2] for row in inserted]
    assert len(set(resumen_ids)) == 2

    cur.execute(
        """
        SELECT "id_Resumen", tipo_pago, labor,
               total_tractor, total_trabajado, total_pagar,
               split_part(fecha, ' ', 1)
        FROM appsheet.tarjas_pagos
        WHERE "id_Resumen" = ANY(%s)
        ORDER BY total_trabajado
        """,
        (resumen_ids,),
    )
    mirrors = cur.fetchall()
    assert len(mirrors) == 2
    assert [(int(row[4]), row[6]) for row in mirrors] == [
        (15000, "06/18/2099"),
        (40000, "06/02/2099"),
    ]
    for row in mirrors:
        assert row[1] == "Bono"
        assert row[2] == "Bono mensual"
        assert int(row[3] or 0) == 0
        assert int(row[4]) == int(row[5])

    where, params = tc._build_bono_mensual_filters(
        "2099-06", contratista="TEST DOS BONOS SPA"
    )
    listed = tc._query_bono_mensual_rows(cur, where, params)
    assert sorted(int(row["monto"]) for row in listed) == [15000, 40000]

    cur.execute(
        """
        UPDATE appsheet.tarjas_bono_mensual
        SET monto = 18000
        WHERE id_bono = 't-bono-dos-b'
        """
    )
    cur.execute(
        """
        SELECT total_trabajado
        FROM appsheet.tarjas_pagos
        WHERE "id_Resumen" = ANY(%s)
        ORDER BY total_trabajado
        """,
        (resumen_ids,),
    )
    assert [int(row[0]) for row in cur.fetchall()] == [18000, 40000]

    cur.execute(
        """
        UPDATE appsheet.tarjas_bono_mensual
        SET mes = DATE '2099-06-08'
        WHERE id_bono = 't-bono-dos-b'
        """
    )
    cur.execute(
        """
        SELECT split_part(fecha, ' ', 1)
        FROM appsheet.tarjas_pagos
        WHERE "id_Resumen" = (
            SELECT id_resumen_pagos
            FROM appsheet.tarjas_bono_mensual
            WHERE id_bono = 't-bono-dos-b'
        )
        """
    )
    assert cur.fetchone()[0] == "06/08/2099"

    cur.execute(
        "DELETE FROM appsheet.tarjas_bono_mensual WHERE id_bono = 't-bono-dos-a'"
    )
    cur.execute(
        """
        SELECT "id_Resumen", total_trabajado
        FROM appsheet.tarjas_pagos
        WHERE "id_Resumen" = ANY(%s)
        """,
        (resumen_ids,),
    )
    left = cur.fetchall()
    assert len(left) == 1
    assert int(left[0][1]) == 18000
