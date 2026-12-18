-- =============================================================================
-- 077 - Reporte "Envío de Resultados por WhatsApp"
-- =============================================================================
-- Lista las órdenes ya enviadas por WhatsApp y las que están pendientes por
-- enviar, en la categoría Laboratorio.
--
--   * Enviada: la orden tiene o_whatsapp_sent = 1 (lo marca el proceso de
--     envío). La fecha de envío es la del último registro de envío por WhatsApp
--     en la traza de la orden.
--   * Pendiente: orden Validada o Impresa que aún no se ha enviado. Las órdenes
--     sin validar no aparecen como pendientes porque todavía no están listas.
--   * Pendiente sin número: no se puede enviar hasta registrar el celular
--     WhatsApp en la orden (Modificar Orden).
--   * No incluye órdenes anuladas.
--
-- Filtros: fecha inicial y final (fecha de la orden), sede y estado de envío.
--
-- Solo crea la definición del reporte; no modifica órdenes ni envía mensajes.
-- Seguro de correr varias veces: si el reporte ya existe, no hace nada.
-- No necesita reiniciar el backend.
-- Los filtros se escriben como @@nombre y se convierten a dos puntos con chr(58),
-- para que DBeaver o pgAdmin no los tomen como parámetros al correr el script.
-- =============================================================================

BEGIN;

DO $mig$
DECLARE
    v_id INTEGER;
BEGIN
    IF EXISTS (SELECT 1 FROM "DynamicReports" WHERE dr_name = 'Envío de Resultados por WhatsApp') THEN
        RETURN;
    END IF;

    INSERT INTO "DynamicReports" (dr_name, dr_description, dr_category_name, dr_sql_query, dr_html_template,
                                  dr_active, dr_created_at, dr_updated_at)
    VALUES (
        'Envío de Resultados por WhatsApp',
        'Órdenes enviadas y pendientes por enviar por WhatsApp',
        'Laboratorio',
        replace($sql$WITH envios AS (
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
        $html$<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <title>Envío de Resultados por WhatsApp</title>
  <style>
    @page { size: letter landscape; margin: 12mm 8mm 12mm 8mm; }
    body { font-family: Arial, sans-serif; font-size: 10px; color: #333; margin: 0; padding: 0; }

    .filtros { width: 100%; border-collapse: collapse; margin-bottom: 10px; font-size: 10px; }
    .filtros td { border: 1px solid #bbb; padding: 5px 8px; }
    .filtros .etiqueta { background: #eef2f7; font-weight: bold; color: #233248; width: 11%; }

    .resumen { width: 100%; border-collapse: collapse; margin-bottom: 10px; }
    .resumen td { border: 1px solid #ccc; padding: 6px 8px; text-align: center; width: 25%; }
    .resumen .valor { display: block; font-size: 15px; font-weight: bold; color: #233248; }
    .resumen .texto { font-size: 9px; color: #555; text-transform: uppercase; }

    .tabla { width: 100%; border-collapse: collapse; }
    .tabla thead { display: table-header-group; }
    .tabla tr { page-break-inside: avoid; }
    .tabla th { background: #233248; color: #fff; font-size: 9.5px; font-weight: bold; text-transform: uppercase;
                padding: 6px 5px; border: 1px solid #233248; text-align: left; }
    .tabla td { border: 1px solid #ccc; padding: 5px; vertical-align: top; }
    .tabla tbody tr:nth-child(even) td { background: #f7f9fc; }

    .centro { text-align: center; }
    .nowrap { white-space: nowrap; }
    .orden  { font-weight: bold; color: #1a4a8a; }

    .estado { display: inline-block; padding: 2px 7px; border-radius: 10px; font-weight: bold; font-size: 9px; white-space: nowrap; }
    .enviada   { background: #d1fae5; color: #065f46; }
    .pendiente { background: #fef3c7; color: #92400e; }
    .sinnumero { background: #fee2e2; color: #991b1b; }

    .vacio { text-align: center; padding: 18px; color: #777; font-style: italic; }
  </style>
</head>
<body>

  <table class="filtros">
    <tr>
      <td class="etiqueta">Fecha inicial</td>
      <td>{{ params.fecha_inicio }}</td>
      <td class="etiqueta">Fecha final</td>
      <td>{{ params.fecha_fin }}</td>
      <td class="etiqueta">Estado de envío</td>
      <td>
        {% if params.estado_envio|string == '1' %}Enviadas
        {% elif params.estado_envio|string == '2' %}Pendientes por enviar
        {% else %}Todas{% endif %}
      </td>
    </tr>
  </table>

  {% set enviadas = data|selectattr('envio', 'equalto', 'Enviada')|list|length %}
  {% set sin_numero = data|selectattr('envio', 'equalto', 'Pendiente sin número')|list|length %}
  {% set pendientes = data|length - enviadas %}
  <table class="resumen">
    <tr>
      <td><span class="valor">{{ data|length }}</span><span class="texto">Órdenes</span></td>
      <td><span class="valor">{{ enviadas }}</span><span class="texto">Enviadas</span></td>
      <td><span class="valor">{{ pendientes }}</span><span class="texto">Pendientes por enviar</span></td>
      <td><span class="valor">{{ sin_numero }}</span><span class="texto">Pendientes sin número</span></td>
    </tr>
  </table>

  <table class="tabla">
    <thead>
      <tr>
        <th style="width:3%;" class="centro">#</th>
        <th style="width:8%;">Orden</th>
        <th style="width:7%;">Fecha</th>
        <th style="width:8%;">Documento</th>
        <th style="width:16%;">Paciente</th>
        <th style="width:12%;">Empresa</th>
        <th style="width:9%;">Sede</th>
        <th style="width:10%;">Celular WhatsApp</th>
        <th style="width:8%;">Estado orden</th>
        <th style="width:10%;">Envío</th>
        <th style="width:9%;">Fecha envío</th>
      </tr>
    </thead>
    <tbody>
      {% for r in data %}
      <tr>
        <td class="centro">{{ loop.index }}</td>
        <td class="orden nowrap">{{ r.numero_orden }}</td>
        <td class="nowrap">{{ r.fecha_orden }}</td>
        <td class="nowrap">{{ r.documento }}</td>
        <td>{{ r.paciente }}</td>
        <td>{{ r.empresa }}</td>
        <td>{{ r.sede }}</td>
        <td class="nowrap">{{ r.celular_whatsapp }}</td>
        <td>{{ r.estado_orden }}</td>
        <td>
          {% if r.envio == 'Enviada' %}<span class="estado enviada">Enviada</span>
          {% elif r.envio == 'Pendiente' %}<span class="estado pendiente">Pendiente</span>
          {% else %}<span class="estado sinnumero">Pendiente sin número</span>{% endif %}
        </td>
        <td class="nowrap">{{ r.fecha_envio or '-' }}</td>
      </tr>
      {% else %}
      <tr>
        <td colspan="11" class="vacio">No hay órdenes enviadas ni pendientes por enviar con los filtros seleccionados.</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>

</body>
</html>$html$,
        TRUE,
        now() AT TIME ZONE 'America/Bogota',
        now() AT TIME ZONE 'America/Bogota'
    )
    RETURNING dr_id INTO v_id;

    INSERT INTO "ReportParameters" (rp_report_id, rp_name, rp_label, rp_type, rp_required, rp_default_value,
                                    rp_source_query, rp_order_index)
    VALUES
        (v_id, 'fecha_inicio', 'Fecha inicial', 'date', TRUE, NULL, NULL, 0),
        (v_id, 'fecha_fin', 'Fecha final', 'date', TRUE, NULL, NULL, 1),
        (v_id, 'id_sede', 'Sede', 'select', TRUE, '0',
         $q$SELECT 0 AS value, '-- TODAS --' AS label, 0 AS orden
UNION ALL
SELECT id, name, 1 FROM "Headquarters"
ORDER BY orden, label$q$, 2),
        (v_id, 'estado_envio', 'Estado de envío', 'select', TRUE, '0',
         $q$SELECT 0 AS value, 'Todas' AS label
UNION ALL SELECT 1, 'Enviadas'
UNION ALL SELECT 2, 'Pendientes por enviar'
ORDER BY value$q$, 3);
END
$mig$;

COMMIT;

-- Verificación: debe salir una fila con el reporte y 4 filtros
SELECT r.dr_id, r.dr_name, r.dr_category_name, count(p.rp_id) AS filtros
FROM "DynamicReports" r
LEFT JOIN "ReportParameters" p ON p.rp_report_id = r.dr_id
WHERE r.dr_name = 'Envío de Resultados por WhatsApp'
GROUP BY r.dr_id, r.dr_name, r.dr_category_name;
