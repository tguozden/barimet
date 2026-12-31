# BariMet — contexto del proyecto

Red de estaciones meteorológicas para Bariloche. Recibe datos de estaciones Fine Offset vía HTTP POST y los muestra en una página web.

## Arquitectura

```
Estación meteorológica (Fine Offset, protocolo Wunderground)
        │
        │  POST /data/report/  (form-urlencoded, cada ~16 segundos)
        ▼
barimet.com.ar (Cloudflare)
        │
        │  Tunnel QUIC
        ▼
Nginx (puerto 80)
         ├── /                  → /var/www/barimet/index.html (mapa: barbas de viento sobre el contorno de los lagos)
         ├── /viento/           → /var/www/barimet/viento/index.html (viento 2 h, 48 h o 1 semana)
         ├── /ahora/            → /var/www/barimet/ahora/index.html (planilla con el último dato de cada estación)
         ├── /temp/             → /var/www/barimet/temp/index.html (temperatura y punto de rocío 48 h, 1 semana o 30 días)
         ├── /presion/          → /var/www/barimet/presion/index.html (presión a nivel del mar 1 semana o 30 días)
         ├── /rosas/            → /var/www/barimet/rosas/index.html (rosas de vientos 2 h, SVG en el navegador; dos en pantallas anchas)
         ├── /rosas2/           → /var/www/barimet/rosas2/index.html (una rosa cada 4 h durante 48 h, por estación)
         ├── /sondeo/           → /var/www/barimet/sondeo/index.html (T y Td según la altura, barbas de viento)
         ├── /mapa/             → /var/www/barimet/mapa/index.html (redirige a `/`; ahí está lagos.svg)
         ├── /lluvia/           → /var/www/barimet/lluvia/index.html (tasa de lluvia 8 h, una franja de color por estación)
         ├── /sol/              → /var/www/barimet/sol/index.html (radiación solar mín–máx por intervalo y energía total, una fila por estación)

        ├── /api/              → FastAPI (puerto 8080)
        └── /data/             → FastAPI (puerto 8080)
        │
        ▼
FastAPI / uvicorn (puerto 8080)
        │
        ▼
PostgreSQL (base de datos: barimet, usuario: tomi)
```

## Archivos importantes

- `~/barimet/main.py` — API FastAPI (recibe datos, sirve endpoints)
- `~/barimet/mqtt_ingesta.py` — servicio `barimet-mqtt`: se suscribe a los tópicos MQTT de ckite, otto y bolson y guarda en `mediciones` (ver "Estación por MQTT")
- `~/barimet/barimet-mqtt.service` — unit de systemd del servicio MQTT (copiar a `/etc/systemd/system/`)
- `~/barimet/estaciones.py` — dicts ESTACIONES y CHALTEN con passkeys, nombres y alturas (no va al repo)
- `~/barimet/estaciones.example.py` — ejemplo sin passkeys reales (va al repo)
- `~/barimet/.env` — variables de entorno (no va al repo)
- `~/barimet/index.html` — página principal: el mapa
- `~/barimet/viento/index.html` — viento medio y ráfaga de las últimas 2 h; solo el medio en 48 h y 1 semana (gráfico en el navegador)
- `~/barimet/ahora/index.html` — planilla con el último dato de cada estación
- `~/barimet/rosas/index.html` — rosa de vientos de la estación elegida (SVG en el navegador)
- `~/barimet/comun.js` — lo que comparten viento, temp, presion, lluvia y sol: colores por estación y la segunda figura (copiar a `/var/www/barimet/`; al cambiarlo, subir el `?v=` en las cinco páginas)
- `/var/www/barimet/` — copias de `index.html`, `comun.js`, `viento/`, `mapa/`, `ahora/`, `temp/`, `presion/`, `rosas/`, `rosas2/`, `lluvia/`, `sol/` y `sondeo/` servidas por nginx (copiar después de editar en `~/barimet`)
- `~/.cloudflared/config.yml` — configuración del tunnel Cloudflare
- `/etc/nginx/sites-available/barimet` — configuración de Nginx
- `/etc/systemd/system/barimet.service` — servicio systemd de uvicorn

## Servicios systemd

```bash
sudo systemctl status cloudflared   # tunnel Cloudflare
sudo systemctl status barimet       # FastAPI / uvicorn
sudo systemctl status barimet-mqtt  # ingesta MQTT (mqtt_ingesta.py)
sudo systemctl status postgresql    # base de datos
sudo systemctl restart barimet      # reiniciar después de cambios en main.py
```

## Entorno virtual Python

```bash
source ~/.venv/barimet/bin/activate
python -m pip install <paquete>
```

## Variables de entorno (.env)

```
DATABASE_URL=postgresql://tomi:PASSWORD@localhost/barimet
```

## Endpoints API

| Endpoint | Método | Descripción |
|---|---|---|
| `/data/report/` | POST | Recibe datos de las estaciones (form-urlencoded) |
| `/api/estaciones` | GET | Último dato de cada estación (excluye CHALTEN): temperatura, humedad, rocío, viento, presión, radiación, UV, `lluvia_rate`, batería; `viento_5min` = {`viento_vel` promedio, `viento_racha` máxima, `viento_dir` promedio vectorial} de los 5 min anteriores al último dato (lo usan `/mapa/` y `/sondeo/`) |
| `/api/viento/{estacion}?horas=24` | GET | Serie de viento (columnas `t`, `medio`, `racha`, `dir`); `estacion` es el nombre sin tildes o el PASSKEY; máximo 48 h. Con `&paso=` (s, múltiplo de 300) da un valor por intervalo, con `t` en su mitad, hasta 31 días: promedio del medio, ráfaga máxima, promedio vectorial de la dirección (`periodo()` en `main.py`, común a viento, temp y presion) |
| `/api/temp/{estacion}?horas=24` | GET | Serie de temperatura (columnas `t`, `temp`, `rocio`; rocío calculado con la humedad); igual que `/api/viento/`. Con `&paso=` (s, múltiplo de 300) da el promedio de cada intervalo, con `t` en su mitad, hasta 31 días; se calcula sobre `mediciones`, sin tabla de resumen (30 días de una estación: ~1 s) |
| `/api/presion/{estacion}?horas=24` | GET | Serie de presión (columnas `t`, `abs`, `mar`); `mar` = absoluta + `suma`, una constante por estación: 1013.25 menos la presión de la atmósfera estándar a su altura (`a_nivel_del_mar()`), más la calibración `CORRECCION_PRESION` de `main.py`; igual que `/api/viento/` (con `&paso=`, promedios) |
| `/api/lluvia/{estacion}?horas=8&paso=300` | GET | Tasa de lluvia (mm/h): el máximo de cada intervalo de `paso` s (múltiplo de 300), como la ráfaga (columnas `t` = comienzo del intervalo, `tasa`; más `total`: los mm acumulados en el período); hasta 31 días; lee de la tabla `lluvia_5min`, no de `mediciones`; igual que `/api/viento/` en lo demás |
| `/api/sol/{estacion}?horas=8&paso=300[&hasta=epoch][&crudo=1]` | GET | Radiación solar (W/m²): mínimo y máximo de cada intervalo de `paso` s (múltiplo de 300) en columnas `t`, `min`, `max`, `media` (promedio de los 5 min con datos), `uv` (máximo del índice UV), `uv_min`, `energia` (kWh/m² de cada intervalo) y `total`: la energía del período en kWh/m² (promedio de cada 5 min por su duración; lo que no tiene datos no suma); hasta 31 días; lee de la tabla `sol_5min`. Con `crudo=1` agrega `crudo` = {`t`, `rad`, `uv`}: cada medición, de `mediciones`, hasta 48 h hacia atrás |
| `/` | GET | Estado del servidor |

## Base de datos

```bash
sudo -u postgres psql -d barimet
```

### Tabla mediciones

Índice `mediciones_estacion_ts` en `(estacion_id, timestamp DESC)`: sin él cada consulta por estación lee los millones de filas (~1 s). Si se recrea la base: `CREATE INDEX CONCURRENTLY mediciones_estacion_ts ON mediciones (estacion_id, timestamp DESC);`. El último dato por estación se busca con un CTE recursivo que salta por el índice (`ultimas_mediciones()` en `main.py`); un `GROUP BY estacion_id` no usa el índice.

### Tablas de resumen: sol_5min y lluvia_5min

`sol_5min` `(estacion_id, b, minimo, maximo, suma, n)`: mínimo, máximo y suma/cantidad de `radiacion_solar` (W/m²), y `uv` (máximo) y `uv_min`, de cada intervalo de 5 min; la usa `/api/sol/`. Se mantiene con el disparador `mediciones_sol_5min` y se rehace con `~/barimet/sol_5min.sql` (el relleno frena unos segundos las escrituras en `mediciones`). Ignora valores fuera de 0–3000 W/m² (mensajes rotos: hubo 10.792 y 12.208). Ojo: el sensor de Belgrano marca 1800–2200 W/m² al mediodía, más de lo físicamente posible, así que su energía total sale inflada.

### Tabla lluvia_5min (resumen)

`(estacion_id, b, tasa, dia0, dia1)`: el máximo de `lluvia_rate` (mm/h) de cada intervalo de 5 min (`b` = comienzo, segundos desde 1970) por estación, y el menor/mayor `lluvia_dia` (acumulado del día, mm; se ignora fuera de 0–500, hubo un −721) del intervalo, con el que `/api/lluvia` calcula `total` (mm del período: suma de lo que sube de un intervalo al siguiente; si baja, se puso en cero y cuenta lo nuevo. No agrupar por día: Varadero se pone en cero a las 12:30, Otto a las 8:30 y Piltri a cualquier hora). La usa `/api/lluvia/`: 30 días salen de ~8.600 filas por estación en vez de ~160.000 de `mediciones` (de ~1.5 s a ~0.02 s). La mantiene sola un disparador `mediciones_lluvia_5min` (AFTER INSERT en `mediciones`), así que no hace falta reiniciar nada. Todo está en `~/barimet/lluvia_5min.sql` (tabla, función, disparador y relleno de la historia; se puede correr de nuevo sin problema). El disparador no mira los UPDATE: si se corrige a mano `lluvia_rate` en `mediciones`, hay que volver a correr ese archivo. Si se recrea la base, correrlo también.

Columnas: `id`, `estacion_id` (PASSKEY de la estación), `timestamp`, `temp_c`, `temp_interior_c`, `humedad`, `humedad_interior`, `viento_vel`, `viento_racha`, `viento_dir`, `presion_rel`, `presion_abs`, `lluvia_rate`, `lluvia_hora`, `lluvia_dia`, `lluvia_semana`, `lluvia_mes`, `lluvia_anio`, `radiacion_solar`, `uv`

Todos los datos están en sistema métrico (conversión desde imperial en el momento de recibir).

## Datos que manda la estación

- Path: `/data/report/`
- Formato: `application/x-www-form-urlencoded`
- Intervalo: ~16 segundos
- Variables: `PASSKEY`, `tempf`, `humidityin`, `baromrelin`, `baromabsin`, `tempf`, `humidity`, `winddir`, `windspeedmph`, `windgustmph`, `rainratein`, `hourlyrainin`, `dailyrainin`, `weeklyrainin`, `monthlyrainin`, `yearlyrainin`, `solarradiation`, `uv`, `wh65batt`, entre otras

## Estación por MQTT

Una estación (Ecowitt GW2000B con WS90) no manda por HTTP: publica en un broker MQTT (`MQTT_HOST`, `MQTT_TOPIC`, usuario y clave en `.env`) cada 10 s. El mensaje es el mismo form-urlencoded que el POST a `/data/report/`, así que `mqtt_ingesta.py` lo convierte con `medicion_ecowitt()` de `main.py` (la misma función que usa el POST). Usa la hora `dateutc` de la estación, para que los mensajes que llegan tarde queden con su hora. La lluvia viene como `*_piezo` (pluviómetro piezoeléctrico). Ver mensajes crudos: `mosquitto_sub -h HOST -u USER -P PASS -t TOPICO -v`.

Si se cambia `medicion_ecowitt()` hay que reiniciar los dos servicios: `barimet` y `barimet-mqtt`.

### Estaciones JSON en broker público (otto, bolson)

El mismo servicio abre un segundo cliente MQTT (`EMQX_HOST`, `EMQX_PORT` en `.env`) contra un broker público, sin usuario: cualquiera puede publicar en esos tópicos. Un tópico por estación (`OTTO_TOPIC`, `BOLSON_TOPIC`); la tabla `ESTACIONES_JSON` de `mqtt_ingesta.py` dice qué `estacion_id` le corresponde y qué clave trae la batería. Cada ~10–50 s llega un JSON en imperial sin PASSKEY ni hora; se guarda con la hora de llegada, y se descartan los mensajes idénticos seguidos (llegan duplicados). Conversión en `medicion_json()`. Claves: `t` temp °F, `h` humedad (si falta, se calcula con `d`, punto de rocío °F), `ih` humedad dentro de la caja (`humedad_interior`), `w` viento mph, `wg` ráfaga mph, `wd` dirección, `b` presión absoluta inHg, `r` lluvia in/h, `dr` lluvia del día in, `s` radiación, `U` UV. Batería (`vin`): en otto `v` (batería solar), en bolson (Piltri) `ve` (batería de la estación; 0 = no medida); `vi` es la del repetidor y no se guarda. No se usan `i`, `n`, `rs` (RSSI) y `sn` (SNR). Lo que una estación no manda queda en NULL (bolson no tiene barómetro). Bolson tampoco manda tasa de lluvia: `tasa_calculada()` de `mqtt_ingesta.py` la calcula al recibir cada mensaje (6 × los mm que subió el acumulado del día en los últimos 10 min; la baja de medianoche y los saltos de más de 10 mm no cuentan; al reiniciar el servicio arranca en 0). El 2026-12-21 se completó con la misma cuenta, en SQL, la historia de bolson.

Control de calidad (por LoRa a veces llega un mensaje roto, casi todo en 0): `fuera_de_rango()` descarta el mensaje entero si una variable sale de `LIMITES` (presión 600–1100 hPa, temp −40–50 °C, humedad y humedad interior 1–100 %, viento hasta 250 km/h, ráfaga hasta 300) y lo deja en el log como "mensaje descartado". La batería fuera de 10.5–16 V queda en NULL. El 2026-12-19 se limpió a mano la historia de otto: un mensaje roto borrado (18/12 16:41) y tres baterías de 10.0/20.0 V en NULL; el resto de las variables no tenía saltos.

### Las estaciones MQTT no entran por HTTP

`/data/report` (POST y GET) responde 403 si el identificador es de una estación de `POR_MQTT` en `main.py` (ckite, otto, Piltri): `mqtt_ingesta.py` las guarda directo en la base. Al agregar una estación por MQTT, sumar su nombre ahí. Los identificadores desconocidos se siguen guardando.

## Estación weewx (Fortín)

Davis Vantage con weewx 5.1.0: manda un GET a `/data/report` cada 60 s (cada 5 min hasta el 2026-12-24) en formato Wunderground. Lo manda `StdCustomApi` / `CustomApiThread`, agregadas a mano en el `restx.py` de su weewx (una actualización de weewx las borra); ahí se agregó `rainratein`, la tasa que mide la consola, y en su `weewx.conf` va `[Accumulator] [[rainRate]] extractor = max` para que mande el máximo del intervalo y no el promedio. Si la tasa no viene, `tasa_calculada()` de `main.py` la calcula con el acumulado del día guardado en la base: 6 × los mm que subió en los últimos ~10 min, en escalones de ~1.5 mm/h. La historia anterior al 2026-12-24 08:03 se completó con esa misma cuenta, en SQL (copia de lo que había: `~/fortin_lluvia_antes_*.csv`).

## Conversiones imperial → métrico

```python
def f_a_c(f): return round((float(f) - 32) * 5 / 9, 1)
def mph_a_kmh(mph): return round(float(mph) * 1.60934, 1)
def in_a_mm(i): return round(float(i) * 25.4, 2)
def inhg_a_hpa(i): return round(float(i) * 33.8639, 1)
```

## Estaciones registradas

Los PASSKEY están solo en `estaciones.py` (fuera del repo), en los dicts `ESTACIONES` y `CHALTEN`. Agregar nuevas estaciones ahí con su nombre, altura en msnm, `lat` y `lon` (para `/mapa/`) y, si tiene, `wunder` (código de Weather Underground; por ahora solo anotado, no lo usa ninguna página), y reiniciar `barimet`. No escribir PASSKEY en archivos del repo.

| Nombre | Altura |
|---|---|
| Belgrano | 880 msnm |
| Fortín | 860 msnm |
| Moreno | 780 msnm |
| ckite (por MQTT) | 780 msnm |
| Otto (por MQTT, JSON) | 1400 msnm |
| Piltri (por MQTT, JSON; id y tópico `bolson`) | 1100 msnm |
| Frey | 1770 msnm |
| Melipal (desde el 2026-12-24) | 870 msnm |

Las estaciones de Chaltén (China, Termo, Repe) siguen en el dict `CHALTEN` y se guardan, pero ya no hay página ni endpoint propio (se sacaron `/chalten` y `/api/chalten`).

## Pendiente

- Sección que explique todas las páginas (qué muestra cada gráfico, intervalos, unidades, cada cuánto se actualiza).
- Presión: los barómetros no están calibrados entre sí. `CORRECCION_PRESION` en `main.py` los lleva a coincidir con Belgrano (diferencia de promedios de una hora, medida el 2026-12-19; Lynch ya coincidía; Melipal, promedio de 11 h, el 2026-12-25). Recalcular si se cambia o recalibra un sensor; una estación nueva entra sin corrección.
- Barbas de viento en `/viento/` (ya están en `/sondeo/`, función `barba()` en SVG a mano).

## Página web

- Estilo: páginas limpias, para un observador que ya sabe de qué se trata. Los encabezados llevan solo el título, sin explicaciones; más adelante habrá una sección aparte que explique todo.
- En todas las páginas las estaciones van de la más alta a la más baja (a igual altura, por nombre; sin altura, al final): selectores, filas, franjas y tooltips. En `/viento/`, `/temp/` y `/presion/` cada estación tiene un color fijo, el mismo en todas: el de su lugar en el orden de alturas (`coloresPorAltura()` en `comun.js`); sin tildar va en gris.
- Segunda figura: en `/viento/`, `/temp/`, `/presion/`, `/lluvia/` y `/sol/`, abajo del gráfico (y de la segunda figura, si hay), un selector (sin nada elegido por defecto; una sola a la vez, y se apaga tocándola de nuevo) con las otras secciones que tienen el mismo período (`SECCIONES` en `comun.js`, que repite las claves de los `RANGOS` de cada página: si cambian, cambiar las dos). Si ninguna coincide (8 h de lluvia, Hoy de sol) no aparece; si al cambiar de período la elegida no lo tiene, se apaga. Queda en la URL (`?abajo=temp`). La figura es la misma página en un iframe con `?solo=1`: solo el gráfico, sin leyenda, vaso, aguja ni pila, con las estaciones, los márgenes y la ventana de tiempo de la de arriba, así las horas quedan alineadas; la de arriba no lleva las horas (salvo viento, que las tiene entre sus dos paneles) ni la nota de viento. Las estaciones sin el sensor no salen.
- Leyendas: si la estación no transmite hace más de 30 min (`VIEJO_MS`), no van sus valores actuales ("–" en `/viento/`, `/temp/` y la aguja de `/sol/`; nada en `/lluvia/` y `/rosas/`); el cronómetro sigue.
- `/viento/` muestra el viento como un área translúcida entre el medio (promedio) y la ráfaga máxima, sin línea de medio, con selector de período 2 h / 48 h / 1 semana (`?rango=2h|7d`, por defecto 48 h, `RANGO_INICIAL`; 30 días se sacó el 2026-12-26). Los dos largos (`soloMedio` en `RANGOS`) muestran solo el viento medio, en líneas, sin ráfaga, con un punto cada 30 min / 2 h (`grupo`, contado desde la medianoche local), con una media móvil centrada de 2 h / 6 h (`suave`; abajo del gráfico dice "v. medio promediado cada 2 hs / 6 hs"), calculado con valores de 5 min / 30 min de la API; con la dirección media de cada intervalo, sin suavizar, abajo; se refrescan cada 5 / 10 min y arrancan con Otto, Varadero y Moreno (`estaciones`; una selección hecha a mano se mantiene al cambiar de período). El tooltip da la dirección en grados (sin flecha) y el comienzo y el fin del intervalo; el punto va en su mitad. Estilo ggplot2 / seaborn darkgrid; el eje llega a 1.05 × el máximo. Selector km/h – nudos (guardado en localStorage). Checkboxes por estación (Moreno tildada por defecto); varias se superponen, cada una con su color. Selección en la URL: `/viento/?estaciones=moreno,frey`. El gráfico se dibuja en el navegador en SVG, sin librerías, con datos de `/api/viento/`; agrupa en intervalos de ~2 px (de 1 px en los períodos largos). Se actualiza cada minuto. La ventana de los largos llega hasta el final del intervalo en curso.
  - Arriba del gráfico, una fila por estación, todo alineado a la derecha (el espacio libre queda a la izquierda): nombre, flecha de dirección, ráfaga (sin el medio), temperatura en °C (último dato de `/api/estaciones`) y un cronómetro "42 s" desde el último dato, que se actualiza cada segundo (la hora exacta en el title). En celular el cronómetro no se muestra y las filas van alineadas a la izquierda (también en `/temp/` y `/presion/`). Decimales con punto, alineados a la derecha (todos con un decimal, así quedan alineados por el punto). Sin leyenda de líneas ni títulos de columnas ni unidad de viento (la da el selector); el eje Y no lleva unidad.
  - El área de ráfaga va del medio a la máxima del intervalo, no de la mínima a la máxima: la ráfaga ya viene calculada por la estación cada ~16 s, y su mínimo dentro de un intervalo depende del largo del intervalo y puede quedar por debajo del medio.
  - Debajo, un segundo panel con la dirección (promedio vectorial de cada intervalo) en puntitos, compartiendo el eje x; los grados crecen hacia arriba, con el corte en 135° (`CORTE_DIR`): de abajo a arriba S, O, N, E (igual en `/rosas/`). Las horas van entre los dos paneles.
  - Pie: link "visitas" a https://barimet.goatcounter.com. Todas las páginas (`/viento/`, `/ahora/`, `/temp/`, `/presion/`, `/rosas/`, `/lluvia/`, `/sondeo/`) tienen el script de GoatCounter.
- `/temp/` igual que `/viento/` (estaciones, URL `?estaciones=`, eje y a la derecha, actualiza cada minuto) con selector de período 48 h / 1 semana / 30 días (`?rango=7d|30d`, por defecto 48 h, `RANGO_INICIAL`; piden a la API promedios de 5 min, 30 min y 1 h; 48 h se refresca cada 5 min y los más largos cada 10; en 48 h las estaciones por defecto son Lynch, Otto, Frey, Melipal y Moreno, `estaciones` en `RANGOS`, y una selección hecha a mano se mantiene al cambiar de período), estilo ggplot2 / seaborn darkgrid (fondo gris, grilla blanca, 0 °C más gruesa) y eje de 1 °C menos que el mínimo a 1 °C más que el máximo, pero con un solo panel de líneas: temperatura y punto de rocío, las dos llenas y con el color de cada estación (el rocío queda siempre abajo), una sola escala, promedio por intervalo. Arriba, una fila por estación: nombre y altura, temperatura y rocío en °C, flecha de dirección y ráfaga en km/h (último dato de `/api/estaciones`), y el mismo cronómetro "42 s", sin títulos de columnas. Checkboxes "temperatura" y "punto de rocío" para mostrar u ocultar cada línea (guardados en localStorage `temp` y `rocio`); la temperatura solo se puede apagar si se ve el rocío. Datos de `/api/temp/`. Fuente: `~/barimet/temp/index.html`. En 30 días, un valor por día (`porDia()`, `ventana()`; los últimos 30 con hoy; un día anterior con menos de 18 h de datos, `HORAS_DIA`, no se dibuja): franja de la mínima a la máxima (`tmin`, `tmax` de la API, solo con `paso`) con la línea de la media; el rocío, solo la línea de su media.
- `/ahora/`: planilla, una fila por estación (de la más alta a la más baja), con columnas Estación | Temp °C | Hum % | Ráfaga y, al lado más chico y gris, el viento medio (una sola columna; el medio tiene ancho fijo para que las ráfagas queden alineadas; km/h o nudos, selector compartido con `/viento/`) | Radiación W/m² | Rain rate mm/h | Transmitió. "Transmitió" es un cronómetro "42 s", alineada a la izquierda (actualizado cada segundo, hora exacta en el title) con un punto verde, que pasa a rojo si el último dato tiene más de 5 minutos. El rain rate se pinta de azul si es mayor que 0; ckite muestra "–" (no mide lluvia, `SIN_LLUVIA`). Datos de `/api/estaciones`, se actualiza cada 10 s. Fuente: `~/barimet/ahora/index.html`.
- `/sol/`: igual que `/lluvia/` (estaciones apiladas, mismo eje de tiempo, selector 2 h / Hoy / 1 semana / 30 días con barras de 5 min / 5 min / 1 h / 3 h ("2 h" son las últimas 2 h, con una línea que une todas las mediciones (`crudo=1`), sin pintar el área y sin la curva de ayer, que confundía; ahí el tooltip va de medición en medición, con la hora con segundos; "Hoy" va de la salida a la puesta del sol de hoy, calculadas en el navegador con la ecuación del amanecer para Bariloche, y detrás, como una sombra negra (`COLOR_AYER`, opacidad 0.13, con borde, porque con un solo dato por intervalo el mínimo y el máximo coinciden y el área no se ve; leyenda "ayer" chiquita en el renglón del título de la primera estación), va la curva de ayer a la misma hora, que también puede salirse por arriba; el tooltip muestra solo la estación bajo el mouse, con la hora y la media del intervalo, sin unidad, y en Hoy también la de ayer: "300 - ayer 150"), las barras blancas con la energía de cada día en 30 días se sacaron el 2026-12-26; si la estación no transmite hace más de 30 min (`VIEJO_MS`), la aguja va vacía, con "–"; en Hoy, 1 semana y 30 días, sobre el área, una línea roja con la media de cada intervalo (`media` en `RANGOS`, `COLOR_MEDIA`; no en uv); en Hoy, además, la media de ayer en gris (`COLOR_MEDIA_AYER`); `?rango=2h|hoy|7d|30d` (por defecto hoy), `?estaciones=`, por defecto todas menos Piltri) pero en cada estación un gráfico tipo `/viento/`: área del mínimo al máximo de radiación de cada intervalo (W/m²), con un eje común fijo de 0 a 1400 W/m² (`EJE_MAX`, sin rótulo del tope); lo que lo supera se sale del gráfico por arriba, sobre el título. Estilo ggplot2 / seaborn darkgrid (`--panel` gris, `--linea` blanca): líneas blancas en las horas y una sola horizontal por estación, fija en 1000 W/m² (`LINEA`; en uv, en el máximo del período de la estación), con el valor adentro del gráfico, a la izquierda (sobre la línea, o debajo si no entra). Selector "sol | uv" (guardado en localStorage `sol_modo`): en uv el gráfico es un área violeta del índice UV mínimo al máximo de cada intervalo (eje común de 0 a 1.08 × el máximo de las elegidas; sale de `sol_5min.uv`), el nombre lleva el UV actual y no hay aguja. Arriba de cada una, solo el nombre; a la derecha, una aguja (semicírculo) con la radiación de ahora (lleno = 1400 W/m², `AGUJA_MAX`) y su valor abajo, y al lado una pila (rectángulo con borne arriba) con la energía acumulada del período en kWh/m² (llena = 2 en 2 h, 8 hoy, 56 en una semana, 240 en 30 días: ~8 por día despejado, `CAPACIDAD`) y su valor abajo; en uv no hay aguja ni pila. Las unidades (W/m² y kWh/m²) van solo arriba de la aguja y la pila de la primera estación, en el renglón de su título. Fuente: `~/barimet/sol/index.html`.
- `/rosas/` muestra dos rosas de vientos de las últimas 2 h, una al lado de la otra, cada una con su selector de estación (botones de opción única; por defecto Moreno y Belgrano; `?estaciones=` da una por panel); en pantallas de menos de 900 px, solo la primera. Cada panel lo arma `crearPanel()`; la unidad y el gráfico de abajo son comunes a los dos, y cada rosa tiene su propia escala. Puntos azules desvaneciéndose con el tiempo, rojos los últimos 5 min, verde el último, con leyenda debajo (azul y rojo) y arriba, bajo el nombre, la del punto verde: un cronómetro "42 s" (sin texto "último dato") que se actualiza cada segundo y la temperatura actual (de `/api/estaciones`). Se dibuja en el navegador en SVG con datos de `/api/viento/` (solo mediciones con medio > 0 y dirección): ángulo = dirección, distancia = ráfaga, 3 o 4 anillos con un paso redondo según la ráfaga máxima (`pasoAnillo()`: 1, 2, 2.5, 5 × 10^k), con los números sobre el eje del este (selector km/h – nudos compartido con `/viento/`). Debajo, un gráfico a elegir con el selector "ráfaga/medio | intensidad", que está encima del gráfico en el lugar del rótulo (se recuerda en localStorage `rosas_abajo`): la razón ráfaga/medio en el tiempo (donde alguno de los dos es 0 no hay razón: la línea se corta y va un punto sobre el eje; Moreno a veces manda ráfaga 0 con medio > 0), o el mismo gráfico que `/viento/` (área entre medio y ráfaga + puntos de dirección, intervalos de ~2 px) para esas 2 h. Tooltip con hora, ráfaga, medio, dirección y razón. Se actualiza cada minuto.
- `/rosas2/`: 12 rosas por estación, una cada 4 h de hora local (0-4, 4-8…) durante 48 h, la última en curso. Pétalos de 16 sectores: el área es la fracción de los datos disponibles del bloque en que el viento vino de ahí, así no se achica si la estación dejó de transmitir (intervalos de 5 min de `/api/viento/` con medio ≥ 1 km/h, `CALMA`), con escala fija: si el viento vino siempre del mismo sector, el pétalo llega al círculo. El área se dibuja un 10 % más grande (`INFLAR`), así que un pétalo puede pasarse un poco del círculo. Círculo punteado si hay menos de 3/4 de los datos del bloque (`COMPLETO`), también en el que está en curso. Cada pétalo va dividido por tramos de viento medio, en décimos del máximo de cada estación (del mayor medio de 5 min de las 48 h, así no hay valores fijos entre estaciones; el tooltip da ese máximo), del más suave en el centro al más fuerte afuera, con un color por tramo (`TRAMOS`: paleta jet, de azul a rojo; antes se probaron la de gnuplot, rgbformulae 7,5,15, sobre fondo claro y sobre `#333`, una de calor de amarillo claro a bordó, `#fff3b0 #ffe066 #ffc933 #ffa81f #ff8110 #f55a0c #dd3311 #b71418 #870a1c #4a0416`, y 4 tramos en celeste, verde, amarillo y magenta) igual para todas; las estaciones no llevan color. Leyenda abajo (en celular, arriba). Bloque sin datos: sin círculo. En compu, una fila por estación, sin límite, con el tiempo hacia la derecha; en celular (≤ 600 px), una columna por estación, hasta 3 (`MAX_COLUMNAS`; las demás no se pueden tildar), con lo más reciente arriba y los nombres fijos al bajar. Por defecto Otto, Varadero y Moreno; `?estaciones=`. Tooltip: bloque, viento medio (unidad elegida en `/viento/`) y los tres sectores principales en %. Abajo, un botón "info" despliega una nota corta, de tres puntos (`#info`): qué resume cada rosa, qué dicen los colores y qué es el círculo punteado. Fuente: `~/barimet/rosas2/index.html`.
- `/presion/` igual que `/temp/` pero con la presión a nivel del mar (`/api/presion/`), con el mismo estilo y selector de período 1 semana / 30 días (`?rango=30d`, por defecto 1 semana; las 8 h se sacaron de `/temp/` y `/presion/` el 2026-12-31); la línea lleva una media móvil centrada de 3 h (`suavizar()`); solo las estaciones con barómetro (Piltri no tiene); por defecto Moreno, Belgrano, Lynch y Fortín (`POR_DEFECTO`). Leyenda: solo nombre, altura y cronómetro, sin valores. Fuente: `~/barimet/presion/index.html`.
- `/sondeo/`: último dato de cada estación (`/api/estaciones`, sin Piltri: está en El Bolsón) en un diagrama altura (msnm) vs temperatura: círculos azules T (en rojo no se distinguían de la adiabática) y cuadrados verdes Td (`marca()`); líneas sutiles unen las T y las Td de Melipal, Otto, Frey y Lynch (`UNIDAS`, símbolos llenos); las más bajas (Varadero, Moreno, ckite, Fortín, Belgrano) van sin unir, con los mismos símbolos huecos (color solo en el borde, grosor `BORDE_HUECO`); `PERFIL` son las `UNIDAS` más Varadero (está a 780 m como Moreno, se eligió Varadero); una sola adiabática seca de fondo, gruesa, que arranca en la T de Melipal y va hacia arriba (si no tiene datos, en la de la estación más baja de `UNIDAS`). Estilo ggplot2 / seaborn darkgrid: fondo gris (`--panel`) y grilla blanca; la línea de 0 °C es más gruesa (3 px). Grilla: líneas horizontales solo a la altura de las estaciones de `PERFIL` (con su altura como rótulo; el eje se ajusta a las estaciones de a 100 m) y verticales de temperatura solo donde hay rótulo (pasos de 2, 4, 10 o 20 °C). A la derecha, una columna con cada estación a su altura (separadas si se pisan, sin línea que las una al gráfico): barba de viento medio en nudos, promedio de 5 min (convención del hemisferio sur: barbas a la izquierda; media 5, barba 10, banderín 50, círculo calma), nombre. No muestra estaciones sin datos en la última media hora. No sale Piltri (`EXCLUIDAS`). De los grupos a la misma altura, solo Varadero (780 m) y Melipal (870 m) llevan barba en la columna; Moreno, ckite, Fortín y Belgrano (`SIN_BARBA`) se grafican igual como puntos de T y Td. Las barbas llevan solo el nombre de la estación, sin la altura. Tooltip al pasar el mouse o tocar: el punto más cercano (T, Td, valor de hace 1 h o barba), con estación y valor; se va al levantar el dedo. En celular (gráfico de menos de 600 px) la columna es angosta (48 px) y lleva solo las barbas, sin nombres. El eje de temperatura va de 1 °C menos que el menor valor a 1 °C más que el mayor (contando los valores de hace 1 h), sin redondear a la grilla. En las estaciones de `PERFIL`, una marca gris clarita (círculo T, cuadrado Td) con el valor de hace 1 h (`ANTES_H`; promedio de ± 2 min, de `/api/temp/`) y una flecha del mismo gris hacia el actual (si están muy cerca, sin flecha). Se probó antes con una serie de puntos en degradé de grises y no gustó.
- `/` (página principal; `/mapa/` redirige acá, y `/?estaciones=` o `/?rango=`, links viejos de viento, a `/viento/`): contorno fijo de los lagos (`mapa/lagos.svg`, de OpenStreetMap, atribución en el pie) en el rectángulo -71.553522, -41.24873, -71.045954, -40.97848 (`OESTE`, `SUR`, `ESTE`, `NORTE`; si cambian hay que rehacer la figura) y, en el lugar de cada estación, la barba de viento medio en nudos, promedio de 5 min (`barba()`, copiada de `/sondeo/`). Las coordenadas salen de `lat` y `lon` en `estaciones.py` (por `/api/estaciones`); sin ellas, o fuera del rectángulo, la estación no sale. Arriba, "promedio 5' - 42 s": los segundos desde la última carga de datos (cada 60 s). Tooltip: "ckite · 21/27 kt · 9.8 °C" (medio/ráfaga). Si no transmite hace más de 30 min, una llave inglesa en vez de la barba (`llave()`), con la hora del último dato en el tooltip. En celular van sin nombres. Fuente: `~/barimet/index.html`.
- `/lluvia/`: una franja por estación (apiladas, mismo eje de tiempo) con una barra de color por intervalo según la tasa de lluvia en mm/h; el dato es siempre el **máximo** de la tasa en el intervalo (como la ráfaga). Selector de período: 8 h (barras de 5 min), 1 semana (1 h), 30 días (3 h); `?rango=7d|30d` (por defecto 8 h). Escala por tramos: ≤0.5, 0.5–2, 2–5, 5–10, 10–20, >20 (gris = 0, vacío = sin dato); la leyenda está detrás de un botón "leyenda"; termina, después de "sin dato", con "acum. en mm" (la unidad del vaso). Arriba de cada franja, nombre y último dato (temperatura y ráfaga, de `/api/estaciones`); a la derecha, un vaso que se llena con los mm acumulados del período (lleno = 20 mm en 8 h, 100 en una semana, 200 en 30 días, `CAPACIDAD`) y el valor al lado. ckite no se ofrece (`SIN_LLUVIA_SENSOR`). Por defecto todas menos Piltri (`NO_POR_DEFECTO`); `?estaciones=`. Tooltip como el de `/sol/`: solo la estación bajo el mouse, con la hora y la tasa. Fuente: `~/barimet/lluvia/index.html`.
- Tooltips en celular: si el recuadro queda debajo o cerca del dedo, `sobreElDedo()` lo sube a 45 px por encima (puede salirse del gráfico) o, si no entra en la pantalla, lo pone al costado. Está copiada en `/viento/`, `/temp/`, `/presion/`, `/lluvia/`, `/sol/` y `/sondeo/`; `/rosas/` no la necesita (el recuadro va en la esquina opuesta).
- Todas las páginas llevan el logo de la UNRN (la "u·" manuscrita roja, `~/barimet/unrn.png`, copiar a `/var/www/barimet/`; sale del favicon de 196 px del sitio de la universidad) junto al título: a la izquierda en compu, a la derecha en celular (clase `.marca`), con link a unrn.edu.ar.
- Todas las secciones (`/ahora/` incluida) tienen arriba a la derecha los botones Ahora | Viento | Temp | Lluvia | Sol | Rosas | Rosas 2 | Sondeo | Presión | Mapa (en celular, en dos renglones de hasta 5 columnas) (cada sección arranca con su selección por defecto: no se arrastra `?estaciones=`)

- `/estado/` (con clave de nginx, usuario tomi; sin link en el menú): uso del sitio y estado del servidor, un valor por hora, 48 h / 1 semana / 30 días (`?rango=`; en 30 días, de a 3 h). Servicios activos y valores de ahora; páginas y pedidos a la API por hora (sin bots ni errores 4xx); respuesta de la API en ms (mediana y percentil 95, de `$request_time`); procesador (carga de 5 min / núcleos) y memoria; una franja por estación con los mensajes por hora respecto de su mediana (rojo 0, naranja < 50 %, verde claro < 90 %). Todo sale de `datos.json`, que escribe `~/barimet/estado/estado.py` cada 5 minutos desde el crontab de tomi (salida en `~/estado.log`), a partir de los logs de nginx y de `mediciones`; guarda los totales en la tabla `estado_hora` (`hora`, `serie`, `v`, `n`). `estado.py --todo` recarga lo que quede en los logs y 30 días de mensajes. `sudo bash ~/barimet/estado/instalar.sh` configura nginx (solo por https: por http redirige), pone la clave y publica la página (para cambiar la clave, agregarle `clave`); después de editar `estado/index.html` alcanza con copiarlo a `/var/www/barimet/estado/`. No están los visitantes únicos (todo llega por el túnel con la misma IP) ni el ranking de secciones.

## Curl local

```bash
curl -s -H "Host: barimet.com.ar" http://localhost/api/estaciones
```

El reverse proxy enruta por Host header, sin él la conexión falla.

## Ver POST crudo de una estación

```bash
sudo tcpdump -i lo -A -s 0 'tcp port 8080' | grep "PASSKEY"
```

Esperar ~16 segundos. Muestra el body form-urlencoded completo con todos los parámetros en imperial.

## Logs

```bash
sudo journalctl -u barimet.service -f       # logs de FastAPI en tiempo real
sudo journalctl -u cloudflared.service -f   # logs del tunnel
```

## Usar 127.0.0.1, no localhost

En nginx (`proxy_pass`) y en cloudflared (`service:`) se usa `127.0.0.1`, nunca `localhost`. `localhost` también resuelve a `::1`, y uvicorn (8080) y nginx (80) escuchan solo en IPv4. Con `localhost`, nginx intentaba primero `[::1]:8080` en cada request y llenaba el error.log de "connection refused".

## Arranque después de un reinicio

Al arrancar, el DNS del proveedor puede tardar unos minutos. cloudflared falla hasta que el DNS responde ("server misbehaving" en el log). Por eso tiene un override en `/etc/systemd/system/cloudflared.service.d/override.conf` que le da más tiempo para arrancar y hace que reintente siempre.

## GitHub

- Repo: https://github.com/tguozden/barimet
- SSH key configurada en el servidor
