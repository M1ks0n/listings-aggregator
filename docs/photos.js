// Photos that no longer load (the portal deleted or moved them): the gallery drops them and shows the
// next one, or "Brak zdjęć" when none is left. The pipeline refreshes the addresses once a day.
const dead = new Set();
export const alive = imgs => imgs.filter(u => !dead.has(u));

document.addEventListener('error', e => {
  const im = e.target;
  if (im.tagName !== 'IMG') return;
  if (im.closest('.mini')) return im.remove(); // small card on the map
  const tr = im.closest('.card .ph .track, .gal .track');
  if (!tr) return; // the large gallery has its own fallback
  const src = im.getAttribute('src'), box = tr.parentElement;
  dead.add(src);
  const list = tr._imgs, i = list ? list.indexOf(src) : -1;
  if (i >= 0) list.splice(i, 1); // the open panel counts and enlarges from this list
  im.remove();
  const n = tr.children.length;
  if (n < 2) box.querySelectorAll('.nav').forEach(b => b.remove());
  if (n) {
    const c = box.querySelector('.count');
    if (c) c.textContent = Math.min(n, Math.round(tr.scrollLeft / (tr.clientWidth || 1)) + 1) + ' / ' + n;
  } else if (box.matches('.ph')) {
    tr.remove(); box.querySelector('.count')?.remove();
    box.insertAdjacentHTML('afterbegin', '<span class="noph">Zdjęcia niedostępne</span>');
  } else {
    box.outerHTML = '<div class="noimg">Zdjęcia nie są już dostępne na portalu.</div>';
  }
}, true);
