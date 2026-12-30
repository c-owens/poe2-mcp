# Improvements

Things Cody wants Claude to do better, to work on later. Add a line under
**To do** yourself, or tell Claude "add this to improvements".

An entry needs only a sentence on what went wrong or what would be better. An
example helps. Claude adds the date, and works on an entry only when asked.

## To do

### Item search result pages: what is left (added 2026-12-30)

- [ ] The background is a fixed dark gray. A page can't read the color of the app
  around it, so it is only close to Claude's.
- [ ] Without a review written by Claude, the "Why", "Good" and "Bad" rows
  come only from Path of Building's numbers: damage, effective health, resistances
  and missing attributes. They say how much is missing, but not which passive or
  item to change.
- [ ] Combining several searches (one per currency) and adding Claude's written
  reviews still needs a one-off script each time. Build it into
  `scripts/pob_trade.py`.

## Done

### Item search result pages: dark background and one card per item (added 2026-12-29)

**Colors**
- Use a darker background. White is very abrasive against the black Claude
  desktop background.
- Ideally, match the background of wherever Claude is replying, with text
  colored to be readable on it.

**Layout** (updated 2026-12-30): give each item its own separate card, going
down the screen. Each card has, in this order:
1. The item's rank and name on top, in larger lettering, e.g. "1. Phoenix Scar".
2. The link, immediately below the name.
3. Price.
4. Stats: all of them grouped together in one row, not a row for each.
5. "Why": why it deserves its position. Short and direct, e.g.
   "The most Sunder damage of any jewel found".
6. "Good": one to three reasons why it's worth buying.
7. "Bad": one to three reasons why it's not, calling out other items or
   passives that would need to change to make it work.

This applies to every search page, not only jewels.

**Done 2026-12-30.** To see it, open `tests/fixtures/trade_page_sample.html` in a
browser (made-up items). Code: `write_page` in `scripts/pob_trade.py`. The tests in
`tests/test_pob_trade.py` fail if the page stops matching the sample.
