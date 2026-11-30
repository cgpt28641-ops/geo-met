"""Mapa w okienku asystenta: liczy, co i gdzie narysować (bez zależności od tkinter, więc da się to testować)."""
from __future__ import annotations

import json

import silnik

KOLORY = ["#22c47f", "#8fd9b3", "#c9ecd9"]   # 1., 2. i 3. typ
TLO, LAD, KRAWEDZ = "#0d1830", "#2a3654", "#4a5878"
_dane: dict = {}


def _wczytaj() -> dict:
    if not _dane:
        _dane.update(json.loads((silnik.katalog_zasobow() / "mapa.json").read_text(encoding="utf-8")))
        for wpis in _dane["kraje"]:
            nowe = []
            for ring in wpis[1]:
                xs, ys = [p[0] for p in ring], [p[1] for p in ring]
                if max(ys) < -60:
                    continue  # Antarktyda
                if max(xs) - min(xs) > 180:  # fragment przecina linię zmiany daty — rozwiń go na wschód
                    ring = [[p[0] + 360 if p[0] < 0 else p[0], p[1]] for p in ring]
                    xs = [p[0] for p in ring]
                nowe.append((ring, (min(xs), min(ys), max(xs), max(ys))))
            wpis[1] = nowe
    return _dane


def plan(kody: list[str], punkty: list[dict], szer: int, wys: int, kolory: list[str] | None = None, szeroko: bool = False, blisko: bool = False) -> dict:
    """kody: typowane kraje (od najlepszego). punkty: [{lat, lon, napis, kolor}]. Zwraca wielokąty i znaczniki w pikselach."""
    d = _wczytaj()
    kolory = kolory or KOLORY          # kolory kolejnych krajów z listy (mała mapa 2. typu dostaje kolor 2. typu)
    ramki = []
    for kod in kody[:3]:
        ringi = [r for k, rs in d["kraje"] if k == kod for r in rs]
        if ringi:
            # główna część kraju: największy fragment i wszystkie większe fragmenty w jego pobliżu (wyspy Indonezji czy Japonii),
            # ale bez dalekich terytoriów zamorskich
            pole = lambda r: (r[1][2] - r[1][0]) * (r[1][3] - r[1][1])
            glowny = max(ringi, key=pole)[1]
            gx, gy = (glowny[0] + glowny[2]) / 2, (glowny[1] + glowny[3]) / 2
            czesc = [r[1] for r in ringi if pole(r) >= 0.03 * pole((None, glowny)) and abs((r[1][0] + r[1][2]) / 2 - gx) < 30 and abs((r[1][1] + r[1][3]) / 2 - gy) < 22]
            ramki.append((min(c[0] for c in czesc), min(c[1] for c in czesc), max(c[2] for c in czesc), max(c[3] for c in czesc)))
        elif kod in d.get("punkty", {}):
            x, y = d["punkty"][kod]
            ramki.append((x - 3, y - 3, x + 3, y + 3))
    dokladne = [p for p in punkty if p.get("dokladny")]
    if dokladne:  # znamy konkretne miejsce (pinezka z mapy wyniku albo miasto z napisu) — przybliżamy mapę na okolicę (ok. 700 km wszerz),
        # tak żeby było jeszcze widać granice lub wybrzeże, a nie samą jednolitą plamę kraju
        # Im większy kraj, tym szerszy kadr (ok. 1/3 kraju w każdą stronę), żeby było widać, GDZIE w kraju to jest, a nie sam wycinek.
        szer_kraju = ramki[0][2] - ramki[0][0] if ramki else 0
        wys_kraju = ramki[0][3] - ramki[0][1] if ramki else 0
        pol_x, pol_y = min(max(4.5, 0.35 * szer_kraju), 25), min(max(3.0, 0.35 * wys_kraju), 17)
        if blisko:       # mała mapka „z bliska”
            pol_x, pol_y = 2.2, 1.5
        ramki = [(p["lon"] - pol_x, p["lat"] - pol_y, p["lon"] + pol_x, p["lat"] + pol_y) for p in dokladne]
    else:
        ramki += [(p["lon"] - 1, p["lat"] - 1, p["lon"] + 1, p["lat"] + 1) for p in punkty if not p.get("tlo") and not p.get("bez_ramki")]
    if ramki:
        x0, y0 = min(r[0] for r in ramki), min(r[1] for r in ramki)
        x1, y1 = max(r[2] for r in ramki), max(r[3] for r in ramki)
    if not ramki or x1 - x0 > 200:
        x0, y0, x1, y1 = -170, -58, 180, 80
    if szeroko:      # szeroki widok: kraj na tle sąsiadów i kontynentu
        mx, my = max(22, (x1 - x0) * 1.2), max(15, (y1 - y0) * 1.2)
    elif dokladne:
        mx, my = max(0.4, (x1 - x0) * 0.1), max(0.3, (y1 - y0) * 0.1)
    else:
        mx, my = max(1.5, (x1 - x0) * 0.12), max(1.2, (y1 - y0) * 0.12)
    x0, x1, y0, y1 = x0 - mx, x1 + mx, max(-85, y0 - my), min(85, y1 + my)
    # dopasuj proporcje do okna
    if (x1 - x0) / (y1 - y0) < szer / wys:
        dod = ((y1 - y0) * szer / wys - (x1 - x0)) / 2
        x0, x1 = x0 - dod, x1 + dod
    else:
        dod = ((x1 - x0) * wys / szer - (y1 - y0)) / 2
        y0, y1 = y0 - dod, y1 + dod
    sx, sy = szer / (x1 - x0), wys / (y1 - y0)
    na_ekran = lambda lon, lat: (round((lon - x0) * sx, 1), round((y1 - lat) * sy, 1))
    wielokaty = []
    for kod, ringi in d["kraje"]:
        kolor = kolory[min(kody.index(kod), len(kolory) - 1)] if kod in kody[:3] else LAD
        for ring, (a, b, c, e) in ringi:
            if c < x0 or a > x1 or e < y0 or b > y1:
                continue
            if (c - a) * sx < 1.5 and (e - b) * sy < 1.5 and kolor == LAD:
                continue  # za małe, żeby było widać
            wsp = [v for p in ring for v in na_ekran(p[0], p[1])]
            wielokaty.append((wsp, kolor))
    wielokaty.sort(key=lambda w: w[1] != LAD)  # typowane kraje na wierzchu
    znaczniki = []
    for i, p in enumerate(punkty):  # podpisy na przemian wyżej i niżej, żeby na siebie nie nachodziły
        x, y = na_ekran(p["lon"], p["lat"])
        if p.get("tlo") and not (0 <= x <= szer and 0 <= y <= wys):
            continue
        znaczniki.append((x, y, p["napis"], p.get("kolor", "#f2a516"), -9 if i % 2 else 9, p.get("tlo") or False))     # tlo: True = miasto, 2 = nazwa regionu
    for kod in kody[:3]:  # małe terytoria bez wielokąta
        if kod in d.get("punkty", {}) and not any(k == kod for k, _ in d["kraje"]):
            x, y = d["punkty"][kod]
            znaczniki.append((*na_ekran(x, y), "", kolory[min(kody.index(kod), len(kolory) - 1)], 0, False))
    return {"wielokaty": wielokaty, "znaczniki": znaczniki, "xy": na_ekran, "kadr": (x0, y0, x1, y1)}
