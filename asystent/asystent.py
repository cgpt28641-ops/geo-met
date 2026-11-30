"""GeoMeta Asystent — małe okienko obok GeoGuessra.

Skróty (domyślnie):
  F8  — analiza bieżącego widoku (tylko gdy podpowiedzi są włączone; drugie naciśnięcie pokazuje kraje)
  F9  — włącz / wyłącz podpowiedzi
  F10 — koniec rundy: nauka na podstawie poprawnego miejsca (zawsze działa)
"""
from __future__ import annotations

import queue
import re
import threading
import time
import tkinter as tk
import traceback
import webbrowser
from collections import deque
from tkinter import messagebox, ttk

import drogi
import mapa
import silnik
import silnik_lokalny
import wynik_mapa
import synchronizacja

KOLOR_TLA = "#0f172a"
KOLOR_TEKSTU = "#e8edf7"
KOLOR_AKCENT = "#22c47f"
# skróty do wyboru w ustawieniach: nazwa → wartość zapisywana w ustawieniach
SKROTY = {**{f"F{i}": f"f{i}" for i in range(1, 13)},
          "Mysz: boczny 1 (wstecz)": "mysz:x", "Mysz: boczny 2 (dalej)": "mysz:x2", "Mysz: środkowy (kółko)": "mysz:middle",
          "Insert": "insert", "Home": "home", "End": "end", "Page Up": "page up", "Page Down": "page down", "Pause": "pause", "Brak": ""}
KOLOR_SZARY = "#95a0b8"
KOLOR_KARTY = "#16203a"
WERSJA = "31.4"


class Asystent:
    def __init__(self) -> None:
        self.cfg = silnik.wczytaj_ustawienia()
        try:
            import platform
            import sys
            jawne = {k: v for k, v in self.cfg.items() if k not in ("api_key", "sync_token", "sync_url")}
            silnik.log(f"════ START · Python {sys.version.split()[0]} · {platform.platform()} · folder danych: {silnik.katalog_aplikacji()}")
            silnik.log(f"ustawienia: {jawne}")
        except Exception:
            pass
        self.silnik = silnik.Silnik(self.cfg)
        self.widoki: deque = deque(maxlen=30)      # różniące się widoki z rundy: (obraz, odcisk)
        self.kolejka: queue.Queue = queue.Queue()  # wyniki z wątków roboczych → okno
        self.ostatnia_analiza: dict | None = None
        self.odkryte = False
        self.zajety = False
        self.ostatni_ekran = "runda"
        self.zrzuty_wyniku: list = []  # zrzuty ekranu wyniku złapane przez pętlę (ostatni element None = komplet)
        self.lekcja_ruszyla = False    # czy dla zebranych właśnie widoków lekcja już wystartowała
        self.ostatnia_lekcja = None    # (czas, kraj, odległość, punkt) — żeby ta sama runda nie zapisała się dwa razy
        self.drogi, self.skrzyzowania = [], []     # drogi z numerów widzianych na zrzutach (rysowane na mapach) i ich skrzyżowania
        self.nr_analizy = 0            # numer bieżącej analizy/lekcji — spóźnione wyniki z poprzedniej są pomijane
        self.pojedynek_czas = 0.0      # kiedy ostatnio pętla widziała ekran pojedynku
        self.podglad_dane = None       # (zrzut z zaznaczeniami w pełnym rozmiarze, miniatura dla okna)
        self.niepewny = None           # (czas, widoki, zrzut wyniku, odczyt, typy) z rundy, w której mapy nie udało się pewnie odczytać
        self.runda_zamknieta = False   # po wyniku/lekcji: kolejny widok z ulicy zaczyna nową rundę
        self.okno_rundy = None

        self.root = tk.Tk()
        # wersja i folder danych w tytule okna — od razu widać, która kopia programu działa i gdzie zapisuje
        self.root.title(f"GeoMeta Asystent · wersja {WERSJA} · dane: {silnik.katalog_aplikacji()}")
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-alpha", 0.93)
        except tk.TclError:
            pass
        self.root.configure(bg=KOLOR_TLA)
        self.wys_pelna = 780
        self.pamiec = ""
        self.pelny_widok = True
        self.root.geometry("460x780-20+40")
        self.root.minsize(300, 200)
        self._buduj_okno()
        try:  # zapamiętane położenie i rozmiar okienka
            if self.cfg.get("okno"):
                self.root.geometry(self.cfg["okno"])
                self.wys_pelna = int(re.match(r"\d+x(\d+)", self.cfg["okno"]).group(1))
        except Exception:
            pass
        self.root.protocol("WM_DELETE_WINDOW", self._zamknij)
        self.niewidoczne = False      # czy system pomija okienko asystenta przy zrzutach ekranu
        self.prostokaty: list = []    # położenie okienek asystenta (do zamalowania, gdy powyższe nie działa)
        self.root.after(400, lambda: self._ukryj_przed_zrzutem(self.root, True))
        self.root.after(500, self._sledz_okno)
        self._podepnij_skroty()
        self.root.after(200, self._obsluz_kolejke)
        threading.Thread(target=self._petla_pamieci, daemon=True).start()
        threading.Thread(target=self._petla_w_tle, daemon=True).start()
        if self.cfg.get("auto_zrzuty"):
            threading.Thread(target=self._petla_zrzutow, daemon=True).start()
        if self.cfg.get("tryb") == "lokalny":
            ok, powod = silnik_lokalny.dostepny()
            if not ok:
                self.cfg["tryb"] = "claude"
                self.root.after(600, lambda: self.pisz([("Tryb darmowy niedostępny. ", "b"), (powod + "\nPrzełączono na tryb Claude (płatny).", "")]))
            else:   # model wczytujemy od razu w tle, żeby pierwsza analiza nie czekała kilkunastu sekund
                threading.Thread(target=silnik_lokalny.przygotuj, daemon=True).start()
        if self.cfg.get("tryb") == "claude" and not (self.cfg.get("api_key") or "").strip():
            self.root.after(400, self.ustawienia)

    @property
    def lokalny(self) -> bool:
        return self.cfg.get("tryb") == "lokalny"

    # ───────────── okno ─────────────
    def _buduj_okno(self) -> None:
        gora = tk.Frame(self.root, bg=KOLOR_TLA)
        gora.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(gora, text="🌍 GeoMeta", fg=KOLOR_AKCENT, bg=KOLOR_TLA, font=("Segoe UI", 12, "bold")).pack(side="left")
        self.lbl_tryb = tk.Label(gora, fg=KOLOR_SZARY, bg=KOLOR_TLA, font=("Segoe UI", 9))
        self.lbl_tryb.pack(side="left", padx=8)
        tk.Button(gora, text="⚙", command=self.ustawienia, bg=KOLOR_TLA, fg=KOLOR_TEKSTU, bd=0, relief="flat", highlightthickness=0, activebackground="#1c2740", activeforeground="#ffffff", cursor="hand2", font=("Segoe UI", 11)).pack(side="right")
        tk.Button(gora, text="📄", command=self._otworz_log, bg=KOLOR_TLA, fg=KOLOR_TEKSTU, bd=0, relief="flat", highlightthickness=0, activebackground="#1c2740", activeforeground="#ffffff", cursor="hand2", font=("Segoe UI", 11)).pack(side="right")
        tk.Button(gora, text="📊", command=self.raport, bg=KOLOR_TLA, fg=KOLOR_TEKSTU, bd=0, relief="flat", highlightthickness=0, activebackground="#1c2740", activeforeground="#ffffff", cursor="hand2", font=("Segoe UI", 11)).pack(side="right")
        tk.Button(gora, text="↕", command=lambda: self.ustaw_widok(not self.pelny_widok), bg=KOLOR_TLA, fg=KOLOR_TEKSTU, bd=0, relief="flat", highlightthickness=0, activebackground="#1c2740", activeforeground="#ffffff", cursor="hand2", font=("Segoe UI", 11)).pack(side="right")

        self.txt = tk.Text(self.root, bg=KOLOR_KARTY, fg=KOLOR_TEKSTU, wrap="word", bd=0, padx=12, pady=10, spacing1=1, spacing3=2,
                           font=("Segoe UI", 10), height=10, insertbackground=KOLOR_TEKSTU, highlightthickness=0)
        self.txt.pack(fill="both", expand=True, padx=10)
        self.txt.tag_configure("b", font=("Segoe UI", 10, "bold"), foreground="#ffffff", spacing1=6)
        self.txt.tag_configure("akc", foreground=KOLOR_AKCENT, font=("Segoe UI", 12, "bold"))
        self.txt.tag_configure("szary", foreground=KOLOR_SZARY)

        # nagłówek wyniku (kraj z lekcji) i paski trzech typów modelu
        self.belka = tk.Label(self.root, text="", anchor="w", justify="left", bg=KOLOR_TLA, fg=KOLOR_AKCENT, font=("Segoe UI", 11, "bold"), wraplength=420)
        self.belka.pack(fill="x", padx=12, pady=(6, 0))
        self.paski = tk.Canvas(self.root, height=1, bg=KOLOR_TLA, highlightthickness=0)
        self.paski.pack(fill="x", padx=10, pady=(2, 0))
        self.ostatnie_typy = None
        self.paski.bind("<Configure>", lambda e: self.pokaz_typy(*self.ostatnie_typy) if self.ostatnie_typy else None)

        # podgląd analizowanego zrzutu z zaznaczonymi napisami (klik = duży podgląd)
        self.ramka_podgladu = tk.Frame(self.root, bg=KOLOR_TLA)
        self.podglad = tk.Label(self.ramka_podgladu, bg=KOLOR_TLA, cursor="hand2", bd=0)
        self.podglad.pack(side="left")
        self.podglad.bind("<Button-1>", lambda _: self._duzy_podglad())
        self.podglad_opis = tk.Label(self.ramka_podgladu, bg=KOLOR_TLA, fg=KOLOR_TEKSTU, justify="left", anchor="nw", font=("Segoe UI", 9), wraplength=170)
        self.podglad_opis.pack(side="left", fill="both", expand=True, padx=(8, 0))

        # mapy: duża dla pierwszego typu (albo poprawnego miejsca) i dwie małe po prawej dla drugiego i trzeciego typu
        self.ramka_map = tk.Frame(self.root, bg=KOLOR_TLA)
        self.ramka_map.pack(fill="x", padx=10, pady=(6, 0))
        self.prawa = tk.Frame(self.ramka_map, bg=KOLOR_TLA)
        self.plotna_male = []
        for i in range(2):
            c = tk.Canvas(self.prawa, width=150, height=102, bg=mapa.TLO, highlightthickness=0)
            c.pack(pady=(0, 6) if i == 0 else 0)
            self.plotna_male.append(c)
        self.plotno = tk.Canvas(self.ramka_map, height=210, bg=mapa.TLO, highlightthickness=0)
        self.plotno.pack(side="left", fill="x", expand=True)
        self.ostatnia_mapa = None
        self.plotno.bind("<Configure>", lambda e: self.rysuj_mape(*self.ostatnia_mapa) if self.ostatnia_mapa else None)

        dol = tk.Frame(self.root, bg=KOLOR_TLA)
        dol.pack(fill="x", padx=10, pady=8)
        styl = dict(bd=0, relief="flat", padx=12, pady=5, font=("Segoe UI", 9, "bold"), cursor="hand2", fg="#ffffff",
                    activeforeground="#ffffff", disabledforeground="#6b7690")
        self.btn_analiza = tk.Button(dol, text="🔍 Analiza", command=self.analiza, bg="#17804f", activebackground="#1c9a60", **styl)
        self.btn_analiza.pack(side="left")
        tk.Button(dol, text="🏁 Koniec rundy", command=self.koniec_rundy, bg="#2b3a5c", activebackground="#36487a", **styl).pack(side="left", padx=6)
        self.lbl_koszt = tk.Label(dol, fg=KOLOR_SZARY, bg=KOLOR_TLA, font=("Segoe UI", 8))
        self.lbl_koszt.pack(side="right")
        self.lbl_koszt.bind("<Button-1>", lambda _: self._otworz_pamiec())   # klik otwiera plik z zapisem pamięci karty
        self._odswiez_status()
        self.pisz([("Gotowy. ", "akc"), (f"{self.nazwa_skrotu('skrot_koniec_rundy')} po każdej rundzie = nauka na poprawnym miejscu.\n", ""),
                   (f"{self.nazwa_skrotu('skrot_podpowiedzi')} włącza podpowiedzi (tylko gra pojedyncza / trening).", "szary")])

    def ustaw_widok(self, pelny: bool) -> None:
        """Pełny widok (z tekstem lekcji) albo kompaktowy (sama belka z typami i mapa)."""
        try:
            if pelny == self.pelny_widok:
                return
            szer = self.root.winfo_width()
            if pelny:
                self.txt.pack(fill="both", expand=True, padx=10, before=self.belka)
                self.root.geometry(f"{szer}x{self.wys_pelna}")
            else:
                self.wys_pelna = max(360, self.root.winfo_height())
                self.txt.pack_forget()
                self.root.geometry(f"{szer}x440")
            self.pelny_widok = pelny
        except Exception:
            pass

    def _zamknij(self) -> None:
        try:
            g = self.root.geometry()            # np. 400x600+1500+60
            if not self.pelny_widok:
                m = re.match(r"(\d+)x(\d+)(.*)", g)
                g = f"{m.group(1)}x{self.wys_pelna}{m.group(3)}"
            self.cfg["okno"] = g
            silnik.zapisz_ustawienia(self.cfg)
        except Exception:
            pass
        self.root.destroy()

    def pokaz_typy(self, typy: list, poprawny: str | None = None) -> None:
        """Trzy typy modelu jako paski z procentami. poprawny: kod kraju z lekcji — jego pasek jest zielony, pozostałe szare."""
        self.ostatnie_typy = (typy, poprawny)
        c = self.paski
        try:
            c.delete("all")
            typy = (typy or [])[:3]
            if not typy:
                c.config(height=1)
                return
            c.config(height=24 * len(typy) + 4)
            szer = max(220, c.winfo_width())
            x0, x1 = int(szer * 0.47), szer - 50
            for i, t in enumerate(typy):
                y = 2 + i * 24
                kolor = mapa.KOLORY[min(i, 2)]
                if poprawny:
                    kolor = KOLOR_AKCENT if t["kod"] == poprawny else "#51607f"
                nazwa = t["kraj"] if len(t["kraj"]) <= 22 else t["kraj"][:21] + "…"
                c.create_text(4, y + 10, text=f"{i + 1}. {nazwa}", anchor="w", fill=KOLOR_TEKSTU, font=("Segoe UI", 10, "bold" if i == 0 else "normal"))
                c.create_rectangle(x0, y + 4, x1, y + 16, fill="#1c2740", outline="")
                c.create_rectangle(x0, y + 4, x0 + max(3, int((x1 - x0) * t["pewnosc"] / 100)), y + 16, fill=kolor, outline="")
                c.create_text(szer - 4, y + 10, text=f"{t['pewnosc']}%", anchor="e", fill=KOLOR_TEKSTU, font=("Segoe UI", 10, "bold"))
        except Exception:
            silnik.log("BŁĄD rysowania pasków typów", blad=True)

    def _rysuj_na(self, plotno, kody: list, punkty: list, kolory: list | None, podpis: str, maly: bool = False, szeroko: bool = False, blisko: bool = False) -> None:
        """Rysuje jedną mapę na wskazanym płótnie."""
        try:
            plotno.update_idletasks()
            szer, wys = max(120, plotno.winfo_width()), max(80, plotno.winfo_height())
            p = mapa.plan(kody, punkty, szer, wys, kolory, szeroko, blisko)
            plotno.delete("all")
            for wsp, kolor in p["wielokaty"]:
                if len(wsp) >= 6:
                    plotno.create_polygon(wsp, fill=kolor, outline=mapa.KRAWEDZ, width=1)
            x0k, y0k, x1k, y1k = p["kadr"]
            for d in ([] if szeroko else [d for d in self.drogi if d.get("kod") in kody[:1]]):      # drogi, których numery widać na zrzutach
                opisana = False
                for linia in d["linie"]:
                    if not any(x0k <= lo <= x1k and y0k <= la <= y1k for la, lo in linia):
                        continue
                    wsp = [v for la, lo in linia for v in p["xy"](lo, la)]
                    if len(wsp) >= 4:
                        plotno.create_line(wsp, fill=d["kolor"], width=2 if maly else 3, capstyle="round", joinstyle="round")
                    if not opisana and not maly:
                        w_kadrze = [(la, lo) for la, lo in linia if x0k <= lo <= x1k and y0k <= la <= y1k]
                        la, lo = w_kadrze[len(w_kadrze) // 2]
                        x, y = p["xy"](lo, la)
                        t = plotno.create_text(x, y - 9, text=d["napis"], fill="#10192e", font=("Segoe UI", 8, "bold"))
                        tlo = plotno.create_rectangle(*[v + dv for v, dv in zip(plotno.bbox(t), (-3, -1, 3, 1))], fill=d["kolor"], outline="")
                        plotno.tag_raise(t, tlo)
                        opisana = True
            for la, lo in ([] if szeroko or not any(d.get("kod") in kody[:1] for d in self.drogi) else self.skrzyzowania):      # dwie widziane drogi spotykają się tutaj
                x, y = p["xy"](lo, la)
                plotno.create_text(x, y, text="★", fill="#ffffff", font=("Segoe UI", 12 if maly else 16, "bold"))
            cel = next((q for q in punkty if q.get("cel")), None)
            strzal = next((q for q in punkty if q.get("strzal")), None)
            if cel and strzal:      # przerywana linia od Twojego strzału do poprawnego miejsca
                (ax, ay), (bx, by) = p["xy"](strzal["lon"], strzal["lat"]), p["xy"](cel["lon"], cel["lat"])
                plotno.create_line(ax, ay, bx, by, fill="#ffffff", width=1 if maly else 2, dash=(4, 3))
            zajete = []          # prostokąty już narysowanych podpisów — kolejny podpis, który by na nie nachodził, pomijamy

            def napisz(x, y, tekst, kotwica, kolor, czcionka):
                t = plotno.create_text(x, y, text=tekst, anchor=kotwica, fill=kolor, font=czcionka)
                x0, y0, x1, y1 = plotno.bbox(t)
                if x0 < 0 or x1 > szer or any(x0 < b[2] and b[0] < x1 and y0 < b[3] and b[1] < y1 for b in zajete):
                    plotno.delete(t)
                    return
                zajete.append((x0 - 2, y0 - 1, x1 + 2, y1 + 1))
            if podpis:
                zajete.append((0, 0, 9 * len(podpis) + 14, 24))      # miejsce na podpis mapy w rogu
            glowne = [z for z in p["znaczniki"] if not z[5]]
            miasta = [z for z in p["znaczniki"] if z[5] is True]
            regiony = [z for z in p["znaczniki"] if z[5] == 2 and z[5] is not True]
            for x, y, napis, kolor, dy, _ in glowne:                 # najpierw najważniejsze: poprawne miejsce, region, miasto z napisu
                w_lewo = x > szer * 0.62          # przy prawej krawędzi podpis idzie w lewo od kropki, żeby się nie ucinał
                r = 4 if maly else 6
                plotno.create_oval(x - r, y - r, x + r, y + r, fill=kolor, outline="white", width=2)
                zajete.append((x - r - 2, y - r - 2, x + r + 2, y + r + 2))
                if napis and not maly:
                    napisz(x - 11 if w_lewo else x + 11, y, napis, "e" if w_lewo else "w", "#ffffff", ("Segoe UI", 9, "bold"))
            for x, y, napis, kolor, dy, _ in miasta:                 # miasta do orientacji: mała jasna kropka i podpis
                plotno.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#ffffff", outline="")
                if napis and not maly:
                    w_lewo = x > szer * 0.62
                    napisz(x - 5 if w_lewo else x + 5, y, napis, "e" if w_lewo else "w", "#e6ecf7", ("Segoe UI", 8))
            for x, y, napis, kolor, dy, _ in regiony:                # nazwy regionów (stanów, województw) jako tło
                if napis and not maly and 0 < x < szer and 0 < y < wys:
                    napisz(x, y, napis.upper(), "center", "#8fd9b3", ("Segoe UI", 7, "bold"))
            if podpis:      # podpis mapy w lewym górnym rogu, na ciemnym tle, żeby był czytelny na każdym kolorze
                czc = ("Segoe UI", 8 if maly else 9, "bold")
                t = plotno.create_text(7, 6, text=podpis, anchor="nw", fill="#ffffff", font=czc)
                x0, y0, x1, y1 = plotno.bbox(t)
                tlo = plotno.create_rectangle(x0 - 4, y0 - 2, x1 + 4, y1 + 2, fill="#0b1326", outline="")
                plotno.tag_raise(t, tlo)
        except Exception as e:
            plotno.delete("all")
            plotno.create_text(10, 10, text=f"Mapa niedostępna: {e}", anchor="nw", fill="white")

    def rysuj_mape(self, kody: list, punkty: list, podpisy: list | None = None) -> None:
        """Mapy typowanych krajów. Przy kilku typach każdy kraj ma własną mapę przybliżoną na siebie: duża dla pierwszego typu
        (z regionem i miastami z napisów), dwie małe po prawej dla drugiego i trzeciego. Przy jednym kraju (lekcja) — jedna mapa."""
        self.ostatnia_mapa = (kody, punkty, podpisy)
        podpisy = podpisy or []
        try:
            lekcja_z_miejscem = len(kody) == 1 and any(p.get("dokladny") for p in punkty)
            kilka = len(kody) >= 2 or lekcja_z_miejscem
            if kilka and not self.prawa.winfo_ismapped():
                self.prawa.pack(side="right", padx=(6, 0), before=self.plotno)
            elif not kilka and self.prawa.winfo_ismapped():
                self.prawa.pack_forget()
            self.root.update_idletasks()
        except Exception:
            kilka = False
        dokladne = [p for p in punkty if p.get("dokladny")]
        przygaszony = ["#1c6e50"]        # przy przybliżeniu kraj jest ciemniejszy, żeby miasta i punkt były czytelne
        if len(kody) == 1 and dokladne:
            # Lekcja ze znanym miejscem: duża mapa pokazuje okolicę, mała u góry — gdzie to jest w kraju, mała na dole — kraj na tle kontynentu.
            self._rysuj_na(self.plotno, kody, punkty, przygaszony, podpisy[0] if podpisy else "")
            cel = next((q for q in punkty if q.get("cel")), dokladne[0])
            punkt = [{"lat": cel["lat"], "lon": cel["lon"], "napis": "", "kolor": cel.get("kolor", "#2a7de1"), "cel": True}]
            punkt += [{"lat": q["lat"], "lon": q["lon"], "napis": "", "kolor": q["kolor"], "strzal": True} for q in punkty if q.get("strzal")]
            w_kraju = [dict(q, bez_ramki=True) if q.get("strzal") else q for q in punkt]      # daleki strzał nie rozciąga mapki kraju
            self._rysuj_na(self.plotna_male[0], kody, w_kraju, [mapa.KOLORY[0]], "w kraju", maly=True)
            self._rysuj_na(self.plotna_male[1], kody, punkt, [mapa.KOLORY[0]], "na świecie", maly=True, szeroko=True)
            return
        if not kilka:
            self._rysuj_na(self.plotno, kody, punkty, przygaszony if dokladne else None, podpisy[0] if podpisy else "")
            return
        # Przy kilku typach duża mapa pokazuje cały pierwszy kraj, a miejscowość z napisu jest na niej zaznaczona kropką —
        # bez zbliżenia, żeby było widać, gdzie w kraju to jest.
        caly_kraj = [{k: v for k, v in q.items() if k != "dokladny"} for q in punkty if not q.get("tlo")]
        self._rysuj_na(self.plotno, kody[:1], caly_kraj, [mapa.KOLORY[0]], podpisy[0] if podpisy else "")
        for i, plotno in enumerate(self.plotna_male):
            if i + 1 < len(kody):
                self._rysuj_na(plotno, [kody[i + 1]], [], [mapa.KOLORY[min(i + 1, 2)]], podpisy[i + 1] if i + 1 < len(podpisy) else "", maly=True)
            else:
                plotno.delete("all")

    @staticmethod
    def _regiony_w_okolicy(kod: str, lat: float, lon: float) -> list:
        """Nazwy regionów kraju (stanów, województw) w pobliżu punktu — jako tło przybliżonej mapy, żeby było wiadomo, gdzie jesteśmy."""
        try:
            import json
            if "regiony" not in silnik_lokalny._stan:
                silnik_lokalny._stan["regiony"] = json.loads((silnik.katalog_zasobow() / "regiony.json").read_text(encoding="utf-8"))
            lista = silnik_lokalny._stan["regiony"].get(kod) or []
            blisko = sorted((r for r in lista if abs(r[2] - lat) < 3.2 and abs(r[3] - lon) < 4.8), key=lambda r: (r[2] - lat) ** 2 + (r[3] - lon) ** 2)
            return [{"lat": r[2], "lon": r[3], "napis": r[1], "kolor": "#8fd9b3", "tlo": 2} for r in blisko[:8]]
        except Exception:
            return []

    @staticmethod
    def _punkty_mapy(regiony: list, napisy: list) -> list:
        pkt = [{"lat": r["lat"], "lon": r["lon"], "napis": f"{r['region'].replace('województwo ', 'woj. ')} {r['pewnosc']}%", "kolor": "#f2a516"} for r in regiony[:1]]
        pkt += [{"lat": n["miasto"]["lat"], "lon": n["miasto"]["lon"], "napis": n["miasto"]["nazwa"], "kolor": "#e5484d", "dokladny": True} for n in napisy if n.get("miasto")]
        if any(p.get("dokladny") for p in pkt):    # miasto z napisu: przybliżamy na nie i zostawiamy tylko region, który jest blisko
            m = next(p for p in pkt if p.get("dokladny"))
            pkt = [p for p in pkt if p.get("dokladny") or (abs(p["lat"] - m["lat"]) < 1.5 and abs(p["lon"] - m["lon"]) < 2)]
            pkt = [p for p in pkt if not p.get("dokladny") or (abs(p["lat"] - m["lat"]) < 3 and abs(p["lon"] - m["lon"]) < 4)]
            try:
                pkt += [t for t in wynik_mapa.miasta_w_okolicy(m["lat"], m["lon"]) if abs(t["lat"] - m["lat"]) + abs(t["lon"] - m["lon"]) > 0.2]
            except Exception:
                pass
        return pkt

    def _zaznaczenia(self, widoki: list, napisy: list) -> tuple[list, list]:
        """Co podświetlić na zrzutach: numery dróg (żółte) i napisy, które coś mówią o kraju (czerwone).
        Zwraca (zaznaczenia [{obraz, ramka, napis, kolor}], numery dróg)."""
        zazn, numery = [], []
        try:
            for sn in silnik_lokalny.surowe_napisy(widoki):
                for n in drogi.numery([sn["napis"]]):
                    if n not in numery:
                        numery.append(n)
                    if sn.get("ramka"):
                        zazn.append({"obraz": sn["obraz"], "ramka": sn["ramka"], "napis": "droga " + drogi.ladnie(n), "kolor": "#ffd23f"})
        except Exception:
            silnik.log("BŁĄD przy szukaniu numerów dróg", blad=True)
        for n in napisy or []:
            if n.get("ramka") is not None:
                zazn.append({"obraz": n.get("obraz", 0), "ramka": n["ramka"], "napis": n["napis"], "kolor": "#ff5a5f"})
        return zazn, numery[:3]

    def pokaz_podglad(self, widoki: list, zazn: list) -> None:
        """Miniatura zrzutu, na którym program coś odczytał, z ramkami wokół tych napisów. Bez zaznaczeń podgląd znika."""
        try:
            from PIL import ImageDraw, ImageTk
            if not zazn or not widoki:
                self.podglad_dane = None
                if self.ramka_podgladu.winfo_ismapped():
                    self.ramka_podgladu.pack_forget()
                return
            ile = {}
            for z in zazn:
                ile[z["obraz"]] = ile.get(z["obraz"], 0) + 1
            nr = max(ile, key=lambda i: (ile[i], i))             # zrzut z największą liczbą zaznaczeń (przy remisie — najnowszy)
            img = widoki[min(nr, len(widoki) - 1)].convert("RGB").copy()
            rys = ImageDraw.Draw(img)
            gr = max(4, img.width // 300)
            for z in [z for z in zazn if z["obraz"] == nr]:
                x0, y0, x1, y1 = z["ramka"]
                m = max(10, img.width // 120)
                for g in range(gr):
                    rys.rectangle((x0 - m - g, y0 - m - g, x1 + m + g, y1 + m + g), outline=z["kolor"])
            mini = img.copy()
            mini.thumbnail((250, 141))
            self.podglad_dane = (img, ImageTk.PhotoImage(mini), [z for z in zazn if z["obraz"] == nr])
            self.podglad.config(image=self.podglad_dane[1])
            opis = "Na zrzucie zaznaczyłem:\n" + "\n".join(dict.fromkeys(("🟨 " if z["kolor"] == "#ffd23f" else "🟥 ") + z["napis"][:26] for z in zazn if z["obraz"] == nr))
            self.podglad_opis.config(text=opis + "\n(kliknij obrazek, by powiększyć)")
            if not self.ramka_podgladu.winfo_ismapped():
                self.ramka_podgladu.pack(fill="x", padx=10, pady=(6, 0), before=self.ramka_map)
                if not self.pelny_widok and self.root.winfo_height() < 590:      # w widoku kompaktowym robimy miejsce na miniaturę
                    self.root.geometry(f"{self.root.winfo_width()}x590")
        except Exception:
            silnik.log("BŁĄD podglądu zrzutu", blad=True)

    def _duzy_podglad(self) -> None:
        if not self.podglad_dane:
            return
        try:
            from PIL import ImageDraw, ImageTk
            img = self.podglad_dane[0].copy()
            szer = min(1280, int(self.root.winfo_screenwidth() * 0.62))
            sk = szer / img.width
            img = img.resize((szer, int(img.height * sk)))
            rys = ImageDraw.Draw(img)
            try:
                from PIL import ImageFont
                czc = ImageFont.truetype("segoeuib.ttf", 15)
            except Exception:
                czc = None
            for z in self.podglad_dane[2]:           # podpisy przy ramkach
                x0, y0 = z["ramka"][0] * sk, z["ramka"][1] * sk
                t = z["napis"][:30]
                x, y = max(2, x0 - 8), max(2, y0 - 34)
                rys.rectangle((x, y, x + (9 if czc else 7) * len(t) + 12, y + 22), fill=z["kolor"])
                rys.text((x + 6, y + (2 if czc else 5)), t, fill="#10192e", font=czc)
            okno = tk.Toplevel(self.root)
            okno.title("Zrzut z zaznaczeniami — kliknij, żeby zamknąć")
            okno.attributes("-topmost", True)
            okno.configure(bg=KOLOR_TLA)
            foto = ImageTk.PhotoImage(img)
            et = tk.Label(okno, image=foto, bd=0, cursor="hand2")
            et.image = foto
            et.pack()
            et.bind("<Button-1>", lambda _: okno.destroy())
            okno.bind("<Escape>", lambda _: okno.destroy())
            self._ukryj_przed_zrzutem(okno)
        except Exception:
            silnik.log("BŁĄD dużego podglądu", blad=True)

    def _szukaj_drog(self, nr: int, kod: str, numery: list, okolica: tuple | None = None) -> None:
        """W tle pobiera przebieg dróg o widzianych numerach i dorysowuje je na mapach (jeśli to wciąż ta sama analiza)."""
        if not numery or not kod:
            return

        def praca():
            kolory = ["#ffd23f", "#ff8fd0", "#7fe0ff"]
            znalezione = []
            for i, n in enumerate(numery):
                linie = drogi.pobierz(kod, n, okolica)
                if linie:
                    znalezione.append({"numer": n, "napis": drogi.ladnie(n), "linie": linie, "kolor": kolory[i % 3], "kod": kod})
            if nr != self.nr_analizy:
                return
            krz = drogi.skrzyzowania(znalezione[0]["linie"], znalezione[1]["linie"]) if len(znalezione) >= 2 else []
            brak = [drogi.ladnie(n) for n in numery if n not in [z["numer"] for z in znalezione]]

            def pokaz():
                if nr != self.nr_analizy:
                    return
                self.drogi, self.skrzyzowania = znalezione, krz
                if self.ostatnia_mapa:
                    self.rysuj_mape(*self.ostatnia_mapa)
                try:
                    self.txt.config(state="normal")
                    if znalezione:
                        self.txt.insert("end", "\n🛣 Na mapie zaznaczyłem: " + ", ".join(z["napis"] for z in znalezione) + (" · ★ = miejsce, gdzie te drogi się spotykają" if krz else ""), "akc")
                    if brak:
                        self.txt.insert("end", "\nNie znalazłem w tym kraju drogi: " + ", ".join(brak) + " (zły odczyt, inny kraj albo brak internetu).", "szary")
                    self.txt.config(state="disabled")
                except Exception:
                    pass
            self.kolejka.put(("akcja", pokaz))
        threading.Thread(target=praca, daemon=True).start()

    def _odswiez_status(self) -> None:
        on = self.cfg.get("podpowiedzi")
        self.lbl_tryb.config(text=("💡 podpowiedzi WŁ." if on else "🎓 tylko nauka"), fg=(KOLOR_AKCENT if on else KOLOR_SZARY))
        self.btn_analiza.config(state=("normal" if on else "disabled"))
        k = self.silnik.koszt
        self.lbl_koszt.config(text=("darmowy · 0 zł" + (" · " + self.pamiec if self.pamiec else "")) if self.lokalny else f"{k.wywolania} analiz · ~{k.pln:.2f} zł")

    def _ukryj_przed_zrzutem(self, okno, glowne: bool = False) -> None:
        """Prosi Windows, żeby pomijał to okienko przy zrzutach ekranu — inaczej asystent czytałby własne napisy."""
        ok = False
        try:
            import ctypes
            okno.update_idletasks()
            uchwyt = ctypes.windll.user32.GetParent(okno.winfo_id()) or okno.winfo_id()
            ok = bool(ctypes.windll.user32.SetWindowDisplayAffinity(uchwyt, 0x11))
        except Exception:
            ok = False
        if glowne:
            self.niewidoczne = ok
            silnik.log(f"okienko pomijane przy zrzutach: {ok}" + ("" if ok else " — będzie zamalowywane na zrzucie"))

    def _sledz_okno(self) -> None:
        """Zapamiętuje położenie okienek asystenta (główne i pytanie o kraj), żeby móc je zamalować na zrzucie."""
        try:
            okna = [self.root] + [o for o in (self.okno_rundy, getattr(self, "okno_ustawien", None)) if o is not None and o.winfo_exists()]
            self.prostokaty = [(o.winfo_rootx() - 10, o.winfo_rooty() - 40, o.winfo_rootx() + o.winfo_width() + 10, o.winfo_rooty() + o.winfo_height() + 10) for o in okna]
        except Exception:
            pass
        self.root.after(500, self._sledz_okno)

    def _zrzut(self):
        return silnik.zrob_zrzut(self.cfg.get("monitor", 1), None if self.niewidoczne else self.prostokaty)

    def _pojedynek(self, img) -> bool:
        # gdy okienko jest zamalowywane, może zasłaniać jeden z pasków życia — wtedy wystarcza drugi
        return silnik.czy_pojedynek(img, jeden_pasek=not self.niewidoczne)

    def _otworz_log(self) -> None:
        try:
            import os
            silnik.log("otwarto log z okienka")
            os.startfile(silnik.katalog_aplikacji() / "log.txt")
        except Exception:
            pass

    def _otworz_pamiec(self) -> None:
        try:
            import os
            os.startfile(silnik.katalog_aplikacji() / "pamiec_karty.txt")
        except Exception:
            pass

    def _petla_pamieci(self) -> None:
        """Co 5 sekund sprawdza pamięć karty graficznej: pokazuje ją na dole okienka i dopisuje do pliku pamiec_karty.txt."""
        plik = silnik.katalog_aplikacji() / "pamiec_karty.txt"
        try:
            plik.write_text("godzina;karta_zajete_MB;karta_cala_MB;asystent_MB;ekran;asystent_liczy\n", encoding="utf-8")
        except Exception:
            pass
        while True:
            try:
                m = silnik_lokalny.pamiec_karty_mb() if self.lokalny else None
                nowa = f"karta {m[0] / 1024:.1f}/{m[1] / 1024:.1f} GB" if m else ""
                if nowa != self.pamiec:
                    self.pamiec = nowa
                    self.kolejka.put(("akcja", self._odswiez_status))
                if m:
                    with open(plik, "a", encoding="utf-8") as f:
                        f.write(f"{time.strftime('%H:%M:%S')};{m[0]};{m[1]};{m[2]};{self.ostatni_ekran or '-'};{'tak' if self.zajety else 'nie'}\n")
            except Exception:
                pass
            time.sleep(5)

    def pisz(self, czesci: list[tuple[str, str]]) -> None:
        self.txt.config(state="normal")
        self.txt.delete("1.0", "end")
        for tekst, tag in czesci:
            self.txt.insert("end", tekst, tag or ())
        self.txt.config(state="disabled")

    # ───────────── skróty globalne ─────────────
    def _podepnij_skroty(self) -> None:
        """Globalne skróty (klawisze i przyciski myszy) działające także, gdy aktywna jest gra."""
        akcje = {"skrot_analiza": self.analiza, "skrot_podpowiedzi": self.przelacz_podpowiedzi, "skrot_koniec_rundy": self.koniec_rundy}
        bledy = []
        try:
            import keyboard
        except Exception as e:
            keyboard = None
            bledy.append(f"klawiatura: {e}")
        try:
            import mouse
        except Exception as e:
            mouse = None
            bledy.append(f"mysz: {e}")
        # zdejmujemy tylko skróty, które sami wcześniej podpięliśmy (po zmianie w ustawieniach)
        for rodzaj, uchwyt in getattr(self, "_podpiete", []):
            try:
                (keyboard.remove_hotkey if rodzaj == "k" else mouse.unhook)(uchwyt)
            except Exception:
                pass
        self._podpiete = []
        for nazwa, fn in akcje.items():
            skrot = str(self.cfg.get(nazwa, "")).strip().lower()
            wywolaj = (lambda f=fn, n=nazwa: (silnik.log(f"naciśnięto skrót {n}"), self.kolejka.put(("akcja", f))))
            try:
                if skrot.startswith("mysz:"):
                    if mouse:
                        self._podpiete.append(("m", mouse.on_button(wywolaj, buttons=(skrot[5:],), types=("down",))))
                elif skrot and keyboard:
                    self._podpiete.append(("k", keyboard.add_hotkey(skrot, wywolaj)))
            except Exception as e:
                bledy.append(f"{skrot}: {e}")
        silnik.log(f"skróty: podpięte {len(self._podpiete)} z {len(akcje)} · " + ", ".join(f"{n}={self.cfg.get(n)!r}" for n in akcje) + (f" · błędy: {bledy}" if bledy else ""))
        if bledy:  # brak uprawnień lub biblioteki — zostają przyciski w okienku
            self.root.after(500, lambda: self.pisz([("Część skrótów niedostępna: ", "b"), ("; ".join(bledy), ""), ("\nUżywaj przycisków w okienku.", "szary")]))

    def nazwa_skrotu(self, nazwa: str) -> str:
        return self._opis_skrotu(str(self.cfg.get(nazwa, "")).lower())

    @staticmethod
    def _opis_skrotu(wartosc: str) -> str:
        """Nazwa skrótu pokazywana w ustawieniach (np. „F8”, „Mysz: boczny 1”, „Klawisz: f13”)."""
        return next((n for n, v in SKROTY.items() if v == wartosc), f"Klawisz: {wartosc}")

    @staticmethod
    def _wartosc_skrotu(opis: str) -> str:
        if opis in SKROTY:
            return SKROTY[opis]
        return opis[9:].strip().lower() if opis.startswith("Klawisz: ") else ""

    def _nagraj_skrot(self, zm, przycisk) -> None:
        """Czeka na naciśnięcie klawisza albo przycisku myszy i wpisuje go jako skrót."""
        stan = {"koniec": False, "k": None, "m": None}
        try:
            import keyboard
        except Exception:
            keyboard = None
        try:
            import mouse
        except Exception:
            mouse = None
        if not keyboard and not mouse:
            messagebox.showwarning("GeoMeta", "Nagrywanie skrótów nie jest dostępne na tym komputerze.")
            return
        przycisk.config(text="Naciśnij klawisz lub przycisk myszy…", state="disabled")

        def zakoncz(wartosc):
            if stan["koniec"]:
                return
            stan["koniec"] = True

            def w_oknie():   # wykonywane w głównym wątku okienka
                for lib, uchwyt in ((keyboard, stan["k"]), (mouse, stan["m"])):
                    try:
                        if lib and uchwyt:
                            lib.unhook(uchwyt)
                    except Exception:
                        pass
                try:
                    if wartosc:
                        zm.set(self._opis_skrotu(wartosc))
                    przycisk.config(text="⏺ Nagraj", state="normal")
                except tk.TclError:
                    pass          # okno ustawień zostało już zamknięte
            self.kolejka.put(("akcja", w_oknie))

        def klawisz(zd):
            if zd.event_type == "down" and zd.name and zd.name != "unknown":
                zakoncz(zd.name.lower())

        def mysz(zd):
            # lewy i prawy przycisk zostają dla gry; przypisać można środkowy i boczne
            if getattr(zd, "event_type", "") == "down" and getattr(zd, "button", "") in ("x", "x2", "middle"):
                zakoncz("mysz:" + zd.button)
        try:
            if keyboard:
                stan["k"] = keyboard.hook(klawisz)
            if mouse:
                stan["m"] = mouse.hook(mysz)
        except Exception as e:
            zakoncz("")
            messagebox.showwarning("GeoMeta", f"Nie udało się nagrać skrótu: {e}")
            return
        self.root.after(10000, lambda: zakoncz(""))   # po 10 s bez naciśnięcia nagrywanie się wyłącza

    def _petla_w_tle(self) -> None:
        """Analiza w tle: w trakcie rundy liczy zawczasu widoki, które wejdą do lekcji, żeby po rundzie nie trzeba było czekać."""
        ostatnie, bledy = (), 0
        while True:
            time.sleep(4)
            try:
                if not (self.lokalny and self.cfg.get("w_tle", True)) or self.zajety or self.ostatni_ekran != "runda" or self.runda_zamknieta:
                    continue
                if "model" not in silnik_lokalny._stan:      # model jeszcze się wczytuje
                    continue
                wybrane = silnik.wybierz_rozne(list(self.widoki), 6)
                klucz = tuple(id(w) for w in wybrane)
                if not wybrane or klucz == ostatnie:
                    continue
                start = time.time()
                silnik_lokalny.przygotuj_widoki(wybrane)
                ostatnie = klucz
                if time.time() - start > 0.3:
                    silnik.log(f"analiza w tle: {len(wybrane)} widoków przygotowanych w {time.time() - start:.1f} s")
            except Exception:
                bledy += 1
                if bledy <= 3:
                    silnik.log("BŁĄD analizy w tle", blad=True)

    def _rozpoznaj_ekran(self, zrzut) -> str:
        """'runda', 'wynik', 'podsumowanie' albo 'mapa' (mapa otwarta w trakcie rundy — taki zrzut pomijamy).

        Koniec rundy poznajemy po stałych elementach ekranu wyniku: w pojedynku to fioletowy pasek u góry (robi to rodzaj_ekranu),
        w zwykłej grze — pasek na dole z czasem, odległością i zielonym przyciskiem NEXT. Wygląd pinezki zmienia się między
        trybami gry, więc na nim się już nie opieramy.
        """
        ekran = silnik.rodzaj_ekranu(zrzut)
        if ekran in ("mapa", "runda") and silnik.pasek_wyniku(zrzut):
            return "wynik"
        return ekran

    def _petla_zrzutow(self) -> None:
        ostatni_log, bledy, z_rzedu = 0.0, 0, 0
        podsum_z_rzedu, zalogowany = 0, self.ostatni_ekran
        zapas, zapas_czas = [], 0.0          # widoki skasowane przy „nowej rundzie” — na wypadek, gdyby to jednak nie była nowa runda
        while True:
            try:
                if not self.zajety:
                    zrzut = self._zrzut()
                    ekran = self._rozpoznaj_ekran(zrzut)
                    if self._pojedynek(zrzut):
                        self.pojedynek_czas = time.time()
                    if ekran != zalogowany:      # każdą zmianę ekranu zapisujemy raz (także otwarcie mapy w rundzie)
                        silnik.log(f"ekran: {zalogowany} → {ekran} · zrzut {zrzut.size[0]}x{zrzut.size[1]} · widoków {len(self.widoki)} · pojedynek {self._pojedynek(zrzut)}")
                        zalogowany = ekran
                    elif time.time() - ostatni_log > 30:   # co pół minuty znak życia
                        ostatni_log = time.time()
                        silnik.log(f"pętla zrzutów działa · ekran {ekran} · widoków {len(self.widoki)} · {self.pamiec or 'karta: brak odczytu'}")
                    if ekran == "runda":
                        z_rzedu += 1
                        if self.runda_zamknieta and z_rzedu >= 2:
                            # zapas tylko wtedy, gdy dla tych widoków NIE było jeszcze lekcji (czyli mogły zostać skasowane przez pomyłkę);
                            # po zwykłej, zakończonej rundzie stare widoki nie mogą wrócić do następnej
                            zapas, zapas_czas = ([] if self.lekcja_ruszyla else list(self.widoki)), time.time()
                            self.lekcja_ruszyla = False
                            self.widoki.clear()   # po wyniku lub podsumowaniu zaczęła się nowa runda
                            self.runda_zamknieta = False
                            silnik.log("nowa runda — widoki wyczyszczone")
                        odcisk = silnik.podpis_klatki(zrzut)
                        # do widoków trafiają tylko czyste zrzuty z ulicy (druga klatka z rzędu, bez dużej mapy), wyraźnie różne od poprzedniego
                        if z_rzedu >= 2 and silnik.czysty_widok(zrzut) and (not self.widoki or silnik.roznica_klatek(odcisk, self.widoki[-1][1]) > 9):
                            self.widoki.append((zrzut, odcisk))
                    else:
                        z_rzedu = 0
                    # Fioletowy ekran trwa sekundę–dwie także tuż przed wynikiem rundy (przejście), więc rundę zamyka dopiero
                    # dłuższe podsumowanie (4 zrzuty z rzędu), a nie pojedyncze mignięcie.
                    podsum_z_rzedu = podsum_z_rzedu + 1 if ekran == "podsumowanie" else 0
                    if podsum_z_rzedu >= 4:
                        self.runda_zamknieta = True
                    elif ekran == "wynik" and self.ostatni_ekran != "wynik" and not self.runda_zamknieta:
                        if len(self.widoki) < 2 and len(zapas) >= 2 and time.time() - zapas_czas < 40:
                            # widoki skasowano chwilę temu przez pomyłkę (mignięcie ekranu przed wynikiem) — przywracamy je
                            silnik.log(f"przywracam {len(zapas)} widoków skasowanych {time.time() - zapas_czas:.0f} s temu")
                            self.widoki.extend(zapas)
                            zapas = []
                        if self.lokalny and self.cfg.get("auto_koniec", True) and len(self.widoki) >= 1:
                            self.runda_zamknieta = True
                            self.lekcja_ruszyla = True
                            silnik.log("wykryto ekran wyniku → uruchamiam lekcję")
                            # Zrzuty wyniku łapie ta pętla (od razu i po 3 s, gdy mapa skończy się animować), a lekcja liczy się obok.
                            # Dzięki temu szybkie przejście do następnej rundy nie gubi wyniku.
                            self.zrzuty_wyniku = [zrzut]
                            self.kolejka.put(("akcja", lambda: self.koniec_rundy_lokalnie(auto=True)))
                            time.sleep(3)
                            pozniej = self._zrzut()
                            if self._rozpoznaj_ekran(pozniej) == "wynik":
                                self.zrzuty_wyniku.append(pozniej)
                            else:
                                silnik.log("po 3 s ekranu wyniku już nie było — użyję pierwszego zrzutu")
                            self.zrzuty_wyniku.append(None)     # znak dla lekcji: więcej zrzutów nie będzie
                        else:
                            self.runda_zamknieta = True
                            silnik.log(f"ekran wyniku, ale lekcja nie ruszyła: tryb lokalny {self.lokalny}, auto_koniec {self.cfg.get('auto_koniec', True)}, widoków {len(self.widoki)}")
                    if ekran != "mapa":      # mapa otwarta w trakcie rundy niczego nie zmienia
                        self.ostatni_ekran = ekran
            except Exception:
                bledy += 1
                if bledy <= 5 or bledy % 50 == 0:
                    silnik.log(f"BŁĄD w pętli zrzutów (nr {bledy})", blad=True)
            time.sleep(max(1, int(self.cfg.get("co_ile_s", 2))))

    def _obsluz_kolejke(self) -> None:
        try:
            while True:
                rodzaj, dane = self.kolejka.get_nowait()
                if rodzaj == "akcja":
                    try:
                        dane()
                    except Exception:
                        silnik.log("BŁĄD", blad=True)
                elif rodzaj == "pisz":
                    self.pisz(dane)
                    self._odswiez_status()
        except queue.Empty:
            pass
        self.root.after(150, self._obsluz_kolejke)

    def _w_tle(self, fn) -> None:
        if self.zajety:
            return
        self.zajety = True

        def praca():
            start = time.time()
            try:
                fn()
                silnik.log(f"praca w tle zakończona po {time.time() - start:.1f} s")
            except Exception as e:
                silnik.log("BŁĄD", blad=True)
                self.kolejka.put(("pisz", [("Błąd: ", "b"), (str(e), "")]))
            finally:
                self.zajety = False
        threading.Thread(target=praca, daemon=True).start()

    # ───────────── akcje ─────────────
    def przelacz_podpowiedzi(self) -> None:
        self.cfg["podpowiedzi"] = not self.cfg.get("podpowiedzi")
        silnik.zapisz_ustawienia(self.cfg)
        self._odswiez_status()
        self.pisz([("Podpowiedzi " + ("włączone 💡" if self.cfg["podpowiedzi"] else "wyłączone"), "akc"),
                   ("\nW trybach rankingowych (Duels, Battle Royale) podpowiedzi są blokowane automatycznie.", "szary")])

    def analiza(self) -> None:
        if not self.cfg.get("podpowiedzi"):
            self.pisz([("Podpowiedzi są wyłączone. ", "b"), (f"Włącz je klawiszem {self.nazwa_skrotu('skrot_podpowiedzi')}.", "")])
            return
        if self.lokalny:
            return self.analiza_lokalna()
        # drugie naciśnięcie po analizie = odkryj kraje
        if self.ostatnia_analiza and not self.odkryte and time.time() - self.ostatnia_analiza.get("_czas", 0) < 120:
            self.odkryte = True
            self._pokaz_analize(self.ostatnia_analiza)
            return
        self.pisz([("Analizuję widok…", "szary")])

        def praca():
            zrzut = self._zrzut()
            wynik = self.silnik.analizuj(zrzut)
            wynik["_czas"] = time.time()
            self.ostatnia_analiza, self.odkryte = wynik, False
            self.kolejka.put(("akcja", lambda: self._pokaz_analize(wynik)))
        self._w_tle(praca)

    def analiza_lokalna(self) -> None:
        """Darmowa podpowiedź: model lokalny + reguły GeoMeta. W pojedynkach (Duels) zablokowana."""
        if self.zajety:
            return
        try:
            zrzut = self._zrzut()
        except Exception as e:
            self.pisz([("Błąd zrzutu ekranu: ", "b"), (str(e), "")])
            return
        if self._pojedynek(zrzut) or any(self._pojedynek(w[0]) for w in list(self.widoki)[-2:]) or time.time() - self.pojedynek_czas < 30:
            silnik.log("analiza: wykryto pojedynek — podpowiedź zablokowana")
            self.pisz([("Pojedynek wykryty 🔒", "akc"), ("\nPodpowiedzi są tu zablokowane. Po rundzie dostaniesz lekcję.", "")])
            return
        if silnik.rodzaj_ekranu(zrzut) != "runda":
            silnik.log(f"analiza: zrzut {zrzut.size} nie wygląda na rundę (rozpoznano: {silnik.rodzaj_ekranu(zrzut)})")
            self.pisz([("To nie wygląda na widok z rundy.", "szary")])
            return
        self.pisz([("Analizuję widok (model lokalny)…", "szary")])
        widoki = silnik.wybierz_rozne([*self.widoki, (zrzut, silnik.podpis_klatki(zrzut))], 4)

        def praca():
            typy = silnik_lokalny.typuj(widoki, 3)
            widziane = silnik_lokalny.sprawdz_reguly(widoki)
            czesci = []
            napisy = silnik_lokalny.ostatnie_napisy()
            if napisy:
                czesci += [("Odczytane napisy:\n", "b")] + [(f" • „{n['napis']}” ({n['powod']}) → {n['kraje']}\n", "") for n in napisy]
            if widziane:
                czesci += [("Zauważone na zrzutach:\n", "b")] + [(f" • {w['widac']} ({w['pewnosc']}%) → {w['regula']}\n", "") for w in widziane]
            czesci.append(("\nNajbardziej prawdopodobne:\n", "b"))
            for nr, t in enumerate(typy):
                czesci.append((f" {t['kraj']} — {t['pewnosc']}%\n", "akc"))
                # dlaczego ten kraj: reguły z poradników (meta GeoGuessr), które najlepiej pasują do widoków; najwięcej dla pierwszego typu
                try:
                    reguly = silnik_lokalny.pasujace_reguly(widoki, t["kod"], 3 if nr == 0 else 1)
                except Exception:
                    silnik.log("BŁĄD przy dobieraniu reguł", blad=True)
                    reguly = []
                czesci += [(f"   • {r if len(r) <= 230 else r[:227].rsplit(' ', 1)[0] + '…'}\n", "") for r in reguly]
            regiony = silnik_lokalny.typuj_region(widoki, typy[0]["kod"], 2) if typy else []
            podpisy = [f"{i + 1}. {t['kraj']} {t['pewnosc']}%" for i, t in enumerate(typy)]
            self.nr_analizy += 1
            nr = self.nr_analizy
            self.drogi, self.skrzyzowania = [], []
            zazn, numery_drog = self._zaznaczenia(widoki, napisy)
            self.kolejka.put(("akcja", lambda: self.pokaz_podglad(widoki, zazn)))
            if numery_drog and typy:
                czesci.insert(0, ("Numery dróg na zrzutach: " + ", ".join(drogi.ladnie(n) for n in numery_drog) + " — szukam ich na mapie…\n", "b"))
            self.kolejka.put(("akcja", lambda: self.rysuj_mape([t["kod"] for t in typy], self._punkty_mapy(regiony, napisy), podpisy)))
            belka = "   ".join(f"{i + 1}. {t['kraj']} {t['pewnosc']}%" for i, t in enumerate(typy))
            self.kolejka.put(("akcja", lambda: (self.belka.config(text=""), self.pokaz_typy(typy))))     # okno nie zmienia już samo rozmiaru; ↕ przełącza ręcznie
            dodatki = silnik_lokalny.ostatnie_dodatki()
            if dodatki:
                czesci += [("\nDodatkowe reguły:\n", "b")] + [(f" • {d}\n", "") for d in dodatki]
            if regiony:
                czesci.append(("\nRegion (orientacyjnie): " + ", ".join(f"{r['region']} {r['pewnosc']}%" for r in regiony), "szary"))
            self.kolejka.put(("pisz", czesci))
            if numery_drog and typy:      # po wypisaniu tekstu, żeby dopisek o drogach nie został skasowany
                self._szukaj_drog(nr, typy[0]["kod"], numery_drog)
        self._w_tle(praca)

    def _pokaz_analize(self, w: dict) -> None:
        self._odswiez_status()
        if w.get("tryb_rankingowy"):
            self.pisz([("Tryb rankingowy wykryty 🔒", "akc"), ("\nPodpowiedzi są tu zablokowane. Po rundzie naciśnij "
                       f"{self.nazwa_skrotu('skrot_koniec_rundy')}, żeby się z niej nauczyć.", "")])
            return
        czesci = [("👀 Na co spojrzeć: ", "akc"), (w.get("gdzie_patrzec", "") + "\n", "")]
        if w.get("widoczne_wskazowki"):
            czesci += [("\nWidoczne wskazówki:\n", "b")] + [(f" • {x}\n", "") for x in w["widoczne_wskazowki"]]
        if self.odkryte:
            czesci.append(("\nNajbardziej prawdopodobne:\n", "b"))
            for k in w.get("kandydaci", [])[:3]:
                czesci += [(f" {k['kraj']} — {k['pewnosc']}%\n", "akc"), (f"   {k['dlaczego']}\n", "")]
        else:
            czesci.append((f"\nNaciśnij {self.nazwa_skrotu('skrot_analiza')} jeszcze raz, żeby zobaczyć kraje.", "szary"))
        self.pisz(czesci)

    def koniec_rundy(self) -> None:
        if self.lokalny:
            return self.koniec_rundy_lokalnie()
        self.pisz([("Uczę się z tej rundy…", "szary")])
        widoki = silnik.wybierz_rozne(list(self.widoki), 2)

        def praca():
            wynik = self._zrzut()
            lekcja = self.silnik.lekcja(widoki, wynik)
            wpis = silnik.zapisz_runde(lekcja, widoki, wynik)
            self.widoki.clear()
            self.ostatnia_analiza = None
            info = ""
            if self.cfg.get("sync_url") and self.cfg.get("sync_token"):
                try:
                    synchronizacja.wyslij_runde(self.cfg, wpis)
                    info = "☁ zapisano w twoim koncie GeoMeta"
                except Exception as e:
                    info = f"☁ nie udało się wysłać ({e}) — zapisano lokalnie"
            czesci = [(("✅ " if lekcja.get("trafiony_kraj") else "❌ ") + f"{lekcja.get('poprawny_kraj', '?')}", "akc"),
                      (f"  {lekcja.get('miejsce', '')}\n", "szary"),
                      (f"Twój strzał: {lekcja.get('twoj_strzal', '?')}\n\n", ""),
                      (lekcja.get("lekcja", "") + "\n", "")]
            if lekcja.get("przeoczone"):
                czesci += [("\nZapamiętaj:\n", "b")] + [(f" • {x}\n", "") for x in lekcja["przeoczone"]]
            if info:
                czesci.append(("\n" + info, "szary"))
            self.kolejka.put(("pisz", czesci))
        self._w_tle(praca)

    def koniec_rundy_lokalnie(self, wynik=None, auto: bool = False) -> None:
        """Tryb darmowy: poprawny kraj odczytywany z mapy wyniku.

        auto=True (program sam wykrył ekran wyniku): nic nie trzeba klikać — gdy mapy nie da się pewnie odczytać, zostaje tylko krótka informacja.
        auto=False (F10 / przycisk): gdy wynik jest niepewny, pojawia się pytanie o kraj.
        """
        if self.zajety and auto:
            silnik.log("lekcja nie ruszyła: asystent był zajęty inną analizą — spróbuję za chwilę")
            self.root.after(1500, lambda: self.koniec_rundy_lokalnie(auto=True) if self.zrzuty_wyniku else None)
            return
        if self.zajety or (self.okno_rundy is not None and self.okno_rundy.winfo_exists()):
            return
        widoki = silnik.wybierz_rozne(list(self.widoki), 6)
        silnik.log(f"koniec rundy (lokalnie, {'sam' if auto else 'F10'}): widoków zapamiętanych {len(self.widoki)}, do analizy {len(widoki)}")
        start = time.time()
        if not auto:
            if self.niepewny and time.time() - self.niepewny[0] < 180:
                # chwilę temu program sam próbował odczytać tę rundę i nie był pewny — pytamy o kraj, zachowując tamten zrzut i odległość
                _, widoki_n, wynik_n, odczyt_n, typy_n = self.niepewny
                silnik.log("koniec rundy (F10): pytam o kraj, korzystam z odczytu sprzed chwili")
                return self._pytaj_o_kraj(widoki_n, wynik_n, odczyt_n, typy_n)
            try:
                wynik = self._zrzut()
            except Exception as e:
                self.pisz([("Błąd zrzutu ekranu: ", "b"), (str(e), "")])
                return
            ekran = self._rozpoznaj_ekran(wynik)
            if not (self.cfg.get("auto_kraj", True) and silnik_lokalny.napisy_dostepne() and ekran in ("wynik", "mapa")):
                silnik.log(f"koniec rundy: pytam o kraj ręcznie · auto_kraj {self.cfg.get('auto_kraj', True)} · czytanie napisów {silnik_lokalny.napisy_dostepne()} · ekran {ekran}")
                return self._pytaj_o_kraj(widoki, wynik)
        self.pisz([("Czytam mapę wyniku…", "szary")])

        def praca():
            nonlocal wynik
            # widoki z rundy liczymy od razu — w tym czasie mapa wyniku kończy się animować
            typy = silnik_lokalny.typuj(widoki, 3) if widoki else []
            if auto:
                while time.time() - start < 6 and (not self.zrzuty_wyniku or self.zrzuty_wyniku[-1] is not None):
                    time.sleep(0.1)      # czekamy, aż pętla złapie zrzut po 3 s
                zlapane = [z for z in self.zrzuty_wyniku if z is not None]
                if not zlapane:
                    silnik.log("brak zrzutu wyniku — lekcja przerwana")
                    return
                wynik = zlapane[-1]      # najpóźniejszy: mapa już stoi, widać pinezkę i odległość
                silnik.log(f"zrzutów wyniku: {len(zlapane)}, do odczytu biorę {'późniejszy' if len(zlapane) > 1 else 'pierwszy'}")
            try:
                odczyt = wynik_mapa.odczytaj(wynik, [t["kod"] for t in typy], bool(self.cfg.get("flaga_kraju", False))) if self.cfg.get("auto_kraj", True) and silnik_lokalny.napisy_dostepne() else None
            except Exception:
                silnik.log("BŁĄD odczytu mapy wyniku", blad=True)
                odczyt = None
            silnik.log(f"typy modelu: {typy} · odczyt mapy: {odczyt}")
            if odczyt and odczyt.get("pewny"):
                self._zrob_lekcje(widoki, wynik, odczyt["kod"], None, odczyt, typy)
            elif auto:   # bez klikania: sama informacja; F10 pozwala wpisać kraj ręcznie
                self.niepewny = (time.time(), widoki, wynik, odczyt, typy)      # F10 skorzysta z tego zrzutu i odczytu (np. odległości)
                czesci = [("Nie udało się pewnie odczytać kraju z mapy wyniku", "b"), (f" ({odczyt['powod']})" if odczyt and odczyt.get("powod") else "", "szary"), (".\n", "")]
                if odczyt and odczyt.get("odleglosc_km") is not None:
                    czesci.append((f"Twoja odległość: {odczyt['odleglosc_km']} km\n", ""))
                if typy:
                    czesci.append(("Model typował: " + ", ".join(f"{t['kraj']} {t['pewnosc']}%" for t in typy) + "\n", ""))
                czesci.append((f"Naciśnij {self.nazwa_skrotu('skrot_koniec_rundy')} na ekranie wyniku, żeby wpisać kraj i dostać lekcję.", "szary"))
                self.kolejka.put(("pisz", czesci))
            else:  # F10: niepewne — okienko z wpisanym krajem do potwierdzenia
                self.kolejka.put(("akcja", lambda: self._pytaj_o_kraj(widoki, wynik, odczyt, typy)))
        self._w_tle(praca)

    def _pytaj_o_kraj(self, widoki: list, wynik, odczyt: dict | None = None, typy: list | None = None) -> None:
        if self.okno_rundy is not None and self.okno_rundy.winfo_exists():
            return
        lista = sorted(silnik_lokalny.kraje(), key=lambda k: k["pl"])
        okno = self.okno_rundy = tk.Toplevel(self.root)
        okno.title("Koniec rundy")
        okno.after(50, lambda: self._ukryj_przed_zrzutem(okno))
        okno.attributes("-topmost", True)
        okno.geometry("360x210")
        ramka = ttk.Frame(okno, padding=12)
        ramka.pack(fill="both", expand=True)
        wstepny = silnik_lokalny.kraj(odczyt["kod"]) if odczyt and odczyt.get("kod") else None
        ttk.Label(ramka, text=("Z mapy wyniku wygląda na ten kraj — Enter potwierdza:" if wstepny else "Jaki to był kraj? (zacznij pisać)")).pack(anchor="w")
        zm = tk.StringVar(value=wstepny["pl"] if wstepny else "")
        pole = ttk.Combobox(ramka, textvariable=zm, values=[k["pl"] for k in lista])
        pole.pack(fill="x", pady=6)
        okno.after(100, lambda: (okno.lift(), okno.focus_force(), pole.focus_set(), pole.selection_range(0, "end")))

        def filtruj(zd=None):
            if zd is not None and zd.keysym in ("Return", "Up", "Down"):
                return
            t = zm.get().lower()
            pole["values"] = [k["pl"] for k in lista if t in k["pl"].lower()] or [k["pl"] for k in lista]
        pole.bind("<KeyRelease>", filtruj)
        trafiony = tk.BooleanVar(value=False)
        ttk.Checkbutton(ramka, text="Trafiłem ten kraj", variable=trafiony).pack(anchor="w", pady=4)
        blad = ttk.Label(ramka, text="", foreground="#c00")
        blad.pack(anchor="w")

        def zatwierdz(_=None):
            t = zm.get().strip().lower()
            pas = ([k for k in lista if k["pl"].lower() == t] or [k for k in lista if k["pl"].lower().startswith(t)]) if t else []
            if len(pas) != 1:
                blad.config(text="Wybierz kraj z listy.")
                return
            kod, ok = pas[0]["id"], trafiony.get()
            okno.destroy()
            self.pisz([("Analizuję rundę (model lokalny)…", "szary"), ("\nPierwsze uruchomienie pobiera model (~1,7 GB) — to może potrwać kilka minut.", "szary")])
            # miejsce z mapy bierzemy tylko wtedy, gdy gracz potwierdził kraj, który z niej wyszedł
            miejsce = odczyt if odczyt and odczyt.get("kod") == kod else ({"odleglosc_km": odczyt.get("odleglosc_km")} if odczyt else None)
            self._w_tle(lambda: self._zrob_lekcje(widoki, wynik, kod, ok, miejsce, typy))
        pole.bind("<Return>", zatwierdz)
        ttk.Button(ramka, text="OK", command=zatwierdz).pack(anchor="e", pady=4)

    def _zrob_lekcje(self, widoki: list, wynik, kod: str, ok: bool | None, odczyt: dict | None, typy: list | None) -> None:
        """Liczy lekcję (w wątku roboczym), zapisuje rundę i pokazuje wynik."""
        porady = bool(self.cfg.get("porady", False))
        znak_rundy = (kod, odczyt.get("odleglosc_km") if odczyt else None, (round(odczyt["lat"], 2), round(odczyt["lon"], 2)) if odczyt and odczyt.get("lat") is not None else None)
        if ok is None and self.ostatnia_lekcja and time.time() - self.ostatnia_lekcja[0] < 180 and self.ostatnia_lekcja[1:] == znak_rundy:
            silnik.log("ta sama runda co przed chwilą (ten sam kraj, odległość i punkt) — nie zapisuję jej drugi raz")
            return
        trafiony = ok if ok is not None else (odczyt or {}).get("trafiony")      # ✓/✗ przy fladze w pasku wyniku
        lekcja = silnik_lokalny.lekcja(widoki, kod, trafiony, odczyt, typy, porady)
        wpis = silnik.zapisz_runde(lekcja, widoki, wynik)
        self.ostatnia_lekcja = (time.time(), *znak_rundy)
        self.niepewny = None
        self.lekcja_ruszyla = True
        self.runda_zamknieta = True     # następny widok z ulicy zaczyna nową rundę (wtedy widoki się wyczyszczą)
        silnik.log(f"lekcja: kraj {kod} · potwierdzenie gracza {ok} · miejsce {lekcja.get('miejsce')!r} · odległość {lekcja.get('odleglosc_km')} · model {lekcja.get('model')} · regiony {lekcja.get('regiony')} · pliki {wpis.get('pliki')}")
        info = f"model lokalny · {silnik_lokalny.urzadzenie()} · 0 zł"
        if self.cfg.get("sync_url") and self.cfg.get("sync_token"):
            try:
                synchronizacja.wyslij_runde(self.cfg, wpis)
                info += " · ☁ zapisano w koncie GeoMeta"
            except Exception as e:
                info += f" · ☁ nie wysłano ({e})"
        znak = "✅ " if silnik.runda_udana(lekcja) else ("❌ " if ok is not None or lekcja.get("odleglosc_km") is not None else "")
        czesci = [(znak + lekcja["poprawny_kraj"], "akc"), (f"  {lekcja['miejsce']}\n" if lekcja.get("miejsce") else "\n", "szary")]
        if lekcja.get("odleglosc_km") is not None:
            czesci.append((f"Twoja odległość: {lekcja['odleglosc_km']} km\n", ""))
        if lekcja.get("strzal_opis"):
            czesci.append((f"Twój strzał: {lekcja['strzal_opis']}\n", ""))
        if odczyt and odczyt.get("powod") and odczyt.get("kod") == kod:
            czesci.append((f"Kraj odczytany z mapy wyniku ({odczyt['powod']}).\n", "szary"))
        czesci.append(("\n" + lekcja["lekcja"] + "\n", ""))
        punkty = self._punkty_mapy(lekcja["regiony"], lekcja["napisy"])
        if lekcja.get("punkt"):
            la, lo = lekcja["punkt"]
            # znamy dokładne miejsce: mapa przybliża się na nie, a wokół pokazuje największe miasta do orientacji
            punkty = [{"lat": la, "lon": lo, "napis": "poprawne miejsce", "kolor": "#2a7de1", "dokladny": True, "cel": True}]
            ps = lekcja.get("punkt_strzalu")
            if ps:      # Twój strzał: gdy jest blisko, mapa obejmuje oba punkty; gdy daleko — widać go na małych mapkach
                blisko = abs(ps[0] - la) < 7 and abs(ps[1] - lo) < 11
                punkty.append({"lat": ps[0], "lon": ps[1], "napis": "Twój strzał", "kolor": "#f2a516", "dokladny": blisko, "strzal": True})
            try:
                punkty += wynik_mapa.miasta_w_okolicy(la, lo)
                punkty += self._regiony_w_okolicy(kod, la, lo)
            except Exception:
                silnik.log("BŁĄD przy szukaniu miast w okolicy", blad=True)
        self.nr_analizy += 1
        self.drogi, self.skrzyzowania = [], []
        zazn, numery_drog = self._zaznaczenia(widoki, lekcja["napisy"])
        self.kolejka.put(("akcja", lambda: self.pokaz_podglad(widoki, zazn)))
        if numery_drog:
            czesci.append(("Numery dróg widoczne na zrzutach: " + ", ".join(drogi.ladnie(n) for n in numery_drog) + "\n", "b"))
        naglowek = znak + lekcja["poprawny_kraj"] + (f"  ·  {lekcja['odleglosc_km']} km" if lekcja.get("odleglosc_km") is not None else "")
        self.kolejka.put(("akcja", lambda: (self.rysuj_mape([kod], punkty, [lekcja.get("miejsce") or lekcja["poprawny_kraj"]]), self.belka.config(text=naglowek),
                                             self.pokaz_typy(lekcja.get("model") or [], kod))))
        if lekcja["napisy"]:
            czesci += [("\nOdczytane napisy:\n", "b")] + [(f" • „{n['napis']}” ({n['powod']}) → {n['kraje']}\n", "") for n in lekcja["napisy"]]
        if lekcja.get("dodatki"):
            czesci += [("\nDodatkowe reguły:\n", "b")] + [(f" • {d}\n", "") for d in lekcja["dodatki"]]
        if lekcja["widziane"]:
            czesci += [("\nModel zauważył na zrzutach (sprawdź sam):\n", "b")] + [(f" • {w['widac']} ({w['pewnosc']}%) → {w['regula']}\n", "") for w in lekcja["widziane"]]
        if porady and lekcja["pasujace"]:
            czesci += [("\nReguły GeoMeta najlepiej pasujące do tych widoków:\n", "b")] + [(f" • {x}\n", "") for x in lekcja["pasujace"]]
        if lekcja["regiony"]:
            czesci += [("\nGdzie w tym kraju:\n", "b")] + [(f" • {r['region']} — {r['pewnosc']}%\n", "") for r in lekcja["regiony"]]
        if porady and lekcja["pasujace_regionalne"]:
            czesci += [("\nWskazówki regionalne pasujące do widoków:\n", "b")] + [(f" • {x}\n", "") for x in lekcja["pasujace_regionalne"]]
        if porady and lekcja["pasujace_pomylony"]:
            czesci += [(f"\nDlaczego model myślał o: {lekcja['pomylony']}\n", "b")] + [(f" • {x}\n", "") for x in lekcja["pasujace_pomylony"]]
        if porady and lekcja["przeoczone"]:
            czesci += [("\nZłote wskazówki:\n", "b")] + [(f" • {x}\n", "") for x in lekcja["przeoczone"]]
        if porady and lekcja["roznice"]:
            czesci += [(f"\nJak odróżnić od: {lekcja['pomylony']}\n", "b")] + [(f" • {x}\n", "") for x in lekcja["roznice"]]
        for kat, lst in (lekcja["wskazowki"].items() if porady else ()):
            czesci += [(f"\n{kat}\n", "b")] + [(f" • {x}\n", "") for x in lst]
        if lekcja.get("uczenie"):
            info += " · " + lekcja["uczenie"]
        czesci.append(("\n" + info, "szary"))
        self.kolejka.put(("pisz", czesci))
        if numery_drog:
            self._szukaj_drog(self.nr_analizy, kod, numery_drog, tuple(lekcja["punkt"]) if lekcja.get("punkt") else None)

    def raport(self) -> None:
        p = silnik.raport_html()
        silnik.eksport_dla_geometa()
        webbrowser.open(p.as_uri())

    # ───────────── ustawienia ─────────────
    def ustawienia(self) -> None:
        okno = tk.Toplevel(self.root)
        okno.title("Ustawienia — GeoMeta Asystent")
        self.okno_ustawien = okno
        okno.after(50, lambda: self._ukryj_przed_zrzutem(okno))     # inaczej asystent czytałby polskie napisy z własnych ustawień
        okno.attributes("-topmost", True)
        okno.geometry("680x800")
        ramka = ttk.Frame(okno, padding=14)
        ramka.pack(fill="both", expand=True)

        def pole(etykieta, wartosc, ukryte=False):
            ttk.Label(ramka, text=etykieta).pack(anchor="w", pady=(8, 2))
            zm = tk.StringVar(value=str(wartosc))
            ttk.Entry(ramka, textvariable=zm, show="•" if ukryte else "").pack(fill="x")
            return zm

        ttk.Label(ramka, text="Tryb:").pack(anchor="w", pady=(0, 2))
        tryby = {"Darmowy — model na tym komputerze": "lokalny", "Claude — płatny, dokładniejszy": "claude"}
        tryb = tk.StringVar(value=next(n for n, v in tryby.items() if v == self.cfg.get("tryb", "lokalny")))
        ttk.Combobox(ramka, textvariable=tryb, values=list(tryby), state="readonly").pack(fill="x")
        klucz = pole("Klucz API Anthropic (tylko tryb Claude):", self.cfg.get("api_key", ""), True)
        ttk.Label(ramka, text="Model:").pack(anchor="w", pady=(8, 2))
        nazwy = {v["nazwa"]: k for k, v in silnik.MODELE.items()}
        model = tk.StringVar(value=silnik.MODELE[self.cfg["model"]]["nazwa"])
        ttk.Combobox(ramka, textvariable=model, values=list(nazwy), state="readonly").pack(fill="x")
        ttk.Label(ramka, text="Skróty (klawisz albo przycisk myszy):").pack(anchor="w", pady=(10, 2))
        wiersz = ttk.Frame(ramka)
        wiersz.pack(fill="x")
        skroty = {}
        for kol, (nazwa, opis) in enumerate([("skrot_analiza", "Analiza widoku"), ("skrot_podpowiedzi", "Podpowiedzi wł./wył."), ("skrot_koniec_rundy", "Koniec rundy")]):
            ttk.Label(wiersz, text=opis).grid(row=0, column=kol, sticky="w", padx=(0, 8))
            zm = tk.StringVar(value=self.nazwa_skrotu(nazwa))
            ttk.Combobox(wiersz, textvariable=zm, values=list(SKROTY), state="readonly", width=20).grid(row=1, column=kol, sticky="we", padx=(0, 8))
            skroty[nazwa] = zm
            przycisk = ttk.Button(wiersz, text="⏺ Nagraj")
            przycisk.config(command=lambda z=zm, b=przycisk: self._nagraj_skrot(z, b))
            przycisk.grid(row=2, column=kol, sticky="we", padx=(0, 8), pady=(2, 0))
            wiersz.columnconfigure(kol, weight=1)
        ttk.Label(ramka, text="„Nagraj”: kliknij, a potem naciśnij klawisz albo przycisk myszy, który chcesz przypisać.\n"
                              "Jeśli przycisk myszy nie reaguje, przypisz mu w programie myszki klawisz (np. F13) i nagraj ponownie.",
                  foreground="#666", wraplength=640, justify="left").pack(anchor="w", pady=(4, 0))
        ttk.Label(ramka, text="Zrzut ekranu co ile sekund (krócej = więcej widoków z rundy):").pack(anchor="w", pady=(10, 0))
        odstep = tk.IntVar(value=int(self.cfg.get("co_ile_s", 2)))
        tk.Scale(ramka, from_=1, to=10, orient="horizontal", variable=odstep, showvalue=True).pack(fill="x")
        porady_zm = tk.BooleanVar(value=bool(self.cfg.get("porady", False)))
        ttk.Checkbutton(ramka, text="Pokazuj w lekcji porady GeoMeta (wyłączone = tylko to, co rozpoznał program)", variable=porady_zm).pack(anchor="w")
        w_tle = tk.BooleanVar(value=bool(self.cfg.get("w_tle", True)))
        ttk.Checkbutton(ramka, text="Analizuj widoki w tle w trakcie rundy (szybsza lekcja po rundzie)", variable=w_tle).pack(anchor="w")
        auto_kraj = tk.BooleanVar(value=bool(self.cfg.get("auto_kraj", True)))
        ttk.Checkbutton(ramka, text="Sam odczytuj poprawny kraj z mapy wyniku", variable=auto_kraj).pack(anchor="w")
        flaga_kraju = tk.BooleanVar(value=bool(self.cfg.get("flaga_kraju", False)))
        ttk.Checkbutton(ramka, text="Kraj bierz z flagi w pasku wyniku, gdy jest (zamiast z mapy)", variable=flaga_kraju).pack(anchor="w")
        monitor = pole("Numer monitora z grą (1 = główny):", self.cfg.get("monitor", 1))
        url = pole("Adres twojej strony GeoMeta (do synchronizacji, opcjonalnie):", self.cfg.get("sync_url", ""))
        token = pole("Token synchronizacji (z panelu Cloudflare, opcjonalnie):", self.cfg.get("sync_token", ""), True)
        ttk.Label(ramka, text="Gra powinna działać w oknie lub w trybie „pełny ekran w oknie” (borderless),\n"
                              "żeby to okienko było widoczne nad nią.", foreground="#666").pack(anchor="w", pady=10)

        def zapisz():
            self.cfg.update(tryb=tryby[tryb.get()], api_key=klucz.get().strip(), model=nazwy[model.get()], sync_url=url.get().strip().rstrip("/"),
                            sync_token=token.get().strip(), co_ile_s=int(odstep.get()), auto_kraj=bool(auto_kraj.get()), porady=bool(porady_zm.get()), w_tle=bool(w_tle.get()), flaga_kraju=bool(flaga_kraju.get()))
            wybrane = [self._wartosc_skrotu(zm.get()) for zm in skroty.values()]
            if len({w for w in wybrane if w}) < len([w for w in wybrane if w]):
                messagebox.showwarning("GeoMeta", "Każda akcja musi mieć inny skrót.")
                return
            for nazwa, zm in skroty.items():
                self.cfg[nazwa] = self._wartosc_skrotu(zm.get())
            try:
                self.cfg["monitor"] = max(1, int(monitor.get()))
            except ValueError:
                pass
            if self.lokalny:
                ok, powod = silnik_lokalny.dostepny()
                if not ok:
                    self.cfg["tryb"] = "claude"
                    messagebox.showwarning("GeoMeta", powod)
            silnik.zapisz_ustawienia(self.cfg)
            okno.destroy()
            self._podepnij_skroty()
            self._odswiez_status()
            if self.cfg.get("sync_url") and self.cfg.get("sync_token"):
                try:
                    synchronizacja.test(self.cfg)
                    messagebox.showinfo("GeoMeta", "Połączenie ze stroną działa ✅")
                except Exception as e:
                    messagebox.showwarning("GeoMeta", f"Nie udało się połączyć ze stroną:\n{e}")
        ttk.Button(ramka, text="Zapisz", command=zapisz).pack(anchor="e", pady=6)

    def uruchom(self) -> None:
        try:      # niższy priorytet w systemie: gdy asystent liczy, Windows najpierw obsługuje grę
            import ctypes
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)      # BELOW_NORMAL
        except Exception:
            pass
        try:
            import mss
            with mss.mss() as sct:
                opis = ", ".join(f"{i + 1}: {m['width']}x{m['height']}" + (" (główny)" if m["left"] == 0 and m["top"] == 0 else "") for i, m in enumerate(silnik.kolejnosc_monitorow(sct.monitors)))
            silnik.log(f"monitory: {opis} · wybrany w ustawieniach: {self.cfg.get('monitor', 1)}")
        except Exception:
            pass
        self.root.mainloop()


if __name__ == "__main__":
    Asystent().uruchom()
