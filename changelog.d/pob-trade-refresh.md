--- MCP Tools ---
* Add bridge add-on commands `trade_open`, `trade_state`, `trade_search`, `trade_results` and `trade_close`: search one gear slot or tree jewel socket through PoB's own Trader, optionally with required stats, and read each listing with its price, link and effect on the open build

--- Infrastructure ---
* Add `scripts/pob_trade.py` (trade search, with `--require "STAT=MIN"` for any stat in PoB's own list) and `scripts/pob_refresh.py` (re-import the character and show what changed); both work while PoB is in the background on Windows
