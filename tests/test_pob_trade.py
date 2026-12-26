"""Trade commands of the bridge add-on, run under lupa against a stub Trader.

Skipped when lupa is not installed. The stub mirrors how PoB's TradeQuery and
its "Query Options" popup hand control back and forth.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from pob_trade import load_stats, resolve_stat  # noqa: E402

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
