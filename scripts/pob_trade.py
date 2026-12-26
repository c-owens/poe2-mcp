#!/usr/bin/env python3
"""Search the PoE2 trade site for one gear slot through Path of Building's own Trader.

Presses "Find best" in PoB's Trader through the MCP Bridge add-on, then prints
each listing with its price, mods, link and effect on the open build. PoB does
the login and rate limiting. Nothing is bought, whispered or equipped.

Usage: python scripts/pob_trade.py "Ring 2" --league NAME [--max-price 5] [--json]
       ... --require "chaos resistance=10" --require "to maximum life=50"
"""

import argparse
import html
import json
import re
import sys
import time
from pathlib import Path

from pob_refresh import awake_pob  # also puts the repo root on sys.path

from src.pob.client import PoBCommandError, PoBConnectionError
from src.pob.installer import find_pob_installation

SHOWN = (
    "Life Mana EnergyShield Armour Evasion Spirit FireResist ColdResist LightningResist "
    "ChaosResist Str Dex Int AverageDamage TotalEHP ManaCost EffectiveMovementSpeedMod"
).split()


def poll(pob, ready, timeout, what):
    """Poll trade_state until ready(state) is true and return that state."""
    state = {}
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = pob._send_command("trade_state")
        if ready(state):
            return state
        time.sleep(0.5)
    raise SystemExit(f"Timed out {what}. {state.get('notice', '')}".strip())


def load_stats(slot, data=None):
    """Return {trade id: text} of the explicit stats PoB knows for this slot.

    Read from PoB's own Data/QueryMods.lua, so new stats need no code here.
    Weapon slots return the stats of every weapon type.
    """
    if data is None:
        root = find_pob_installation()
        paths = [root / "Data/QueryMods.lua", root / "src/Data/QueryMods.lua"] if root else []
        path = next((p for p in paths if p.is_file()), None)
        if path is None:
            raise SystemExit("Path of Building's Data/QueryMods.lua was not found.")
        data = path.read_text(encoding="utf-8")
    name = re.sub(r" \d+( Swap)?$", "", slot)
    category = {"Body Armour": "Chest", "Weapon": None}.get(name, name)
    if name == "Flask":
        category = "LifeFlask" if slot.endswith("1") else "ManaFlask"
    if name.startswith("Socket #"):
        category = "BaseJewel"
    explicit = re.search(r'^\t\["Explicit"\] = \{\n(.*?)^\t\}', data, re.M | re.S)
    stats = {}
    for block in re.split(r'^\t\t\["', explicit.group(1) if explicit else "", flags=re.M)[1:]:
        found = re.search(r'\["id"\] = "([^"]+)",\s*\["text"\] = "([^"]*)"', block)
        if found and (category is None or f'\n\t\t\t["{category}"]' in block):
            stats[found[1]] = found[2]
    return stats


def resolve_stat(requirement, stats):
    """Turn "stat words=minimum" into (trade id, minimum, stat text).

    The stat must contain every given word; the one with the fewest other words
    wins. A tie or no match stops with the choices, so nothing is guessed.
    """
    name, _, minimum = requirement.partition("=")
    name = name.strip()
    try:
        minimum = float(minimum or 1)
    except ValueError:
        raise SystemExit(f"Not a number in --require {requirement!r}") from None
    if name in stats:
        return name, minimum, stats[name]

    def words(text):
        return re.findall(r"[a-z]+", text.lower())

    wanted = words(name)
    matches = [
        (len(words(text)) - len(wanted), text, stat)
        for stat, text in stats.items()
        if wanted and set(wanted) <= set(words(text))
    ]
    matches.sort()
    best = [m for m in matches if m[0] == matches[0][0]]
    if len(best) != 1:
        listed = "".join(f"\n  {stat}  {text}" for _, text, stat in matches[:15])
        problem = "matches several stats" if matches else "matches no stat for this slot"
        raise SystemExit(f"{name!r} {problem}; use more words or an id.{listed}")
    return best[0][2], minimum, best[0][1]


def search(pob, args):
    """Run one search in PoB and return the trade_results reply."""
    build = pob.ping().get("build_name")
    if args.build and build != args.build:
        raise SystemExit(f"Open build is {build!r}, not {args.build!r}; nothing was searched.")
    level = args.max_level or pob._send_command("get_calcs").get("level")
    if not level:
        raise SystemExit("PoB did not report the character level; pass --max-level.")
    pob._send_command("trade_open")
    try:
        poll(pob, lambda s: s["leagues"], 30, "loading the league list")
        params = {"slot": args.slot, "league": args.league, "max_level": int(level)}
        if args.max_price:
            params["max_price"] = args.max_price
        if args.currency:
            params["currency"] = args.currency
        if args.required:
            params["required"] = [{"id": i, "min": least} for i, least, _ in args.required]
        pob._send_command("trade_search", params)
        state = poll(
            pob, lambda s: s["phase"] in ("done", "failed"), args.timeout, "waiting for results"
        )
        if state["phase"] == "failed":
            raise SystemExit(f"Search failed: {state['notice'] or 'no reason given by PoB'}")
        pob.timeout = 30.0  # PoB recalculates the build once per listing
        return {"build": build, **pob._send_command("trade_results", {"limit": args.limit})}
    finally:
        pob._send_command("trade_close")


def describe(item, baseline):
    """Return printable lines for one listing."""
    text = re.sub(r"\{[^}]*\}", "", item["text"])
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    score = item.get("score_percent")
    head = f"{item['amount']} {item['currency']}"
    if score is not None:
        head += f", PoB score {score:+.1f}%"
    stats = item["stats"]
    changes = []
    for key in SHOWN:
        diff = stats.get(key, 0) - baseline.get(key, 0)
        if abs(diff) >= 0.05:
            changes.append(f"{key} {diff:+.1f}".replace(".0", ""))
    out = [head, "  " + " | ".join(lines), "  change: " + (", ".join(changes) or "none")]
    for attr in ("Str", "Dex", "Int"):
        need = stats.get("Req" + attr, 0)
        if need > stats.get(attr, 0):
            out.append(
                f"  WARNING: gear would need {need:.0f} {attr}, has {stats.get(attr, 0):.0f}"
            )
    if item.get("url"):
        out.append("  " + item["url"])
    return out


def write_page(path, result):
    """Write a local HTML page with a clickable trade link per listing."""
    rows = []
    for item in result["items"]:
        *lines, last = describe(item, result["baseline"])
        text = html.escape("\n".join(lines if item.get("url") else [*lines, last]))
        link = html.escape(item.get("url") or "")
        rows.append(f'<li><pre>{text}</pre><a href="{link}">Open on trade site</a></li>')
    style = "<style>pre{white-space:pre-wrap;margin-bottom:4px}li{margin:16px}</style>"
    title = html.escape(result["slot"])
    page = (
        f"<!DOCTYPE html><meta charset=utf-8><title>{title}</title>{style}<ol>{''.join(rows)}</ol>"
    )
    Path(path).write_text(page, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("slot", help='PoB slot name, e.g. "Ring 2", "Body Armour" or "Socket #1"')
    ap.add_argument("--league", required=True)
    ap.add_argument("--max-price", type=int)
    ap.add_argument("--currency", help='e.g. "Exalted Orb"; default: any, as exalted equivalent')
    ap.add_argument("--max-level", type=int, help="default: the build's level")
    ap.add_argument(
        "--require",
        action="append",
        default=[],
        metavar="STAT=MIN",
        help='only listings with this stat, e.g. "movement speed=15"; repeat to require several',
    )
    ap.add_argument("--limit", type=int, default=10, help="listings to show")
    ap.add_argument("--timeout", type=float, default=120, help="seconds to wait for results")
    ap.add_argument("--build", help="stop unless the open PoB build has this name")
    ap.add_argument("--json", action="store_true", help="print the raw results")
    ap.add_argument("--html", help="also write the listings and links to this local page")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    stats = load_stats(args.slot) if args.require else {}
    args.required = [resolve_stat(text, stats) for text in args.require]
    for _, least, text in args.required:
        print(f"Requiring: {text} (at least {least:g})", file=sys.stderr)

    with awake_pob(30) as pob:
        result = search(pob, args)
    if args.html:
        write_page(args.html, result)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    print(f"Build: {result['build']}")
    print(f"{result['slot']}: {result['found']} listings, showing {len(result['items'])}")
    for number, item in enumerate(result["items"], 1):
        print(f"\n{number}. " + "\n".join(describe(item, result["baseline"])))


if __name__ == "__main__":
    try:
        main()
    except (PoBConnectionError, PoBCommandError) as e:
        raise SystemExit(f"Path of Building error: {e}")
