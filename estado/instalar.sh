#!/bin/bash
# Publica /estado/ con clave y hace que nginx anote cuánto tarda cada respuesta. Correr: sudo bash ~/barimet/estado/instalar.sh
# Se puede repetir. Para cambiar la clave: sudo bash ~/barimet/estado/instalar.sh clave
set -e
AQUI=$(cd "$(dirname "$0")" && pwd)
CONF=${CONF:-/etc/nginx/sites-available/barimet}
CLAVE=/etc/nginx/estado.clave
WEB=/var/www/barimet/estado

if [ -z "$PROBAR" ] && { [ ! -e "$CLAVE" ] || [ "$1" = clave ]; }; then
  echo "Clave para entrar a barimet.com.ar/estado/ (usuario: tomi)"
  htpasswd -c "$CLAVE" tomi
  chown root:www-data "$CLAVE"; chmod 640 "$CLAVE"
fi

if ! grep -q 'location = /estado' "$CONF"; then
  COPIA="$CONF.antes_estado"
  [ -e "$COPIA" ] && COPIA="$CONF.antes_https"
  cp "$CONF" "$COPIA"
  python3 - "$CONF" <<'P'
import sys
p = sys.argv[1]; s = open(p).read()
def r(a, b):
    global s
    assert s.count(a) == 1, f'no encontré en {p}: {a}'
    s = s.replace(a, b)
if 'location /estado/' not in s:
  r('''\'$status $body_bytes_sent "$http_referer" "$http_user_agent"';
''', '''\'$status $body_bytes_sent "$http_referer" "$http_user_agent" $request_time';
# "combined" más lo que tardó la respuesta, en segundos (lo lee estado/estado.py)
log_format con_tiempo '$remote_addr - $remote_user [$time_local] "$request" '
                      '$status $body_bytes_sent "$http_referer" "$http_user_agent" $request_time';
''')
  r('''    server_name barimet.com.ar;
''', '''    server_name barimet.com.ar;
    access_log /var/log/nginx/access.log con_tiempo;

    # estado del servidor, con clave
    location /estado/ {
        root /var/www/barimet;
        index index.html;
        auth_basic "BariMet";
        auth_basic_user_file /etc/nginx/estado.clave;
        add_header Cache-Control "no-store";
    }
''')
# la clave, solo por https: Cloudflare también atiende por http y avisa cuál fue en X-Forwarded-Proto
r('''    location /estado/ {
''', '''    location = /estado { return 301 https://barimet.com.ar/estado/; }
    location /estado/ {
        if ($http_x_forwarded_proto = http) { return 301 https://barimet.com.ar$request_uri; }
''')
open(p, 'w').write(s)
P
  [ -n "$PROBAR" ] && exit 0
  if ! nginx -t; then cp "$COPIA" "$CONF"; echo "nginx quedó como estaba"; exit 1; fi
fi
systemctl reload nginx
sleep 1

# la página se copia recién cuando nginx ya pide la clave
cod=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: barimet.com.ar' http://127.0.0.1/estado/)
[ "$cod" = 401 ] || { echo "nginx no pide la clave (respondió $cod): no publico la página"; exit 1; }
install -d -o tomi -g tomi "$WEB"
install -o tomi -g tomi -m 644 "$AQUI/index.html" "$WEB/"
sudo -u tomi /home/tomi/.venv/barimet/bin/python "$AQUI/estado.py"
echo "Listo: https://barimet.com.ar/estado/"
