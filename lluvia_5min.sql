-- Resumen de lluvia: el máximo de lluvia_rate (mm/h) de cada intervalo de 5 min por estación.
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

CREATE OR REPLACE FUNCTION lluvia_5min_actualizar() RETURNS trigger AS $$
BEGIN
    IF NEW.lluvia_rate IS NOT NULL THEN
        INSERT INTO lluvia_5min (estacion_id, b, tasa)
        VALUES (NEW.estacion_id, floor(extract(epoch FROM NEW.timestamp) / 300)::bigint * 300, NEW.lluvia_rate)
        ON CONFLICT (estacion_id, b) DO UPDATE SET tasa = greatest(lluvia_5min.tasa, EXCLUDED.tasa);
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS mediciones_lluvia_5min ON mediciones;
CREATE TRIGGER mediciones_lluvia_5min AFTER INSERT ON mediciones
    FOR EACH ROW EXECUTE FUNCTION lluvia_5min_actualizar();

-- Historia (el disparador ya está puesto, así que lo que llegue mientras tanto no se pierde)
INSERT INTO lluvia_5min (estacion_id, b, tasa)
SELECT estacion_id, floor(extract(epoch FROM timestamp) / 300)::bigint * 300, max(lluvia_rate)
FROM mediciones WHERE lluvia_rate IS NOT NULL GROUP BY 1, 2
ON CONFLICT (estacion_id, b) DO UPDATE SET tasa = EXCLUDED.tasa;
