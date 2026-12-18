-- =============================================================================
-- 078 - Corrige la consulta del reporte "Envío de Resultados por WhatsApp"
-- =============================================================================
-- Al correr el 077 desde DBeaver, el programa tomó los filtros del reporte
-- (fecha_inicio, fecha_fin, id_sede, estado_envio) como parámetros suyos y los
-- guardó como NULL, por eso el reporte no devuelve órdenes.
--
-- Este script vuelve a guardar la consulta. Los filtros se escriben como @@nombre
-- y se convierten a dos puntos con chr(58) dentro de la base, para que DBeaver o
-- pgAdmin no los reemplacen. Si DBeaver pide valores de parámetros, no debería:
-- en este script no hay ninguno.
--
-- Solo cambia la consulta de ese reporte. No toca órdenes, el diseño ni los filtros.
-- Seguro de correr varias veces. No necesita reiniciar el backend.
-- =============================================================================

BEGIN;

UPDATE "DynamicReports"
SET dr_sql_query = replace($sql$WITH envios AS (
    SELECT t.order_id, MAX(t.created_at) AS fecha_envio
    FROM "AppTrace" t
    WHERE t.operation_type = 8                    -- Envío de resultado por WhatsApp
    GROUP BY t.order_id
)
SELECT
    o.o_number                                                     AS numero_orden,
    TO_CHAR(o.o_date, 'DD/MM/YYYY')                                AS fecha_orden,
    p."pt_Number_document"                                         AS documento,
    CONCAT_WS(' ', NULLIF(TRIM(p.pt_firts_name), ''), NULLIF(TRIM(p.pt_middle_name), ''),
                   NULLIF(TRIM(p.pt_last_name), ''), NULLIF(TRIM(p.pt_second_last_name), '')) AS paciente,
    COALESCE(e.en_name, '-')                                       AS empresa,
    COALESCE(h.name, '-')                                          AS sede,
    COALESCE(NULLIF(TRIM(o.o_pat_num_whatsapp), ''), '-')          AS celular_whatsapp,
    CASE o.o_order_state
        WHEN 1 THEN 'Ingresada'
        WHEN 2 THEN 'Pendiente'
        WHEN 3 THEN 'Con Resultados'
        WHEN 4 THEN 'Validada'
        WHEN 5 THEN 'Impresa'
        WHEN 6 THEN 'Cerrada'
        ELSE '-'
    END                                                            AS estado_orden,
    CASE
        WHEN o.o_whatsapp_sent = 1 THEN 'Enviada'
        WHEN NULLIF(TRIM(o.o_pat_num_whatsapp), '') IS NULL THEN 'Pendiente sin número'
        ELSE 'Pendiente'
    END                                                            AS envio,
    COALESCE(TO_CHAR(ev.fecha_envio, 'DD/MM/YYYY HH24:MI'), '')    AS fecha_envio
FROM "Orders" o
JOIN "Patients" p          ON p.pt_id = o.o_his_id
LEFT JOIN "Enterprises" e  ON e.en_id = o.o_enterprise_id
LEFT JOIN "Headquarters" h ON h.id = o.o_headquarter_id
LEFT JOIN envios ev        ON ev.order_id = o.o_id
WHERE o.o_date BETWEEN @@fecha_inicio AND @@fecha_fin
  AND COALESCE(o.o_cancelled, 0) = 0
  AND o.o_order_state <> 7                        -- 7 = Anulada
  AND (o.o_whatsapp_sent = 1 OR o.o_order_state IN (4, 5))   -- enviadas, o listas para enviar
  AND (@@id_sede = 0 OR o.o_headquarter_id = @@id_sede)
  AND (@@estado_envio = 0
       OR (@@estado_envio = 1 AND o.o_whatsapp_sent = 1)
       OR (@@estado_envio = 2 AND COALESCE(o.o_whatsapp_sent, 0) <> 1))
ORDER BY o.o_date, o.o_number$sql$, '@@', chr(58)),
    dr_updated_at = now() AT TIME ZONE 'America/Bogota'
WHERE dr_name = 'Envío de Resultados por WhatsApp';

COMMIT;

-- Verificación: debe salir una fila con filtros_ok = true y sin_nulos = true
SELECT dr_id,
       dr_name,
       (position(chr(58) || 'fecha_inicio' IN dr_sql_query) > 0
        AND position(chr(58) || 'estado_envio' IN dr_sql_query) > 0) AS filtros_ok,
       (position('BETWEEN NULL' IN dr_sql_query) = 0)                 AS sin_nulos
FROM "DynamicReports"
WHERE dr_name = 'Envío de Resultados por WhatsApp';
