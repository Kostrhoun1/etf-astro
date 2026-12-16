#!/usr/bin/env python3
"""
Doplňkové fondy mimo justETF (4. 12. 2026): korunově zajištěné třídy BlueSphere (KBC AM, platforma HANetf).

PROČ: hlavní scraper bere vesmír fondů ze sitemap justETF (refresh_isin_list.py → ISIN.csv → final_scraper.py).
Fondy, které justETF neuvádí (profil přesměruje na hledání), se tak do etf_funds nikdy nedostanou – a to jsou
právě jediné UCITS ETF zajištěné do CZK. Tenhle skript je plní přímo od emitenta.

CO DĚLÁ (konfigurace v doplnkove_fondy.json, statická pole ověřená ručně proti 2. zdroji):
  - stránka emitenta (HANetf, tabulky <td>popisek</td><td>hodnota</td>): TER, ISIN, měna třídy,
  - historie NAV emitenta (xlsx: Date | NAV | AuM | Shares Outstanding): velikost TŘÍDY v CZK k poslednímu dni,
  - kurz ČNB EUR/CZK k témuž dni (kontrola proti ECB) → fund_size_numeric v mil. EUR (stejná jednotka jako justETF,
    který u vícetřídních fondů uvádí velikost třídy – ověřeno na sesterské třídě IE000N7ES011: justETF „EUR 1m“
    = HANetf share class $1,42 mil., ne fond $13 mil.).

PRAVIDLO Č. 1 (data musí být správně):
  - co nejde přečíst nebo neprojde kontrolou, je None – nikdy odhad,
  - výnosy, volatilita, rating apod. se posílají VÝSLOVNĚ jako None: sloupce v etf_funds mají DEFAULT 0, takže
    vynechaný sloupec by se při vložení stal „výnos 0,0 %“,
  - NAV/velikost starší než MAX_STARI_NAV_DNI → fond se NEZAPÍŠE vůbec (scraping_date nesmí tvrdit čerstvost
    starých dat; zestárnutí hlídá etf-nextjs-ssr/scripts/check-fund-data.mjs),
  - nesouhlasí-li ISIN nebo měna třídy na stránce emitenta s konfigurací → fond se nezapíše.

SPUŠTĚNÍ:
  python doplnkove_fondy.py                 # dry run: vypíše řádky jako JSON, nic nezapisuje
  python doplnkove_fondy.py --out rows.json # dry run + uloží řádky do souboru
  python doplnkove_fondy.py --write         # upsert do etf_funds (VITE_SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY)
Exit 1, když se některý fond nepodařilo připravit (workflow krok pak zčervená, data ostatních fondů se zapíšou).
"""
import argparse
import html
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
ISIN_CSV = ADRESAR / 'ISIN.csv'
# Poctivý identifikátor BEZ „Mozilla/…“: firewall HANetf 4. 12. 2026 zavíral spojení všem UA tvářícím se jako
# prohlížeč (curl i requests, HTTP/1.1 i /2: „Empty reply“ / PROTOCOL_ERROR), prostý název klienta projde (200).
UA = {'User-Agent': 'doplnkove-fondy/1.0'}
TIMEOUT = 30

MAX_STARI_NAV_DNI = 5          # NAV/velikost třídy starší než tohle (kalendářní dny) → fond se nezapíše
MAX_STARI_KURZU_DNI = 4        # kurz ČNB smí být z nejbližšího předchozího pracovního dne (svátky)
TOLERANCE_AUM = 0.005          # AuM vs. NAV × počet akcií (vnitřní konzistence xlsx)
TOLERANCE_ECB = 0.01           # kurz ČNB vs. ECB k témuž dni

# Sloupce s DEFAULT 0 v etf_funds (information_schema 4. 12. 2026) + výnosové sloupce bez defaultu, které tenhle
# zdroj NEMÁ. Posílají se výslovně jako None, aby web ukázal „—“, ne 0. Fondy jsou mladší než rok → 1/3/5 let nemají.
VYSLOVNE_NONE = [
    'total_holdings', 'holdings_as_of',
    'return_1m', 'return_3m', 'return_6m', 'return_ytd', 'return_1y', 'return_3y', 'return_5y', 'return_inception',
    'return_2021', 'return_2022', 'return_2023', 'return_2024', 'return_2025', 'return_2026', 'return_2027',
    'return_1m_czk', 'return_3m_czk', 'return_6m_czk', 'return_ytd_czk', 'return_1y_czk', 'return_3y_czk',
    'return_5y_czk', 'return_2021_czk', 'return_2022_czk', 'return_2023_czk', 'return_2024_czk', 'return_2025_czk',
    'return_2026_czk', 'return_2027_czk',
    'return_1m_usd', 'return_3m_usd', 'return_6m_usd', 'return_ytd_usd', 'return_1y_usd', 'return_3y_usd',
    'return_5y_usd', 'return_2021_usd', 'return_2022_usd', 'return_2023_usd', 'return_2024_usd', 'return_2025_usd',
    'return_2026_usd', 'return_2027_usd',
    'returns_as_of', 'performance_last_updated', 'currency_performance_updated_at',
    'volatility_1y', 'volatility_3y', 'volatility_5y',
    'return_per_risk_1y', 'return_per_risk_3y', 'return_per_risk_5y',
    'max_drawdown_1y', 'max_drawdown_3y', 'max_drawdown_5y', 'max_drawdown_inception',
    'beta', 'correlation', 'tracking_error', 'information_ratio',
    'current_price', 'ytd_return_percent', 'return_1y_percent', 'return_3y_percent', 'return_5y_percent',
    'return_10y_percent',
    'current_dividend_yield_numeric', 'dividends_12m_numeric',
    'rating', 'rating_score', 'rating_ter_score', 'rating_size_score', 'rating_track_record_score',
    'rating_provider_score', 'rating_performance_score',
    'description_en', 'description_cs', 'currency_risk', 'strategy_risk', 'legal_structure', 'sustainability',
    'distribution_frequency',
]


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ── stránka emitenta ─────────────────────────────────────────────────────────────────────────────────────────────

def tabulka_stranky(h: str) -> Dict[str, str]:
    """Popisek → hodnota z řádků <tr><td>…</td><td>…</td></tr>; při opakování platí PRVNÍ výskyt."""
    out: Dict[str, str] = {}
    for m in re.finditer(r'<tr>\s*<td>([^<]{1,80})</td>\s*<td>([^<]{0,160})</td>\s*</tr>', h):
        k = html.unescape(m.group(1)).strip().lower()
        if k not in out:
            out[k] = html.unescape(m.group(2)).strip()
    return out


def ter_z_textu(s: Optional[str]) -> Optional[float]:
    """„40 bps“ → 0.40; „0.40%“ → 0.40; jinak None."""
    if not s:
        return None
    s = s.strip().replace(',', '.')
    m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*bps', s, re.I)
    if m:
        return round(float(m.group(1)) / 100, 4)
    m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*%', s)
    if m:
        return round(float(m.group(1)), 4)
    return None


def datum_stranky(h: str) -> Optional[date]:
    """„As of 03.12.2026“ (DD.MM.YYYY – ověřeno proti NAV xlsx 4. 12. 2026: 03.12.2026 = poslední řádek 2026-12-03)."""
    m = re.search(r'As of (\d{2})\.(\d{2})\.(\d{4})', h)
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


# ── historie NAV (xlsx emitenta) ─────────────────────────────────────────────────────────────────────────────────

def posledni_nav(obsah: bytes, isin: str) -> Tuple[Optional[dict], Optional[str]]:
    """Poslední řádek historie NAV: {'den', 'nav', 'aum', 'akcie'}; (None, důvod) když formát nesedí."""
    import openpyxl  # až tady: dry run bez xlsx nemá padat na importu
    wb = openpyxl.load_workbook(io.BytesIO(obsah), read_only=True, data_only=True)
    radky = list(wb.worksheets[0].iter_rows(values_only=True))
    hlavicka = None
    isin_v_souboru = None
    for i, r in enumerate(radky[:15]):
        if r and isinstance(r[0], str) and r[0].strip().lower().startswith('isin') and len(r) > 1:
            isin_v_souboru = str(r[1]).strip()
        if r and [str(c).strip().lower() if c is not None else '' for c in r[:4]] == ['date', 'nav', 'aum', 'shares outstanding']:
            hlavicka = i
            break
    if isin_v_souboru != isin:
        return None, f'ISIN v xlsx {isin_v_souboru!r} ≠ {isin}'
    if hlavicka is None:
        return None, 'v xlsx chybí hlavička Date | NAV | AuM | Shares Outstanding'
    data = [r for r in radky[hlavicka + 1:] if r and isinstance(r[0], datetime)]
    if not data:
        return None, 'xlsx bez datových řádků'
    posl = max(data, key=lambda r: r[0])
    try:
        nav, aum, akcie = float(posl[1]), float(posl[2]), float(posl[3])
    except (TypeError, ValueError):
        return None, f'nečitelný řádek {posl!r}'
    if nav <= 0 or aum <= 0 or akcie <= 0:
        return None, f'nekladné hodnoty {posl!r}'
    if abs(aum / (nav * akcie) - 1) > TOLERANCE_AUM:
        return None, f'AuM {aum:.0f} ≠ NAV {nav} × akcie {akcie:.0f} (> {TOLERANCE_AUM:.1%})'
    return {'den': posl[0].date(), 'nav': nav, 'aum': aum, 'akcie': akcie, 'prvni_den': min(r[0] for r in data).date()}, None


# ── kurzy ────────────────────────────────────────────────────────────────────────────────────────────────────────

_kurzy: Dict[date, Tuple[Optional[float], Optional[date]]] = {}


def kurz_cnb_eur(den: date) -> Tuple[Optional[float], Optional[date]]:
    """Kč za 1 EUR podle ČNB k `den` (ČNB vrátí poslední vyhlášený kurz ≤ den; jeho datum je v 1. řádku)."""
    if den in _kurzy:
        return _kurzy[den]
    vysl: Tuple[Optional[float], Optional[date]] = (None, None)
    try:
        url = ('https://www.cnb.cz/cs/financni-trhy/devizovy-trh/kurzy-devizoveho-trhu/kurzy-devizoveho-trhu/'
               f'denni_kurz.txt?date={den.strftime("%d.%m.%Y")}')
        r = requests.get(url, headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        radky = r.text.splitlines()
        m = re.match(r'(\d{2})\.(\d{2})\.(\d{4})', radky[0] if radky else '')
        d_kurzu = date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None
        for ln in radky[2:]:
            c = ln.split('|')
            if len(c) == 5 and c[3] == 'EUR':
                vysl = (float(c[4].replace(',', '.')) / float(c[2].replace(',', '.')), d_kurzu)
                break
    except Exception as e:  # noqa: BLE001 – kurz chybí → velikost None
        log(f'  ČNB kurz {den}: {e}')
    _kurzy[den] = vysl
    return vysl


def kurz_ecb_eur_czk(den: date) -> Optional[float]:
    try:
        r = requests.get(f'https://api.frankfurter.dev/v1/{den.isoformat()}?base=EUR&symbols=CZK', headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        return float(r.json()['rates']['CZK'])
    except Exception as e:  # noqa: BLE001
        log(f'  ECB kurz {den}: {e}')
        return None


# ── řádek ────────────────────────────────────────────────────────────────────────────────────────────────────────

def isiny_justetf() -> set:
    if not ISIN_CSV.exists():
        return set()
    return {ln.split(',')[0].strip() for ln in ISIN_CSV.read_text(encoding='utf-8').splitlines()[1:] if ln.strip()}


def priprav_radek(f: dict, dnes: date) -> Tuple[Optional[dict], List[str]]:
    """Řádek pro etf_funds, nebo (None, důvody), když se fond zapsat nesmí."""
    isin = f['isin']
    poznamky: List[str] = []

    r = requests.get(f['stranka'], headers=UA, timeout=TIMEOUT)
    if r.status_code != 200:
        return None, [f'stránka emitenta HTTP {r.status_code}']
    h = r.text
    t = tabulka_stranky(h)
    if t.get('isin') != isin:
        return None, [f'ISIN na stránce {t.get("isin")!r} ≠ {isin} (změnila se stránka?)']
    mena = t.get('share class currency')
    if mena != f['mena_tridy']:
        return None, [f'měna třídy na stránce {mena!r} ≠ {f["mena_tridy"]}']

    ter = ter_z_textu(t.get('ter'))
    if ter is None:
        poznamky.append(f'TER nečitelný ({t.get("ter")!r}) → None')
    elif not (0 < ter <= f['ter_max']):
        poznamky.append(f'TER {ter} mimo (0, {f["ter_max"]}] podle dodatku prospektu → None')
        ter = None

    x = requests.get(f['nav_xlsx'], headers=UA, timeout=TIMEOUT)
    if x.status_code != 200 or not x.content.startswith(b'PK'):
        return None, [f'NAV xlsx HTTP {x.status_code} / není xlsx']
    nav, chyba = posledni_nav(x.content, isin)
    if nav is None:
        return None, [f'NAV xlsx: {chyba}']
    stari = (dnes - nav['den']).days
    if stari > MAX_STARI_NAV_DNI or stari < 0:
        return None, [f'NAV k {nav["den"]} je {stari} dní starý (max {MAX_STARI_NAV_DNI}) – nezapisuji stará data jako nová']

    # Křížová kontrola se stránkou: k témuž dni musí sedět velikost třídy (jiný den = jen poznámka).
    d_str = datum_stranky(h)
    aum_str = t.get('net assets of share class') or ''
    m = re.fullmatch(r'CZK\s*([\d,]+(?:\.\d+)?)', aum_str.replace(' ', ''))
    if d_str == nav['den'] and m:
        aum_s = float(m.group(1).replace(',', ''))
        if abs(aum_s / nav['aum'] - 1) > 0.001:
            return None, [f'velikost třídy: stránka {aum_s:.0f} ≠ xlsx {nav["aum"]:.0f} k {nav["den"]}']
    else:
        poznamky.append(f'stránka k {d_str}, xlsx k {nav["den"]} – velikost jen z xlsx')

    velikost = None
    kurz, d_kurzu = kurz_cnb_eur(nav['den'])
    if kurz is None or d_kurzu is None or not (0 <= (nav['den'] - d_kurzu).days <= MAX_STARI_KURZU_DNI):
        poznamky.append(f'kurz ČNB EUR/CZK k {nav["den"]} nedostupný ({kurz}, {d_kurzu}) → velikost None')
    else:
        ecb = kurz_ecb_eur_czk(d_kurzu)
        if ecb is not None and abs(kurz / ecb - 1) > TOLERANCE_ECB:
            poznamky.append(f'kurz ČNB {kurz} vs ECB {ecb} > {TOLERANCE_ECB:.0%} → velikost None')
        else:
            if ecb is None:
                poznamky.append('kurz ECB nedostupný – velikost jen podle ČNB')
            velikost = round(nav['aum'] / kurz / 1e6, 2)

    burzy = f['burzy']
    radek = {k: None for k in VYSLOVNE_NONE}
    radek.update(f['staticke'])
    radek.update({
        'isin': isin,
        'url': f['stranka'],
        'ter': f'{ter:.2f}%' if ter is not None else None,
        'ter_numeric': ter,
        'fund_size': f'EUR {round(velikost)}m' if velikost is not None else None,
        'fund_size_numeric': velikost,
        'fund_size_currency': 'EUR' if velikost is not None else None,
        'is_leveraged': False,
        'degiro_free': False,
        'primary_exchange': burzy[0]['name'],
        'primary_ticker': burzy[0]['ticker'],
        'total_exchanges': len(burzy),
        'scraping_date': datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),  # naivní UTC jako final_scraper
        'scraping_status': 'success',
        'retry_count': 0,
    })
    for i in range(1, 11):
        b = burzy[i - 1] if i <= len(burzy) else {}
        for k in ('name', 'currency', 'ticker', 'bloomberg', 'reuters', 'market_maker'):
            radek[f'exchange_{i}_{k}'] = b.get(k)
    radek['_kontrola'] = {  # jen pro výpis, do DB se neposílá
        'nav_den': nav['den'].isoformat(), 'nav_czk': nav['nav'], 'aum_tridy_czk': round(nav['aum']),
        'prvni_den_nav': nav['prvni_den'].isoformat(), 'kurz_cnb_eur_czk': kurz,
        'kurz_den': d_kurzu.isoformat() if d_kurzu else None, 'poznamky': poznamky,
    }
    return radek, poznamky


def zapis(radky: List[dict]) -> None:
    url = os.environ.get('VITE_SUPABASE_URL') or os.environ.get('SUPABASE_URL')
    key = os.environ.get('SUPABASE_SERVICE_ROLE_KEY')
    if not url or not key:
        raise SystemExit('Chybí VITE_SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY')
    telo = [{k: v for k, v in r.items() if not k.startswith('_')} for r in radky]
    r = requests.post(f'{url.rstrip("/")}/rest/v1/etf_funds?on_conflict=isin', json=telo, timeout=TIMEOUT, headers={
        'apikey': key, 'Authorization': f'Bearer {key}', 'Content-Type': 'application/json',
        'Prefer': 'resolution=merge-duplicates,return=minimal'})
    if r.status_code >= 300:
        raise SystemExit(f'Upsert selhal: HTTP {r.status_code} {r.text[:500]}')
    log(f'Zapsáno {len(telo)} řádků do etf_funds.')


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    ap.add_argument('--write', action='store_true', help='upsert do etf_funds (bez toho jen dry run)')
    ap.add_argument('--out', help='uložit připravené řádky jako JSON')
    a = ap.parse_args()

    konf = json.loads(KONFIGURACE.read_text(encoding='utf-8'))
    na_justetf = isiny_justetf()
    dnes = datetime.now(timezone.utc).date()
    radky, chyby = [], []
    for f in konf['fondy']:
        if f['isin'] in na_justetf:
            log(f'{f["isin"]}: je v ISIN.csv (justETF ho uvádí) → přeskakuji, zdrojem je hlavní scraper')
            continue
        try:
            radek, pozn = priprav_radek(f, dnes)
        except Exception as e:  # noqa: BLE001 – jeden fond nesmí shodit ostatní
            radek, pozn = None, [f'výjimka: {e}']
        if radek is None:
            chyby.append(f'{f["isin"]}: {"; ".join(pozn)}')
            log(f'✗ {f["isin"]}: {"; ".join(pozn)}')
            continue
        k = radek['_kontrola']
        log(f'✓ {f["isin"]} {radek["primary_ticker"]}: TER {radek["ter_numeric"]} %, třída {k["aum_tridy_czk"]:,} Kč k {k["nav_den"]}'
            f' = {radek["fund_size_numeric"]} mil. EUR (ČNB {k["kurz_cnb_eur_czk"]} k {k["kurz_den"]})'
            + (f' | {"; ".join(pozn)}' if pozn else ''))
        radky.append(radek)

    vystup = json.dumps(radky, ensure_ascii=False, indent=2, default=str)
    if a.out:
        Path(a.out).write_text(vystup, encoding='utf-8')
    else:
        print(vystup)
    if a.write and radky:
        zapis(radky)
    elif not a.write:
        log('DRY RUN – nic nezapsáno (pro zápis --write).')
    for c in chyby:
        print(f'::warning::Doplňkový fond nezapsán – {c}', file=sys.stderr)
    return 1 if chyby else 0


if __name__ == '__main__':
    sys.exit(main())
