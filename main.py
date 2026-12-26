from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import create_engine, Column, Integer, Float, DateTime, String, bindparam, text
from sqlalchemy.orm import DeclarativeBase, Session
from datetime import datetime, timedelta, timezone

import math
import time
import logging
import re
import unicodedata

import os
from dotenv import load_dotenv
load_dotenv()
#DATABASE_URL = "postgresql://usuario:passwd@localhost/barimet"
DATABASE_URL = os.getenv("DATABASE_URL")
engine = create_engine(DATABASE_URL)

class Base(DeclarativeBase):
    pass

class Medicion(Base):
    __tablename__ = "mediciones"
    id              = Column(Integer, primary_key=True)
    estacion_id     = Column(String, nullable=False)  # PASSKEY
    timestamp       = Column(DateTime(timezone=True))
    # Temperatura
    temp_c          = Column(Float)   # exterior
    temp_interior_c = Column(Float)
    # Humedad
    humedad         = Column(Integer)
    humedad_interior= Column(Integer)
    # Viento
    viento_vel      = Column(Float)   # km/h
    viento_racha    = Column(Float)   # km/h
    viento_dir      = Column(Integer) # grados
    # Presión
    presion_rel     = Column(Float)   # hPa
    presion_abs     = Column(Float)   # hPa
    # Lluvia
    lluvia_rate     = Column(Float)   # mm/h
    lluvia_hora     = Column(Float)
    lluvia_dia      = Column(Float)
    lluvia_semana   = Column(Float)
    lluvia_mes      = Column(Float)
    lluvia_anio     = Column(Float)
    # Solar
    radiacion_solar = Column(Float)   # W/m²
    uv              = Column(Integer)
    vin             = Column(Float)   # Voltaje batería (V)

Base.metadata.create_all(engine)

def f_a_c(f): return round((float(f) - 32) * 5 / 9, 1)
def mph_a_kmh(mph): return round(float(mph) * 1.60934, 1)
def in_a_mm(i): return round(float(i) * 25.4, 2)
def inhg_a_hpa(i): return round(float(i) * 33.8639, 1)
def entero(x): return int(float(x))

def valor(datos, clave, conv=float):
    """campo convertido, o None si la estación no lo mandó (por ej. sensor exterior caído)"""
    v = datos.get(clave)
    if v is None or v == '' or float(v) == -9999:
        return None
    return conv(v)

def primero(datos, claves, conv=float):
    """el primer campo de la lista que la estación mande (por ej. lluvia común o piezoeléctrica)"""
    for c in claves:
        if c in datos:
            return valor(datos, c, conv)
    return None

def medicion_ecowitt(datos, timestamp=None):
    """Medicion a partir de los campos del protocolo Ecowitt/Wunderground (en imperial).
    La usan el POST de /data/report/ y el servicio MQTT (mqtt_ingesta.py)."""
    vin_raw = datos.get("vin") or datos.get("Vin")
    return Medicion(
        estacion_id     = datos.get("PASSKEY"),
        timestamp       = timestamp or datetime.now(timezone.utc),
        temp_c          = valor(datos, "tempf", f_a_c),
        temp_interior_c = valor(datos, "tempinf", f_a_c),
        humedad         = valor(datos, "humidity", entero),
        humedad_interior= valor(datos, "humidityin", entero),
        viento_vel      = valor(datos, "windspeedmph", mph_a_kmh),
        viento_racha    = valor(datos, "windgustmph", mph_a_kmh),
        viento_dir      = valor(datos, "winddir", entero),
        presion_rel     = valor(datos, "baromrelin", inhg_a_hpa),
        presion_abs     = valor(datos, "baromabsin", inhg_a_hpa),
        # las estaciones con pluviómetro piezoeléctrico (WS90) mandan *_piezo
        lluvia_rate     = primero(datos, ["rainratein", "rrain_piezo"], in_a_mm),
        lluvia_hora     = primero(datos, ["hourlyrainin", "hrain_piezo"], in_a_mm),
        lluvia_dia      = primero(datos, ["dailyrainin", "drain_piezo"], in_a_mm),
        lluvia_semana   = primero(datos, ["weeklyrainin", "wrain_piezo"], in_a_mm),
        lluvia_mes      = primero(datos, ["monthlyrainin", "mrain_piezo"], in_a_mm),
        lluvia_anio     = primero(datos, ["yearlyrainin", "yrain_piezo"], in_a_mm),
        radiacion_solar = valor(datos, "solarradiation"),
        uv              = valor(datos, "uv" if "uv" in datos else "UV", entero),  # china manda "UV"
        vin             = float(vin_raw) if vin_raw else None,
    )

from estaciones import ESTACIONES, CHALTEN

CHALTEN_PASSKEYS = set(CHALTEN.keys())

# Estaciones que entran solo por MQTT: mqtt_ingesta.py las guarda directo en la base, sin pasar por HTTP.
# Un POST o GET a /data/report con su identificador no viene de la estación, y se rechaza.
POR_MQTT = {"ckite", "otto", "piltri"}       # por nombre, en minúsculas
IDS_MQTT = {p for p, i in ESTACIONES.items() if i["nombre"].lower() in POR_MQTT}

def rechazar_mqtt(estacion_id):
    if estacion_id in IDS_MQTT:
        raise HTTPException(status_code=403, detail="Esta estación no manda datos por HTTP")

app = FastAPI()

class _OcultarPassword(logging.Filter):
    """weewx manda PASSWORD en la URL; que no quede en el access log"""
    def filter(self, record):
        if isinstance(record.args, tuple):
            record.args = tuple(re.sub(r'PASSWORD=[^&\s]*', 'PASSWORD=***', a) if isinstance(a, str) else a
                                for a in record.args)
        return True

logging.getLogger("uvicorn.access").addFilter(_OcultarPassword())

async def _procesar_datos(request: Request):
    datos = await request.form()
    rechazar_mqtt(datos.get("PASSKEY"))

    medicion = medicion_ecowitt(datos)

    with Session(engine) as session:
        session.add(medicion)
        session.commit()

    return {"ok": True}

@app.post("/data/report/")
async def recibir_datos(request: Request):
    return await _procesar_datos(request)

# mm que subió el acumulado del día en los mensajes de los últimos 570 s (con uno cada 5 min, los dos
# últimos: 10 min de lluvia; no 600 s, porque el tercero entraría o no según el segundo en que llegó).
# Las bajas (puesta en cero), los saltos de 10 mm o más y los huecos de más de 30 min no cuentan.
SUBIDA_LLUVIA = text("""
    SELECT coalesce(sum(d - previo), 0) FROM (
        SELECT t, d, lag(d) OVER w AS previo, t - lag(t) OVER w AS hueco FROM (
            SELECT timestamp AS t, lluvia_dia AS d FROM mediciones
            WHERE estacion_id = :p AND lluvia_dia IS NOT NULL
              AND timestamp > :ahora - interval '40 minutes' AND timestamp < :ahora
            UNION ALL SELECT :ahora, :dia) m
        WINDOW w AS (ORDER BY t)) x
    WHERE t > :ahora - interval '570 seconds' AND d > previo AND d - previo < 10
      AND hueco < interval '30 minutes'
""").bindparams(bindparam("ahora", type_=DateTime(timezone=True)), bindparam("dia", type_=Float))

def tasa_calculada(session, estacion_id, ahora, dia_mm):
    """Tasa de lluvia (mm/h) para las estaciones weewx que no la mandan (Fortín): seis veces lo que
    subió el acumulado en 10 min, como en Piltri (mqtt_ingesta.py), pero leyendo de la base."""
    subio = session.execute(SUBIDA_LLUVIA, {"p": estacion_id, "ahora": ahora, "dia": dia_mm}).scalar()
    return round(float(subio) * 6, 2)

@app.get("/data/report")
async def recibir_datos_weewx(request: Request):
    datos = request.query_params
    rechazar_mqtt(datos.get("ID"))
    medicion = Medicion(
        estacion_id     = datos.get("ID"),
        timestamp       = datetime.now(timezone.utc),
        temp_c          = valor(datos, "tempf", f_a_c),
        temp_interior_c = valor(datos, "tempinf", f_a_c),
        humedad         = valor(datos, "humidity", entero),
        humedad_interior= None,
        viento_vel      = valor(datos, "windspeedmph", mph_a_kmh),
        viento_racha    = valor(datos, "windgustmph", mph_a_kmh),
        viento_dir      = valor(datos, "winddir", entero),
        presion_rel     = valor(datos, "baromin", inhg_a_hpa),
        presion_abs     = valor(datos, "absbaromin", inhg_a_hpa) or valor(datos, "baromin", inhg_a_hpa),
        lluvia_rate     = valor(datos, "rainratein", in_a_mm),
        lluvia_hora     = valor(datos, "rainin", in_a_mm),
        lluvia_dia      = valor(datos, "dailyrainin", in_a_mm),
        lluvia_semana   = None,
        lluvia_mes      = None,
        lluvia_anio     = None,
        radiacion_solar = valor(datos, "solarradiation"),
        uv              = valor(datos, "UV", entero),
    )
    with Session(engine) as session:
        if medicion.lluvia_rate is None and medicion.lluvia_dia is not None:
            medicion.lluvia_rate = tasa_calculada(session, medicion.estacion_id,
                                                  medicion.timestamp, medicion.lluvia_dia)
        session.add(medicion)
        session.commit()
    return {"ok": True}

@app.get("/")
def home():
    return {"status": "BariMet online"}

def punto_rocio(temp_c, humedad, presion_hpa=None):
    if temp_c is None or humedad is None or humedad <= 0:
        return None
    gamma = (17.27 * temp_c) / (temp_c + 237.3) + math.log(humedad / 100.0)
    return round(237.3 * gamma / (17.27 - gamma), 1)

# Última medición de cada estación. Recorre el índice (estacion_id, timestamp DESC)
# saltando de estación en estación, en vez de leer toda la tabla con GROUP BY.
ULTIMAS_IDS = text("""
    WITH RECURSIVE ids AS (
        (SELECT estacion_id FROM mediciones ORDER BY estacion_id LIMIT 1)
        UNION ALL
        SELECT (SELECT m.estacion_id FROM mediciones m
                WHERE m.estacion_id > ids.estacion_id
                ORDER BY m.estacion_id LIMIT 1)
        FROM ids WHERE ids.estacion_id IS NOT NULL
    )
    SELECT u.id FROM ids
    CROSS JOIN LATERAL (
        SELECT id FROM mediciones m
        WHERE m.estacion_id = ids.estacion_id
        ORDER BY m.timestamp DESC LIMIT 1
    ) u
""")

def ultimas_mediciones(session):
    ids = session.execute(ULTIMAS_IDS).scalars().all()
    return session.query(Medicion).filter(Medicion.id.in_(ids)).all()

# Viento de los 5 minutos anteriores a cada una de esas mediciones, con la misma cuenta que /api/viento con `paso`
VIENTO_5MIN = text("""
    SELECT avg(viento_vel) AS medio, max(viento_racha) AS racha,
           degrees(atan2(sum(greatest(viento_vel, 0.1) * sin(radians(viento_dir))),
                         sum(greatest(viento_vel, 0.1) * cos(radians(viento_dir))))) AS dir
    FROM mediciones WHERE estacion_id = :p AND timestamp > :desde AND timestamp <= :hasta
""")

def viento_5min(session, mediciones):
    """estacion_id → {viento_vel (promedio), viento_racha (máxima), viento_dir (promedio vectorial)}"""
    # una consulta por estación: todas juntas en un JOIN no usan el índice y tardan más de 1 s
    resultado = {}
    for m in mediciones:
        f = session.execute(VIENTO_5MIN, {"p": m.estacion_id, "hasta": m.timestamp,
                                          "desde": m.timestamp - timedelta(minutes=5)}).one()
        resultado[m.estacion_id] = {
            "viento_vel": None if f.medio is None else round(float(f.medio), 1),
            "viento_racha": f.racha,
            "viento_dir": None if f.dir is None else round(f.dir) % 360,
        }
    return resultado

@app.get("/api/estaciones")
def todas_estaciones():
    with Session(engine) as session:
        mediciones = ultimas_mediciones(session)
        mediciones_dict = {m.estacion_id: m for m in mediciones}
        viento5 = viento_5min(session, mediciones)
        resultado = []
        vistos = set()
        for estacion_id, info in ESTACIONES.items():
            m = mediciones_dict.get(estacion_id)
            if not m:
                continue
            vistos.add(estacion_id)
            resultado.append({
                "nombre": info.get("nombre", estacion_id),
                "altura": info.get("altura"),
                "lat": info.get("lat"),
                "lon": info.get("lon"),
                "registrada": True,    # está en ESTACIONES (aunque todavía no tenga altura)
                "timestamp": m.timestamp.isoformat(),
                "temp_c": m.temp_c,
                "humedad": m.humedad,
                "rocio": punto_rocio(m.temp_c, m.humedad, m.presion_rel),
                "viento_vel": m.viento_vel,
                "viento_racha": m.viento_racha,
                "viento_dir": m.viento_dir,
                "viento_5min": viento5.get(estacion_id),
                "presion_rel": m.presion_rel,
                "presion_abs": m.presion_abs,
                "radiacion_solar": m.radiacion_solar,
                "lluvia_rate": m.lluvia_rate,
                "uv": m.uv,
                "vin": m.vin,
            })
        for m in mediciones:
            if m.estacion_id not in vistos and m.estacion_id not in CHALTEN_PASSKEYS:
                resultado.append({
                    "nombre": m.estacion_id,
                    "altura": None,
                    "registrada": False,
                    "timestamp": m.timestamp.isoformat(),
                    "temp_c": m.temp_c,
                    "humedad": m.humedad,
                    "rocio": punto_rocio(m.temp_c, m.humedad, m.presion_rel),
                    "viento_vel": m.viento_vel,
                    "viento_racha": m.viento_racha,
                    "viento_dir": m.viento_dir,
                    "presion_rel": m.presion_rel,
                    "presion_abs": m.presion_abs,
                    "radiacion_solar": m.radiacion_solar,
                    "lluvia_rate": m.lluvia_rate,
                    "uv": m.uv,
                    "vin": m.vin,
                })
        return resultado

def normalizar(texto):
    return "".join(c for c in unicodedata.normalize("NFKD", texto.lower()) if not unicodedata.combining(c))

HORAS_MAX = 48

def buscar_estacion(estacion):
    """(passkey, info) por nombre sin tildes o PASSKEY; 404 si no existe"""
    clave = normalizar(estacion)
    passkey, info = next(((p, i) for p, i in {**ESTACIONES, **CHALTEN}.items()
                          if clave in (normalizar(i["nombre"]), normalizar(p))), (None, None))
    if passkey is None:
        raise HTTPException(status_code=404, detail=f"Estación desconocida: {estacion}")
    return passkey, info

def periodo(horas, paso):
    """(horas, paso, desde) de una serie: sin `paso`, cada medición, hasta 48 h; con `paso` (segundos, múltiplo
    de 300), un valor por intervalo, hasta 31 días"""
    if paso > 0:
        paso, tope = max(300, paso - paso % 300), 24 * 31
    else:
        paso, tope = 0, HORAS_MAX
    horas = min(max(horas, 0.25), tope)
    return horas, paso, datetime.now(timezone.utc) - timedelta(hours=horas)

# mitad de cada intervalo de :paso segundos, en segundos unix
INTERVALO = "floor(extract(epoch FROM timestamp) / :paso)::bigint * :paso + :paso / 2 AS b"

@app.get("/api/viento/{estacion}")
def viento(estacion: str, horas: float = 4, paso: int = 0):
    """Serie de viento medio, ráfaga y dirección de una estación, en columnas (para graficar en el navegador).
    Con `paso`, por intervalo (ver periodo()): promedio del medio, ráfaga máxima y promedio vectorial de la dirección"""
    passkey, info = buscar_estacion(estacion)
    horas, paso, desde = periodo(horas, paso)
    params = {"p": passkey, "desde": desde}
    if paso:
        params["paso"] = paso
        # la dirección pesa según el viento medio (al menos 0.1, para que cuente también en calma)
        consulta = f"""SELECT {INTERVALO}, avg(viento_vel) AS medio, max(viento_racha) AS racha,
                              degrees(atan2(sum(greatest(viento_vel, 0.1) * sin(radians(viento_dir))),
                                            sum(greatest(viento_vel, 0.1) * cos(radians(viento_dir))))) AS dir
                       FROM mediciones WHERE estacion_id = :p AND timestamp >= :desde GROUP BY 1 ORDER BY 1"""
    else:
        consulta = """SELECT extract(epoch FROM timestamp) AS b, viento_vel AS medio, viento_racha AS racha, viento_dir AS dir
                      FROM mediciones WHERE estacion_id = :p AND timestamp >= :desde ORDER BY timestamp"""
    with Session(engine) as session:
        filas = session.execute(text(consulta), params).all()
    return {
        "estacion": info["nombre"],
        "altura": info.get("altura"),
        "horas": horas,
        "t": [int(f.b) for f in filas],
        "medio": [None if f.medio is None else round(float(f.medio), 1) for f in filas],
        "racha": [f.racha for f in filas],
        "dir": [None if f.dir is None else round(f.dir) % 360 if paso else f.dir for f in filas],
    }

@app.get("/api/temp/{estacion}")
def temperatura(estacion: str, horas: float = 4, paso: int = 0):
    """Serie de temperatura y punto de rocío de una estación, en columnas. Sin `paso`, cada medición (hasta 48 h);
    con `paso` (segundos, múltiplo de 300), el promedio de cada intervalo, con `t` en su mitad (hasta 31 días)"""
    passkey, info = buscar_estacion(estacion)
    horas, paso, desde = periodo(horas, paso)
    params = {"p": passkey, "desde": desde}
    if paso:
        params["paso"] = paso
        consulta = f"""SELECT {INTERVALO}, avg(temp_c) AS temp, avg(humedad) AS hum,
                              min(temp_c) AS tmin, max(temp_c) AS tmax
                       FROM mediciones WHERE estacion_id = :p AND timestamp >= :desde GROUP BY 1 ORDER BY 1"""
    else:
        consulta = """SELECT extract(epoch FROM timestamp) AS b, temp_c AS temp, humedad AS hum
                      FROM mediciones WHERE estacion_id = :p AND timestamp >= :desde ORDER BY timestamp"""
    with Session(engine) as session:
        filas = session.execute(text(consulta), params).all()
    temp = [None if f.temp is None else round(float(f.temp), 1) for f in filas]
    # con `paso`, también la mínima y la máxima de cada intervalo
    extremos = {"tmin": [f.tmin for f in filas], "tmax": [f.tmax for f in filas]} if paso else {}
    return {
        "estacion": info["nombre"],
        "altura": info.get("altura"),
        "horas": horas,
        "t": [int(f.b) for f in filas],
        "temp": temp,
        "rocio": [punto_rocio(t, None if f.hum is None else float(f.hum)) for t, f in zip(temp, filas)],
        **extremos,
    }

def a_nivel_del_mar(altura):
    """hPa que hay que sumar a la presión absoluta para llevarla al nivel del mar: la diferencia
    entre 1013.25 y la presión de la atmósfera estándar (ISA) a esa altura. Una constante por estación."""
    return 1013.25 - 1013.25 * (1 - 2.25577e-5 * altura) ** 5.25588

# Los barómetros no están calibrados entre sí. Corrección en hPa (por nombre sin tildes) que lleva la presión
# a nivel del mar de cada estación a la de Belgrano: diferencia de los promedios de la última hora, medida el
# 2026-12-19 a las 9 h. Belgrano es la referencia; Lynch ya coincidía y no se corrige.
CORRECCION_PRESION = {"varadero": 8.6, "ckite": 0.9, "frey": -3.0, "otto": 4.4, "fortin": -5.0, "moreno": 1.0,
                      "melipal": 2.9}   # Melipal: promedio de 11 h, medido el 2026-12-25

@app.get("/api/presion/{estacion}")
def presion(estacion: str, horas: float = 4, paso: int = 0):
    """Serie de presión absoluta y a nivel del mar (absoluta + constante según la altura + calibración), en columnas.
    Con `paso`, el promedio de cada intervalo (ver periodo())"""
    passkey, info = buscar_estacion(estacion)
    horas, paso, desde = periodo(horas, paso)
    params = {"p": passkey, "desde": desde}
    if paso:
        params["paso"] = paso
        consulta = f"""SELECT {INTERVALO}, avg(presion_abs) AS pabs
                       FROM mediciones WHERE estacion_id = :p AND timestamp >= :desde GROUP BY 1 ORDER BY 1"""
    else:
        consulta = """SELECT extract(epoch FROM timestamp) AS b, presion_abs AS pabs
                      FROM mediciones WHERE estacion_id = :p AND timestamp >= :desde ORDER BY timestamp"""
    with Session(engine) as session:
        filas = session.execute(text(consulta), params).all()
    absoluta = [None if f.pabs is None else round(float(f.pabs), 1) for f in filas]
    altura = info.get("altura")
    correccion = CORRECCION_PRESION.get(normalizar(info["nombre"]), 0.0)
    suma = round(a_nivel_del_mar(altura) + correccion, 1) if altura is not None else None
    return {
        "estacion": info["nombre"],
        "altura": altura,
        "horas": horas,
        "suma": suma,                # altura + calibración
        "correccion": correccion,    # solo la calibración contra Belgrano
        "t": [int(f.b) for f in filas],
        "abs": absoluta,
        "mar": [round(p + suma, 1) if p is not None and suma is not None else None for p in absoluta],
    }

@app.get("/api/lluvia/{estacion}")
def lluvia(estacion: str, horas: float = 8, paso: int = 300):
    """Tasa de lluvia (mm/h) de una estación, el MÁXIMO de cada intervalo de `paso` segundos (como la ráfaga), en columnas.
    `t` es el comienzo de cada intervalo. Lee de la tabla de resumen `lluvia_5min` (máximo cada 5 min, la mantiene un
    disparador de la base; ver lluvia_5min.sql), no de `mediciones`. Hasta 31 días. `total`: mm acumulados en el período."""
    passkey, info = buscar_estacion(estacion)
    horas = min(max(horas, 0.25), 24 * 31)
    paso = max(300, paso - paso % 300)
    desde = int(time.time() - horas * 3600) // 300 * 300
    with Session(engine) as session:
        filas = session.execute(
            text("""SELECT b / :paso * :paso AS b, max(tasa) AS tasa FROM lluvia_5min
                    WHERE estacion_id = :p AND b >= :desde GROUP BY 1 ORDER BY 1"""),
            {"p": passkey, "desde": desde, "paso": paso},
        ).all()
        # lluvia acumulada: se suma lo que sube el acumulado del día (lluvia_dia) de un intervalo al siguiente. Si baja,
        # se puso en cero y cuenta todo lo nuevo. No se agrupa por día porque no todas las estaciones lo ponen en cero a
        # la medianoche (Varadero a las 12:30, Otto a las 8:30, Piltri a cualquier hora)
        total = session.execute(
            text("""SELECT coalesce(sum(CASE WHEN previo IS NULL THEN dia1 - dia0
                                             WHEN dia1 >= previo THEN dia1 - previo
                                             ELSE dia1 END), 0) FROM (
                        SELECT dia0, dia1, lag(dia1) OVER (ORDER BY b) AS previo FROM lluvia_5min
                        WHERE estacion_id = :p AND b >= :desde AND dia1 IS NOT NULL) x"""),
            {"p": passkey, "desde": desde},
        ).scalar()
    return {
        "estacion": info["nombre"],
        "altura": info.get("altura"),
        "horas": horas,
        "paso": paso,
        "total": round(float(total), 1),   # mm de lluvia en todo el período
        "t": [int(f.b) for f in filas],
        "tasa": [round(float(f.tasa), 2) for f in filas],
    }

@app.get("/api/sol/{estacion}")
def sol(estacion: str, horas: float = 8, paso: int = 300, hasta: int | None = None, crudo: bool = False):
    """Radiación solar (W/m²) de una estación: mínimo y máximo de cada intervalo de `paso` segundos, en columnas
    (`t` es el comienzo de cada intervalo), y `total`, la energía recibida en todo el período en kWh/m² (el promedio
    de cada 5 min por su duración; los tramos sin datos no suman). Lee de la tabla de resumen `sol_5min`
    (ver sol_5min.sql). Hasta 31 días. `hasta` (segundos unix, opcional) corta el período ahí, para ver un día pasado.
    Con `crudo`, además cada medición (hasta 48 h hacia atrás), de `mediciones`: `crudo` = {`t`, `rad`, `uv`}"""
    passkey, info = buscar_estacion(estacion)
    horas = min(max(horas, 0.25), 24 * 31)
    paso = max(300, paso - paso % 300)
    desde = int(time.time() - horas * 3600) // 300 * 300
    fin = hasta if hasta else 2**62
    with Session(engine) as session:
        filas = session.execute(
            text("""SELECT b / :paso * :paso AS b, min(minimo) AS minimo, max(maximo) AS maximo, max(uv) AS uv, min(uv_min) AS uv_min,
                           avg(suma / n) AS media, sum(suma / n) * 300 / 3600000.0 AS energia FROM sol_5min
                    WHERE estacion_id = :p AND b >= :desde AND b < :fin GROUP BY 1 ORDER BY 1"""),
            {"p": passkey, "desde": desde, "paso": paso, "fin": fin},
        ).all()
        # energía: promedio de cada intervalo de 5 min (W/m²) × 300 s = Ws/m²; /3.6e6 = kWh/m²
        total = session.execute(
            text("SELECT coalesce(sum(suma / n), 0) * 300 / 3600000.0 FROM sol_5min WHERE estacion_id = :p AND b >= :desde AND b < :fin"),
            {"p": passkey, "desde": desde, "fin": fin},
        ).scalar()
        extra = {}
        if crudo:
            ahora = int(time.time())
            # mismos límites que sol_5min: fuera de 0–3000 W/m² o de 0–20 de UV son mensajes rotos
            med = session.execute(
                text("""SELECT extract(epoch FROM timestamp) AS b, radiacion_solar AS rad,
                               CASE WHEN uv BETWEEN 0 AND 20 THEN uv END AS uv FROM mediciones
                        WHERE estacion_id = :p AND timestamp >= to_timestamp(:desde) AND timestamp < to_timestamp(:fin)
                          AND radiacion_solar BETWEEN 0 AND 3000 ORDER BY timestamp"""),
                {"p": passkey, "desde": max(desde, ahora - HORAS_MAX * 3600), "fin": min(fin, ahora + 3600)},
            ).all()
            extra["crudo"] = {"t": [int(f.b) for f in med], "rad": [round(float(f.rad), 1) for f in med],
                              "uv": [None if f.uv is None else round(float(f.uv), 1) for f in med]}
    return {
        "estacion": info["nombre"],
        "altura": info.get("altura"),
        "horas": horas,
        "paso": paso,
        "total": round(float(total), 3),
        "t": [int(f.b) for f in filas],
        "min": [round(float(f.minimo), 1) for f in filas],
        "max": [round(float(f.maximo), 1) for f in filas],
        "media": [None if f.media is None else round(float(f.media), 1) for f in filas],   # promedio de los 5 min con datos
        "uv": [None if f.uv is None else round(float(f.uv), 1) for f in filas],   # índice UV máximo de cada intervalo
        "uv_min": [None if f.uv_min is None else round(float(f.uv_min), 1) for f in filas],
        "energia": [round(float(f.energia or 0), 4) for f in filas],   # kWh/m² de cada intervalo
        **extra,
    }
