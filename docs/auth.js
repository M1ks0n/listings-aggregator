// Sign-in screen and the "set password" dialog. Kept apart from index.html because it rarely changes.
// sb: Supabase client, app: root element, esc: HTML escaping, onLogin(user): called after signing in,
// user(): the signed-in account.
export function makeAuth({ sb, app, esc, onLogin, user }) {
  function renderLogin(step = 'pass', email = '', msg = '', err = false) {
    app.innerHTML = `
    <form class="login" id="lf">
      <h1>Mieszkania Kraków</h1>
      ${step === 'pass' ? `
        <label for="em">Adres e-mail</label>
        <input id="em" name="email" type="email" autocomplete="username" required value="${esc(email)}">
        <label for="pw">Hasło</label>
        <input id="pw" name="password" type="password" autocomplete="current-password" required>
        <button class="primary" type="submit">Zaloguj</button>
        <button class="link" type="button" id="tolink">Nie masz hasła albo go nie pamiętasz? Zaloguj się linkiem z maila</button>`
      : step === 'link' ? `
        <p class="msg">Wyślemy link do logowania. Po zalogowaniu możesz ustawić hasło przyciskiem „Hasło” u góry strony.</p>
        <label for="em">Adres e-mail</label>
        <input id="em" type="email" autocomplete="email" required value="${esc(email)}">
        <button class="primary" type="submit">Wyślij link</button>
        <button class="link" type="button" id="back">Wróć do logowania hasłem</button>`
      : `
        <p class="msg">Wysłaliśmy link na <b>${esc(email)}</b>. Otwórz go na tym urządzeniu i w tej samej przeglądarce. Sprawdź też spam.</p>
        <button class="link" type="button" id="back">Wróć do logowania hasłem</button>`}
      <p class="msg ${err ? 'err' : ''}" id="lm">${esc(msg)}</p>
    </form>`;
    const f = document.getElementById('lf');
    document.getElementById(step === 'pass' && email ? 'pw' : 'em')?.focus();
    document.getElementById('back')?.addEventListener('click', () => renderLogin('pass', email));
    document.getElementById('tolink')?.addEventListener('click', () => renderLogin('link', document.getElementById('em').value.trim()));
    f.addEventListener('submit', async e => {
      e.preventDefault();
      const btn = f.querySelector('.primary'); if (!btn) return; btn.disabled = true;
      const em = document.getElementById('em').value.trim().toLowerCase();
      if (step === 'pass') {
        const { data, error } = await sb.auth.signInWithPassword({ email: em, password: document.getElementById('pw').value });
        if (error) return renderLogin('pass', em, error.status === 429 ? 'Za dużo prób. Odczekaj chwilę.' : 'Nieprawidłowy e-mail lub hasło. Jeśli nie masz jeszcze hasła, zaloguj się linkiem i ustaw je.', true);
        await onLogin(data.user);
      } else {
        const { error } = await sb.auth.signInWithOtp({ email: em, options: { shouldCreateUser: false, emailRedirectTo: location.origin + location.pathname } });
        if (error) return renderLogin('link', em, error.status === 429 ? 'Limit maili logowania na godzinę wyczerpany. Spróbuj później.' : 'Nie udało się wysłać maila. Sprawdź adres.', true);
        renderLogin('sent', em);
      }
    });
  }

  function renderPassword(msg = '', err = false) {
    const box = document.getElementById('detail'); if (!box) return;
    box.innerHTML = `
    <div class="scrim" data-act="pwclose" style="display:block"></div>
    <form class="login panel-pw" id="pf" role="dialog" aria-modal="true" aria-label="Ustaw hasło">
      <h1>Ustaw hasło</h1>
      <p class="msg">Konto: <b>${esc(user().email)}</b>. Wklej hasło z generatora albo pozwól menedżerowi haseł zaproponować nowe. Min. 8 znaków.</p>
      <input type="email" name="email" autocomplete="username" value="${esc(user().email)}" hidden>
      <label for="np">Nowe hasło</label>
      <input id="np" name="new-password" type="password" autocomplete="new-password" minlength="8" required>
      <label for="np2">Powtórz hasło</label>
      <input id="np2" type="password" autocomplete="new-password" minlength="8" required>
      <button class="primary" type="submit">Zapisz hasło</button>
      <button class="link" type="button" data-act="pwclose">Anuluj</button>
      <p class="msg ${err ? 'err' : ''}">${esc(msg)}</p>
    </form>`;
    document.getElementById('np').focus();
    box.onclick = e => { if (e.target.closest('[data-act="pwclose"]')) { box.innerHTML = ''; box.onclick = null; } };
    document.getElementById('pf').addEventListener('submit', async e => {
      e.preventDefault();
      const a = document.getElementById('np').value, b = document.getElementById('np2').value;
      if (a !== b) return renderPassword('Hasła się różnią.', true);
      e.target.querySelector('.primary').disabled = true;
      const { error } = await sb.auth.updateUser({ password: a });
      if (error) return renderPassword(/reauth|nonce/i.test(error.message) ? 'Supabase wymaga ponownego zalogowania przed zmianą hasła. Wyloguj się, zaloguj linkiem i spróbuj od razu.' : 'Nie udało się zapisać: ' + error.message, true);
      box.innerHTML = `<div class="scrim" data-act="pwclose" style="display:block"></div><div class="login panel-pw"><h1>Hasło zapisane</h1><p class="msg">Od teraz logujesz się e-mailem i tym hasłem, także w aplikacji na telefonie.</p><button class="primary" data-act="pwclose">OK</button></div>`;
    });
  }
  return { renderLogin, renderPassword };
}
