"""Servicio barimet-mqtt: se suscribe a un tópico MQTT y guarda cada mensaje en `mediciones`.

El mensaje trae el mismo form-urlencoded que las estaciones mandan por POST a /data/report/
(PASSKEY, tempf, windspeedmph, ...), así que se convierte con medicion_ecowitt() de main.py.
Configuración en .env: MQTT_HOST, MQTT_PORT, MQTT_USER, MQTT_PASS, MQTT_TOPIC.
"""
import logging
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import paho.mqtt.client as mqtt
from sqlalchemy.orm import Session

from main import engine, medicion_ecowitt  # main carga el .env

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("barimet-mqtt")

HOST = os.environ["MQTT_HOST"]
PORT = int(os.getenv("MQTT_PORT", "1883"))
TOPIC = os.environ["MQTT_TOPIC"]


def hora_estacion(datos):
    """dateutc de la estación, para que un mensaje que llega tarde quede con su hora.
    Si falta o no es creíble, None (se usa la hora de llegada)."""
    try:
        t = datetime.strptime(datos["dateutc"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (KeyError, ValueError):
        return None
    ahora = datetime.now(timezone.utc)
    return t if ahora - timedelta(days=1) < t < ahora + timedelta(minutes=2) else None


def al_conectar(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        log.error("no se pudo conectar a %s:%s: %s", HOST, PORT, reason_code)
        return
    log.info("conectado a %s:%s, suscripto a %s", HOST, PORT, TOPIC)
    client.subscribe(TOPIC, qos=1)


def al_desconectar(client, userdata, flags, reason_code, properties):
    log.warning("desconectado (%s), reintentando", reason_code)


def al_recibir(client, userdata, msg):
    try:
        datos = {k: v[0] for k, v in parse_qs(msg.payload.decode()).items()}
        if not datos.get("PASSKEY"):
            log.warning("mensaje sin PASSKEY en %s: %.200s", msg.topic, msg.payload)
            return
        with Session(engine) as session:
            session.add(medicion_ecowitt(datos, hora_estacion(datos)))
            session.commit()
    except Exception:
        log.exception("no se pudo guardar el mensaje de %s", msg.topic)


# client_id fijo y clean_session=False: si el broker lo permite, guarda los mensajes
# mientras estamos desconectados (reinicio, corte de red) y los entrega al volver
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="barimet-ingesta", clean_session=False)
client.username_pw_set(os.getenv("MQTT_USER"), os.getenv("MQTT_PASS"))
client.on_connect = al_conectar
client.on_disconnect = al_desconectar
client.on_message = al_recibir
client.reconnect_delay_set(min_delay=1, max_delay=60)
client.connect_async(HOST, PORT, keepalive=60)
client.loop_forever(retry_first_connection=True)
