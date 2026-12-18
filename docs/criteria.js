// Search criteria (the "i" next to the title). Loaded on the first click.
// The data are kept in the database, not in the public code: "criteria" is rebuilt by every fetch from the
// private config (limits, portals with search links, locations of the Otodom search), "criteria_notes" is written by hand.
const STYLE = `
.crit{position:fixed;inset:0;z-index:45;background:rgba(10,12,16,.45);display:flex;align-items:flex-start;justify-content:center;padding:calc(56px + env(safe-area-inset-top)) 14px 20px;overflow-y:auto}
.crit .box{background:#fff;border-radius:16px;width:min(560px,100%);box-shadow:0 12px 40px rgba(0,0,0,.25);position:relative;padding:18px 20px 16px}
.crit h2{margin:0 40px 2px 0;font-size:20px}
.crit h3{margin:16px 0 6px;font-size:13px;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.06em}
.crit ul{margin:0;padding-left:18px;display:flex;flex-direction:column;gap:4px;font-size:14px}
.crit .x{position:absolute;right:12px;top:12px;width:36px;height:36px;border-radius:50%;border:1px solid var(--line);background:#fff;cursor:pointer;font-size:18px}
.crit .pt{display:grid;grid-template-columns:auto 1fr;gap:6px 14px;font-size:14px;align-items:baseline}
.crit .pt b{font-weight:600;white-space:nowrap}
.crit .pt a{white-space:nowrap;font-size:13px}
.crit .msg{font-size:12.5px;color:var(--muted);margin:14px 0 0}
@media (max-width:520px){.crit .pt{grid-template-columns:1fr}.crit .pt b{margin-top:6px}}
`;
let ctx = null, styled = false;
// Kept in the database, not in this public file: "criteria" is rebuilt by every fetch from the private
// config (limits, portals with search links, locations of the Otodom search), "criteria_notes" is written by hand.
let critRows = null;
const slotsLocal = () => ctx.RUN_SLOTS_UTC.map(([h, m]) => { const d = new Date(); d.setUTCHours(h, m, 0, 0); return d; })
  .map(d => (d.getHours() + (d.getMinutes() ? 1 : 0)) % 24).sort((a, b) => a - b) // cron starts early, GitHub delays it to about the full hour
  .map(h => h + ':00');
export async function show(context) {
  ctx = context;
  const { sb } = ctx;
  if (!styled) { const st = document.createElement('style'); st.textContent = STYLE; document.head.appendChild(st); styled = true; }
  closeCriteria();
  const el = document.createElement('div');
  el.className = 'crit'; el.id = 'crit'; el.setAttribute('role', 'dialog'); el.setAttribute('aria-modal', 'true'); el.setAttribute('aria-label', 'Kryteria wyszukiwania');
  el.innerHTML = '<div class="box"><button class="x" data-c="x" aria-label="Zamknij">✕</button><h2>Kryteria wyszukiwania</h2><p class="msg">Ładowanie…</p></div>';
  document.body.appendChild(el);
  document.addEventListener('keydown', onKey, true);
  el.addEventListener('click', e => {
    const c = e.target.closest('[data-c]')?.dataset.c;
    if (c === 'x' || e.target === el) return closeCriteria();
    if (c === 'map') { closeCriteria(); ctx.toMap(); }
  });
  el.querySelector('.x').focus();
  if (!critRows) {
    const { data, error } = await sb.from('map_layers').select('key,geojson,updated_at').in('key', ['criteria', 'criteria_notes']);
    if (error) { el.querySelector('.msg').textContent = 'Nie udało się wczytać kryteriów. Odśwież stronę i spróbuj ponownie.'; return; }
    critRows = Object.fromEntries((data || []).map(r => [r.key, r]));
  }
  if (!el.isConnected) return;
  el.querySelector('.box').innerHTML = '<button class="x" data-c="x" aria-label="Zamknij">✕</button><h2>Kryteria wyszukiwania</h2>' + criteriaHtml(critRows);
  el.querySelector('.x').focus();
}
function closeCriteria() { document.getElementById('crit')?.remove(); document.removeEventListener('keydown', onKey, true); }
function onKey(e) { if (e.key === 'Escape') { e.stopPropagation(); closeCriteria(); } }
function criteriaHtml(rows) {
  const { esc, zl, hhmm, PORTAL } = ctx;
  const c = rows.criteria?.geojson || {}, n = rows.criteria_notes?.geojson || {};
  const li = xs => xs.filter(Boolean).map(x => `<li>${esc(x)}</li>`).join('');
  const general = [c.max_price ? 'Cena do ' + zl(c.max_price) : null, c.min_area ? 'Powierzchnia od ' + String(c.min_area).replace('.', ',') + ' m²' : null, ...(n.general || [])];
  const portals = (c.portals || Object.keys(n.portals || {}).map(p => ({ portal: p, name: PORTAL[p] || p })))
    .map(p => `<b>${esc(p.name || PORTAL[p.portal] || p.portal)}</b><span>${esc((n.portals || {})[p.portal] || '')}${p.url ? ` · <a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">wyszukiwanie na portalu ↗</a>` : ''}</span>`).join('');
  const area = [...(c.area || [])].sort((a, b) => a.district.localeCompare(b.district, 'pl'));
  const areaHtml = area.length ? `<div class="pt">${area.map(d => `<b>${esc(d.district)}</b><span>${d.estates.length ? esc(d.estates.join(', ')) : 'cała dzielnica'}</span>`).join('')}</div>`
    : '<p class="msg" style="margin:0">Lista osiedli pojawi się po najbliższym pobraniu.</p>';
  const hidden = [c.min_price_per_m2 ? `Cena poniżej ${zl(c.min_price_per_m2)}/m² (podejrzana)` : null, ...(n.hidden || [])];
  const upd = rows.criteria?.updated_at;
  return `<h3>Wspólne dla wszystkich portali</h3><ul>${li(general)}</ul>
    <h3>Portale</h3><div class="pt">${portals}</div>
    <h3>Obszar${area.length ? ' (z wyszukiwania Otodom)' : ''}</h3>${areaHtml}
    ${n.area_note ? `<p class="msg" style="margin:6px 0 0">${esc(n.area_note)}</p>` : ''}
    <p style="margin:8px 0 0"><button class="link" data-c="map">Pokaż obszar na mapie</button></p>
    <h3>Ukrywane automatycznie</h3><ul>${li(hidden)}</ul>
    <p class="msg" style="margin:6px 0 0">Ukryte widać po kliknięciu „Tylko ukryte”. Ogłoszenia dodane ręcznie nigdy nie są ukrywane.</p>
    <h3>Pobieranie</h3><ul><li>${slotsLocal().length} razy dziennie, ok. ${slotsLocal().join(', ')} (GitHub bywa spóźniony nawet o godzinę)</li></ul>
    ${upd ? `<p class="msg">Stan z pobrania ${hhmm(upd)}.</p>` : ''}`;
}
