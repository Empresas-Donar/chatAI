-- Empresa Donar a la que factura cada contratista en cada campo.
-- Un mismo contratista puede facturar a Donar Uno en Talagante y a
-- Donar Dos en Isla de Maipo o Zúñiga. No agrega columnas a AppSheet.

CREATE TABLE IF NOT EXISTS intranet.contratista_empresa (
  id_intranet TEXT NOT NULL,
  id_campo    TEXT NOT NULL,
  company_id  INTEGER NOT NULL,
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (id_intranet, id_campo),
  CONSTRAINT intranet_contratista_empresa_company
    CHECK (company_id IN (2, 3))
);

COMMENT ON TABLE intranet.contratista_empresa IS
  'Razón social Donar a la que factura el contratista en ese campo.';
