-- Un envío real por alerta, campo y día. La prueba puede repetirse.
-- Si dos corridas pasan el chequeo a la vez, la segunda no deja otra fila enviado.

CREATE UNIQUE INDEX IF NOT EXISTS ux_intranet_alerta_envio_un_envio
    ON intranet.alerta_envio (alerta_id, id_campo, fecha_revisada)
    WHERE motivo = 'enviado';
