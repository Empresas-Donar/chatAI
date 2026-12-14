-- Alerta de no tarja por contratista y tractorista (issue #206).
--
-- Apagado por defecto: hasta que el administrador lo prenda en Utilidades →
-- Alertas, las 08:00 siguen avisando solo cuando el campo completo no tiene
-- tarjas. Prendido, el mismo mensaje también nombra a cada contratista o
-- tractorista que tenía tarjas en los 3 días anteriores y ese día no.

ALTER TABLE intranet.alerta
    ADD COLUMN IF NOT EXISTS por_contratista BOOLEAN NOT NULL DEFAULT FALSE;
