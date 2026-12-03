"""Editing supervisor hours recalculates the Al día amount on tarjas_pagos."""

import os

import psycopg2
import pytest
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"), interpolate=False)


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


def _seed(cur, sup_id, pago_id, horas_sup, horas_pago, valor, total, contratista):
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_supervisor (id_supervisor, fecha, horas_trabajadas)
        VALUES (%s, '2099-12-31 00:00:00', %s)
        """,
        (sup_id, horas_sup),
    )
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_det_supervisor (id_detalle, id_supervisor)
        VALUES (%s, %s)
        """,
        (pago_id, sup_id),
    )
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_pagos (
            "id_Resumen", fecha, trabajador, tipo_pago, horas_trabajadas,
            valor_jornada, total_jornada, total_trabajado,
            total_contratista, contratista_jornada, total_pagar, estado
        ) VALUES (
            %s, '12/31/2099 00:00:00', 'Test Horas', 'Al dia', %s,
            %s, %s, %s, %s, %s, 0, 'Pendiente'
        )
        """,
        (pago_id, horas_pago, valor, total, total, contratista, contratista),
    )


def _totals(cur, pago_id):
    cur.execute(
        """
        SELECT horas_trabajadas, total_jornada, total_trabajado,
               total_contratista, contratista_jornada, total_pagar
        FROM appsheet.tarjas_pagos
        WHERE "id_Resumen" = %s
        """,
        (pago_id,),
    )
    return cur.fetchone()


def test_167_trigger_is_enabled(conn):
    cur = conn.cursor()
    cur.execute(
        """
        SELECT tgenabled::text
        FROM pg_trigger
        WHERE tgname = 'trg_sync_horas_supervisor'
          AND tgrelid = 'appsheet.tarjas_supervisor'::regclass
        """
    )
    row = cur.fetchone()
    assert row is not None, "trg_sync_horas_supervisor is not installed"
    assert row[0] == "O"


def test_167_supervisor_hour_change_recalculates_jornada(conn):
    cur = conn.cursor()
    _seed(cur, "t167-sup", "t167-pago", "75", 75, "2933.333333333", 220000, 110000)

    cur.execute(
        """
        UPDATE appsheet.tarjas_supervisor
           SET horas_trabajadas = '7.5'
         WHERE id_supervisor = 't167-sup'
        """
    )
    horas, jornada, trabajado, contratista, c_jornada, pagar = _totals(cur, "t167-pago")
    assert float(horas) == 7.5
    assert int(jornada) == 22000
    assert int(trabajado) == 22000
    assert int(contratista) == 11000
    assert int(c_jornada) == 11000
    assert int(pagar) == 0


def test_167_comma_hours_on_scaled_rate_are_left_alone(conn):
    """7,5 stored as 75 with the rate already divided must not drop the day to $2.200."""
    cur = conn.cursor()
    _seed(cur, "t167-sup-scaled", "t167-pago-scaled", "7,5", 75, "293.333333333", 22000, 11000)

    cur.execute(
        """
        UPDATE appsheet.tarjas_supervisor
           SET horas_trabajadas = '8'
         WHERE id_supervisor = 't167-sup-scaled'
        """
    )
    horas, jornada, _, contratista, _, _ = _totals(cur, "t167-pago-scaled")
    assert float(horas) == 75
    assert int(jornada) == 22000
    assert int(contratista) == 11000


def _seed_trato(cur, pago_id, horas):
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_pagos (
            "id_Resumen", fecha, contratista, trabajador, tipo_pago,
            horas_trabajadas, rendimiento, valor_trato,
            total_trabajado, total_contratista, total_pagar, estado
        ) VALUES (
            %s, '11/30/2099 00:00:00', 'HERBI ML SPA', 'Test Trato Horas',
            'trato', %s, 1064, 20, 21280, 9550, 0, 'Aprobado'
        )
        """,
        (pago_id, horas),
    )


def _assert_trato_hours_only(cur, pago_id, horas):
    got, _, trabajado, contratista, _, pagar = _totals(cur, pago_id)
    assert float(got) == horas
    assert int(trabajado) == 21280
    assert int(contratista) == 9550
    assert int(pagar) == 0


def test_192_trato_hours_follow_supervisor_without_touching_pay(conn):
    """Editing the tarja from a full day down to 4.5 h does not change the pay."""
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_supervisor (id_supervisor, fecha, horas_trabajadas)
        VALUES ('t192-sup', '2099-11-30 00:00:00', '9')
        """
    )
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_det_supervisor (id_detalle, id_supervisor)
        VALUES ('t192-pago', 't192-sup')
        """
    )
    _seed_trato(cur, "t192-pago", 9)
    _assert_trato_hours_only(cur, "t192-pago", 9)

    cur.execute(
        """
        UPDATE appsheet.tarjas_supervisor
           SET horas_trabajadas = '4.5'
         WHERE id_supervisor = 't192-sup'
        """
    )
    _assert_trato_hours_only(cur, "t192-pago", 4.5)


def test_192_trato_born_after_the_tarja_takes_its_hours(conn):
    """The pago is inserted at 9 h when the tarja link already says 4.5."""
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_supervisor (id_supervisor, fecha, horas_trabajadas)
        VALUES ('t192-born-sup', '2099-11-30 00:00:00', '4.5')
        """
    )
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_det_supervisor (id_detalle, id_supervisor)
        VALUES ('t192-born-pago', 't192-born-sup')
        """
    )
    _seed_trato(cur, "t192-born-pago", 9)
    _assert_trato_hours_only(cur, "t192-born-pago", 4.5)


def test_192_trato_link_born_after_the_pago_copies_hours(conn):
    """The pago exists at 9 h. Linking it to a 4.5 h tarja rewrites the hours."""
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_supervisor (id_supervisor, fecha, horas_trabajadas)
        VALUES ('t192-link-sup', '2099-11-30 00:00:00', '4,5')
        """
    )
    _seed_trato(cur, "t192-link-pago", 9)
    _assert_trato_hours_only(cur, "t192-link-pago", 9)

    cur.execute(
        """
        INSERT INTO appsheet.tarjas_det_supervisor (id_detalle, id_supervisor)
        VALUES ('t192-link-pago', 't192-link-sup')
        """
    )
    _assert_trato_hours_only(cur, "t192-link-pago", 4.5)


def test_192_tarja_born_last_copies_hours_onto_trato(conn):
    """Pago and link exist first. Inserting the tarja at 4.5 h fixes the pago."""
    cur = conn.cursor()
    _seed_trato(cur, "t192-last-pago", 9)
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_det_supervisor (id_detalle, id_supervisor)
        VALUES ('t192-last-pago', 't192-last-sup')
        """
    )
    _assert_trato_hours_only(cur, "t192-last-pago", 9)

    cur.execute(
        """
        INSERT INTO appsheet.tarjas_supervisor (id_supervisor, fecha, horas_trabajadas)
        VALUES ('t192-last-sup', '2099-11-30 00:00:00', '4.5')
        """
    )
    _assert_trato_hours_only(cur, "t192-last-pago", 4.5)


def test_192_aldia_birth_does_not_take_the_tarja_hours(conn):
    """Al día keeps the hours it was inserted with. Copying them would change the pay."""
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_supervisor (id_supervisor, fecha, horas_trabajadas)
        VALUES ('t192-dia-sup', '2099-11-30 00:00:00', '4.5')
        """
    )
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_det_supervisor (id_detalle, id_supervisor)
        VALUES ('t192-dia-pago', 't192-dia-sup')
        """
    )
    cur.execute(
        """
        INSERT INTO appsheet.tarjas_pagos (
            "id_Resumen", fecha, trabajador, tipo_pago, horas_trabajadas,
            valor_jornada, total_jornada, total_trabajado,
            total_contratista, contratista_jornada, total_pagar, estado
        ) VALUES (
            't192-dia-pago', '11/30/2099 00:00:00', 'Test Dia', 'Al dia', 9,
            3000, 27000, 27000, 13500, 13500, 0, 'Aprobado'
        )
        """
    )
    horas, jornada, trabajado, contratista, _, pagar = _totals(cur, "t192-dia-pago")
    assert float(horas) == 9
    assert int(jornada) == 27000
    assert int(trabajado) == 27000
    assert int(contratista) == 13500
    assert int(pagar) == 0

