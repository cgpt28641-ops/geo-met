"""Numery dróg z napisów na zrzutach i ich przebieg na mapie.

Numer drogi (np. „RN 40”, „BR-116”, „E75”, „A4”) rozpoznajemy w odczytanych napisach, a przebieg drogi w danym kraju
pobieramy z OpenStreetMap (usługa Overpass) — raz, potem leży w pamięci podręcznej na dysku. Bez internetu po prostu nic się nie rysuje.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import urllib.request

import silnik

SERWERY = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
# skróty, które wyglądają jak numer drogi, ale nim nie są (kilometraż, telefon, godziny, ograniczenia)
NIE_DROGI = {"KM", "NO", "NR", "TEL", "PH", "AM", "PM", "MAX", "KG", "CM", "MM", "TON", "FM", "TV", "CD", "DVD", "HD", "PC", "USD", "EUR", "GSM", "LTE", "WC", "KW", "CC", "FT", "MPH", "KMH", "LPG", "ON", "PB"}
WZOR = re.compile(r"(?<![A-Z0-9])([A-Z]{1,3})[ \-.]?(\d{1,4})([A-Z]?)(?![A-Z0-9])")
_blokada = threading.Lock()
_pamiec: dict | None = None


def numery(teksty: list[str]) -> list[str]:
    """Numery dróg znalezione w napisach, w zapisie ujednoliconym („RN40”, „BR116”, „E75”). Same liczby pomijamy —
    nie da się ich odróżnić od ograniczeń prędkości i numerów domów."""
    wynik = []
    for t in teksty:
        t = (t or "").upper().strip()
        if not 2 <= len(t) <= 14:
            continue
        for lit, cyf, przyr in WZOR.findall(t):
            if lit in NIE_DROGI or cyf.startswith("0") and len(cyf) > 1:
                continue
            n = f"{lit}{cyf}{przyr}"
            if n not in wynik:
                wynik.append(n)
    return wynik[:3]


def ladnie(numer: str) -> str:
    m = re.match(r"([A-Z]+)(\d+[A-Z]?)$", numer)
    return f"{m.group(1)} {m.group(2)}" if m else numer


def _plik():
    return silnik.katalog_aplikacji() / "drogi_pamiec.json"


def _wczytaj() -> dict:
    global _pamiec
    if _pamiec is None:
        try:
            _pamiec = json.loads(_plik().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _pamiec = {}
    return _pamiec


def _zapytanie(kod: str, numer: str, okolica: tuple | None) -> str:
    m = re.match(r"([A-Z]+)(\d+)([A-Z]?)$", numer)
    wzor = f"(^|;) ?{m.group(1)}[ -]?{m.group(2)}{m.group(3)} ?($|;)"
    drogi = '["highway"~"^(motorway|trunk|primary|secondary)$"]["ref"~"' + wzor + '",i]'
    if okolica:      # znamy miejsce: szukamy tylko w okolicy (szybko)
        la, lo = okolica
        return f"[out:json][timeout:20];way({la - 2.5:.3f},{lo - 3.5:.3f},{la + 2.5:.3f},{lo + 3.5:.3f}){drogi};out tags geom;"
    return f'[out:json][timeout:25];area["ISO3166-1"="{kod.upper()}"]["admin_level"="2"]->.k;way(area.k){drogi};out tags geom;'


def _uprosc(linia: list, krok: float = 0.01) -> list:
    """Wyrzuca punkty leżące bliżej niż ok. 1 km od poprzedniego — na mapie kraju i tak ich nie widać."""
    wynik = [linia[0]]
    for p in linia[1:-1]:
        if abs(p[0] - wynik[-1][0]) + abs(p[1] - wynik[-1][1]) >= krok:
            wynik.append(p)
    if len(linia) > 1:
        wynik.append(linia[-1])
    return wynik


def _z_odpowiedzi(dane: dict) -> list:
    linie = []
    for el in dane.get("elements", []):
        g = el.get("geometry") or []
        if el.get("type") == "way" and len(g) >= 2:
            linie.append(_uprosc([[round(p["lat"], 4), round(p["lon"], 4)] for p in g]))
    return linie


def pobierz(kod: str, numer: str, okolica: tuple | None = None, czas: float = 30.0) -> list:
    """Przebieg drogi o danym numerze: lista odcinków [[lat, lon], …]. Pusta lista = nie znaleziono albo brak internetu."""
    klucz = f"{kod}|{numer}|{round(okolica[0])},{round(okolica[1])}" if okolica else f"{kod}|{numer}"
    with _blokada:
        pam = _wczytaj()
        if klucz in pam:
            return pam[klucz]
    zap = _zapytanie(kod, numer, okolica).encode("utf-8")
    linie, udane = [], False
    for serwer in SERWERY:
        try:
            t0 = time.time()
            req = urllib.request.Request(serwer, data=b"data=" + urllib.parse.quote_from_bytes(zap).encode("ascii"),
                                         headers={"User-Agent": "GeoMetaAsystent/1.0", "Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=czas) as odp:
                linie = _z_odpowiedzi(json.loads(odp.read().decode("utf-8")))
            udane = True
            silnik.log(f"drogi: {numer} w {kod}{' (okolica)' if okolica else ''} — {len(linie)} odcinków w {time.time() - t0:.1f} s")
            break
        except Exception as e:
            silnik.log(f"drogi: {serwer.split('/')[2]} nie odpowiedział ({type(e).__name__}: {e})")
    if udane:
        with _blokada:
            pam = _wczytaj()
            pam[klucz] = linie
            if len(pam) > 300:
                for k in list(pam)[:100]:
                    pam.pop(k, None)
            try:
                _plik().write_text(json.dumps(pam, separators=(",", ":")), encoding="utf-8")
            except OSError:
                pass
    return linie


def skrzyzowania(a: list, b: list, prog: float = 0.04) -> list:
    """Miejsca, w których dwie drogi się spotykają (bliżej niż ok. 3 km) — najmocniejsza wskazówka, gdy widać dwa numery."""
    pa = [p for l in a for p in l]
    pb = [p for l in b for p in l]
    while len(pa) * len(pb) > 3_000_000:      # bardzo długie drogi: rzadsze punkty, żeby liczyło się w ułamku sekundy
        pa, pb, prog = pa[::2], pb[::2], prog * 1.6
    if not pa or not pb:
        return []
    wynik = []
    for p in pa:
        for q in pb:
            if abs(p[0] - q[0]) < prog and abs(p[1] - q[1]) < prog * 1.5:
                if not any(abs(p[0] - w[0]) < 0.3 and abs(p[1] - w[1]) < 0.4 for w in wynik):
                    wynik.append(p)
                break
    return wynik[:6]
