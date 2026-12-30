#!/usr/bin/env python3
"""Search the PoE2 trade site for one gear slot through Path of Building's own Trader.

Presses "Find best" in PoB's Trader through the MCP Bridge add-on, then prints
each listing with its price, mods, link and effect on the open build. PoB does
the login and rate limiting. Nothing is bought, whispered or equipped.

Usage: python scripts/pob_trade.py "Ring 2" --league NAME [--max-price 5] [--json]
       ... --require "chaos resistance=10" --require "to maximum life=50"
"""

import argparse
import base64
import gzip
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

STAT_CAPS = (24, 16, 10)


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


def simple_link(item):
    """Return a short trade link for one listing: its seller, category and exact price.

    PoB's own link repeats the whole weighted query plus the seller, which the
    trade site refuses as too complex. The short one can also show other items
    the seller lists in that category at the same price.
    """
    base, _, code = item["url"].rpartition("/")
    query = json.loads(gzip.decompress(base64.urlsafe_b64decode(code + "=" * (-len(code) % 4))))
    filters = query["filters"]
    price = {"option": item["currency"], "min": item["amount"], "max": item["amount"]}
    short = {
        "status": query["status"],
        "stats": [{"type": "and", "filters": []}],
        "filters": {
            "trade_filters": {
                "filters": {
                    "account": filters["trade_filters"]["filters"]["account"],
                    "price": price,
                }
            }
        },
    }
    category = filters.get("type_filters", {}).get("filters", {}).get("category")
    if category:
        short["filters"]["type_filters"] = {"filters": {"category": category}}
    packed = gzip.compress(json.dumps(short, separators=(",", ":")).encode(), mtime=0)
    return f"{base}/{base64.urlsafe_b64encode(packed).decode().rstrip('=')}"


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
        # The trade site can lower its complexity limit below the one PoB fills
        # queries to, so ask for fewer stats and step down while it still refuses.
        for max_stats in [args.max_stats] if args.max_stats else STAT_CAPS:
            pob._send_command("trade_search", {**params, "max_stats": max_stats})
            state = poll(
                pob, lambda s: s["phase"] in ("done", "failed"), args.timeout, "waiting for results"
            )
            if state["phase"] == "done" or "too complex" not in state["notice"]:
                break
        if state["phase"] == "failed":
            raise SystemExit(f"Search failed: {state['notice'] or 'no reason given by PoB'}")
        pob.timeout = 30.0  # PoB recalculates the build once per listing
        result = {"build": build, **pob._send_command("trade_results", {"limit": args.limit})}
        for item in result["items"]:
            if item.get("url"):
                item["url"] = simple_link(item)
        return result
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


# Fixed colors: a page cannot read the background of the app that shows it. These
# are close to Claude's dark theme; change --page to match another background.
PAGE_STYLE = """
:root{color-scheme:dark;--page:#1f1e1d;--card:#292826;--line:#403e3a;--text:#e8e6dc;--dim:#aaa79c}
body{margin:0 auto;padding:24px 16px;max-width:720px;background:var(--page);color:var(--text);
font:16px/1.5 system-ui,sans-serif}
h1{font-size:18px;font-weight:600;color:var(--dim);margin:0 0 16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px 20px;
margin:0 0 20px}
h2{font-size:26px;line-height:1.2;margin:0 0 4px;color:#ecd98a}
a{color:#8ab8f0}
table{width:100%;border-collapse:collapse;margin:14px 0}
th,td{text-align:left;vertical-align:top;padding:6px 0;border-top:1px solid var(--line)}
th{width:130px;padding-right:12px;font-weight:400;color:var(--dim)}
ul{margin:0;padding-left:20px}
.positives li::marker{color:#8fce9a}
.negatives li::marker{color:#f0a08a}
"""


def parse_item(text):
    """Return (name, [(label, value)], [mod line]) from a listing's item text."""
    lines = [ln.strip() for ln in re.sub(r"\{[^}]*\}", "", text).splitlines() if ln.strip()]
    fields, rest = [], []
    for line in lines:
        label, colon, value = line.partition(": ")
        if label in ("Implicits", "Unique ID"):
            continue
        if colon and not re.search(r"\d+%|^[+-]", label):
            fields.append((label, value))
        else:
            rest.append(line)
    rarity = dict(fields).get("Rarity", "")
    name = rest.pop(0) if rest else "Item"
    if rarity in ("RARE", "UNIQUE") and rest:
        fields.insert(1, ("Base", rest.pop(0)))
    return name, fields, rest


def join_words(words):
    """Return "a", "a and b" or "a, b and c"."""
    return " and ".join(filter(None, [", ".join(words[:-1]), *words[-1:]]))


def auto_review(item, baseline):
    """Return (reason, positives, warnings, drawbacks) from PoB's numbers alone.

    Warnings are losses and gaps the build must make up elsewhere, so they are
    always shown; drawbacks only matter when there is room.
    """
    stats = item["stats"]
    price = f"{item['amount']} {item['currency']}"
    changes = []
    for key, label in (("TotalDPS", "main skill damage"), ("TotalEHP", "effective health")):
        old = baseline.get(key)
        change = 100 * (stats.get(key, 0) / old - 1) if old else 0
        if abs(change) >= 0.05:
            changes.append((change, f"{change:+.1f}% {label}"))
    gains = [text for change, text in changes if change > 0]
    reason = f"{join_words(gains) or 'No gain'} for {price}."
    positives = [f"{text}." for text in gains]

    warnings = []
    short = []
    for attr in ("Str", "Dex", "Int"):
        gap = stats.get("Req" + attr, 0) - stats.get(attr, 0)
        if gap > 0:
            passives = -(-gap // 5)
            short.append(
                f"{gap:.0f} {attr} ({passives:.0f} attribute passive{'s' * (passives > 1)})"
            )
    if short:
        warnings.append(
            f"Leaves you short of {join_words(short)}: change passives to match, "
            "or get it from another item."
        )
    lower, higher = [], []
    for element in ("Fire", "Cold", "Lightning", "Chaos"):
        new = stats.get(element + "Resist", 0)
        diff = new - baseline.get(element + "Resist", 0)
        if diff <= -0.5:
            lower.append(f"{element} by {-diff:.0f} to {new:.0f}%")
        elif diff >= 0.5:
            higher.append(f"{element} +{diff:.0f}")
    if lower:
        warnings.append(f"Lowers resistance: {join_words(lower)}. Make it up on another item.")
    if higher:
        positives.append(f"Raises resistance: {join_words(higher)}.")
    losses = [text.lstrip("-") for change, text in changes if change < 0]
    if losses:
        warnings.append(f"Costs you {join_words(losses)}.")
    drawbacks = []
    if re.search(r"^Corrupted$", item["text"], re.M):
        drawbacks.append("Corrupted, so you can't change it with currency.")
    return reason, positives, warnings, drawbacks


def write_page(path, result):
    """Write a local HTML page with one card per listing, best first.

    Each card shows its rank and name, the trade link, the price, all stats together,
    then rows "Why" (it ranks there), "Good" and "Bad" (one to three points each).
    An item may carry its own "review": {"reason": str, "positives": [...],
    "negatives": [...]}, which replaces the text worked out from PoB's numbers,
    except that PoB's warnings always stay.
    """
    cards = []
    for rank, item in enumerate(result["items"], 1):
        name, fields, mods = parse_item(item["text"])
        reason, positives, warnings, drawbacks = auto_review(item, result["baseline"])
        review = item.get("review", {})
        reason = review.get("reason") or reason
        positives = (review.get("positives") or positives)[:3]
        negatives = (warnings + (review.get("negatives") or drawbacks))[:3]
        info = dict(fields)
        about = [info.pop("Rarity", "").capitalize(), info.pop("Base", "")]
        extra = [f"{label}: {value}" for label, value in info.items() if value != "0"]
        rows = [
            ("Price", [f"{item['amount']} {item['currency']}"]),
            ("Stats", [*filter(None, [" ".join(filter(None, about))]), *extra, *mods]),
            ("Why", [reason]),
            ("Good", positives or ["None found in Path of Building's numbers."]),
            ("Bad", negatives or ["None found in Path of Building's numbers."]),
        ]
        cells = []
        for label, lines in rows:
            kind = {"Good": "positives", "Bad": "negatives"}.get(label)
            if kind:
                body = "".join(f"<li>{html.escape(line)}</li>" for line in lines)
                body = f'<ul class="{kind}">{body}</ul>'
            else:
                body = "<br>".join(html.escape(line) for line in lines)
            cells.append(f"<tr><th>{label}</th><td>{body}</td></tr>")
        url = html.escape(item.get("url") or "")
        target = 'target="_blank" rel="noopener"'
        link = f'<a href="{url}" {target}>Open on trade site</a>' if url else "No link"
        cards.append(
            f'<section class="card">\n<h2>{rank}. {html.escape(name)}</h2>\n{link}\n'
            f"<table>\n{chr(10).join(cells)}\n</table>\n</section>\n"
        )
    title = html.escape(result["slot"])
    page = (
        '<!DOCTYPE html>\n<html lang="en">\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f"<title>{title}</title>\n<style>{PAGE_STYLE}</style>\n<h1>{title}</h1>\n"
        f"{''.join(cards)}</html>\n"
    )
    Path(path).write_text(page, encoding="utf-8", newline="\n")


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
    ap.add_argument(
        "--max-stats",
        type=int,
        help="most stats to search for; default: 24, then fewer if the site refuses",
    )
    ap.add_argument("--limit", type=int, default=10, help="listings to show")
    ap.add_argument("--timeout", type=float, default=120, help="seconds to wait for results")
    ap.add_argument("--build", help="stop unless the open PoB build has this name")
    ap.add_argument("--json", action="store_true", help="print the raw results")
    ap.add_argument("--html", help="also write the listings to this local page as cards")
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
