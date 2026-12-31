// Lo que comparten /viento/, /temp/, /presion/, /lluvia/ y /sol/: el color de cada estación y la segunda figura.
// Va en el <head>, antes del script de cada página. Al cambiarlo, subir el ?v= en las cinco páginas (Cloudflare lo guarda).

// ---------- colores ----------
// cada estación tiene siempre el mismo, en todas las páginas: el de su lugar en el orden de alturas
const COLORES = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647', '#8a5a2b', '#00a5c8'];
// lista: la respuesta de /api/estaciones completa (así una página que no ofrece alguna no corre los colores). nombre -> color
function coloresPorAltura(lista) {
  const orden = lista.filter(e => e.registrada || e.altura != null)
                     .sort((a, b) => (b.altura ?? -1) - (a.altura ?? -1) || a.nombre.localeCompare(b.nombre));
  return Object.fromEntries(orden.map((e, i) => [e.nombre, COLORES[i % COLORES.length]]));
}

// ---------- segunda figura ----------
// Abajo de todo, un selector con las otras secciones que tienen el mismo período. La elegida se muestra en un iframe:
// es la misma página con ?solo=1, que deja solo el gráfico y toma de la de arriba las estaciones, los márgenes y la ventana de tiempo.
const SOLO = new URLSearchParams(location.search).has('solo') && parent !== window;
// período con que las muestra cada sección (las claves de su RANGOS)
const SECCIONES = [
  { k: 'viento',  nombre: 'viento',  rangos: ['2h', '48h', '7d'] },
  { k: 'temp',    nombre: 'temp',    rangos: ['48h', '7d', '30d'] },
  { k: 'lluvia',  nombre: 'lluvia',  rangos: ['8h', '7d', '30d'] },
  { k: 'sol',     nombre: 'sol',     rangos: ['2h', 'hoy', '7d', '30d'] },
  { k: 'presion', nombre: 'presión', rangos: ['7d', '30d'] },
];
const SECCION = location.pathname.split('/')[1];
let abajo = SOLO ? null : new URLSearchParams(location.search).get('abajo');      // sección elegida, o null

document.head.appendChild(document.createElement('style')).textContent = `
  .abajo { text-align: center; margin: 12px 0 4px; }
  .abajo:has(iframe) { margin-top: 0; }
  .card:has(.abajo iframe) .nota { display: none; }
  .abajo[hidden] { display: none; }
  .abajo iframe { display: block; width: 100%; height: 0; border: 0; margin-bottom: 12px; }
  @media (max-width: 600px) { .abajo .rangos button { padding: 5px 10px; } }
  html.solo { overflow: hidden; }
  html.solo body { padding: 0; margin: 0; max-width: none; background: #fff; }
  html.solo :is(.header, .controles, .ahora, .barra, .escala, .nota, .footer) { display: none; }
  html.solo .viz-root { max-width: none; }
  html.solo .card { border: 0; border-radius: 0; padding: 0; }
`;
if (SOLO) document.documentElement.classList.add('solo');

const seccionesAbajo = () => SECCIONES.filter(s => s.k !== SECCION && s.rangos.includes(rango.k));

// para escribirURL(): el parámetro de la figura de abajo. Si el período no la tiene, se apaga
function parametrosAbajo() {
  if (!seccionesAbajo().some(s => s.k === abajo)) abajo = null;
  return abajo ? [`abajo=${abajo}`] : [];
}

// al final de cada dibujar(): arriba, pone al día el selector y la figura de abajo; abajo, avisa cuánto mide
function figuraAbajo() {
  if (SOLO) {
    parent.altoAbajo(window, document.body.offsetHeight);
    const a = arriba();                      // si la de arriba cambió mientras esta cargaba
    if (a && !alDia(a.claves, a.rango)) ponerAbajo(a.claves, a.rango);
    return;
  }
  let caja = document.querySelector('.abajo');
  if (!caja) {
    caja = document.createElement('div');
    caja.className = 'abajo';
    caja.innerHTML = '<div class="rangos" role="group" aria-label="Agregar otra figura"></div>';
    document.querySelector('.card').appendChild(caja);
  }
  const ofrecidas = seccionesAbajo(), sel = caja.querySelector('.rangos');
  caja.hidden = !ofrecidas.length;
  sel.replaceChildren(...ofrecidas.map(s => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = s.nombre;
    b.setAttribute('role', 'checkbox');      // se apaga tocándola de nuevo
    b.setAttribute('aria-checked', s.k === abajo);
    b.addEventListener('click', () => { abajo = abajo === s.k ? null : s.k; escribirURL(); dibujar(); });
    return b;
  }));

  let marco = caja.querySelector('iframe');
  if (marco && marco.dataset.k !== abajo) { marco.remove(); marco = null; }
  if (!abajo) return;
  const claves = [...elegidas];
  if (!marco) {
    marco = document.createElement('iframe');
    marco.dataset.k = abajo;
    marco.title = ofrecidas.find(s => s.k === abajo).nombre;
    marco.src = `/${abajo}/?solo=1&rango=${rango.k}&estaciones=${claves.join(',')}`;
    caja.insertBefore(marco, sel);      // el selector queda debajo de la figura
  } else if (marco.contentWindow.ponerAbajo) marco.contentWindow.ponerAbajo(claves, rango.k);
}
function altoAbajo(ventana, alto) {
  const marco = document.querySelector('.abajo iframe');
  if (marco && marco.contentWindow === ventana) marco.style.height = alto + 'px';
}
// lo que la figura de abajo toma de la de arriba: márgenes del panel y extremos del eje de tiempo
function vistaAbajo() {
  return vista && { izq: vista.m.izq, der: vista.m.der, t0: vista.v0, t1: vista.v1, claves: [...elegidas], rango: rango.k };
}

// ---------- del lado de la figura de abajo ----------
const arriba = () => SOLO ? parent.vistaAbajo() : null;
// ventana de tiempo: en intervalos enteros de `paso` segundos (contados desde `origen`), la que cubre la de arriba
function ventanaAbajo(paso, origen = 0) {
  const a = arriba();
  return a && { t0: Math.floor((a.t0 - origen) / paso) * paso + origen, t1: Math.ceil((a.t1 - origen) / paso) * paso + origen };
}
// la de arriba cambió: mismas estaciones (las que esta sección ofrece) y mismo período
const lasDeAbajo = claves => estaciones.map(e => e.clave).filter(c => claves.includes(c));
function alDia(claves, k) {
  const nuevas = lasDeAbajo(claves);
  return !RANGOS.some(r => r.k === k) || (rango.k === k && nuevas.length === elegidas.size && nuevas.every(c => elegidas.has(c)));
}
function ponerAbajo(claves, k) {
  if (!estaciones.length) return;          // todavía cargando: figuraAbajo() la pone al día al terminar
  if (alDia(claves, k)) return dibujar();
  rango = RANGOS.find(r => r.k === k);
  elegidas = new Set(lasDeAbajo(claves));
  idx = null;
  cargar(false);
}
// recorta lo que se dibuja al panel (los intervalos de los extremos pueden pasarse un poco)
function recorte(svg, el, m, W) {
  if (!SOLO) return {};
  const c = el('clipPath', { id: 'panel' }, svg);
  el('rect', { x: m.izq, y: -1000, width: W, height: 5000 }, c);
  return { 'clip-path': 'url(#panel)' };
}
