-- Resumen de radiación solar: mínimo, máximo y promedio (W/m²), y UV máximo, de cada intervalo de 5 min por estación.
-- /api/sol lee de acá en vez de recorrer ~160.000 filas por estación de un mes en `mediciones`.
-- Igual que lluvia_5min.sql: un disparador en `mediciones` actualiza el intervalo con cada fila nueva.
-- Correr una vez con:  psql -d barimet -f ~/barimet/sol_5min.sql  (se puede repetir sin problema).
-- Si se corrige a mano radiacion_solar en `mediciones` (UPDATE), volver a correrlo: el disparador solo mira los INSERT.
-- Los valores fuera de 0–3000 W/m² se ignoran (mensajes rotos: hubo 10.792 y 12.208 en Varadero y Belgrano;
-- el sol llega como mucho a ~1400, aunque el sensor de Belgrano marca 1800–2200 al mediodía).

CREATE TABLE IF NOT EXISTS sol_5min (
    estacion_id text   NOT NULL,
    b           bigint NOT NULL,   -- comienzo del intervalo, segundos desde 1970 (múltiplo de 300)
    minimo      real   NOT NULL,
    maximo      real   NOT NULL,
    suma        double precision NOT NULL,   -- suma de los valores del intervalo (el promedio es suma / n)
    n           integer NOT NULL,
    PRIMARY KEY (estacion_id, b)
);
ALTER TABLE sol_5min ADD COLUMN IF NOT EXISTS uv real;   -- índice UV máximo del intervalo (puede faltar)
ALTER TABLE sol_5min ADD COLUMN IF NOT EXISTS uv_min real;   -- y el mínimo

CREATE OR REPLACE FUNCTION sol_5min_actualizar() RETURNS trigger AS $$
BEGIN
    IF NEW.radiacion_solar BETWEEN 0 AND 3000 THEN
        INSERT INTO sol_5min (estacion_id, b, minimo, maximo, suma, n, uv, uv_min)
        VALUES (NEW.estacion_id, floor(extract(epoch FROM NEW.timestamp) / 300)::bigint * 300,
                NEW.radiacion_solar, NEW.radiacion_solar, NEW.radiacion_solar, 1,
                CASE WHEN NEW.uv BETWEEN 0 AND 20 THEN NEW.uv END,
                CASE WHEN NEW.uv BETWEEN 0 AND 20 THEN NEW.uv END)
        ON CONFLICT (estacion_id, b) DO UPDATE SET
            minimo = least(sol_5min.minimo, EXCLUDED.minimo),
            maximo = greatest(sol_5min.maximo, EXCLUDED.maximo),
            suma = sol_5min.suma + EXCLUDED.suma,
            n = sol_5min.n + 1,
            uv = greatest(sol_5min.uv, EXCLUDED.uv),   -- greatest y least ignoran los nulos
            uv_min = least(sol_5min.uv_min, EXCLUDED.uv_min);
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS mediciones_sol_5min ON mediciones;
CREATE TRIGGER mediciones_sol_5min AFTER INSERT ON mediciones
    FOR EACH ROW EXECUTE FUNCTION sol_5min_actualizar();

-- Relleno de la historia. Frena unos segundos las escrituras en `mediciones` (LOCK ... SHARE) para que ninguna fila
-- nueva entre por el disparador mientras se rehace todo (si no, chocaría con la clave primaria o contaría de más).
BEGIN;
LOCK TABLE mediciones IN SHARE MODE;
TRUNCATE sol_5min;
INSERT INTO sol_5min (estacion_id, b, minimo, maximo, suma, n, uv, uv_min)
SELECT estacion_id, floor(extract(epoch FROM timestamp) / 300)::bigint * 300,
       min(radiacion_solar), max(radiacion_solar), sum(radiacion_solar), count(*),
       max(uv) FILTER (WHERE uv BETWEEN 0 AND 20), min(uv) FILTER (WHERE uv BETWEEN 0 AND 20)
FROM mediciones WHERE radiacion_solar BETWEEN 0 AND 3000 GROUP BY 1, 2;
COMMIT;
