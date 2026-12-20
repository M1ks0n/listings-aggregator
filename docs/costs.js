// Extra costs read from a listing's description: the rows shown on a card and in the detail panel,
// and the price "if everything is bought". The total is counted here from the apartment's CURRENT price
// (as gross() in pipeline/costs.py), so a price change moves it too; the total saved with the costs is not used.
const ST = { w_cenie: 'w cenie', obowiazkowa_doplata: 'obowiązkowa dopłata', opcjonalna_doplata: 'można dokupić', brak: 'brak', nie_wiadomo: 'brak informacji' };
const KIND = { komorka: 'Komórka lokatorska', piwnica: 'Piwnica', garaz: 'Miejsce w garażu', miejsce_postojowe: 'Miejsce postojowe', parking_dla_mieszkancow: 'Parking tylko dla mieszkańców' };
const PAID = ['obowiazkowa_doplata', 'opcjonalna_doplata'];

// a variant quoted as a whole-apartment price (e.g. with finishing) costs the difference to the current price
const extra = (o, price) => o.total_price_pln ? Math.max(0, Math.round(o.total_price_pln - price)) : o.price_pln || 0;

export function grossOf(c, price) {
  let total = Number(price), unknown = false;
  const com = c.commission || {};
  if (com.status === 'do_zaplaty') {
    if (com.amount_pln) total += com.amount_pln;
    else if (com.percent) total += price * com.percent / 100;
    else unknown = true;
  }
  for (const k of ['storage', 'parking']) {
    const it = c[k] || {};
    if (!PAID.includes(it.status) || it.joint) continue; // joint: counted with the parking place
    if (it.price_pln) total += it.price_pln; else unknown = true;
  }
  for (const o of c.other || []) total += extra(o, price);
  return { total: Math.round(total), unknown };
}

export function makeCosts({ esc, zl }) {
  function costLines(c, price) {
    if (!c) return [];
    const L = [], q = x => x ? ` <small>„${esc(x)}”</small>` : '';
    const com = c.commission || {};
    L.push(['Prowizja', com.status === 'brak' ? 'bez prowizji' : com.status === 'do_zaplaty'
      ? 'do zapłaty' + (com.amount_pln ? ' ' + zl(com.amount_pln) : com.percent ? ` ${String(com.percent).replace('.', ',')}% (ok. ${zl(price * com.percent / 100)})` : ', kwota nieznana')
      : 'brak informacji', q(com.quote), com.status === 'do_zaplaty' ? 'amber' : com.status === 'brak' ? 'green' : '']);
    for (const [key, def] of [['storage', 'Komórka / piwnica'], ['parking', 'Miejsce postojowe']]) {
      const it = c[key] || {};
      const paid = PAID.includes(it.status);
      L.push([KIND[it.kind] || def, (KIND[it.kind] && it.status === 'nie_wiadomo' ? 'jest, nie wiadomo czy w cenie' : ST[it.status] || 'brak informacji') + (paid ? (key === 'storage' && it.joint ? ', kwota łącznie z miejscem postojowym' : it.price_pln ? ' +' + zl(it.price_pln) + (key === 'parking' && (c.storage || {}).joint ? ' (łącznie z ' + (c.storage.kind === 'komorka' ? 'komórką' : 'piwnicą') + ')' : '') : ', kwota nieznana') : ''), q(it.quote), it.status === 'obowiazkowa_doplata' ? 'amber' : it.status === 'w_cenie' ? 'green' : '']);
    }
    if (c.public_parking) L.push(['Parking ogólnodostępny', 'nieprzypisany do mieszkania', ` <small>${esc(c.public_parking)}</small>`, '']);
    for (const o of c.other || []) { const x = extra(o, price); L.push([esc(o.label), (o.required ? 'obowiązkowo' : 'opcjonalnie') + (x ? ' +' + zl(x) : ''), q(o.quote), o.required ? 'amber' : '']); }
    return L;
  }
  const grossTxt = (c, price) => { const g = grossOf(c, price); return zl(g.total) + (g.unknown ? ' + nieznane kwoty' : ''); };
  const costMini = a => {
    const c = a.costs; if (!c) return '';
    return `<div class="cmini">${costLines(c, a.price).map(([k, v, , cls]) => `<div><span>${k}</span><b class="${cls}">${v}</b></div>`).join('')}
    <div class="tot"><span>Cena przy kupnie wszystkiego</span><b>${grossTxt(c, a.price)}</b></div></div>`;
  };
  return { costLines, costMini, grossTxt };
}
