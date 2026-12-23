-- Resumen de lluvia: el máximo de lluvia_rate (mm/h) de cada intervalo de 5 min por estación, y el menor y el mayor
-- valor del acumulado del día (lluvia_dia, mm) en el intervalo, para sumar los mm de un período. Ignora acumulados
-- fuera de 0–500 mm (hubo un -721 en bolson).
-- /api/lluvia lee de acá en vez de recorrer las ~160.000 filas por estación de un mes en `mediciones`.
-- Se mantiene solo: un disparador en `mediciones` actualiza el intervalo con cada fila nueva (incluso las que
-- llegan tarde). Correr una vez con:  psql -d barimet -f ~/barimet/lluvia_5min.sql  (se puede repetir sin problema)
-- Si se corrige a mano lluvia_rate en `mediciones` (UPDATE), hay que volver a correr este archivo para rehacer
-- el resumen: el disparador solo mira los INSERT.

CREATE TABLE IF NOT EXISTS lluvia_5min (
    estacion_id text   NOT NULL,
    b           bigint NOT NULL,   -- comienzo del intervalo, segundos desde 1970 (múltiplo de 300)
    tasa        real   NOT NULL,   -- máximo de lluvia_rate en el intervalo, mm/h
    PRIMARY KEY (estacion_id, b)
);
ALTER TABLE lluvia_5min ADD COLUMN IF NOT EXISTS dia0 real;   -- menor lluvia_dia del intervalo (mm, acumulado del día)
ALTER TABLE lluvia_5min ADD COLUMN IF NOT EXISTS dia1 real;   -- mayor lluvia_dia del intervalo

CREATE OR REPLACE FUNCTION lluvia_5min_actualizar() RETURNS trigger AS $$
BEGIN
    IF NEW.lluvia_rate IS NOT NULL OR NEW.lluvia_dia IS NOT NULL THEN
        INSERT INTO lluvia_5min (estacion_id, b, tasa, dia0, dia1)
        VALUES (NEW.estacion_id, floor(extract(epoch FROM NEW.timestamp) / 300)::bigint * 300,
                coalesce(NEW.lluvia_rate, 0),
                CASE WHEN NEW.lluvia_dia BETWEEN 0 AND 500 THEN NEW.lluvia_dia END,
                CASE WHEN NEW.lluvia_dia BETWEEN 0 AND 500 THEN NEW.lluvia_dia END)
        ON CONFLICT (estacion_id, b) DO UPDATE SET
            tasa = greatest(lluvia_5min.tasa, EXCLUDED.tasa),
            dia0 = least(lluvia_5min.dia0, EXCLUDED.dia0),   -- least y greatest ignoran los nulos
            dia1 = greatest(lluvia_5min.dia1, EXCLUDED.dia1);
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS mediciones_lluvia_5min ON mediciones;
CREATE TRIGGER mediciones_lluvia_5min AFTER INSERT ON mediciones
    FOR EACH ROW EXECUTE FUNCTION lluvia_5min_actualizar();

-- Historia (el disparador ya está puesto, así que lo que llegue mientras tanto no se pierde)
INSERT INTO lluvia_5min (estacion_id, b, tasa, dia0, dia1)
SELECT estacion_id, floor(extract(epoch FROM timestamp) / 300)::bigint * 300, coalesce(max(lluvia_rate), 0), min(lluvia_dia) FILTER (WHERE lluvia_dia BETWEEN 0 AND 500), max(lluvia_dia) FILTER (WHERE lluvia_dia BETWEEN 0 AND 500)
FROM mediciones WHERE lluvia_rate IS NOT NULL OR lluvia_dia IS NOT NULL GROUP BY 1, 2
ON CONFLICT (estacion_id, b) DO UPDATE SET tasa = EXCLUDED.tasa, dia0 = EXCLUDED.dia0, dia1 = EXCLUDED.dia1;
