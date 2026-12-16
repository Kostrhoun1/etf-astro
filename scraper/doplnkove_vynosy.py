#!/usr/bin/env python3
"""
Výnosy doplňkových fondů (korunově zajištěné třídy BlueSphere, 4. 12. 2026) z DENNÍ HISTORIE NAV emitenta.

PROČ: justETF tyto fondy neuvádí, takže hlavní scraper (vynosy_z_rady.py) jim výnosy nespočítá. doplnkove_fondy.py
plní statická pole, TER a velikost a výnosy posílá jako None. Tenhle skript je doplní ze stejného zdroje (HANetf
NAV xlsx, Date | NAV | AuM | Shares Outstanding | Dividend) – NAV třídy je v korunách.

STEJNÁ PRAVIDLA JAKO HLAVNÍ SCRAPER (vynosy_z_rady.py + performance_converter.py):
  - konec období = poslední den řady NAV (emitent zveřejňuje NAV až po výpočtu → je konečný) → returns_as_of,
  - začátek = poslední bod ≤ (konec − N kalendářních měsíců), nejvýš MAX_MEZERA_ZACATKU dní před požadovaným dnem;
    fond tehdy neexistoval → None (NE 0); letos = poslední bod ≤ 31. 12. předchozího roku; od vzniku = první bod,
  - výnosy v %, sloupce: return_<p> (EUR), return_<p>_czk, return_<p>_usd, return_inception (EUR, jako justETF),
  - EUR/USD = NAV v Kč přepočtený kurzem ČNB k začátku a ke konci (poslední vyhlášený kurz ≤ den), stejně jako
    performance_converter převádí EUR → CZK.
  - Akumulační třídy (Dividend prázdné) → NAV je celkový výnos. Objeví-li se dividenda, skript fond NEZAPÍŠE (výnos
    z NAV by ji nezahrnul).

NEZÁVISLÁ KONTROLA (pravidlo č. 1): výnos z NAV (Kč, zajištěná třída) se porovná s výnosem KOTVY – velkého fondu na
stejný/blízký trh v jeho měně (Yahoo chart API, upravené ceny): zajištěná třída má vydělat zhruba to co podklad
v místní měně ± úrokový rozdíl (carry) a rozdíl indexů. Rozdíl > tolerance kotvy u kteréhokoli období → fond se
NEZAPÍŠE (exit 1). Burzovní cenu třídy (Euronext, CZK) NEPOUŽÍVÁME: třídy jsou nelikvidní – 4. 12. 2026 měla BSUC
obchod jen v 9 dnech z ~115, „close“ je týdny stará poslední cena (např. 214,34 Kč 30. 10.–19. 11. při NAV
202–217), takže výnos z ní se od NAV lišil o 2–4 p. b. bez jakékoli chyby NAV. V dny se skutečným obchodem byla cena
do ±2,5 % od NAV (vypisuje se jen informativně).

SPUŠTĚNÍ:  python doplnkove_vynosy.py            # dry run (JSON na stdout)
           python doplnkove_vynosy.py --write    # update existujících řádků etf_funds (jen výnosové sloupce)
"""
import argparse
import io
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

ADRESAR = Path(__file__).resolve().parent
KONFIGURACE = ADRESAR / 'doplnkove_fondy.json'
UA = {'User-Agent': 'doplnkove-fondy/1.0'}
UA_YAHOO = {'User-Agent': 'Mozilla/5.0'}
TIMEOUT = 30
MESICU = {'1m': 1, '3m': 3, '6m': 6, '1y': 12, '3y': 36, '5y': 60}
MAX_MEZERA_ZACATKU = 7
MAX_STARI_NAV_DNI = 5
# Kotvy: (symbol Yahoo, tolerance p. b.). US 500 ≈ S&P 500 (SPY, USD, s dividendami), US tech 100 ≈ Nasdaq-100 (QQQ, bez dividend
# ~0,3 %/rok), svět ≈ MSCI World (URTH, USD), Evropa ≈ MSCI Europe v EUR (IMAE; nezajištěná – GBP/CHF
# vůči EUR dělají ±1 p. b. za měsíce → širší tolerance).
# 16. 12. 2026: kotvy US a svět změněny z CSPX.L a IBCH.DE (závěr ~17:30 SEČ) na SPY a URTH (závěr New York jako NAV
# fondu). Při větších denních pohybech dělal dřívější závěr rozdíl až 2,2 p. b. bez chyby NAV (6 dnů 20. 11.–15. 12.);
# proti SPY/URTH je rozdíl do 0,6 p. b. Tolerance 1,0 p. b. beze změny.
KOTVY = {'IE000AZ0ORF1': ('SPY', 1.0), 'IE000W1W8IY2': ('QQQ', 1.5),
         'IE000YC7FPB6': ('URTH', 1.0), 'IE000K5XQD29': ('IMAE.AS', 2.0)}
Rada = List[Tuple[date, float]]


def log(m: str) -> None:
    print(m, file=sys.stderr, flush=True)


def mesice_zpet(d: date, n: int) -> date:
    import calendar
    t = d.year * 12 + (d.month - 1) - n
    rok, mes = divmod(t, 12)
    return date(rok, mes + 1, min(d.day, calendar.monthrange(rok, mes + 1)[1]))


def rada_nav(url: str, isin: str) -> Tuple[Optional[Rada], Optional[str]]:
    import openpyxl
    r = requests.get(url, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    radky = list(openpyxl.load_workbook(io.BytesIO(r.content), read_only=True, data_only=True).worksheets[0].iter_rows(values_only=True))
    isin_x = next((str(x[1]).strip() for x in radky[:10] if x and isinstance(x[0], str) and x[0].lower().startswith('isin')), None)
    if isin_x != isin:
        return None, f'ISIN v xlsx {isin_x!r} ≠ {isin}'
    hl = next((i for i, x in enumerate(radky[:15]) if x and str(x[0]).strip().lower() == 'date' and str(x[1]).strip().lower() == 'nav'), None)
    if hl is None:
        return None, 'chybí hlavička Date | NAV'
    out: Rada = []
    for x in radky[hl + 1:]:
        if not x or not isinstance(x[0], datetime):
            continue
        if len(x) > 4 and x[4] not in (None, '', 0):
            return None, f'dividenda {x[4]!r} k {x[0].date()} – výnos z NAV by ji nezahrnul'
        try:
            v = float(x[1])
        except (TypeError, ValueError):
            return None, f'nečitelný NAV {x!r}'
        if v <= 0:
            return None, f'nekladný NAV {x!r}'
        out.append((x[0].date(), v))
    out.sort()
    return (out or None), (None if out else 'prázdná řada')


def rada_yahoo(symbol: str) -> Rada:
    """Upravené ceny (adjclose, jinak close) z Yahoo; datum = obchodní den burzy."""
    r = requests.get(f'https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=2y&interval=1d', headers=UA_YAHOO, timeout=TIMEOUT)
    r.raise_for_status()
    res = r.json()['chart']['result'][0]
    ceny = (res['indicators'].get('adjclose') or [{}])[0].get('adjclose') or res['indicators']['quote'][0]['close']
    # Datum v čase burzy (gmtoffset). Dřív „+12 h v UTC“: u New Yorku (otevření 14:30 UTC) vyšel následující den,
    # takže se NAV porovnával s cenou z předchozího dne (opraveno 16. 12. 2026).
    posun = res['meta']['gmtoffset']
    out = []
    for t, c in zip(res['timestamp'], ceny):
        if c:
            out.append((datetime.fromtimestamp(t + posun, tz=timezone.utc).date(), float(c)))
    return sorted(out)


_kurzy: Dict[date, Dict[str, float]] = {}


def kurzy_cnb(den: date) -> Dict[str, float]:
    """Kč za 1 EUR / 1 USD podle ČNB, poslední vyhlášený kurz ≤ den."""
    if den not in _kurzy:
        url = ('https://www.cnb.cz/cs/financni-trhy/devizovy-trh/kurzy-devizoveho-trhu/kurzy-devizoveho-trhu/'
               f'denni_kurz.txt?date={den.strftime("%d.%m.%Y")}')
        t = requests.get(url, headers=UA, timeout=TIMEOUT).text.splitlines()
        k = {}
        for ln in t[2:]:
            c = ln.split('|')
            if len(c) == 5 and c[3] in ('EUR', 'USD'):
                k[c[3]] = float(c[4].replace(',', '.')) / float(c[2].replace(',', '.'))
        if set(k) != {'EUR', 'USD'}:
            raise ValueError(f'ČNB {den}: kurz EUR/USD chybí')
        _kurzy[den] = k
    return _kurzy[den]


def bod_le(rada: Rada, den: date) -> Optional[Tuple[date, float]]:
    b = None
    for d, v in rada:
        if d <= den:
            b = (d, v)
        else:
            break
    return b


def zacatky(rada: Rada, konec: date) -> Dict[str, Optional[Tuple[date, float]]]:
    out: Dict[str, Optional[Tuple[date, float]]] = {}
    for p, n in MESICU.items():
        cil = mesice_zpet(konec, n)
        b = bod_le(rada, cil)
        out[p] = b if b and (cil - b[0]).days <= MAX_MEZERA_ZACATKU else None
    cil = date(konec.year - 1, 12, 31)
    b = bod_le(rada, cil)
    out['ytd'] = b if b and (cil - b[0]).days <= MAX_MEZERA_ZACATKU else None
    out['inception'] = rada[0]
    return out


def vynosy(rada: Rada, konec_bod: Tuple[date, float]) -> Dict[str, Optional[float]]:
    konec, v1 = konec_bod
    k1 = kurzy_cnb(konec)
    out: Dict[str, Optional[float]] = {}
    for p, z in zacatky(rada, konec).items():
        if z is None or z[0] >= konec:
            out[f'czk_{p}'] = out[f'eur_{p}'] = out[f'usd_{p}'] = None
            continue
        d0, v0 = z
        k0 = kurzy_cnb(d0)
        out[f'czk_{p}'] = round((v1 / v0 - 1) * 100, 4)
        out[f'eur_{p}'] = round(((v1 / k1['EUR']) / (v0 / k0['EUR']) - 1) * 100, 4)
        out[f'usd_{p}'] = round(((v1 / k1['USD']) / (v0 / k0['USD']) - 1) * 100, 4)
        out[f'od_{p}'] = d0.isoformat()
    return out


def radek(f: dict) -> Tuple[Optional[dict], Optional[str], dict]:
    isin = f['isin']
    rada, chyba = rada_nav(f['nav_xlsx'], isin)
    if chyba:
        return None, chyba, {}
    konec = rada[-1]
    stari = (date.today() - konec[0]).days
    if stari > MAX_STARI_NAV_DNI:
        return None, f'NAV k {konec[0]} je starý {stari} dní', {}
    v = vynosy(rada, konec)
    # nezávislá kontrola proti kotvě (velký fond na blízký trh, jeho měna)
    kontrola = {}
    sym, tol = KOTVY[isin]
    try:
        kotva = rada_yahoo(sym)
        kk = bod_le(kotva, konec[0])
        for p in ('1m', '3m', '6m', 'ytd', 'inception'):
            if v.get(f'czk_{p}') is None:
                continue
            k0 = bod_le(kotva, date.fromisoformat(v[f'od_{p}']))
            if not k0 or not kk or (konec[0] - kk[0]).days > 4:
                return None, f'kotva {sym} nemá data pro {p}', {}
            rk = (kk[1] / k0[1] - 1) * 100
            kontrola[p] = {'kotva': round(rk, 2), 'nav_czk': round(v[f'czk_{p}'], 2), 'rozdil_pb': round(v[f'czk_{p}'] - rk, 2)}
    except Exception as e:  # noqa: BLE001
        return None, f'kontrola kotvou {sym} selhala: {e}', {}
    spatne = [p for p, k in kontrola.items() if abs(k['rozdil_pb']) > tol]
    if spatne:
        return None, f'NAV vs kotva {sym} > {tol} p. b.: {spatne} {kontrola}', kontrola
    row = {'isin': isin, 'returns_as_of': konec[0].isoformat(),
           'return_inception': v.get('eur_inception')}
    for p in ('1m', '3m', '6m', 'ytd', '1y', '3y', '5y'):
        row[f'return_{p}'] = v.get(f'eur_{p}')
        row[f'return_{p}_czk'] = v.get(f'czk_{p}')
        row[f'return_{p}_usd'] = v.get(f'usd_{p}')
    row['_czk_od_vzniku'] = v.get('czk_inception')   # jen pro zprávu (sloupec v DB není)
    row['_od_vzniku_den'] = v.get('od_inception')
    return row, None, kontrola


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--write', action='store_true')
    a = ap.parse_args()
    fondy = json.loads(KONFIGURACE.read_text())['fondy']
    rows, chyby = [], 0
    for f in fondy:
        try:
            row, ch, k = radek(f)
        except Exception as e:  # noqa: BLE001
            row, ch, k = None, str(e), {}
        if ch:
            chyby += 1
            print(f"✗ {f['isin']}: {ch}")
            continue
        print(f"✓ {f['isin']} k {row['returns_as_of']}: Kč 1m {row['return_1m_czk']} · 3m {row['return_3m_czk']} · "
              f"6m {row['return_6m_czk']} · od vzniku ({row['_od_vzniku_den']}) {row['_czk_od_vzniku']} | EUR od vzniku "
              f"{row['return_inception']} | kotva {KOTVY[f['isin']][0]}: {json.dumps(k, ensure_ascii=False)}")
        rows.append(row)
    print(json.dumps(rows, ensure_ascii=False, indent=1))
    if a.write and rows:
        url, key = os.environ.get('VITE_SUPABASE_URL'), os.environ.get('SUPABASE_SERVICE_ROLE_KEY')
        if not url or not key:
            print('✗ chybí VITE_SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY')
            return 1
        h = {'apikey': key, 'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
        for row in rows:
            # Řádek zakládá doplnkove_fondy.py. Bez něj by upsert vložil řádek s výchozími nulami → nejdřív ověřit existenci.
            g = requests.get(f"{url}/rest/v1/etf_funds?isin=eq.{row['isin']}&select=isin,name", headers=h, timeout=TIMEOUT)
            if g.status_code >= 300 or not g.json():
                print(f"✗ zápis {row['isin']}: řádek v etf_funds neexistuje (spusťte nejdřív doplnkove_fondy.py --write)")
                chyby += 1
                continue
            data = {k: v for k, v in row.items() if not k.startswith('_')}
            data['performance_last_updated'] = datetime.now(timezone.utc).isoformat()
            # Upsert jako doplnkove_fondy.py: PATCH (UPDATE) shodí RLS politika app_admins (42P17, 4. 12. 2026),
            # INSERT … ON CONFLICT s merge-duplicates projde a změní JEN poslané sloupce.
            r = requests.post(f"{url.rstrip('/')}/rest/v1/etf_funds?on_conflict=isin", json=data, timeout=TIMEOUT,
                              headers={**h, 'Prefer': 'resolution=merge-duplicates,return=minimal'})
            if r.status_code >= 300:
                print(f"✗ zápis {row['isin']}: HTTP {r.status_code} {r.text[:300]}")
                chyby += 1
            else:
                print(f"✓ zapsáno {row['isin']}")
    return 1 if chyby else 0


if __name__ == '__main__':
    sys.exit(main())
