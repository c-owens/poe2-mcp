--- Infrastructure ---
* `scripts/pob_trade.py --html` writes a dark page with one card per listing: rank and name, trade link, price, all stats together, then why it ranks there (`Why`), reasons for (`Good`) and against (`Bad`) (what the build would have to change); see `tests/fixtures/trade_page_sample.html`
* `scripts/pob_trade.py` searches for at most 24 stats, and fewer if the trade site calls the query too complex (`--max-stats`, bridge `trade_search` parameter `max_stats`): the site now refuses the full-size queries PoB builds
* `scripts/pob_trade.py` links each listing by seller, category and exact price: the trade site refuses the long links PoB builds
