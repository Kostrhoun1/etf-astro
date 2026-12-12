#!/usr/bin/env python3
"""Doplní return_*_czk fondům, kterým se při stažení nepřevedly do Kč (výpadek ČNB u scraperu).

Proč (12. 12. 2026): www.cnb.cz od runneru GitHubu celý den neodpovídal (ConnectTimeout), scraper
správně neuložil nic (raději „—“ než špatné číslo), takže ~4 450 fondů zůstalo bez výnosů v Kč.
Skript vezme výnosy v EUR a `returns_as_of` z DB a přepočítá je STEJNÝM kódem jako scraper
(performance_converter.add_currency_performance_to_etf, kurz ČNB ke dnům začátku a konce období).
Zapisuje JEN prázdné sloupce return_*_czk (nikdy nepřepisuje existující hodnotu).

Ověření proti sobě: USD se přepočítá stejnou cestou a porovná s tím, co už je v DB (scraper USD zapsal
z Frankfurteru) – nesmí se lišit o víc než 0,01 p. b., jinak skript nic nezapíše.

Použití:  SUPABASE_KEY=… python3 scraper/doplnit_czk.py [--zapsat]   (bez --zapsat jen vypíše, co by udělal)
"""
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests

sys.path.insert(0, os.path.dirname(__file__))
from performance_converter import create_performance_conversion_for_scraper  # noqa: E402

URL = 'https://nbhwnatadyubiuadfakx.supabase.co/rest/v1/etf_funds'
KEY = os.environ.get('SUPABASE_KEY')
if not KEY:
    sys.exit('Chybí SUPABASE_KEY')
H = {'apikey': KEY, 'Authorization': f'Bearer {KEY}'}
OBDOBI = ['1m', '3m', '6m', 'ytd', '1y', '3y', '5y', '2021', '2022', '2023', '2024', '2025']
POLE = ['isin', 'returns_as_of'] + [f'return_{p}' for p in OBDOBI] + [f'return_{p}_usd' for p in OBDOBI] + [f'return_{p}_czk' for p in OBDOBI]
ZAPSAT = '--zapsat' in sys.argv

radky, videno = [], set()
# Fondy s prázdným Kč: buď chybí 1R, nebo (nové fondy bez 1R) aspoň YTD.
for filtr in ('return_1y_czk=is.null&return_1y=not.is.null', 'return_ytd_czk=is.null&return_ytd=not.is.null'):
    od = 0
    while True:
        r = requests.get(f'{URL}?select={",".join(POLE)}&{filtr}&order=isin&limit=1000&offset={od}', headers=H, timeout=60)
        r.raise_for_status()
        d = r.json()
        radky += [x for x in d if x['isin'] not in videno]
        videno.update(x['isin'] for x in d)
        if len(d) < 1000:
            break
        od += 1000
print(f'Fondů s výnosem v EUR a prázdným Kč: {len(radky)}')

fn = create_performance_conversion_for_scraper()['add_currency_performance']
zapis, rozdily, bez_kurzu = [], [], []
for x in radky:
    vstup = {'isin': x['isin'], 'returns_as_of': x.get('returns_as_of')}
    for p in OBDOBI:
        vstup[f'return_{p}'] = x.get(f'return_{p}')
    vystup = fn(dict(vstup))
    for p in OBDOBI:  # kontrola USD proti DB
        nove, db = vystup.get(f'return_{p}_usd'), x.get(f'return_{p}_usd')
        if nove is not None and db is not None and abs(float(nove) - float(db)) > 0.01:
            rozdily.append((x['isin'], p, nove, db))
    patch = {f'return_{p}_czk': vystup[f'return_{p}_czk'] for p in OBDOBI if vystup.get(f'return_{p}_czk') is not None and x.get(f'return_{p}_czk') is None}
    if any(x.get(f'return_{p}') is not None and x.get(f'return_{p}_czk') is None and f'return_{p}_czk' not in patch for p in OBDOBI):
        bez_kurzu.append(x['isin'])
    if patch:
        zapis.append((x['isin'], patch))

print(f'K zápisu: {len(zapis)} fondů; USD se liší od DB: {len(rozdily)}; bez kurzu u některého období: {len(bez_kurzu)}')
for t in rozdily[:10]:
    print('  USD rozdíl', t)
if rozdily:
    sys.exit('USD přepočet nesedí s DB – nezapisuji (přepočet by neodpovídal scraperu).')
if bez_kurzu:
    print('  bez kurzu (ukázka):', bez_kurzu[:10])
if not ZAPSAT:
    for isin, patch in zapis[:3]:
        print('  ukázka', isin, patch)
    sys.exit(0)


def zapis_jeden(t):
    isin, patch = t
    for pokus in range(3):
        try:
            r = requests.patch(f'{URL}?isin=eq.{isin}', headers={**H, 'Content-Type': 'application/json', 'Prefer': 'return=minimal'}, json=patch, timeout=30)
            if r.status_code < 300:
                return True
        except requests.RequestException:
            pass
        time.sleep(2)
    return False


with ThreadPoolExecutor(8) as ex:
    ok = list(ex.map(zapis_jeden, zapis))
print(f'Zapsáno: {sum(ok)} / {len(zapis)}')
sys.exit(0 if all(ok) else 1)
