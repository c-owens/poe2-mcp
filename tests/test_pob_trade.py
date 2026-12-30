"""Trade commands of the bridge add-on, run under lupa against a stub Trader.

Skipped when lupa is not installed. The stub mirrors how PoB's TradeQuery and
its "Query Options" popup hand control back and forth.
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import pob_trade  # noqa: E402
from pob_trade import load_stats, parse_item, resolve_stat, write_page  # noqa: E402

COMMANDS_LUA = (
    Path(__file__).resolve().parent.parent
    / "pob_addon"
    / "src"
    / "Addons"
    / "MCPBridge"
    / "commands.lua"
)

LUA_STUB = """
MCPConfig = { VERSION = "test" }
function ConPrintf() end
package.preload["dkjson"] = function()
  return { decode = function() return { query = { stats = { { type = "weight" } } } } end,
           encode = function(q) return q.filters.trade_filters.filters.account.input .. q.stats[1].value.min end }
end
package.preload["Classes.TradeHelpers"] = function()
  return { B64GzipEncode = function(s) return "ENC-" .. s end }
end
function new() return { Item = function(_, raw) return { raw = raw } end } end
local function dropdown(list)
  return { list = list, selIndex = 1,
    SetSel = function(self, i) self.selIndex = i; if self.onSel then self.onSel(list[i]) end end,
    SelByValue = function(self, v) for i, x in ipairs(self.list) do if x == v then self.selIndex = i end end end,
    GetSelValue = function(self) return self.list[self.selIndex] end }
end
trader = { slotTables = { { slotName = "Ring 1" }, { slotName = "Ring 2" },
             { slotName = "Socket", nodeId = 5 }, { slotName = "Megalomaniac", unique = true } },
  controls = {}, resultTbl = {}, sortedResultTbl = {}, lastQueries = {},
  pbRealm = "poe2", pbLeague = "Standard", tradeQueryGenerator = { calcContext = {} } }
main = { popups = {}, api = { authToken = "secret" } }
function main:ClosePopup() table.remove(self.popups, 1) end
launch = { main = main }
function trader:PriceItem()
  self.controls.league = dropdown({ "Standard", "My League" })
  self.controls.league.onSel = function(v) self.pbLeague = v end
  self.controls.pbNotice = { label = "" }
  for row = 1, 4 do
    self.controls["priceButton" .. row] = { label = "Price Item" }
    self.controls["bestButton" .. row] = { onClick = function()
      opts = { maxPrice = {}, maxLevel = {}, maxPriceType = dropdown({ "Exalted Orb Equivalent", "Chaos Orb" }) }
      opts.generateQuery = { onClick = function()
        main:ClosePopup()
        self.tradeQueryGenerator.calcContext.co = "running"
      end }
      table.insert(main.popups, 1, { controls = opts })
    end }
  end
  table.insert(main.popups, 1, { controls = self.controls })
end
function trader:ResetResultRow(row) self.resultTbl[row] = nil end
function trader:GetResultEvaluation() return { {} } end
function trader:GetResultScorePercent() return 12.5 end
build = { calcsTab = { GetMiscCalculator = function()
    return function(o) repSlot = o.repSlotName; assert(o.repItem.raw); return { Life = 750, Note = "x" } end, { Life = 700 }
  end }, itemsTab = { tradeQuery = trader } }
trader.itemsTab = { build = build, UpdateSockets = function() trader.slotTables[3].slotName = "Socket #1" end }
function finish(row)
  trader.tradeQueryGenerator.calcContext.co = nil
  trader.lastQueries[row] = "{}"
  trader.resultTbl[row] = { { item_string = "A", amount = 3, currency = "exalted", trader = "T", weight = "10.5" },
                            { item_string = "B", amount = 1, currency = "exalted", trader = "U", weight = "9" } }
  trader.sortedResultTbl[row] = { { index = 2 }, { index = 1 } }
end
function call(name, params) return MCPCommands[name](params or {}) end
"""


@pytest.fixture()
def lua():
    lupa = pytest.importorskip("lupa")
    runtime = lupa.LuaRuntime(unpack_returned_tuples=True)
    runtime.execute(LUA_STUB)
    runtime.execute(COMMANDS_LUA.read_text(encoding="utf-8"))
    return runtime


def test_search_flow_and_results(lua):
    lua.execute('assert(call("trade_open").opened)')
    lua.execute('assert(call("trade_state").phase == "idle")')
    lua.execute(
        'assert(call("trade_search", { slot = "Ring 2", league = "My League", max_price = 5, max_level = 39 }))'
    )
    assert lua.eval("opts.maxPrice.buf") == "5"
    assert lua.eval("opts.maxLevel.buf") == "39"
    assert lua.eval("trader.pbLeague") == "My League"
    assert lua.eval('call("trade_state").phase') == "calculating"
    assert lua.eval('call("trade_search", { slot = "Ring 1", league = "My League" })')[0] is None
    lua.execute("finish(2)")
    assert lua.eval('call("trade_state").phase') == "done"
    result = lua.eval('call("trade_results", { limit = 1 })')
    assert result["found"] == 2 and len(result["items"]) == 1
    item = result["items"][1]
    assert item["text"] == "B" and item["score_percent"] == 12.5
    assert dict(item["stats"]) == {"Life": 750}
    assert lua.eval("repSlot") == "Ring 2"
    assert item["url"] == "https://www.pathofexile.com/trade2/search/poe2/My%20League/ENC-U8"
    assert lua.eval('call("trade_close").closed') is True
    assert lua.eval("#main.popups") == 0


@pytest.mark.parametrize(
    "params, message",
    [
        ('{ slot = "Megalomaniac", league = "Standard" }', "Unknown slot"),
        ('{ slot = "Ring 2", league = "Nope" }', "League not available"),
        ('{ slot = "Ring 2", league = "Standard", currency = "Gold" }', "Unknown currency"),
    ],
)
def test_bad_input_leaves_only_the_trader_open(lua, params, message):
    lua.execute('call("trade_open")')
    result, error = lua.eval(f'call("trade_search", {params})')
    assert result is None and message in error
    assert lua.eval("#main.popups") == 1


def test_jewel_socket_is_searched_and_calculated_by_node(lua):
    lua.execute('call("trade_open")')
    assert "Socket #1" in list(lua.eval('call("trade_state").slots').values())
    lua.execute('assert(call("trade_search", { slot = "Socket #1", league = "Standard" }))')
    lua.execute("finish(3)")
    assert lua.eval('call("trade_results").found') == 2
    assert lua.eval("repSlot") == "Jewel 5"


def test_required_stats_reach_the_query_only_when_given(lua):
    lua.execute('call("trade_open")')
    lua.execute('assert(call("trade_search", { slot = "Ring 2", league = "Standard" }))')
    assert lua.eval("trader.tradeQueryGenerator.calcContext.requiredMods") is None
    lua.execute("finish(2)")
    lua.execute(
        'assert(call("trade_search", { slot = "Ring 2", league = "Standard",'
        ' required = { { id = "explicit.stat_1", min = 15 } } }))'
    )
    mod = lua.eval("trader.tradeQueryGenerator.calcContext.requiredMods")[1]
    assert (mod["tradeId"], mod["value"]) == ("explicit.stat_1", 15)


def test_open_respects_login_and_other_popups(lua):
    lua.execute("main.popups[1] = { controls = {} }")
    assert "popup" in lua.eval('call("trade_open")')[1]
    lua.execute("main.popups = {}; main.api.authToken = nil")
    assert "not logged in" in lua.eval('call("trade_open")')[1]


def test_trader_opened_by_user_stays_open(lua):
    lua.execute("trader:PriceItem()")
    lua.execute('assert(call("trade_open").opened == false)')
    assert lua.eval('call("trade_close").closed') is False
    assert lua.eval("#main.popups") == 1


def test_no_results_is_reported_as_failed_with_plain_notice(lua):
    lua.execute(
        'call("trade_open"); call("trade_search", { slot = "Ring 2", league = "Standard" })'
    )
    lua.execute("trader.tradeQueryGenerator.calcContext.co = nil")
    lua.execute('trader.controls.pbNotice.label = "^xFF0000No Matching ^7Results"')
    assert lua.eval('call("trade_state").phase') == "failed"
    assert lua.eval('call("trade_state").notice') == "No Matching Results"


def query_mods(*stats):
    """Build a QueryMods.lua like PoB's: (section, hash, slot category, text)."""
    out = "return {\n"
    for section in ("Explicit", "Implicit"):
        out += f'\t["{section}"] = {{\n'
        for kind, number, category, text in stats:
            if kind == section:
                out += (
                    f'\t\t["{number}"] = {{\n\t\t\t["{category}"] = {{\n\t\t\t\t["max"] = 9,\n'
                    f'\t\t\t}},\n\t\t\t["tradeMod"] = {{\n\t\t\t\t["id"] = "{kind.lower()}.stat_{number}",\n'
                    f'\t\t\t\t["text"] = "{text}",\n\t\t\t}},\n\t\t}},\n'
                )
        out += "\t},\n"
    return out + "}\n"


DATA = query_mods(
    ("Explicit", 1, "Ring", "#% to Chaos Resistance"),
    ("Explicit", 2, "Ring", "#% to Fire and Chaos Resistances"),
    ("Explicit", 3, "Ring", "# to maximum Life"),
    ("Explicit", 4, "Ring", "#% increased maximum Life"),
    ("Explicit", 5, "Boots", "#% increased Movement Speed"),
    ("Explicit", 6, "Chest", "# to Armour"),
    ("Explicit", 8, "BaseJewel", "#% increased Damage"),
    ("Implicit", 7, "Ring", "# to Strength"),
)


def test_stats_are_explicit_and_fit_the_slot():
    assert list(load_stats("Ring 2", DATA)) == [f"explicit.stat_{n}" for n in (1, 2, 3, 4)]
    assert list(load_stats("Body Armour", DATA)) == ["explicit.stat_6"]
    assert list(load_stats("Socket #1", DATA)) == ["explicit.stat_8"]
    assert len(load_stats("Weapon 1", DATA)) == 7


def test_stat_is_found_by_words_or_id():
    ring = load_stats("Ring 1", DATA)
    assert resolve_stat("chaos resistance=10", ring)[:2] == ("explicit.stat_1", 10)
    assert resolve_stat("to maximum life", ring)[:2] == ("explicit.stat_3", 1)
    assert resolve_stat("explicit.stat_4=5", ring)[:2] == ("explicit.stat_4", 5)


@pytest.mark.parametrize(
    "text, message",
    [
        ("maximum life=50", "several stats"),
        ("movement speed=15", "no stat for this slot"),
        ("=5", "no stat for this slot"),
        ("chaos resistance=lots", "Not a number"),
    ],
)
def test_unclear_stat_stops_instead_of_guessing(text, message):
    with pytest.raises(SystemExit, match=message):
        resolve_stat(text, load_stats("Ring 1", DATA))


JEWEL = """Rarity: RARE
Phoenix <Scar>
Ruby
Unique ID: abc
Item Level: 67
LevelReq: 0
Implicits: 0
{range:1}16% increased Critical Damage Bonus
Damage Penetrates 8% Fire Resistance
Corrupted"""


def test_item_text_is_split_into_name_fields_and_mods():
    name, fields, mods = parse_item(JEWEL)
    assert name == "Phoenix <Scar>"
    assert fields == [
        ("Rarity", "RARE"),
        ("Base", "Ruby"),
        ("Item Level", "67"),
        ("LevelReq", "0"),
    ]
    assert mods == [
        "16% increased Critical Damage Bonus",
        "Damage Penetrates 8% Fire Resistance",
        "Corrupted",
    ]


def test_magic_item_keeps_its_one_line_name():
    assert parse_item("Rarity: MAGIC\nSharp Ruby\n5% increased Damage") == (
        "Sharp Ruby",
        [("Rarity", "MAGIC")],
        ["5% increased Damage"],
    )


SAMPLE_PAGE = Path(__file__).resolve().parent / "fixtures" / "trade_page_sample.html"
SAMPLE = {
    "slot": "Sample page: Ring 2 (made-up items)",
    "baseline": {
        "TotalDPS": 1000,
        "TotalEHP": 4000,
        "Str": 85,
        "FireResist": 75,
        "ColdResist": 75,
        "ChaosResist": 0,
    },
    "items": [
        {
            "text": "Rarity: RARE\nSample Loop\nAmethyst Ring\nItem Level: 67\nLevelReq: 50\n"
            "Implicits: 1\n+10% to Chaos Resistance\n+60 to maximum Life\n"
            "12% increased Attack Damage <test>",
            "amount": 2,
            "currency": "exalted",
            "url": "https://example.com/a?b=1&c=2",
            "stats": {
                "TotalDPS": 1072,
                "TotalEHP": 4100,
                "Str": 85,
                "ReqStr": 80,
                "FireResist": 75,
                "ColdResist": 75,
                "ChaosResist": 10,
            },
            "review": {
                "reason": "Raises both damage and survivability for little.",
                "positives": ["Adds damage, life and chaos resistance at once."],
                "negatives": ["Replaces your current ring, so you lose its 20 mana."],
            },
        },
        {
            "text": "Rarity: RARE\nSample Coil\nRuby Ring\nItem Level: 40\nLevelReq: 30\n"
            "Implicits: 0\n20% increased Attack Damage\nCorrupted",
            "amount": 1,
            "currency": "chaos",
            "url": "https://example.com/b",
            "stats": {
                "TotalDPS": 1050,
                "TotalEHP": 3800,
                "Str": 68,
                "ReqStr": 80,
                "FireResist": 60,
                "ColdResist": 70,
                "ChaosResist": 0,
            },
        },
    ],
}


def test_page_matches_the_sample_in_the_repo(tmp_path):
    """Open tests/fixtures/trade_page_sample.html in a browser to see the format.

    After a wanted change to the page, rewrite the sample with
    write_page(SAMPLE_PAGE, SAMPLE) and look at it again.
    """
    page = tmp_path / "page.html"
    write_page(page, SAMPLE)
    assert page.read_text(encoding="utf-8") == SAMPLE_PAGE.read_text(encoding="utf-8")


def cards(tmp_path, *items):
    page = tmp_path / "page.html"
    write_page(page, {**SAMPLE, "items": list(items)})
    return page.read_text(encoding="utf-8").split("<section")[1:]


def test_card_is_name_link_then_five_rows_with_stats_together(tmp_path):
    card = cards(tmp_path, SAMPLE["items"][0])[0]
    assert re.findall(r"<th>(.*?)</th>", card) == [
        "Price",
        "Stats",
        "Why",
        "Good",
        "Bad",
    ]
    assert card.index("<h2>1. Sample Loop</h2>") < card.index("b=1&amp;c=2") < card.index("<table>")
    stats = re.search(r"<th>Stats</th><td>(.*?)</td>", card)[1].split("<br>")
    assert stats == [
        "Rare Amethyst Ring",
        "Item Level: 67",
        "LevelReq: 50",
        "+10% to Chaos Resistance",
        "+60 to maximum Life",
        "12% increased Attack Damage &lt;test&gt;",
    ]


def test_header_has_the_number_and_why_has_the_reason(tmp_path):
    page = "".join(cards(tmp_path, *SAMPLE["items"]))
    assert re.findall("<h2>(.*?)</h2>", page) == ["1. Sample Loop", "2. Sample Coil"]
    assert re.findall("<th>Why</th><td>(.*?)</td>", page) == [
        "Raises both damage and survivability for little.",
        "+5.0% main skill damage for 1 chaos.",
    ]


def test_negatives_say_what_the_build_must_change(tmp_path):
    card = cards(tmp_path, SAMPLE["items"][1])[0]
    listed = re.search(r'<ul class="negatives">(.*?)</ul>', card)[1]
    assert re.findall("<li>(.*?)</li>", listed) == [
        "Leaves you short of 12 Str (3 attribute passives): change passives to match, "
        "or get it from another item.",
        "Lowers resistance: Fire by 15 to 60% and Cold by 5 to 70%. Make it up on another item.",
        "Costs you 5.0% effective health.",
    ]


def test_written_review_never_hides_a_warning(tmp_path):
    review = {"reason": "S", "positives": ["1", "2", "3", "4"], "negatives": ["mine"]}
    item = {**SAMPLE["items"][1], "review": review}
    item["stats"] = {**item["stats"], "TotalEHP": 4000, "FireResist": 75, "ColdResist": 75}
    card = cards(tmp_path, item)[0]
    assert "<th>Why</th><td>S</td>" in card and "<li>4</li>" not in card
    assert card.index("short of 12 Str") < card.index("<li>mine</li>")


def test_search_keeps_only_the_most_valuable_stats(lua):
    lua.execute(
        """
        generator = trader.tradeQueryGenerator
        function generator:FinishQuery() sent = self.modWeights end
        function weights()
          return { { id = "low", meanStatDiff = 1, weight = 1 },
                   { id = "top", meanStatDiff = 9, weight = 1 },
                   { id = "mid", meanStatDiff = 5, weight = 1 } }
        end
        call("trade_open")
        assert(call("trade_search", { slot = "Ring 2", league = "Standard", max_stats = 2 }))
        generator.modWeights = weights(); generator:FinishQuery()
        """
    )
    assert [m["id"] for m in lua.eval("sent").values()] == ["top", "mid"]
    lua.execute(
        """
        finish(2)
        assert(call("trade_search", { slot = "Ring 2", league = "Standard" }))
        generator.modWeights = weights(); generator:FinishQuery()
        """
    )
    assert len(lua.eval("sent")) == 3


class FakePoB:
    """Refuses a search as too complex until it asks for few enough stats."""

    def __init__(self, allowed, notice="Query is too complex."):
        self.allowed, self.notice, self.tried = allowed, notice, []

    def ping(self):
        return {"build_name": "B"}

    def _send_command(self, name, params=None):
        if name == "trade_search":
            self.tried.append(params["max_stats"])
        ok = bool(self.tried) and self.tried[-1] <= self.allowed
        return {
            "get_calcs": {"level": 60},
            "trade_state": {
                "leagues": ["L"],
                "phase": "done" if ok else "failed",
                "notice": "" if ok else self.notice,
            },
            "trade_results": {"items": []},
        }.get(name, {})


def trade_args(**changes):
    values = dict(build=None, max_level=None, slot="Ring 2", league="L", max_price=None)
    values.update(currency=None, required=[], timeout=1, limit=1, max_stats=None)
    return pob_trade.argparse.Namespace(**{**values, **changes})


def test_search_asks_for_fewer_stats_while_the_site_refuses():
    pob = FakePoB(allowed=16)
    assert pob_trade.search(pob, trade_args())["items"] == []
    assert pob.tried == [24, 16]


def test_search_does_not_repeat_other_failures_or_a_chosen_cap():
    pob = FakePoB(allowed=0, notice="Rate limited")
    with pytest.raises(SystemExit, match="Rate limited"):
        pob_trade.search(pob, trade_args())
    assert pob.tried == [24]
    pob = FakePoB(allowed=0)
    with pytest.raises(SystemExit, match="too complex"):
        pob_trade.search(pob, trade_args(max_stats=20))
    assert pob.tried == [20]


def encode(query):
    packed = pob_trade.gzip.compress(pob_trade.json.dumps(query).encode())
    return pob_trade.base64.urlsafe_b64encode(packed).decode().rstrip("=")


def decode(url):
    code = url.rsplit("/", 1)[1]
    raw = pob_trade.base64.urlsafe_b64decode(code + "=" * (-len(code) % 4))
    return pob_trade.json.loads(pob_trade.gzip.decompress(raw))


@pytest.mark.parametrize("category", [{"option": "jewel"}, None])
def test_link_keeps_only_seller_category_and_price(category):
    query = {
        "status": {"option": "securable"},
        "stats": [{"type": "weight", "filters": [{"id": f"s{n}"} for n in range(24)]}],
        "filters": {
            "req_filters": {"filters": {"lvl": {"max": 64}}},
            "trade_filters": {
                "filters": {"account": {"input": "A#1"}, "price": {"max": 43, "option": "chaos"}}
            },
        },
    }
    if category:
        query["filters"]["type_filters"] = {"filters": {"category": category}}
    base = "https://www.pathofexile.com/trade2/search/poe2/My%20League/"
    item = {"url": base + encode(query), "amount": 2, "currency": "chaos"}
    link = pob_trade.simple_link(item)
    assert link.startswith(base)
    short = decode(link)
    assert short["stats"] == [{"type": "and", "filters": []}]
    price = {"option": "chaos", "min": 2, "max": 2}
    trade = {"filters": {"account": {"input": "A#1"}, "price": price}}
    expected = {"trade_filters": trade}
    if category:
        expected["type_filters"] = {"filters": {"category": category}}
    assert short["filters"] == expected
