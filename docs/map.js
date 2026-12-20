// Map view. Loaded only when the map is opened; Leaflet comes from a CDN.
// Layers: apartments (pins and circles), the searched area, tram tracks, aerial photos.
const CDN = 'https://cdnjs.cloudflare.com/ajax/libs/';
const KRAKOW = [50.0614, 19.9383];
const ORTO = 'https://mapy.geoportal.gov.pl/wss/service/PZGIK/ORTO/WMS/StandardResolution';

const css = href => new Promise(done => { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = href; l.onload = l.onerror = done; document.head.appendChild(l); });
const js = src => new Promise((done, fail) => { const s = document.createElement('script'); s.src = src; s.onload = done; s.onerror = () => fail(new Error('Nie udało się wczytać mapy. Sprawdź połączenie i odśwież stronę.')); document.head.appendChild(s); });

const STYLE = `
.mapbox{height:max(420px,calc(100dvh - 170px));border:1px solid var(--line);border-radius:14px;overflow:hidden;background:#E5E7EB;position:relative;z-index:0}
.mapbox .leaflet-container{height:100%;font:inherit}
.pinwrap{overflow:visible}
.pin{position:absolute;left:0;top:0;transform:translate(-50%,calc(-100% - 7px));white-space:nowrap;background:#fff;color:var(--ink);border:2px solid var(--ink);border-radius:8px;padding:3px 7px;font-size:12.5px;font-weight:600;line-height:1.25;box-shadow:0 2px 6px rgba(0,0,0,.25);cursor:pointer}
.pin:after{content:"";position:absolute;left:50%;bottom:-7px;margin-left:-6px;border:6px solid transparent;border-bottom:0;border-top-color:var(--ink)}
.pin.priv{border-left:6px solid #E8853A}
.pin.new{background:var(--blue);border-color:var(--blue);color:#fff}.pin.new:after{border-top-color:var(--blue)}
.pin.fav{background:#FFF1E6;border-color:#C2570C;color:#8A3B06}.pin.fav:after{border-top-color:#C2570C}
.pin.hid{background:#EEF0F3;border-color:#6B7280;color:#4B5563}.pin.hid:after{border-top-color:#6B7280}
.pin.approx{transform:translate(-50%,-50%);border-style:dashed;border-width:2.5px;border-radius:14px}.pin.approx:after{display:none}
.pin.sel{outline:3px solid #111;outline-offset:2px;z-index:5}
.mcl{background:var(--ink);color:#fff;border-radius:50%;width:38px;height:38px;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:14px;border:3px solid #fff;box-shadow:0 2px 6px rgba(0,0,0,.3)}
.mini{width:230px;cursor:pointer;font-size:13px;display:flex;flex-direction:column;gap:4px}
.mini img{width:100%;aspect-ratio:16/10;object-fit:cover;border-radius:8px;background:#E5E7EB;display:block}
.mini .price{font-size:18px}
.mini.gone img{filter:grayscale(1);opacity:.8}
.mini .gonebar{background:#EEF0F3;color:#4B5563;text-align:center;font-size:12.5px;padding:4px 6px;border-radius:6px}
.mini .sub{color:var(--muted);font-size:12px}
.mini .go{font-weight:600;color:var(--blue)}
.minitip{padding:8px;border-radius:12px}
.leaflet-popup-content{margin:10px}
.maplegend{background:rgba(255,255,255,.92);padding:6px 9px;border-radius:8px;font-size:11.5px;line-height:1.5;box-shadow:0 1px 4px rgba(0,0,0,.25)}
.maplegend i{display:inline-block;vertical-align:middle;margin-right:5px}
.nomap{margin-top:16px}
.nomap h3{margin:0 0 4px;font-size:15px}
.nomap p{margin:0 0 10px;color:var(--muted);font-size:13px}
.nomap .row .chip{font-weight:500}
`;

let ready = null, map = null, host = null, group = null, circles = null, ctx = null, pending = [];
let control = null, fitted = false;
const view = loadView();

function loadView() { try { return JSON.parse(localStorage.getItem('mapview') || '{}'); } catch { return {}; } }
function saveView() {
  if (!map) return;
  const c = map.getCenter();
  Object.assign(view, { c: [c.lat, c.lng], z: map.getZoom() });
  try { localStorage.setItem('mapview', JSON.stringify(view)); } catch {}
}

export async function show(slot, list, context) {
  ctx = context; pending = list;
  if (!host) {
    host = document.createElement('div');
    host.innerHTML = '<div class="mapbox"><p class="empty">Ładowanie mapy…</p></div><div class="nomap"></div>';
  }
  slot.appendChild(host);
  slot.style.minHeight = '';
  try { await (ready ||= boot()); } catch (e) { ready = null; host.querySelector('.mapbox').innerHTML = `<p class="empty">${ctx.esc(e.message)}</p>`; return; }
  if (!host.isConnected) return;
  draw(pending);
  map.invalidateSize();
}

let libs = null;
const loadLibs = () => libs ||= (async () => {
  const st = document.createElement('style'); st.textContent = STYLE; document.head.appendChild(st);
  await Promise.all([css(CDN + 'leaflet/1.9.4/leaflet.min.css'), css(CDN + 'leaflet.markercluster/1.5.3/MarkerCluster.min.css')]);
  await js(CDN + 'leaflet/1.9.4/leaflet.min.js');
  await js(CDN + 'leaflet.markercluster/1.5.3/leaflet.markercluster.min.js');
})();
let layerRows = null;
const loadLayers = () => layerRows ||= ctx.sb.from('map_layers').select('key,geojson').then(({ data }) => data || []);

async function boot() {
  await loadLibs();
  const L = window.L, box = host.querySelector('.mapbox');
  box.innerHTML = '';
  map = L.map(box, { zoomControl: true, maxZoom: 19, minZoom: 10 }).setView(view.c || KRAKOW, view.z || 12);
  fitted = !!view.c;
  panes(map);
  const { osm, orto } = bases();
  (view.base === 'orto' ? orto : osm).addTo(map);
  control = L.control.layers({ 'Mapa': osm, 'Zdjęcia lotnicze': orto }, {}, { collapsed: ctx.narrow() }).addTo(map);
  circles = L.layerGroup().addTo(map);
  group = L.markerClusterGroup({
    showCoverageOnHover: false, spiderfyOnMaxZoom: true, maxClusterRadius: z => z >= 15 ? 10 : z >= 13 ? 34 : 48,
    iconCreateFunction: c => L.divIcon({ className: 'pinwrap', iconSize: [0, 0], html: `<div class="mcl" style="transform:translate(-50%,-50%)">${c.getChildCount()}</div>` }),
  }).addTo(map);
  legendTo(map);
  map.on('moveend', saveView);
  map.on('baselayerchange', e => { view.base = e.layer === orto ? 'orto' : 'osm'; saveView(); });
  map.on('overlayadd overlayremove', e => { (view.off ||= {})[e.name] = e.type === 'overlayremove'; saveView(); });
  loadLayers().then(rows => {
    for (const r of rows) {
      const layer = buildLayer(map, r.key, r.geojson);
      if (layer) overlay(r.key === 'area' ? 'Mój obszar' : 'Tramwaje', layer);
    }
  });
}

function overlay(name, layer) {
  control.addOverlay(layer, name);
  if (!(view.off || {})[name]) layer.addTo(map);
}

// shared by the big map and the minimap in the detail panel
function panes(m) {
  for (const [name, z] of [['area', 410], ['approx', 420], ['trams', 430]]) { m.createPane(name).style.zIndex = z; m.getPane(name).style.pointerEvents = 'none'; }
  m.createPane('stops').style.zIndex = 450; // above the tram lines, still clickable for the stop name
}
function bases() {
  const L = window.L;
  return {
    osm: L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>' }),
    orto: L.tileLayer.wms(ORTO, { layers: 'Raster', format: 'image/jpeg', version: '1.1.1', maxZoom: 19, attribution: 'Ortofotomapa: <a href="https://www.geoportal.gov.pl">GUGiK</a>' }),
  };
}
function legendTo(m) {
  const L = window.L, legend = L.control({ position: 'bottomleft' });
  legend.onAdd = () => {
    const d = L.DomUtil.create('div', 'maplegend');
    d.innerHTML = '<div><i style="width:14px;height:9px;border:1.5px solid #16181D;border-radius:3px;background:#fff"></i>lokalizacja z ulicą</div>'
      + '<div><i style="width:12px;height:12px;border:2px dashed #16181D;border-radius:4px"></i>lokalizacja przybliżona (okrąg po wskazaniu)</div>'
      + '<div><i style="width:14px;height:0;border-top:3px solid #D4111E"></i>tramwaj</div>'
      + '<div><i style="width:10px;height:10px;border:2px solid #16181D;border-radius:50%;background:#FACC15"></i>przystanek (po przybliżeniu)</div>'
      + '<div><i style="width:14px;height:0;border-top:3px solid #1D4ED8"></i>mój obszar</div>';
    return d;
  };
  legend.addTo(m);
}
// area outline or tram layer (tracks + stops; stops only when zoomed in, otherwise they cover the tracks)
function buildLayer(m, key, gj) {
  const L = window.L;
  if (key === 'area') return L.geoJSON(gj, { pane: 'area', interactive: false,
    style: () => ({ color: '#1D4ED8', weight: 3, fillColor: '#1D4ED8', fillOpacity: .05 }) });
  if (key !== 'trams') return null;
  const kind = k => ({ filter: f => f.properties.kind === k, pane: 'trams', interactive: false });
  const casing = L.geoJSON(gj, { ...kind('track'), style: { color: '#fff', weight: 6, opacity: .9 } });
  const track = L.geoJSON(gj, { ...kind('track'), style: { color: '#D4111E', weight: 3.5 } });
  const built = L.geoJSON(gj, { ...kind('construction'), style: { color: '#D4111E', weight: 3.5, dashArray: '3 8' } });
  const st = L.geoJSON(gj, { filter: f => f.properties.kind === 'stop',
    pointToLayer: (f, ll) => L.circleMarker(ll, { pane: 'stops', radius: 5.5, color: '#16181D', weight: 2, fillColor: '#FACC15', fillOpacity: 1 }).bindTooltip(f.properties.name, { direction: 'top' }) });
  const grp = L.layerGroup([casing, track, built]);
  const sync = () => {
    const want = m.getZoom() >= 14;
    if (want && !grp.hasLayer(st)) grp.addLayer(st);
    if (!want && grp.hasLayer(st)) grp.removeLayer(st);
  };
  m.on('zoomend', sync); sync();
  return grp;
}

const label = a => Math.round(a.price / 1000) + ' tys. · ' + Math.round(a.area) + ' m²';

function mini(a) {
  const { esc, zl } = ctx, img = (a.images || [])[0];
  const gone = a.reject_reason === 'nieaktualne'; // every listing of the apartment has ended
  return `<div class="mini${gone ? ' gone' : ''}" data-mini="${esc(a.cluster_id)}">
    ${gone ? '<div class="gonebar">Ogłoszenie nieaktualne</div>' : ''}${img ? `<img referrerpolicy="no-referrer" src="${esc(img)}" alt="">` : ''}
    <div class="price">${zl(a.price)}</div>
    <div class="sub">${zl(a.price / a.area)}/m² · ${a.priv ? 'oferta prywatna' : 'agencja'}${a.mem.length > 1 ? ' · ' + a.mem.length + ' ogłoszenia' : ''}</div>
    <div>${[String(a.area).replace('.', ',') + ' m²', ctx.rooms(a.rooms), ctx.floorTxt(a.floor, a.total_floors)].filter(Boolean).join(' · ')}</div>
    <div><b>${esc(a.location_label || 'Dzielnica nieznana')}</b>, ${esc(ctx.streetOf(a))}</div>
    <div class="sub">${a.build_year ? 'Rok ' + a.build_year : 'Rok nieznany'}${a.geo_precision === 'approx' ? ' · lokalizacja przybliżona (ok. ' + (a.geo_radius || 500) + ' m)' : ''}</div>
    ${ctx.narrow() ? '<div class="go">Szczegóły ›</div>' : ''}
  </div>`;
}

// the circle of a rough location is drawn only for the apartment being pointed at or opened
function ring(a) {
  const L = window.L;
  circles.clearLayers();
  if (!a || a.geo_precision !== 'approx') return;
  for (const st of [{ color: '#fff', weight: 5, opacity: .85, fill: false }, { color: '#16181D', weight: 2, dashArray: '6 6', fillOpacity: .08 }])
    L.circle([a.lat, a.lon], { radius: a.geo_radius || 500, pane: 'approx', interactive: false, ...st }).addTo(circles);
}

function draw(list) {
  const L = window.L;
  group.clearLayers();
  const on = list.filter(a => a.lat != null && a.lon != null && (a.geo_precision === 'exact' || a.geo_precision === 'approx'));
  const off = list.filter(a => !on.includes(a));
  const markers = [], sel = on.find(a => ctx.openId() === a.cluster_id);
  ring(sel);
  for (const a of on) {
    const approx = a.geo_precision === 'approx';
    const cls = [approx ? 'approx' : '', ctx.hidden(a) || a.reject_reason === 'nieaktualne' ? 'hid' : ctx.isFlag(a, 'favorite') ? 'fav' : a.isNew ? 'new' : '',
      a.priv ? 'priv' : '', ctx.openId() === a.cluster_id ? 'sel' : ''].join(' ');
    const m = L.marker([a.lat, a.lon], { icon: L.divIcon({ className: 'pinwrap', iconSize: [0, 0], html: `<div class="pin ${cls}">${label(a)}</div>` }), keyboard: false });
    if (ctx.narrow()) {
      m.bindPopup(() => mini(a), { maxWidth: 260, autoPanPadding: [20, 20] });
      m.on('popupclose', () => ring(sel));
      m.on('popupopen', e => { ring(a); const el = e.popup.getElement().querySelector('.mini'); if (el) el.onclick = () => ctx.open(a.cluster_id); });
    } else {
      m.bindTooltip(() => mini(a), { direction: 'top', offset: [0, approx ? -14 : -34], opacity: 1, className: 'minitip' });
      m.on('mouseover', () => ring(a)); m.on('mouseout', () => ring(sel));
      m.on('click', () => ctx.open(a.cluster_id));
    }
    markers.push(m);
  }
  group.addLayers(markers);
  if (!fitted && markers.length) { map.fitBounds(L.latLngBounds(on.map(a => [a.lat, a.lon])).pad(.05)); fitted = true; }
  host.querySelector('.nomap').innerHTML = !off.length ? '' : `
    <h3>Bez lokalizacji na mapie (${off.length})</h3>
    <p>Portal podał tylko dzielnicę albo samo miasto, więc tych mieszkań nie da się uczciwie zaznaczyć.</p>
    <div class="row">${off.map(a => `<button class="chip" data-open="${ctx.esc(a.cluster_id)}">${label(a)} · ${ctx.esc(a.location_label || 'dzielnica nieznana')}</button>`).join('')}</div>`;
}

// Small map in the detail panel: the same base map and layers as the big map
// (tram tracks and stops, my area, aerial photos), with only this one apartment.
let miniMap = null;
export async function minimap(el, a, context) {
  ctx = context;
  await loadLibs();
  if (!el.isConnected) return;
  const L = window.L, approx = a.geo_precision === 'approx', at = [a.lat, a.lon];
  try { if (miniMap) miniMap.remove(); } catch {}
  miniMap = L.map(el, { scrollWheelZoom: false, maxZoom: 19, minZoom: 10 }).setView(at, approx ? 14 : 16);
  const m = miniMap;
  panes(m);
  const { osm, orto } = bases();
  (view.base === 'orto' ? orto : osm).addTo(m);
  const ctl = L.control.layers({ 'Mapa': osm, 'Zdjęcia lotnicze': orto }, {}, { collapsed: true }).addTo(m);
  if (approx) L.circle(at, { radius: a.geo_radius || 500, pane: 'approx', interactive: false, color: '#16181D', weight: 2, dashArray: '6 6', fillOpacity: .08 }).addTo(m);
  else L.marker(at, { interactive: false, keyboard: false, zIndexOffset: 1000, icon: L.divIcon({ className: 'pinwrap', iconSize: [0, 0], html: `<div class="pin">${label(a)}</div>` }) }).addTo(m);
  const rows = await loadLayers();
  if (miniMap !== m || !el.isConnected) return;
  for (const r of rows) {
    const layer = buildLayer(m, r.key, r.geojson); if (!layer) continue;
    const name = r.key === 'area' ? 'Mój obszar' : 'Tramwaje';
    ctl.addOverlay(layer, name);
    if (!(view.off || {})[name]) layer.addTo(m);
  }
  // frame the apartment together with its nearest tram stop, if it is within walking distance
  const tr = rows.find(r => r.key === 'trams');
  if (!approx && tr) {
    let best = null, bd = Infinity;
    for (const f of tr.geojson.features || []) {
      if (f.properties.kind !== 'stop' || f.geometry?.type !== 'Point') continue;
      const [lon, lat] = f.geometry.coordinates, d = m.distance(at, [lat, lon]);
      if (d < bd) { bd = d; best = [lat, lon]; }
    }
    if (best && bd > 150 && bd <= 1500) m.fitBounds(L.latLngBounds([at, best]), { padding: [40, 40], maxZoom: 16 });
  }
}
