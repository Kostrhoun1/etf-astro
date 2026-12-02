#!/usr/bin/env python3
"""
Testy seznamu výplat zdroje (vynosy_z_rady.vyplaty_z_odpovedi / okno_vyplat / vynosy_a_vyplaty) a jeho uložení
(final_scraper.vyplaty_pro_db, sloupec etf_funds.dividend_history).

PROČ (2. 12. 2026): zdroj připisuje dividendy do řady „s dividendami“ distribučních tříd se zpožděním a do té doby
jsou všechny výnosy za období nižší o celou výplatu. Seznam výplat přichází v téže odpovědi jako řada
(`features.DIVIDENDS`), ale zahazoval se. Hlídá se hlavně:
  - seznam je z TÉŽE odpovědi jako výnosy a nestojí ŽÁDNÉ volání navíc,
  - „odpověď nepřišla“ (None) se neplete s „zdroj žádnou výplatu nevede“ ([]),
  - sloupec, který v databázi ještě není, se neposílá (jinak spadne upsert celé dávky 5 fondů).

Spuštění: cd scraper && python3 -m unittest test_seznam_vyplat -v
"""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import vynosy_z_rady as v  # noqa: E402
from test_kurzy_a_roky import _final_scraper  # noqa: E402

UTC = timezone.utc


def odpoved(posledni: date, vyplaty, od: date = date(2024, 1, 1)):
    """Odpověď chart API ve tvaru zdroje: denní řada (po–ne) + features.DIVIDENDS."""
    series, d, u = [], od, 0.0
    while d <= posledni:
        if d.weekday() < 5:
            u += 0.05
        series.append({'date': d.isoformat(), 'value': {'raw': round(u, 2), 'localized': f'{u:.2f}'}})
        d += timedelta(days=1)
    return {'series': series, 'features': {'DIVIDENDS': [
        {'date': den, 'value': {'raw': castka, 'localized': str(castka)}} for den, castka in vyplaty]}}


class Session:
    """Náhrada requests.Session: počítá volání a vrací připravenou odpověď (nebo chybu HTTP)."""
    def __init__(self, data=None, status=200):
        self.data, self.status, self.volani = data, status, []

    def get(self, url, **kw):
        self.volani.append(url)
        r = mock.Mock(status_code=self.status)
        r.json.return_value = self.data
        r.raise_for_status.return_value = None
        return r


class VyplatyZOdpovedi(unittest.TestCase):
    def test_datum_a_castka(self):
        # Tvar odpovědi zdroje 2. 12. 2026 (IQQY, IE00B1YZSC51): {"date": "2026-08-20", "value": {"raw": 0.33, …}}
        j = {'features': {'DIVIDENDS': [{'date': '2026-08-20', 'value': {'raw': 0.33, 'localized': '0.33'}},
                                         {'date': '2026-05-21', 'value': {'raw': 0.43, 'localized': '0.43'}}]}}
        self.assertEqual(v.vyplaty_z_odpovedi(j), [(date(2026, 5, 21), 0.43), (date(2026, 8, 20), 0.33)])

    def test_bez_seznamu_je_prazdny(self):
        for j in ({}, {'features': None}, {'features': {}}, {'features': {'DIVIDENDS': None}}, None,
                  {'features': {'DIVIDENDS': 'x'}}):
            self.assertEqual(v.vyplaty_z_odpovedi(j), [])

    def test_vadne_polozky(self):
        j = {'features': {'DIVIDENDS': [
            {'date': 'nesmysl', 'value': {'raw': 1.0}},          # bez data → pryč
            {'date': '2026-03-10', 'value': {'raw': 'abc'}},      # nečitelná částka → den zůstane, částka None
            {'date': '2026-06-10', 'value': None},
            {'date': '2026-09-10', 'value': {'raw': 0}},          # nulová částka → None
            'x', None,
            {'date': '2026-11-19T00:00:00', 'value': {'raw': 0.1474}}]}}
        self.assertEqual(v.vyplaty_z_odpovedi(j), [(date(2026, 3, 10), None), (date(2026, 6, 10), None),
                                                   (date(2026, 9, 10), None), (date(2026, 11, 19), 0.1474)])

    def test_dve_polozky_na_stejny_den_se_sectou(self):
        j = {'features': {'DIVIDENDS': [{'date': '2026-04-02', 'value': {'raw': 0.92}},
                                         {'date': '2026-04-02', 'value': {'raw': 1.22}}]}}
        (den, castka), = v.vyplaty_z_odpovedi(j)
        self.assertEqual(den, date(2026, 4, 2))
        self.assertAlmostEqual(castka, 2.14, places=9)


class OknoVyplat(unittest.TestCase):
    def test_26_mesicu_zpet_a_nic_po_dnesku(self):
        dnes = date(2026, 12, 2)
        vse = [(date(2024, 10, 1), 0.1),   # starší než 26 měsíců (hranice 2. 10. 2024) → pryč
               (date(2024, 10, 2), 0.2),   # přesně na hranici → zůstává
               (date(2026, 8, 20), 0.33),
               (date(2026, 12, 2), 0.5),   # dnešek → zůstává
               (date(2026, 12, 17), 0.4)]  # ohlášená budoucí výplata → pryč
        self.assertEqual(v.okno_vyplat(vse, dnes), [{'date': '2024-10-02', 'amount': 0.2},
                                                    {'date': '2026-08-20', 'amount': 0.33},
                                                    {'date': '2026-12-02', 'amount': 0.5}])

    def test_castka_none_zustava(self):
        self.assertEqual(v.okno_vyplat([(date(2026, 5, 21), None)], date(2026, 12, 2)),
                         [{'date': '2026-05-21', 'amount': None}])

    def test_strop_poctu(self):
        vse = [(date(2026, 1, 1) + timedelta(days=i), 0.01) for i in range(200)]
        self.assertEqual(len(v.okno_vyplat(vse, date(2026, 12, 2))), v.MAX_VYPLAT)
        self.assertEqual(v.okno_vyplat(vse, date(2026, 12, 2))[-1]['date'], '2026-07-19')   # nejnovější zůstávají


class VynosyAVyplaty(unittest.TestCase):
    TED = datetime(2026, 12, 2, 5, 30, tzinfo=UTC)

    def setUp(self):
        mock.patch.object(v.time, 'sleep').start()
        self.addCleanup(mock.patch.stopall)

    def test_seznam_je_z_tehoz_volani_jako_vynosy(self):
        s = Session(odpoved(date(2026, 12, 2), [('2026-05-21', 0.43), ('2026-08-20', 0.33), ('2023-11-16', 0.12)]))
        konec, vynosy, _, vyplaty = v.vynosy_a_vyplaty(s, 'IE00B1YZSC51', ted=self.TED)
        self.assertEqual(len(s.volani), 1)                       # ŽÁDNÉ volání navíc
        self.assertIn('features=DIVIDENDS', s.volani[0])
        self.assertEqual(konec, date(2026, 11, 30))              # st 2. 12. 05:30 UTC → 2 prac. dny zpět
        self.assertIsNotNone(vynosy['1y'])
        self.assertEqual(vyplaty, [{'date': '2026-05-21', 'amount': 0.43}, {'date': '2026-08-20', 'amount': 0.33}])

    def test_fond_bez_vyplat_ma_prazdny_seznam_ne_none(self):
        s = Session(odpoved(date(2026, 12, 2), []))
        _, _, _, vyplaty = v.vynosy_a_vyplaty(s, 'IE00B5BMR087', ted=self.TED)
        self.assertEqual(vyplaty, [])

    def test_bez_odpovedi_je_seznam_neznamy(self):
        for status in (404, 500):
            konec, vynosy, _, vyplaty = v.vynosy_a_vyplaty(Session(None, status), 'XX0000000000', ted=self.TED)
            self.assertIsNone(konec)
            self.assertIsNone(vyplaty)
            self.assertTrue(all(x is None for x in vynosy.values()))

    def test_stara_rada_seznam_i_tak_vrati(self):
        # Řada končí víc než měsíc před stažením → výnosy None, seznam z odpovědi zůstává (odpověď přišla).
        s = Session(odpoved(date(2026, 10, 1), [('2026-08-20', 0.33)]))
        konec, _, _, vyplaty = v.vynosy_a_vyplaty(s, 'XX0000000000', ted=self.TED)
        self.assertIsNone(konec)
        self.assertEqual(vyplaty, [{'date': '2026-08-20', 'amount': 0.33}])

    def test_vynosy_konecne_vraci_dal_trojici(self):
        s = Session(odpoved(date(2026, 12, 2), [('2026-08-20', 0.33)]))
        vysl = v.vynosy_konecne(s, 'IE00B1YZSC51', ted=self.TED)
        self.assertEqual(len(vysl), 3)
        self.assertEqual(vysl[:2], v.vynosy_a_vyplaty(s, 'IE00B1YZSC51', ted=self.TED)[:2])

    def test_vynosy_stejne_jako_bez_seznamu(self):
        # Seznam výplat nesmí změnit výnosy: stejná řada se seznamem a bez něj → stejná čísla.
        a = v.vynosy_a_vyplaty(Session(odpoved(date(2026, 12, 2), [('2026-08-20', 0.33)])), 'X', ted=self.TED)
        b = v.vynosy_a_vyplaty(Session(odpoved(date(2026, 12, 2), [])), 'X', ted=self.TED)
        self.assertEqual(a[:2], b[:2])


class UlozeniDoDatabaze(unittest.TestCase):
    def setUp(self):
        self.fs = _final_scraper()
        self.s = object.__new__(self.fs.CompleteProductionScraper)   # bez __init__ (žádná síť)
        self.s.stat_nahrani = {'nenahrane': [], 'bez_nazvu': [], 'oriznuto': [], 'roky_bez_sloupce': {}, 'zachovane_roky': {}}
        self.s.supabase = mock.MagicMock()
        self.dotaz = self.s.supabase.table.return_value.select.return_value.limit.return_value.execute
        self.seznam = [{'date': '2026-05-21', 'amount': 0.43}, {'date': '2026-08-20', 'amount': 0.33}]

    def test_vyplaty_pro_db(self):
        f = self.fs.vyplaty_pro_db
        self.assertEqual(f(self.seznam), self.seznam)
        self.assertEqual(f(json.dumps(self.seznam)), self.seznam)                 # text z checkpointu
        self.assertEqual(f([]), [])                                               # prázdný ≠ neznámý
        self.assertEqual(f('[]'), [])
        self.assertEqual(f(list(reversed(self.seznam))), self.seznam)             # vždy vzestupně
        self.assertEqual(f([{'date': '2026-05-21', 'amount': float('nan')}]), [{'date': '2026-05-21', 'amount': None}])
        for vadne in (None, '', 'nesmysl', 5, {'date': '2026-05-21'}, [{'date': '21. 5. 2026', 'amount': 1}], ['x']):
            self.assertIsNone(f(vadne), vadne)

    def test_to_dict_dava_text_a_checkpoint_ho_vrati(self):
        etf = self.fs.ETFDataComplete('IE00B1YZSC51')
        etf.dividend_history = self.seznam
        d = etf.to_dict()
        self.assertIsInstance(d['dividend_history'], str)                         # Excel/CSV snese jen skalár
        json.dumps(d)                                                             # checkpoint je JSON
        obnoveny = self.fs.ETFDataComplete('IE00B1YZSC51')
        for k, hodnota in json.loads(json.dumps(d)).items():                      # stejně jako load_checkpoint
            if hasattr(obnoveny, k):
                setattr(obnoveny, k, hodnota)
        self.assertEqual(self.fs.vyplaty_pro_db(obnoveny.dividend_history), self.seznam)
        self.assertIsNone(self.fs.ETFDataComplete('X').to_dict()['dividend_history'])

    def test_radek_pro_db_nese_seznam(self):
        etf = self.fs.ETFDataComplete('IE00B1YZSC51')
        etf.dividend_history = self.seznam
        with redirect_stdout(io.StringIO()):
            radek = self.s.transform_etf_for_database(etf)
        self.assertEqual(radek['dividend_history'], self.seznam)
        self.assertEqual(self.s._hlidej_rozsah(dict(radek))['dividend_history'], self.seznam)

    def test_bez_sloupce_v_db_se_seznam_neposila(self):
        self.dotaz.side_effect = Exception("{'code': '42703', 'message': 'column etf_funds.dividend_history does not exist'}")
        r = self.s._odeber_chybejici_sloupce({'isin': 'IE00B1YZSC51', 'dividend_history': self.seznam})
        self.assertNotIn('dividend_history', r)
        self.assertEqual(self.s.stat_nahrani['sloupce_bez_db'], {'dividend_history': 1})
        r = self.s._odeber_chybejici_sloupce({'isin': 'IE00B5BMR087', 'dividend_history': None})
        self.assertNotIn('dividend_history', r)
        self.assertEqual(self.s.stat_nahrani['sloupce_bez_db'], {'dividend_history': 1})   # None se nepočítá

    def test_neovereny_sloupec_se_neposila(self):
        self.dotaz.side_effect = Exception('timeout')    # nevíme, jestli sloupec je → raději neposlat než shodit dávku
        r = self.s._odeber_chybejici_sloupce({'isin': 'IE00B1YZSC51', 'dividend_history': self.seznam})
        self.assertNotIn('dividend_history', r)

    def test_se_sloupcem_v_db_se_seznam_posila(self):
        self.dotaz.return_value = mock.Mock(data=[])
        r = self.s._odeber_chybejici_sloupce({'isin': 'IE00B1YZSC51', 'dividend_history': self.seznam})
        self.assertEqual(r['dividend_history'], self.seznam)
        self.assertEqual(self.s.stat_nahrani.get('sloupce_bez_db', {}), {})

    def test_export_do_excelu_a_csv_projde(self):
        # export_batch_results dělá DataFrame z to_dict; seznam v buňce by Excel odmítl a spadl by celý běh.
        import pandas as pd
        etf = self.fs.ETFDataComplete('IE00B1YZSC51')
        etf.dividend_history = self.seznam
        df = pd.DataFrame([etf.to_dict()])
        df.to_csv(io.StringIO(), index=False, sep=';')
        try:
            df.to_excel(io.BytesIO(), index=False)
        except ImportError:
            self.skipTest('openpyxl není nainstalovaný')


if __name__ == '__main__':
    unittest.main()
