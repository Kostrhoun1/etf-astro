-- Seznam výplat zdroje u fondu (2. 12. 2026). NEPOUŠTĚT bez souhlasu majitele.
-- Jeden nullable sloupec, bez výchozí hodnoty → okamžitá změna, stávající řádky i dotazy beze změny.
--   dividend_history: [{"date": "YYYY-MM-DD", "amount": částka v EUR na podíl nebo null}, …] vzestupně, posledních ~26 měsíců
--   NULL = seznam neznámý (scraper odpověď nedostal / řádek ze starší verze), [] = zdroj žádnou výplatu nevede.
-- Pořadí: 1) tato migrace, 2) scraper (smí běžet i dřív – sloupec, který v DB není, neposílá), 3) web.
alter table public.etf_funds add column if not exists dividend_history jsonb;
comment on column public.etf_funds.dividend_history is
  'Výplaty, které zdroj u fondu vede (features.DIVIDENDS z téže odpovědi jako výnosy za období): [{date, amount EUR/podíl}], ~26 měsíců. NULL = neznámé.';
