#!/usr/bin/env python3
"""
Výnosy za období (letos, 1 m, 3 m, 6 m, 1 r, 3 r, 5 let) z DENNÍ ŘADY zdroje – nezávisle na čase stažení.

PROČ (21. 10. 2026): justETF zveřejní večer za obchodní den D PŘEDBĚŽNOU hodnotu (≈ evropská závěrečná cena)
a během dne D+1 ji PŘEPÍŠE konečnou (NAV). Příklad SXR8: 19. 10. = 743,07 do 20. 10. 05:25 UTC, pak 739,32.
Výnosy z HTML profilu se počítají k POSLEDNÍMU bodu řady – ten je v době stažení předběžný → u fondů na USA
odchylka 0,2–0,9 p. b. u všech období. Profil navíc u části fondů není přepočítaný denně (LYP6, ZPRV, WSPX
21. 10. ukazovaly výnosy k jinému dni než poslední bod řady) a některé fondy mají řadu o dny pozadu
(ESEA, PSP5, S5USAS, WSPX končily 16. 10.), web je ale značil globálním datem.

JAK: jedno volání chart API na fond (EUR, s dividendami – stejné parametry jako graf na profilu zdroje, celá
historie fondu, ~60–530 kB, tj. méně než samotný HTML profil ~440 kB), konec období = poslední pracovní den
≥ 2 prac. dny před stažením (před 05:00 UTC ≥ 3, viz mez_konecnosti) a zároveň ne poslední bod řady
(= poslední jistě konečný, viz konec_konecny; víkendové kopie se přeskakují podle data), začátek = poslední bod ≤ (konec − N
kalendářních měsíců), letos = poslední bod ≤ 31. 12. předchozího roku, od vzniku = první bod řady (= profil
„Since inception (MAX)“, ověřeno: SXR8 862,35 % = profil 862,35 %, EXSA 413,93 = 413,93).

PROČ RELATIVE_CHANGE, NE MARKET_VALUE: obě řady má zdroj zaokrouhlené na 2 desetinná místa. U ceny (MARKET_VALUE)
to u levných fondů dělá chybu až 0,1 % na bod (CBUS za 4,93 € → výnos o 0,12 p. b. vedle profilu, ESEA 0,03).
Relativní změna (% od prvního bodu okna, také 2 des. místa) má chybu 0,005 p. b. na úroveň ~100 % → shoda s
profilem ≤ 0,015 p. b. u všech 34 ověřených fondů (21. 10. 2026; MARKET_VALUE ≤ 0,005 jen u dražších fondů).
Kde by chyba zaokrouhlení přesáhla MAX_CHYBA_PB (fond od začátku okna spadl na zlomek – páka, krypto),
stáhne se řada znovu s počátkem přímo v začátku období (úroveň ≈ 100 %, chyba ≤ 0,01 p. b.).

Selže-li API, výnosy za období = None (web ukáže „—"), NIKDY ne tichá náhrada z HTML profilu.

PORUCHY ŘADY U ZDROJE (22. 10. 2026, kontrolní kolo 7):
- NULOVÁ CENA v historii: BTCW (GB00BJYDH287, 1,4 mld. €) má u zdroje 25. 5.–15. 8. 2021 cenu 0 / 0,01 €. Relativní
  řada celé historie je od první nuly navždy −100 % → body se zahazovaly, řada „končila“ 24. 5. 2021 a fond měl
  VŠECHNY výnosy None (stejně dalších 12 pákových ETP). Teď se nulové body drží (úroveň 0) a období, které díru
  nezahrnuje, se spočítá z řady s kotvou v začátku období. Období přes díru (a od vzniku) zůstane None.
- SKOK, KTERÝ NEMŮŽE BÝT SKUTEČNÝ: jednodenní změna úrovně víc než ×MAX_SKOK nebo pod ×1/MAX_SKOK (−90 %).
  HASH/HAMO (Hashdex) 21.→22. 9. 2026 49,55 → 1,70 (−96,6 %; burza ani bitcoin nic takového nemají – obchodování
  na Xetře stojí od 11. 9. na 49,61 €), DIS3 16.→17. 9. 2026 0,13 → 26,37 (×200, neupravená konsolidace) → výnos
  za 1 m +22 208 %. Výnos období, které takový den obsahuje, = None.
- PŘETEČENÍ SLOUPCE: |výnos| ≥ MAX_VYNOS_PCT se do DB nevejde (numeric(8,4)) a shodí upload CELÉ dávky 5 fondů
  (21.–22. 10. 2026 denně 25 fondů bez aktualizace, mj. BTCN, SPUT, SGLS) → None.

SEZNAM VÝPLAT (2. 12. 2026): odpověď téhož volání nese i `features.DIVIDENDS` – výplaty, které zdroj u fondu vede
(datum + částka v EUR na podíl). Řada „s dividendami“ obsahuje právě tyhle výplaty: zdroj je připisuje se zpožděním
(dny až týdny po ex-dni; výplaty iShares s ex-dnem 19. 11. 2026 neměl ani 2. 12.) a do té doby jsou VŠECHNY výnosy
za období nižší o celou výplatu (IQQY za rok o 0,4 p. b., pololetní dluhopisové fondy o 1,3–3,1 p. b.). Seznam se
dřív zahazoval, takže web neměl jak poznat, že poslední výplata chybí. Teď ho `vynosy_a_vyplaty` vrací spolu
s výnosy (posledních MESICU_VYPLAT měsíců) a scraper ho ukládá do etf_funds.dividend_history – ze STEJNÉ odpovědi
jako výnosy, takže „seznam výplatu nemá“ = „výnosy ji nemají“. Žádné volání navíc.
"""

import calendar
import random
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import requests

API = ("https://www.justetf.com/api/etfs/{isin}/performance-chart?locale=en&currency=EUR"
       "&valuesType=RELATIVE_CHANGE&reduceData=false&includeDividends=true&features=DIVIDENDS"
       "&dateFrom={od}&dateTo={do}")

MESICU = {'1m': 1, '3m': 3, '6m': 6, '1y': 12, '3y': 36, '5y': 60}
OBDOBI = ('ytd', '1m', '3m', '6m', '1y', '3y', '5y', 'inception')
OD_POCATKU = date(1990, 1, 1)   # dateFrom celé historie (první ETF v Evropě 2000)
MAX_MEZERA_ZACATKU = 7   # dní: bod začátku smí být nejvýš týden před požadovaným dnem (jinak fond tehdy neexistoval)
MAX_CHYBA_PB = 0.02      # p. b.: nejvyšší přípustná chyba zaokrouhlení zdroje u výnosu (jinak přesnější řada / None)
ZAOKROUHLENI = 0.005     # zdroj dává relativní změnu v % na 2 desetinná místa → ±0,005 p. b.
MAX_SKOK = 10.0          # jednodenní změna úrovně > ×10 nebo < ×0,1 = porucha řady u zdroje (ne trh)
MAX_VYNOS_PCT = 9999.0   # sloupce výnosů numeric(8,4) pojmou |x| < 10 000 → větší = None (jinak spadne celá dávka)
HODINA_KONECNOSTI_UTC = 5   # zdroj přepisuje bod D konečným ~04:00 UTC dne D+2 (+1 h rezerva), viz mez_konecnosti
MESICU_VYPLAT = 26       # seznam výplat: kolik měsíců zpět se ukládá (roční výplata → 2–3 položky = skutečný rozestup)
MAX_VYPLAT = 60          # pojistka velikosti (měsíční výplata za 26 měsíců = 26–27 položek; víc = nesmysl ze zdroje)

Rada = List[Tuple[date, float]]   # (datum, úroveň; 1.0 = první bod okna)
Vyplaty = List[Dict[str, object]]  # [{'date': 'YYYY-MM-DD', 'amount': částka v EUR na podíl nebo None}], vzestupně


def mesice_zpet(d: date, mesicu: int) -> date:
    """d − N kalendářních měsíců, den oříznutý na konec měsíce (31. 3. − 1 m = 28./29. 2.)."""
    t = d.year * 12 + (d.month - 1) - mesicu
    rok, mes = divmod(t, 12)
    return date(rok, mes + 1, min(d.day, calendar.monthrange(rok, mes + 1)[1]))


def zacatek_obdobi(konec: date, obdobi: str) -> date:
    if obdobi == 'inception':
        return OD_POCATKU
    if obdobi == 'ytd':
        return date(konec.year - 1, 12, 31)
    return mesice_zpet(konec, MESICU[obdobi])


def vyplaty_z_odpovedi(odpoved: dict) -> List[Tuple[date, Optional[float]]]:
    """Výplaty z odpovědi chart API (`features.DIVIDENDS`): [(den, částka v EUR na podíl nebo None)], vzestupně.

    Položka bez čitelného data se zahodí; nečitelná / nekladná částka → None (den výplaty je i tak informace).
    Dvě položky na tentýž den se sečtou."""
    podle_dne: Dict[date, Optional[float]] = {}
    polozky = ((odpoved or {}).get('features') or {}).get('DIVIDENDS') or []
    for p in polozky if isinstance(polozky, list) else []:
        if not isinstance(p, dict):
            continue
        try:
            d = date.fromisoformat(str(p.get('date'))[:10])
        except (TypeError, ValueError):
            continue
        try:
            c = float((p.get('value') or {}).get('raw'))
            c = c if c == c and 0 < c < float('inf') else None   # NaN / ∞ / ≤ 0 → None
        except (TypeError, ValueError, AttributeError):
            c = None
        if d in podle_dne:
            stara = podle_dne[d]
            c = stara if c is None else c if stara is None else stara + c
        podle_dne[d] = c
    return sorted(podle_dne.items())


def okno_vyplat(vyplaty: List[Tuple[date, Optional[float]]], dnes: date) -> Vyplaty:
    """Výplaty za posledních MESICU_VYPLAT měsíců do `dnes` ve tvaru pro databázi (jsonb), vzestupně.

    Den po `dnes` (ohlášená budoucí výplata) se NEukládá – do řady ještě započtená být nemůže a web by podle ní
    čekal další výplatu o celý rozestup později."""
    od = mesice_zpet(dnes, MESICU_VYPLAT)
    v = [{'date': d.isoformat(), 'amount': (None if c is None else round(c, 6))} for d, c in vyplaty if od <= d <= dnes]
    return v[-MAX_VYPLAT:]


def stahni_radu(session: requests.Session, isin: str, od: date, do: date,
                pokusu: int = 3, pauza_s: float = 20.0, navic: Optional[dict] = None) -> Optional[Rada]:
    """Denní řada úrovní (1.0 = první bod) v EUR s dividendami za [od, do]. None = nepodařilo se / fond nemá data.

    Šetrně: jedno volání (~60 kB za 5 let), krátká náhodná pauza před voláním, retry s rostoucí pauzou při
    chybě sítě / 429 / 5xx.

    `navic` (slovník, volitelný): po ÚSPĚŠNÉ odpovědi do něj funkce uloží `navic['vyplaty']` = výplaty z téže
    odpovědi (vyplaty_z_odpovedi). Klíč chybí = odpověď nepřišla → seznam výplat je NEZNÁMÝ (ne prázdný)."""
    url = API.format(isin=isin, od=od.isoformat(), do=do.isoformat())
    for pokus in range(pokusu):
        try:
            time.sleep(random.uniform(0.2, 0.6))
            r = session.get(url, timeout=30, headers={'Accept': 'application/json'})
            if r.status_code in (400, 404):
                return None
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.exceptions.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            odpoved = r.json()
            if navic is not None:
                navic['vyplaty'] = vyplaty_z_odpovedi(odpoved)
            rada = []
            for b in odpoved.get('series') or []:
                try:
                    v = float((b.get('value') or {}).get('raw'))
                    d = date.fromisoformat(str(b.get('date'))[:10])
                except (TypeError, ValueError):
                    continue
                # ≤ −100 % = nulová cena u zdroje (díra v datech). Bod se DRŽÍ s úrovní 0 (dřív se zahazoval a řada
                # pak „končila“ před dírou → všechny výnosy None, BTCW); období přes něj vyřadí _porucha.
                rada.append((d, max(0.0, 1 + v / 100)))
            rada.sort(key=lambda x: x[0])
            return rada or None
        except (requests.exceptions.RequestException, ValueError):
            if pokus < pokusu - 1:
                time.sleep(pauza_s * (pokus + 1))
    return None


def _pracovni_den_zpet(d: date, n: int) -> date:
    """d − n pracovních dnů (po–pá; svátky burz neznáme)."""
    while n > 0:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            n -= 1
    return d


def mez_konecnosti(ted: datetime) -> date:
    """Nejnovější den, jehož bod je u zdroje v okamžiku `ted` jistě KONEČNÝ.

    Zdroj přepisuje předběžný bod dne D konečným (NAV) až kolem 04:00 UTC dne D+2: 30. 10. 2026 se bod 28. 10.
    změnil mezi 03:59 a 04:01 UTC. Dřívější mez „2 pracovní dny před dnem stažení“ bez ohledu na hodinu proto
    neplatila pro začátek běhu (pg_cron út–pá 01:30 UTC, stahuje do ~05:55 UTC): 29. 10. 2026 vzalo 2 373 fondů
    stažených před ~04:00 UTC předběžný bod 28. 10. → úroveň typicky o 0,1–0,5 % vedle (nejhůř SPGP IE00B6R52036
    −1,43 %, EMIM letos o 1,12 p. b.; úroveň 28. 10. v DB vs konečná: VWCE 140,06 vs 140,27, EXSA 417,83 vs 417,50,
    EMIM 155,52 vs 155,35). Fondy stažené po 04:01 UTC seděly se zdrojem přesně.

    Proto: od HODINA_KONECNOSTI_UTC (05:00 UTC, 1 h rezerva po přepisu) 2 pracovní dny zpět, dřív 3.
    Pátek 01:30 UTC → úterý, pátek 05:30 UTC → středa, pondělí 05:00 UTC → čtvrtek (pondělí 04:59 → středa).
    Raději o den starší konečný bod než předběžný (pravidlo č. 1).

    Víkend (3. 11. 2026): přepis běží jen v PRACOVNÍ dny (D + 2 pracovní dny) – čtvrteční bod 29. 10. byl v sobotu 31. 10.
    06:07 UTC ještě předběžný (YTD SXR8 k 29. 10. 19,61 % → po přepisu 19,94 %). Sobota/neděle = jako pátek po 05:00 UTC
    → středa."""
    if ted.tzinfo is None:
        # Naivní čas může být místní (Mac v Praze) i UTC – hodina by pak byla o 1–2 h vedle. Nehádat.
        raise ValueError('mez_konecnosti potřebuje čas s časovou zónou (UTC)')
    ted = ted.astimezone(timezone.utc)
    den = ted.date()
    if den.weekday() >= 5:   # o víkendu zdroj nepřepisuje → stav jako v pátek po přepisu
        return _pracovni_den_zpet(den - timedelta(days=den.weekday() - 4), 2)
    return _pracovni_den_zpet(den, 2 if ted.hour >= HODINA_KONECNOSTI_UTC else 3)


def konec_konecny(rada: Rada, dnes: Optional[date] = None, ted: Optional[datetime] = None) -> Optional[date]:
    """Poslední JISTĚ KONEČNÝ obchodní den řady.

    Zdroj (ověřeno 20.–21. 10. 2026, SXR8; přesný čas přepisu 30. 10. 2026, viz mez_konecnosti): bod dne D je
    večer PŘEDBĚŽNÝ (≈ evropská závěrečná cena) a konečnou hodnotou ho přepíše až ~04:00 UTC dne D+2; během
    obchodování navíc přidává PRŮBĚŽNÝ bod dneška. Proto nestačí „předposlední bod řady“ (21. 10. po 07:20 UTC
    to byl předběžný 20. 10.). Konec = nejnovější pracovní den, který (a) není posledním pracovním bodem řady
    a (b) je ≤ mez_konecnosti(ted) (stažení ve středu od 05:00 UTC → pondělí, dřív → pátek). Víkendové body
    jsou kopie pátku a přeskakují se podle data.

    `ted` = okamžik stažení (s časovou zónou), výchozí teď v UTC. Jen `dnes` bez hodiny (31. 10. 2026: nikdo
    nevolá, zůstává kvůli zpětné kompatibilitě) → konzervativně 3 pracovní dny, protože nevíme, zda už zdroj
    bod přepsal."""
    prac = [d for d, _ in rada if d.weekday() < 5]
    if len(prac) < 2:
        return None
    if ted is not None:
        mez = mez_konecnosti(ted)
    elif dnes is not None:
        mez = _pracovni_den_zpet(dnes, 3)
    else:
        mez = mez_konecnosti(datetime.now(timezone.utc))
    kandidati = [d for d in prac[:-1] if d <= mez]
    return kandidati[-1] if kandidati else None


def _bod(rada: Rada, d: date) -> Optional[Tuple[date, float]]:
    """Poslední bod řady s datem ≤ d (řada je seřazená)."""
    vysl = None
    for b in rada:
        if b[0] <= d:
            vysl = b
        else:
            break
    return vysl


def _porucha(rada: Rada, od: date, do: date) -> Optional[date]:
    """První den v (od, do], kdy je řada u zdroje porušená: nulová úroveň, nebo jednodenní skok víc než ×MAX_SKOK
    / pod ×1/MAX_SKOK proti předchozímu bodu. None = řada je v okně v pořádku."""
    pred = None
    for d, u in rada:
        if d > do:
            break
        if d >= od:
            if u <= 0:
                return d
            if pred is not None and pred[0] >= od and (u / pred[1] > MAX_SKOK or u / pred[1] < 1 / MAX_SKOK):
                return d
        pred = (d, u)
    return None


def vynos_obdobi(rada: Rada, konec: date, obdobi: str) -> Tuple[Optional[float], float, Optional[date]]:
    """(výnos v % nebo None, odhad chyby zaokrouhlení zdroje v p. b., datum bodu začátku).

    Od vzniku = první bod řady (řada se stahuje od OD_POCATKU, tj. začíná prvním dnem fondu u zdroje).
    Chyba: každá úroveň má ±0,005 p. b. z zaokrouhlení; první bod řady (kotva, 0,00 %) je přesný."""
    e = _bod(rada, konec)
    if obdobi == 'inception':
        s = rada[0] if rada else None
    else:
        z = zacatek_obdobi(konec, obdobi)
        s = _bod(rada, z)
        if s and (z - s[0]).days > MAX_MEZERA_ZACATKU:
            s = None
    if not e or e[0] != konec or not s or s[1] <= 0 or e[1] <= 0:
        return None, 0.0, None
    if _porucha(rada, s[0], e[0]) is not None:   # díra nebo nemožný skok uvnitř období → raději „—“
        return None, 0.0, None
    pomer = e[1] / s[1]
    chyba = 100 * pomer * (ZAOKROUHLENI / 100) * (1 / e[1] + (0 if s is rada[0] else 1 / s[1]))
    return (pomer - 1) * 100, chyba, s[0]


def vynosy_k_datu(rada: Rada, konec: date) -> Dict[str, Optional[float]]:
    """Výnosy v % (EUR) za období k dni `konec` (bez kontroly přesnosti – pro testy a kontroly)."""
    return {o: (None if (v := vynos_obdobi(rada, konec, o)[0]) is None else round(v, 4)) for o in OBDOBI}


def vynosy_konecne(session: requests.Session, isin: str, dnes: Optional[date] = None,
                   ted: Optional[datetime] = None) -> Tuple[Optional[date], Dict[str, Optional[float]], str]:
    """(returns_as_of, výnosy EUR v % podle období, poznámka do logu) – vynosy_a_vyplaty bez seznamu výplat."""
    return vynosy_a_vyplaty(session, isin, dnes, ted)[:3]


def vynosy_a_vyplaty(session: requests.Session, isin: str, dnes: Optional[date] = None,
                     ted: Optional[datetime] = None
                     ) -> Tuple[Optional[date], Dict[str, Optional[float]], str, Optional[Vyplaty]]:
    """(returns_as_of, výnosy EUR v % podle období, poznámka do logu, seznam výplat zdroje).

    Seznam výplat = `features.DIVIDENDS` z TÉŽE odpovědi jako řada, ze které jsou výnosy (okno_vyplat).
    None = odpověď nepřišla (seznam neznámý); [] = zdroj u fondu v okně žádnou výplatu nevede.

    `ted` = okamžik stažení s časovou zónou (výchozí teď v UTC); na hodině závisí, který bod je už konečný
    (mez_konecnosti). `dnes` bez hodiny → konzervativní mez (viz konec_konecny).

    Při neúspěchu (None, {všechna None}, důvod) – volající NESMÍ výnosy nahradit hodnotami z HTML profilu."""
    if ted is None and dnes is None:
        ted = datetime.now(timezone.utc)
    if ted is not None:
        if ted.tzinfo is None:
            raise ValueError('vynosy_konecne: ted potřebuje časovou zónu (UTC)')
        ted = ted.astimezone(timezone.utc)
        dnes = ted.date()   # den v UTC (dřív date.today() = místní den; na runneru GitHubu je to totéž)
    prazdne: Dict[str, Optional[float]] = {o: None for o in OBDOBI}
    navic: dict = {}
    rada = stahni_radu(session, isin, OD_POCATKU, dnes + timedelta(days=1), navic=navic)
    # Seznam výplat jen z odpovědi, která opravdu přišla (klíč v `navic`); jinak None = neznámý.
    vyplaty = okno_vyplat(navic['vyplaty'], dnes) if isinstance(navic.get('vyplaty'), list) else None
    if not rada:
        return None, prazdne, 'chart API nevrátilo řadu', vyplaty
    konec = konec_konecny(rada, dnes, ted)
    if konec is None:
        return None, prazdne, f'řada má méně než 2 obchodní dny ({len(rada)} bodů)', vyplaty
    if (dnes - konec).days > 31:
        # Fond u zdroje už měsíc nemá nové ceny (zrušený / pozastavený) – výnosy „k dnešku“ nepsat.
        return None, prazdne, f'řada končí {rada[-1][0]} (víc než měsíc stará)', vyplaty
    vysl: Dict[str, Optional[float]] = {}
    poznamky = []
    nulova = next((d for d, u in rada if u <= 0), None)   # nulová cena u zdroje → řada celé historie od ní −100 %
    if nulova:
        poznamky.append(f'nulová cena u zdroje od {nulova}')
    for o in OBDOBI:
        v, chyba, den_zacatku = vynos_obdobi(rada, konec, o)
        if v is None and nulova and o != 'inception':
            # Díra v historii zdroje (BTCW 2021). Řada s kotvou těsně před začátkem období díru neobsahuje, pokud
            # období začíná až po ní; jinak _porucha výnos odmítne (raději None než výnos přes díru).
            z = zacatek_obdobi(konec, o)
            rada2 = stahni_radu(session, isin, z - timedelta(days=MAX_MEZERA_ZACATKU), konec + timedelta(days=1))
            v, chyba, den_zacatku = vynos_obdobi(rada2, konec, o) if rada2 else (None, 0.0, None)
        if v is not None and chyba > MAX_CHYBA_PB:
            # Úroveň řady je u začátku/konce malá (fond od vzniku hodně spadl – páka, krypto) → řada s kotvou
            # přímo v bodě začátku období (ten je pak přesně 0,00 %, chyba jen z konce ≈ 0,005 p. b.).
            rada2 = stahni_radu(session, isin, den_zacatku, konec + timedelta(days=1))
            v2, chyba2, z2 = vynos_obdobi(rada2, konec, o) if rada2 else (None, 0.0, None)
            if v2 is not None and z2 == den_zacatku and chyba2 <= MAX_CHYBA_PB:
                v = v2
            else:
                poznamky.append(f'{o}: chyba zaokrouhlení {chyba:.3f} p. b. → None')
                v = None
        if v is not None and abs(v) >= MAX_VYNOS_PCT:
            poznamky.append(f'{o}: {v:.0f} % se nevejde do DB → None')
            v = None
        vysl[o] = None if v is None else round(v, 4)
    return konec, vysl, '; '.join(poznamky), vyplaty


if __name__ == '__main__':
    # Ruční kontrola: python vynosy_z_rady.py IE00B5BMR087 FR0011550680
    import sys
    s = requests.Session()
    s.headers['User-Agent'] = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    for isin in sys.argv[1:]:
        print(isin, *vynosy_a_vyplaty(s, isin))
