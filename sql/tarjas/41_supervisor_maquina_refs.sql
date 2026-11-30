-- Las tarjas de supervisor guardan id_maquina, no el nombre.
-- Al dejar un solo id por máquina, las tarjas de otro campo quedaron
-- apuntando a la fila que conservó ese id. Este script las devuelve
-- a la fila cuyo nombre coincide con appsheet.tarjas_pagos.maquina
-- y, cuando existe, con el mismo id_campo_tractor.
--
-- VPYY10 se usó en Isla de Maipo y no hay fila de esa máquina en el
-- campo 2: esas tarjas quedan en la fila de Talagante (6a95f84b8691d7a5).
-- Una tarja de Zúñiga (e7rxzs82) ya muestra RXZS88; no hay fila en el campo 3.

BEGIN;

UPDATE appsheet.tarjas_supervisor
   SET maquina = '6a95f84b8691d7a5'
 WHERE maquina = 'c520d028' AND id_campo_tractor = '1';

UPDATE appsheet.tarjas_supervisor
   SET maquina = '6a95f84b8691d7a5'
 WHERE maquina = 'c520d028' AND id_campo_tractor = '2';

UPDATE appsheet.tarjas_supervisor
   SET maquina = '216966dde2a7df7f'
 WHERE maquina = '98677ec2' AND id_campo_tractor = '1';

UPDATE appsheet.tarjas_supervisor
   SET maquina = '31a6a2bd645a6d5e'
 WHERE maquina = '98677ec2' AND id_campo_tractor = '2';

UPDATE appsheet.tarjas_supervisor
   SET maquina = 'af932cff879234ef'
 WHERE maquina = '3aa5e989' AND id_campo_tractor = '2';

UPDATE appsheet.tarjas_supervisor
   SET maquina = '15e8c40af9a97caa'
 WHERE maquina = '96088b6f' AND id_campo_tractor = '2';

UPDATE appsheet.tarjas_supervisor
   SET maquina = '0b2fe27d22830d5c'
 WHERE maquina = 'c520d027' AND id_campo_tractor = '2';

UPDATE appsheet.tarjas_supervisor
   SET maquina = 'c520d028'
 WHERE maquina = '4b6513d3' AND id_campo_tractor = '3';

UPDATE appsheet.tarjas_supervisor
   SET maquina = '98677ec2'
 WHERE maquina = '51ac4d14' AND id_campo_tractor = '3';

UPDATE appsheet.tarjas_supervisor
   SET maquina = '216966dde2a7df7f'
 WHERE maquina = '48d46934' AND id_campo_tractor = '1';

COMMIT;
