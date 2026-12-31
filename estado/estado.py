"""Junta el uso del sitio y el estado del servidor para la página /estado/.

Lo corre cron cada 5 minutos. Guarda totales por hora en la tabla estado_hora y escribe
/var/www/barimet/estado/datos.json, que es lo que lee la página. Con --todo lee todos los logs que
quedan de nginx y 30 días de mediciones (para cargar la historia; se puede repetir sin problema).
"""
import gzip, json, os, re, shutil, subprocess, sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from estaciones import ESTACIONES

load_dotenv(RAIZ / '.env')
SALIDA = Path(os.getenv('ESTADO_SALIDA', '/var/www/barimet/estado/datos.json'))
LOGS = Path('/var/log/nginx')
SERVICIOS = ['nginx', 'barimet', 'barimet-mqtt', 'postgresql', 'cloudflared']
HORAS = 30 * 24
HORA = timedelta(hours=1)
PAGINAS = {'', 'viento', 'ahora', 'temp', 'presion', 'rosas', 'rosas2', 'sondeo', 'mapa', 'lluvia', 'sol'}
# formato combined; al final, si está, lo que tardó la respuesta en segundos ($request_time)
LINEA = re.compile(r'\[([^\]]+)\] "(\S+) (\S+)[^"]*" (\d{3}) \S+ "[^"]*" "([^"]*)"(?: ([\d.]+))?$')
BOT = re.compile(r'bot|crawl|spider|slurp|preview|curl|python|wget|go-http|scan|headless', re.I)


def tipo(ruta, codigo, agente):
    ruta = ruta.split('?')[0]
    if ruta.startswith('/data/'):
        return 'estacion'
    if BOT.search(agente) or codigo in (400, 403, 404, 405):
        return 'otro'
    if ruta.startswith('/api/'):
        return 'api'
    if ruta.strip('/').removesuffix('index.html').strip('/') in PAGINAS and codigo in (200, 304):
        return 'pagina'
    return None         # imágenes, scripts, redirecciones


def percentil(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(p * len(v)))]


def leer_logs(todo):
    """{(hora, serie): valor} de los logs de hoy y de ayer, o de todos"""
    archivos = [LOGS / 'access.log.1', LOGS / 'access.log']
    if todo:
        archivos = sorted(LOGS.glob('access.log.*.gz'), key=lambda a: -int(a.name.split('.')[2])) + archivos
    cuenta, tiempos, horas = defaultdict(int), defaultdict(list), {}
    for a in archivos:
        if not a.exists():
            continue
        with (gzip.open if a.suffix == '.gz' else open)(a, 'rt', errors='replace') as f:
            for linea in f:
                m = LINEA.search(linea)
                if not m:
                    continue
                fecha, _, ruta, codigo, agente, seg = m.groups()
                clave = fecha[:14] + fecha[20:]         # día y hora, con la zona
                h = horas.get(clave)
                if h is None:
                    h = horas[clave] = datetime.strptime(fecha, '%d/%b/%Y:%H:%M:%S %z').replace(minute=0, second=0)
                t = tipo(ruta, int(codigo), agente)
                if not t:
                    continue
                cuenta[h, t] += 1
                if t == 'api':
                    cuenta[h, 'api_5xx'] += codigo[0] == '5'
                    if seg:
                        tiempos[h].append(float(seg) * 1000)
    if not horas:
        return {}
    # la primera hora puede estar incompleta: el comienzo quedó en un archivo que no se leyó
    primera = min(horas.values())
    res = {(h, s): n for (h, s), n in cuenta.items() if h > primera}
    for h, v in tiempos.items():
        if h > primera:
            res[h, 'api_p50'], res[h, 'api_p95'] = percentil(v, .5), percentil(v, .95)
    # una hora con log y sin pedidos es 0, no un hueco
    for h in horas.values():
        if h > primera:
            for s in ('pagina', 'api', 'otro'):
                res.setdefault((h, s), 0)
    return res


def servidor():
    mem = {l.split(':')[0]: int(l.split()[1]) for l in open('/proc/meminfo')}
    disco = shutil.disk_usage('/')
    return {
        'carga': 100 * os.getloadavg()[1] / os.cpu_count(),         # % de los núcleos, promedio de 5 min
        'mem': 100 * (1 - mem['MemAvailable'] / mem['MemTotal']),
        'disco': 100 * disco.used / (disco.used + disco.free),
        'disco_libre_gb': disco.free / 1e9,
        'arranque': datetime.now().timestamp() - float(open('/proc/uptime').read().split()[0]),
    }


def main():
    todo = '--todo' in sys.argv
    ahora = datetime.now(timezone.utc)
    hora = ahora.replace(minute=0, second=0, microsecond=0)
    srv = servidor()
    nombres = {k: e['nombre'] for k, e in ESTACIONES.items()}
    motor = create_engine(os.environ['DATABASE_URL'])
    with motor.begin() as con:
        con.execute(text('create table if not exists estado_hora (hora timestamptz, serie text, v real not null, '
                         'n int not null default 1, primary key (hora, serie))'))
        filas = [{'h': h, 's': s, 'v': v} for (h, s), v in leer_logs(todo).items()]
        # mensajes por hora de cada estación; las últimas 3 h de nuevo, por los que llegan tarde
        desde = hora - (HORAS * HORA if todo else 3 * HORA)
        for est, h, n in con.execute(text(
                "select estacion_id, date_trunc('hour', timestamp), count(*) from mediciones "
                "where estacion_id = any(:ids) and timestamp >= :d and timestamp <= :a group by 1, 2"),
                {'ids': list(nombres), 'd': desde, 'a': ahora}):
            filas.append({'h': h, 's': 'msg:' + nombres[est], 'v': n})
        if filas:
            con.execute(text('insert into estado_hora (hora, serie, v) values (:h, :s, :v) '
                             'on conflict (hora, serie) do update set v = excluded.v'), filas)
        # carga y memoria: promedio de las muestras de la hora
        con.execute(text('insert into estado_hora as e (hora, serie, v) values (:h, :s, :v) on conflict (hora, serie) '
                         'do update set v = (e.v * e.n + excluded.v) / (e.n + 1), n = e.n + 1'),
                    [{'h': hora, 's': s, 'v': srv[s]} for s in ('carga', 'mem')])
        t0 = hora - (HORAS - 1) * HORA
        series = defaultdict(lambda: [None] * HORAS)
        for h, s, v in con.execute(text('select hora, serie, v from estado_hora where hora >= :d'), {'d': t0}):
            i = round((h - t0) / HORA)
            if 0 <= i < HORAS:
                series[s][i] = round(v, 1)
        base = con.execute(text('select pg_database_size(current_database())')).scalar()

    activos = {s: subprocess.run(['systemctl', 'is-active', '--quiet', s]).returncode == 0 for s in SERVICIOS}
    ests = sorted(ESTACIONES.values(), key=lambda e: (-(e.get('altura') or -1), e['nombre'].lower()))
    datos = {
        'generado': ahora.timestamp(), 't0': t0.timestamp(), 'servicios': activos,
        'ahora': {**{k: round(v, 1) for k, v in srv.items()}, 'base_gb': round(base / 1e9, 2)},
        **{s: series[s] for s in ('pagina', 'api', 'otro', 'api_5xx', 'api_p50', 'api_p95', 'carga', 'mem')},
        'estaciones': [{'nombre': e['nombre'], 'n': series['msg:' + e['nombre']]} for e in ests],
    }
    if SALIDA.parent.is_dir():          # no existe hasta correr instalar.sh, que le pone la clave
        tmp = SALIDA.with_suffix('.tmp')
        tmp.write_text(json.dumps(datos, ensure_ascii=False))
        tmp.replace(SALIDA)


if __name__ == '__main__':
    main()
