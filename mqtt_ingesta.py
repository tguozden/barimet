"""Servicio barimet-mqtt: se suscribe a tópicos MQTT y guarda cada mensaje en `mediciones`.

Dos fuentes, cada una con su cliente:
- ckite (MQTT_HOST, MQTT_PORT, MQTT_USER, MQTT_PASS, MQTT_TOPIC en .env): el mensaje trae el mismo
  form-urlencoded que las estaciones mandan por POST a /data/report/ (PASSKEY, tempf, ...),
  así que se convierte con medicion_ecowitt() de main.py.
- emqx (EMQX_HOST, EMQX_PORT en .env, broker público sin usuario): estaciones que mandan JSON con
  claves cortas en imperial, un tópico por estación (OTTO_TOPIC, BOLSON_TOPIC). Ver
  medicion_json(). Se guardan con estacion_id = nombre de la estación y hora de llegada.
"""
import json
import logging
import math
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import paho.mqtt.client as mqtt
from sqlalchemy.orm import Session

from main import Medicion, engine, entero, f_a_c, in_a_mm, inhg_a_hpa, medicion_ecowitt, mph_a_kmh, valor  # main carga el .env

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("barimet-mqtt")

HOST = os.environ["MQTT_HOST"]
PORT = int(os.getenv("MQTT_PORT", "1883"))
TOPIC = os.environ["MQTT_TOPIC"]
EMQX_HOST = os.getenv("EMQX_HOST")
EMQX_PORT = int(os.getenv("EMQX_PORT", "1883"))

# estaciones JSON del broker emqx: tópico -> (estacion_id, clave de la tensión de la batería)
#   otto:   v es la batería solar; ih la humedad dentro de la caja; sin h (la humedad sale de d)
#   bolson: ve es la batería de la estación, vi la del repetidor (no se guarda); v no es batería
ESTACIONES_JSON = {t: e for t, e in [
    (os.getenv("OTTO_TOPIC"), ("otto", "v")),
    (os.getenv("BOLSON_TOPIC"), ("bolson", "ve")),
] if t}


def hora_estacion(datos):
    """dateutc de la estación, para que un mensaje que llega tarde quede con su hora.
    Si falta o no es creíble, None (se usa la hora de llegada)."""
    try:
        t = datetime.strptime(datos["dateutc"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (KeyError, ValueError):
        return None
    ahora = datetime.now(timezone.utc)
    return t if ahora - timedelta(days=1) < t < ahora + timedelta(minutes=2) else None


def humedad_de_rocio(t, td):
    """humedad relativa (%) a partir de temperatura y punto de rocío en °C (Magnus)"""
    if t is None or td is None:
        return None
    return min(100, round(100 * math.exp(17.625 * td / (243.04 + td) - 17.625 * t / (243.04 + t))))


def bateria(x):
    """tensión de la batería; 0 es que la estación no la mide. Fuera de 10.5–16 V es basura
    de la transmisión (en otto llegaron 10.0 y 20.0 V en mensajes por lo demás buenos)."""
    v = float(x)
    return v if 10.5 <= v <= 16 else None


# Control de calidad de las estaciones JSON: por LoRa a veces llega un mensaje roto, con casi todo
# en 0 (otto, 18/12/2026: presión 0, humedad interior 0, humedad 19 %). Se descarta entero.
LIMITES = {
    "presion_abs":      (600, 1100),   # hPa
    "temp_c":           (-40, 50),
    "humedad":          (1, 100),
    "humedad_interior": (1, 100),      # adentro de la caja nunca es 0
    "viento_vel":       (0, 250),      # km/h
    "viento_racha":     (0, 300),
}

def fuera_de_rango(m):
    """nombre de la primera variable fuera de rango, o None si el mensaje es creíble"""
    for col, (lo, hi) in LIMITES.items():
        v = getattr(m, col)
        if v is not None and not lo <= v <= hi:
            return f"{col}={v}"
    return None


VENTANA_LLUVIA = 600      # s: la tasa de lluvia calculada es lo que subió el acumulado en los últimos 10 min
subidas = {}              # estacion_id -> (último acumulado del día, hora, [(hora, mm que subió)])

def tasa_calculada(estacion_id, ahora, dia_mm):
    """Tasa de lluvia (mm/h) para las estaciones que no la mandan (Piltri): seis veces los mm que subió
    el acumulado del día en los últimos 10 min. La baja de medianoche y los saltos de más de 10 mm entre
    dos mensajes (mensajes rotos) no cuentan. Al reiniciar el servicio empieza en 0.
    El mismo cálculo, en SQL, se usó para completar la historia de bolson (2026-12-21)."""
    previo, t_previo, lista = subidas.get(estacion_id, (None, None, []))
    subio = 0.0
    if previo is not None and 0 < dia_mm - previo < 10 and (ahora - t_previo).total_seconds() < 1800:
        subio = dia_mm - previo
    lista = [(t, mm) for t, mm in lista + [(ahora, subio)] if (ahora - t).total_seconds() < VENTANA_LLUVIA]
    subidas[estacion_id] = (dia_mm, ahora, lista)
    return round(sum(mm for _, mm in lista) * 3600 / VENTANA_LLUVIA, 2)


def medicion_json(estacion_id, clave_bateria, datos):
    """Estaciones JSON: t temp °F, h humedad (si no viene, se calcula con d, punto de rocío °F),
    ih humedad dentro de la caja, w viento mph, wg ráfaga mph, wd dirección, b presión absoluta
    inHg, r lluvia in/h, dr lluvia del día in, s radiación W/m², U UV. No se usan: i, n,
    rs (RSSI), sn (SNR), vi (batería del repetidor). Lo que la estación no manda queda en None."""
    t = valor(datos, "t", f_a_c)
    humedad = valor(datos, "h", entero)
    if humedad is None:
        humedad = humedad_de_rocio(t, valor(datos, "d", f_a_c))
    ahora = datetime.now(timezone.utc)
    dia = valor(datos, "dr", in_a_mm)
    tasa = valor(datos, "r", in_a_mm)
    if tasa is None and dia is not None:
        tasa = tasa_calculada(estacion_id, ahora, dia)
    return Medicion(
        estacion_id      = estacion_id,
        timestamp        = ahora,
        temp_c           = t,
        humedad          = humedad,
        humedad_interior = valor(datos, "ih", entero),
        viento_vel       = valor(datos, "w", mph_a_kmh),
        viento_racha     = valor(datos, "wg", mph_a_kmh),
        viento_dir       = valor(datos, "wd", entero),
        presion_abs      = valor(datos, "b", inhg_a_hpa),
        lluvia_rate      = tasa,
        lluvia_dia       = dia,
        radiacion_solar  = valor(datos, "s"),
        uv               = valor(datos, "U", entero),
        vin              = valor(datos, clave_bateria, bateria),
    )


def guardar(medicion):
    with Session(engine) as session:
        session.add(medicion)
        session.commit()


def ecowitt(topic, payload):
    datos = {k: v[0] for k, v in parse_qs(payload.decode()).items()}
    if not datos.get("PASSKEY"):
        raise ValueError("mensaje sin PASSKEY")
    return medicion_ecowitt(datos, hora_estacion(datos))


ultimo_json = {}

def estacion_json(topic, payload):
    """las estaciones publican cada mensaje dos veces seguidas: se guarda una sola"""
    if ultimo_json.get(topic) == payload:
        return None
    ultimo_json[topic] = payload
    estacion_id, clave_bateria = ESTACIONES_JSON[topic]
    m = medicion_json(estacion_id, clave_bateria, json.loads(payload))
    motivo = fuera_de_rango(m)
    if motivo:
        log.warning("%s: mensaje descartado (%s): %.200s", estacion_id, motivo, payload)
        return None
    return m


def cliente(nombre, host, port, topics, convertir, client_id, clean_session, user=None, password=None):
    def al_conectar(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error("%s: no se pudo conectar a %s:%s: %s", nombre, host, port, reason_code)
            return
        log.info("%s: conectado a %s:%s, suscripto a %s", nombre, host, port, ", ".join(topics))
        client.subscribe([(t, 1) for t in topics])

    def al_desconectar(client, userdata, flags, reason_code, properties):
        log.warning("%s: desconectado (%s), reintentando", nombre, reason_code)

    def al_recibir(client, userdata, msg):
        try:
            medicion = convertir(msg.topic, msg.payload)
            if medicion is not None:
                guardar(medicion)
        except Exception:
            log.exception("%s: no se pudo guardar el mensaje de %s: %.200s", nombre, msg.topic, msg.payload)

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=clean_session)
    if user:
        c.username_pw_set(user, password)
    c.on_connect = al_conectar
    c.on_disconnect = al_desconectar
    c.on_message = al_recibir
    c.reconnect_delay_set(min_delay=1, max_delay=60)
    c.connect_async(host, port, keepalive=60)
    c.loop_start()
    return c


# ckite: client_id fijo y clean_session=False: si el broker lo permite, guarda los mensajes
# mientras estamos desconectados (reinicio, corte de red) y los entrega al volver
cliente("ckite", HOST, PORT, [TOPIC], ecowitt, "barimet-ingesta", False,
        os.getenv("MQTT_USER"), os.getenv("MQTT_PASS"))
# emqx: broker público, client_id al azar para no chocar con otro cliente que use el mismo
if EMQX_HOST and ESTACIONES_JSON:
    cliente("emqx", EMQX_HOST, EMQX_PORT, list(ESTACIONES_JSON), estacion_json,
            f"barimet-{uuid.uuid4().hex[:12]}", True)

threading.Event().wait()  # los clientes corren en sus propios hilos
