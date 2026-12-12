-- =============================================================================
-- 076 - Edad del paciente en "Reporte Pendiente Area y Estudios"
-- =============================================================================
-- Agrega la columna Edad después de Paciente, en la consulta (Excel) y en la
-- plantilla del reporte (vista y PDF).
--
--   * Es la edad en la fecha de la orden, igual que en Consulta a Planos.
--   * Desde 2 años: "35 años". Menores de 2 años: "18 meses" o "12 días".
--   * Sin fecha de nacimiento válida, muestra la edad guardada en la orden; si
--     tampoco existe, muestra "-".
--
-- Solo cambia la definición de este reporte; no modifica órdenes ni pacientes.
-- Hace todos los cambios o ninguno: si la consulta o la plantilla son diferentes
-- a las esperadas, no toca nada. Seguro de correr varias veces. No necesita
-- reiniciar el backend.
-- =============================================================================

BEGIN;

DO $mig$
DECLARE
    v_id    INTEGER;
    v_sql   TEXT;
    v_html  TEXT;
    v_pair  TEXT[];
    -- {texto actual, texto nuevo}: cada texto actual debe estar una única vez
    v_sql_changes TEXT[][] := ARRAY[
        ARRAY['AS paciente,', $q$AS paciente,
    CASE
        WHEN p.pt_date_of_birth IS NULL OR p.pt_date_of_birth > CAST(o.o_date AS DATE)
            THEN COALESCE(NULLIF(TRIM(o.o_age), ''), '-')
        WHEN EXTRACT(YEAR FROM AGE(CAST(o.o_date AS DATE), p.pt_date_of_birth)) >= 2
            THEN CAST(EXTRACT(YEAR FROM AGE(CAST(o.o_date AS DATE), p.pt_date_of_birth)) AS INTEGER) || ' años'
        WHEN EXTRACT(YEAR FROM AGE(CAST(o.o_date AS DATE), p.pt_date_of_birth)) * 12
                + EXTRACT(MONTH FROM AGE(CAST(o.o_date AS DATE), p.pt_date_of_birth)) >= 2
            THEN CAST(EXTRACT(YEAR FROM AGE(CAST(o.o_date AS DATE), p.pt_date_of_birth)) * 12
                + EXTRACT(MONTH FROM AGE(CAST(o.o_date AS DATE), p.pt_date_of_birth)) AS INTEGER) || ' meses'
        WHEN EXTRACT(MONTH FROM AGE(CAST(o.o_date AS DATE), p.pt_date_of_birth)) = 1
            THEN '1 mes'
        WHEN CAST(o.o_date AS DATE) - p.pt_date_of_birth = 1
            THEN '1 día'
        ELSE (CAST(o.o_date AS DATE) - p.pt_date_of_birth) || ' días'
    END                                                            AS edad,$q$],
        ARRAY['GROUP BY o.o_id,', 'GROUP BY o.o_id, o.o_age, p.pt_date_of_birth,']
    ];
    v_html_changes TEXT[][] := ARRAY[
        ARRAY['<th style="width:15%;">Paciente</th>', '<th style="width:14%;">Paciente</th>
        <th style="width:6%;">Edad</th>'],
        ARRAY['<th style="width:10%;">Empresa</th>', '<th style="width:9%;">Empresa</th>'],
        ARRAY['<th style="width:10%;">Sede</th>', '<th style="width:9%;">Sede</th>'],
        ARRAY['<th style="width:14%;">Estudio</th>', '<th style="width:13%;">Estudio</th>'],
        ARRAY['<th style="width:20%;">Pruebas sin validar</th>', '<th style="width:18%;">Pruebas sin validar</th>'],
        ARRAY['<td>{{ r.paciente }}</td>', '<td>{{ r.paciente }}</td>
        <td class="nowrap">{{ r.edad }}</td>'],
        ARRAY['colspan="10"', 'colspan="11"']
    ];
BEGIN
    FOR v_id, v_sql, v_html IN
        SELECT dr_id, dr_sql_query, dr_html_template
        FROM "DynamicReports"
        WHERE dr_name = 'Reporte Pendiente Area y Estudios'
        FOR UPDATE
    LOOP
        -- Ya aplicada
        CONTINUE WHEN position('AS edad,' IN v_sql) > 0 OR position('{{ r.edad }}' IN v_html) > 0;

        FOREACH v_pair SLICE 1 IN ARRAY v_sql_changes LOOP
            IF length(v_sql) - length(replace(v_sql, v_pair[1], '')) = length(v_pair[1]) THEN
                v_sql := replace(v_sql, v_pair[1], v_pair[2]);
            ELSE
                v_sql := NULL;
            END IF;
        END LOOP;

        FOREACH v_pair SLICE 1 IN ARRAY v_html_changes LOOP
            IF length(v_html) - length(replace(v_html, v_pair[1], '')) = length(v_pair[1]) THEN
                v_html := replace(v_html, v_pair[1], v_pair[2]);
            ELSE
                v_html := NULL;
            END IF;
        END LOOP;

        -- Solo si se pudieron hacer todos los cambios
        IF v_sql IS NOT NULL AND v_html IS NOT NULL THEN
            UPDATE "DynamicReports"
            SET dr_sql_query = v_sql,
                dr_html_template = v_html,
                dr_updated_at = now() AT TIME ZONE 'America/Bogota'
            WHERE dr_id = v_id;
        END IF;
    END LOOP;
END
$mig$;

COMMIT;

-- Verificación: debe salir una fila con "Edad agregada". Si no sale ninguna, el
-- reporte tiene otro nombre en esta base.
SELECT dr_id, dr_name,
       CASE WHEN position('AS edad,' IN dr_sql_query) > 0
             AND position('{{ r.edad }}' IN dr_html_template) > 0
            THEN 'Edad agregada'
            ELSE 'REVISAR: el reporte es diferente y no se modificó'
       END AS resultado
FROM "DynamicReports"
WHERE dr_name = 'Reporte Pendiente Area y Estudios';
