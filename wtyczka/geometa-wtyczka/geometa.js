// Działa na stronie GeoMeta: przekazuje jej dane zebrane przez wtyczkę (zostają w tej przeglądarce).
(() => {
  const przekaz = ggm => {
    if (!ggm || !ggm.gracz) { try { localStorage.setItem('geometa:ggWtyczka', JSON.stringify({ wersja: chrome.runtime.getManifest().version, rund: 0 })); } catch (e) { /* brak pamięci */ } window.dispatchEvent(new Event('geometa-wtyczka')); return; }
    try {
      const stan = JSON.stringify({ wersja: chrome.runtime.getManifest().version, gracz: ggm.gracz, rund: ggm.rundy.length, zsynchronizowano: ggm.zsynchronizowano || '', blad: ggm.blad || '' });
      if (localStorage.getItem('geometa:ggWtyczka') === stan) return;
      if (ggm.rundy.length) localStorage.setItem('geometa:ggRundy', JSON.stringify(ggm.rundy.map(r => ({ c: r.c, ok: null, pkt: r.pkt, km: r.km, s: '', d: r.d, t: r.t }))));
      let profil = []; try { profil = JSON.parse(localStorage.getItem('geometa:ggProfile') || '[]'); } catch (e) { /* zły zapis */ }
      if (!profil.length) localStorage.setItem('geometa:ggProfile', JSON.stringify([{ id: ggm.gracz }]));
      localStorage.setItem('geometa:ggWtyczka', stan);
    } catch (e) { return; }
    window.dispatchEvent(new Event('geometa-wtyczka'));
  };
  chrome.storage.local.get('ggm').then(d => przekaz(d.ggm));
  chrome.storage.onChanged.addListener(z => { if (z.ggm) przekaz(z.ggm.newValue); });
})();
