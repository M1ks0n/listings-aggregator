// Changes of known listings (price, ended, resumed) from price_history: the history table in the detail
// panel, and which changes a person has not seen yet. A change is unread until the person opens the
// apartment (seen.seen_at) or marks everything as seen (seen_state.seen_before), like "new" listings.
const EVENT = { added: 'Dodanie ogłoszenia', price: 'Zmiana ceny', ended: 'Zakończenie ogłoszenia', resumed: 'Wznowienie ogłoszenia' };
const t = iso => new Date(iso).getTime();
const dm = iso => { const d = new Date(iso); return d.getDate() + '.' + String(d.getMonth() + 1).padStart(2, '0'); };

// change of a listing's price against the first price known for it (Otodom: since it was published)
export function priceMove(l, H) {
  const first = (H[l?.id] || []).find(e => e.price != null);
  return first && l.price != null && Math.abs(l.price - first.price) >= 1 ? l.price - first.price : 0;
}
// events of an apartment (a.hist, newest first) later than the last time this person looked at it
export function unread(a, seenBefore, seenAt) {
  const last = Math.max(seenBefore, ...a.mem.map(m => seenAt[m.id] || 0));
  return a.hist.filter(e => e.event !== 'added' && t(e.at) > last);
}
// the price of the same listing just before the event e
const before = (a, e) => { const i = a.hist.indexOf(e); return a.hist.slice(i + 1).find(x => x.listing_id === e.listing_id && x.price != null); };

export function makeChanges({ zl, PORTAL }) {
  // one line for the photo badge: the newest unread change, "+N" when there are other kinds
  function chgBadge(a) {
    const list = a.chg.length ? a.chg : a.chgKept || [], e = list.find(x => x.event === 'price') || list[0]; if (!e) return null; // a price change matters most
    let txt, cls = '';
    if (e.event === 'price') {
      const p = before(a, e), d = p && e.price != null ? e.price - p.price : 0;
      txt = d ? (d < 0 ? 'Obniżka ' : 'Podwyżka ') + zl(Math.abs(d)) : 'Zmiana ceny'; cls = d < 0 ? 'down' : 'up';
    } else if (e.event === 'ended') { txt = a.mem.every(m => m.status === 'ended') ? 'Oferta nieaktualna' : 'Zakończone: ' + PORTAL[e.portal]; cls = 'end'; }
    else txt = 'Wznowione: ' + PORTAL[e.portal];
    const others = new Set(list.map(x => x.event + ':' + (x.event === 'price' ? x.price : x.portal))).size - 1;
    return { txt: txt + ' · ' + dm(e.at) + (others > 0 ? ' (+' + others + ')' : ''), cls };
  }
  function histHtml(a) {
    if (!a.hist.length) return '';
    const many = new Set(a.hist.map(e => e.portal)).size > 1, SHOWN = 6, fresh = new Set(a.chgKept || a.chg);
    const dmy = iso => { const d = new Date(iso); return isNaN(d) ? '' : d.toLocaleDateString('pl-PL', { day: 'numeric', month: 'numeric', year: 'numeric' }); };
    const rows = a.hist.map((e, i) => {
      const prev = e.event === 'price' ? before(a, e) : null; // difference against the previous price of the same listing
      const d = prev && e.price != null ? e.price - prev.price : 0;
      const price = e.event === 'added' || e.event === 'price' ? zl(e.price) : '-';
      return `<tr class="${i >= SHOWN ? 'more' : ''}${fresh.has(e) ? ' fresh' : ''}"><td>${dmy(e.at)}</td><td>${EVENT[e.event] || e.event}${fresh.has(e) ? ' <i>nowa zmiana</i>' : ''}${many ? `<small>${PORTAL[e.portal]}</small>` : ''}</td>
      <td>${price}${d ? `<small class="${d < 0 ? 'down' : 'up'}">${d < 0 ? '▼ −' : '▲ +'}${zl(Math.abs(d))}</small>` : ''}</td></tr>`;
    }).join('');
    const fromOtodom = a.hist.some(e => e.source === 'otodom');
    return `<div class="sec"><h3>Historia ogłoszeń</h3>
    <table class="hist" id="hist"><thead><tr><th>Data</th><th>Zmiana</th><th style="text-align:right">Cena</th></tr></thead><tbody>${rows}</tbody></table>
    ${a.hist.length > SHOWN ? `<button class="link" data-act="hist">Pokaż całą historię (${a.hist.length})</button>` : ''}
    <p class="msg" style="margin:0">${fromOtodom ? 'Ogłoszenia z Otodom: historia z portalu od dodania. ' : ''}Pozostałe zmiany widzi agregator od 16.12.2026, sprawdzając ogłoszenia raz dziennie.</p></div>`;
  }
  return { chgBadge, histHtml };
}
