// Działa na geoguessr.com w przeglądarce zalogowanego gracza. Czyta JEGO historię gier (już zakończonych)
// i zapisuje rundy w pamięci wtyczki. Niczego nie wysyła poza GeoGuessr.
(() => {
  const MAX_GIER = 300, MAX_RUND = 6000, PRZERWA_MIN = 10;
  const wGrze = () => /\/(game|duels|team-duels|challenge|battle-royale|live-challenge|bullseye|party|multiplayer|competitive-streak)(\/|$)/.test(location.pathname);
  const j = async u => { const r = await fetch(u, { credentials: 'include' }); if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); };
  const czekaj = ms => new Promise(r => setTimeout(r, ms));
  let box = null, trwa = false;
  const pisz = t => {
    if (!box) { box = document.createElement('div'); box.style.cssText = 'position:fixed;z-index:999999;right:16px;bottom:16px;max-width:320px;padding:12px 14px;border-radius:12px;background:#10192e;color:#fff;font:13px system-ui;box-shadow:0 8px 30px rgba(0,0,0,.5);line-height:1.4'; document.body.appendChild(box); }
    box.textContent = 'GeoMeta: ' + t;
  };
  const schowaj = ms => { const b = box; box = null; if (b) setTimeout(() => b.remove(), ms); };

  async function synchronizuj() {
    if (trwa || wGrze()) return;
    trwa = true;
    try {
      let { ggm } = await chrome.storage.local.get('ggm');
      if (ggm && ggm.sprawdzono && Date.now() - ggm.sprawdzono < PRZERWA_MIN * 60000) return;
      let ja;
      try { ja = (await j('/api/v3/profiles')).user.id; } catch (e) { return; }      // niezalogowany — nic nie robimy
      if (!ggm || ggm.gracz !== ja) ggm = { gracz: ja, znane: [], rundy: [] };
      const znane = new Set(ggm.znane), nowe = new Map();
      const przejdz = (o, czas) => {
        if (typeof o === 'string') { if (o[0] === '{' || o[0] === '[') { try { przejdz(JSON.parse(o), czas); } catch (e) { /* zwykły tekst */ } } return; }
        if (Array.isArray(o)) return o.forEach(x => przejdz(x, czas));
        if (!o || typeof o !== 'object') return;
        const t = o.time || czas;
        let klucz = null;
        if (typeof o.gameId === 'string' && /duel/i.test(String(o.gameMode || ''))) klucz = 'd:' + o.gameId;
        else if (typeof o.gameToken === 'string') klucz = 's:' + o.gameToken;
        if (klucz) { wszystkie++; if (!znane.has(klucz) && !nowe.has(klucz)) nowe.set(klucz, t); }
        for (const k in o) if (o[k] && (typeof o[k] === 'object' || typeof o[k] === 'string')) przejdz(o[k], t);
      };
      let wszystkie = 0, token = '', bladListy = '';
      try {
        for (let strona = 0; strona < 60 && nowe.size < MAX_GIER; strona++) {
          const przed = nowe.size; wszystkie = 0;
          const d = await j('/api/v4/feed/private?count=26' + (token ? '&paginationToken=' + encodeURIComponent(token) : ''));
          przejdz(d.entries || [], null);
          token = d.paginationToken;
          if (!token || !(d.entries || []).length) break;
          if (wszystkie > 0 && nowe.size === przed) break;          // cała strona już znana — dalej są same stare gry
          await czekaj(300);
        }
      } catch (e) { bladListy = e.message; }
      const lista = [...nowe].slice(0, MAX_GIER), glosno = lista.length > 8;
      let nr = 0, bledy = 0; const rundy = [];
      for (const [klucz, czas] of lista) {
        if (wGrze()) break;                                           // gracz zaczął grę — dokończymy następnym razem
        if (glosno) pisz('pobieram Twoją historię gier: ' + (++nr) + ' / ' + lista.length);
        const d = String(czas || '').slice(0, 10), id = klucz.slice(2);
        try {
          if (klucz[0] === 's') {
            const g = await j('/api/v3/games/' + id), strzaly = (g.player || {}).guesses || [];
            if (g.state && g.state !== 'finished') continue;           // gra w toku — weźmiemy ją, gdy się skończy
            (g.rounds || []).forEach((r, i) => { const s = strzaly[i], c = r.streakLocationCode; if (s && c && c.length === 2) rundy.push({ c: c.toLowerCase(), pkt: s.roundScoreInPoints, km: Math.round(s.distanceInMeters / 100) / 10, d, t: 'gra' }); });
          } else {
            const g = await j('https://game-server.geoguessr.com/api/duels/' + id);
            if (g.status && !/finish|ended/i.test(String(g.status))) continue;
            const gracz = (g.teams || []).flatMap(t => t.players || []).find(p => p.playerId === ja);
            if (gracz) (g.rounds || []).forEach(r => { const s = (gracz.guesses || []).find(x => x.roundNumber === r.roundNumber), c = (r.panorama || {}).countryCode; if (s && c && c.length === 2) rundy.push({ c: c.toLowerCase(), pkt: s.score, km: Math.round(s.distance / 100) / 10, d, t: 'pojedynek' }); });
          }
          znane.add(klucz);
        } catch (e) { bledy++; if (/HTTP 40[34]/.test(e.message)) znane.add(klucz); }     // usunięta / niedostępna gra — nie próbujemy w kółko
        await czekaj(200);
      }
      ggm.rundy = ggm.rundy.concat(rundy).slice(-MAX_RUND);
      ggm.znane = [...znane].slice(-5000);
      ggm.sprawdzono = Date.now();
      ggm.blad = bladListy && !lista.length ? 'lista gier: ' + bladListy : (bledy && !rundy.length && lista.length ? 'gry: ' + bledy + ' błędów' : '');
      if (!ggm.blad) ggm.zsynchronizowano = new Date().toISOString();
      await chrome.storage.local.set({ ggm });
      if (glosno) { pisz('gotowe — masz ' + ggm.rundy.length + ' rund. Otwórz stronę GeoMeta → Profil GeoGuessr.'); schowaj(12000); }
    } catch (e) { /* cicho — spróbujemy przy następnej wizycie */ }
    finally { trwa = false; if (box) schowaj(3000); }
  }
  setTimeout(synchronizuj, 2500);
  setInterval(synchronizuj, 5 * 60000);
})();
