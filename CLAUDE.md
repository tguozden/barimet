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
         ├── /                  → /var/www/barimet/index.html (viento 24 h)
         ├── /ahora/            → /var/www/barimet/ahora/index.html (último dato de cada estación)
         ├── /temp/             → /var/www/barimet/temp/index.html (temperatura y punto de rocío 24 h)
         ├── /chalten           → /var/www/barimet/chalten.html
         ├── /vientos/          → /var/www/barimet/vientos/index.html
         ├── /vientos2/         → /var/www/barimet/vientos2/index.html (redirige a /)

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
- `~/barimet/index.html` — página principal: viento medio y ráfaga de las últimas 24 h (gráfico en el navegador)
- `~/barimet/ahora/index.html` — cards con el último dato de cada estación
- `~/barimet/chalten.html` — página para estaciones de Chaltén
- `/var/www/barimet/index.html` y `/var/www/barimet/ahora/index.html` — copias servidas por nginx (copiar después de editar en `~/barimet`)
- `/var/www/barimet/chalten.html` — página /chalten servida por nginx
- `/var/www/barimet/vientos/index.html` — página /vientos servida por nginx
- `/var/www/barimet/vientos/rosa_de_vientos_*.png` — figuras mostradas en /vientos (una por estación)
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
| `/api/estaciones` | GET | Último dato de cada estación (excluye CHALTEN) |
| `/api/chalten` | GET | Último dato de cada estación de Chaltén |
| `/api/viento/{estacion}?horas=24` | GET | Serie de viento (columnas `t`, `medio`, `racha`, `dir`); `estacion` es el nombre sin tildes o el PASSKEY; máximo 48 h |
| `/api/temp/{estacion}?horas=24` | GET | Serie de temperatura (columnas `t`, `temp`, `rocio`; rocío calculado con la humedad); igual que `/api/viento/` |
| `/` | GET | Estado del servidor |

## Base de datos

```bash
sudo -u postgres psql -d barimet
```

### Tabla mediciones

Índice `mediciones_estacion_ts` en `(estacion_id, timestamp DESC)`: sin él cada consulta por estación lee los millones de filas (~1 s). Si se recrea la base: `CREATE INDEX CONCURRENTLY mediciones_estacion_ts ON mediciones (estacion_id, timestamp DESC);`. El último dato por estación se busca con un CTE recursivo que salta por el índice (`ultimas_mediciones()` en `main.py`); un `GROUP BY estacion_id` no usa el índice.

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

El mismo servicio abre un segundo cliente MQTT (`EMQX_HOST`, `EMQX_PORT` en `.env`) contra un broker público, sin usuario: cualquiera puede publicar en esos tópicos. Un tópico por estación (`OTTO_TOPIC`, `BOLSON_TOPIC`); la tabla `ESTACIONES_JSON` de `mqtt_ingesta.py` dice qué `estacion_id` le corresponde y qué clave trae la batería. Cada ~10–50 s llega un JSON en imperial sin PASSKEY ni hora; se guarda con la hora de llegada, y se descartan los mensajes idénticos seguidos (llegan duplicados). Conversión en `medicion_json()`. Claves: `t` temp °F, `h` humedad (si falta, se calcula con `d`, punto de rocío °F), `ih` humedad dentro de la caja (`humedad_interior`), `w` viento mph, `wg` ráfaga mph, `wd` dirección, `b` presión absoluta inHg, `r` lluvia in/h, `dr` lluvia del día in, `s` radiación, `U` UV. Batería (`vin`): en otto `v` (batería solar), en bolson (Piltri) `ve` (batería de la estación; 0 = no medida); `vi` es la del repetidor y no se guarda. No se usan `i`, `n`, `rs` (RSSI) y `sn` (SNR). Lo que una estación no manda queda en NULL (bolson no tiene barómetro ni tasa de lluvia).

## Conversiones imperial → métrico

```python
def f_a_c(f): return round((float(f) - 32) * 5 / 9, 1)
def mph_a_kmh(mph): return round(float(mph) * 1.60934, 1)
def in_a_mm(i): return round(float(i) * 25.4, 2)
def inhg_a_hpa(i): return round(float(i) * 33.8639, 1)
```

## Estaciones registradas

Los PASSKEY están solo en `estaciones.py` (fuera del repo), en los dicts `ESTACIONES` y `CHALTEN`. Agregar nuevas estaciones ahí con su nombre y altura en msnm, y reiniciar `barimet`. No escribir PASSKEY en archivos del repo.

| Nombre | Altura |
|---|---|
| Belgrano | 880 msnm |
| Fortín | 860 msnm |
| Moreno | 780 msnm |
| ckite (por MQTT) | 780 msnm |
| Otto (por MQTT, JSON) | 1400 msnm |
| Piltri (por MQTT, JSON; id y tópico `bolson`) | 1100 msnm |
| Frey | 1770 msnm |

### Estaciones Chaltén (en `/chalten`)

| Nombre | Altura |
|---|---|
| China | 2000 msnm |
| Termo | 1500 msnm |
| Repe | 1200 msnm |

## Pendiente

- Wind barbs: mostrar velocidad/racha con barbas meteorológicas. Intentado con SVG manual, quedó solo el círculo de calma. Requiere una librería apropiada.

## Página web

- `/` muestra el viento como un área translúcida entre el medio (promedio) y la ráfaga máxima, sin línea de medio, de las últimas 24 h (8 h en pantallas de menos de 600 px; la API se pide igual con 24 h). Selector km/h – nudos (guardado en localStorage). Checkboxes por estación (Moreno tildada por defecto); varias se superponen, cada una con un color fijo. Selección en la URL: `/?estaciones=moreno,frey`. El gráfico se dibuja en el navegador en SVG, sin librerías, con datos de `/api/viento/`; agrupa en intervalos de ~2 px (unos 3 min, tanto en escritorio con 24 h como en celular con 8 h). Se actualiza cada minuto.
  - Arriba del gráfico, una fila por estación, todo alineado a la derecha (el espacio libre queda a la izquierda): nombre, flecha de dirección, ráfaga, medio (un solo "km/h" centrado arriba) y "último HH:MM:SS". Decimales con punto, alineados a la derecha (todos con un decimal, así quedan alineados por el punto). Sin leyenda de líneas ni títulos de columnas; el eje Y no lleva unidad.
  - El área de ráfaga va del medio a la máxima del intervalo, no de la mínima a la máxima: la ráfaga ya viene calculada por la estación cada ~16 s, y su mínimo dentro de un intervalo depende del largo del intervalo y puede quedar por debajo del medio.
  - Debajo, un segundo panel con la dirección (promedio vectorial de cada intervalo) en puntitos, compartiendo el eje x; los grados crecen hacia arriba, corrido para que el corte quede en el sur: de abajo a arriba S, O, N, E, S. Las horas van entre los dos paneles.
  - Pie: link "visitas" a https://barimet.goatcounter.com. Todas las páginas (`/`, `/ahora/`, `/chalten`, `/vientos/`) tienen el script de GoatCounter.
- `/temp/` igual que `/` (estaciones, URL `?estaciones=`, 8 h en celular, ejes y a la derecha, actualiza cada minuto) pero con dos paneles de líneas, mismo tamaño y escala propia: temperatura arriba y punto de rocío abajo, promedio por intervalo. Datos de `/api/temp/`. Fuente: `~/barimet/temp/index.html`.
- `/ahora/` muestra una card por estación con último dato (presión relativa y absoluta; si la estación no manda la relativa, como otto, solo la absoluta)
- Actualiza automáticamente cada 10 segundos via fetch a `/api/estaciones`
- `/chalten` muestra estaciones de Chaltén con fetch a `/api/chalten`
- `/vientos/` muestra cinco rosas de vientos (Varadero, Lynch, Frey, Belgrano y Fortín) en una grilla de 3 columnas
- `~/rosadevientos/rosa_de_vientos.py <estacion>` consulta las últimas 2 horas de viento en PostgreSQL y genera `rosa_de_vientos_<estacion>.png`; usar `/home/tomi/.venv/barimet/bin/python`
- Para regenerar todas: `for e in varadero lynch frey belgrano fortin; do /home/tomi/.venv/barimet/bin/python ~/rosadevientos/rosa_de_vientos.py $e; done` y copiar los PNG a `/var/www/barimet/vientos/`
- `/vientos2/` redirige a `/` (antes mostraba un PNG de `~/rosadevientos/viento_tiempo.py`, ya no se usa)
- Indicador online/offline (verde/rojo) según si el último dato tiene menos de 5 minutos
- Muestra: temperatura / punto de rocío, humedad (con barra), viento / racha con flecha direccional, presión relativa y absoluta, radiación solar, UV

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
