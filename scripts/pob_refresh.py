#!/usr/bin/env python3
"""Re-import a character into the open Path of Building (PoE2) build and show what changed.

Uses Path of Building's own authorized character import through the MCP Bridge
add-on. The open build is updated in PoB but not saved to disk.

PoB pauses while its window is visible but unfocused, and keeps running while
the window is hidden. If PoB is paused, its window is hidden for the few seconds
this takes, then shown again without taking focus (Windows only).

Usage: python scripts/pob_refresh.py [--build Titan] [--character NAME] [--wait SECONDS]
"""

import argparse
import contextlib
import ctypes
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.pob import frame_pump  # noqa: E402
from src.pob.client import PoBClient, PoBCommandError, PoBConnectionError  # noqa: E402

STATS = (
    "level Life Mana ManaRegen EnergyShield Armour Evasion FireResist ColdResist LightningResist "
    "ChaosResist Str Dex Int Spirit HitChance AverageDamage TotalDPS TotalEHP"
).split()


@contextlib.contextmanager
def awake_pob(wait):
    """Yield a client for a responding PoB, hiding its paused window meanwhile."""
    pob = PoBClient.find_bridge(timeout=1.5)
    hwnd = None
    if pob is None and sys.platform == "win32":
        pids = (frame_pump.pid_listening_on(port) for port in PoBClient.BRIDGE_PORTS)
        pid = next((p for p in pids if p), None)
        hwnd = frame_pump.find_pob_window(pid) if pid else None
    show = ctypes.windll.user32.ShowWindowAsync if hwnd else None
    try:
        if hwnd:
            show(ctypes.c_void_p(hwnd), 0)  # SW_HIDE
        deadline = time.time() + wait
        while pob is None and time.time() < deadline:
            pob = PoBClient.find_bridge(timeout=3.0)
        if pob is None:
            raise SystemExit("Path of Building is not answering. Is it open with the add-on?")
        pob.timeout = 10.0
        yield pob
    finally:
        if hwnd:
            show(ctypes.c_void_p(hwnd), 8)  # SW_SHOWNA: show without activating


def snapshot(pob):
    """Return (stats, items by slot, skill groups, main socket group) for the open build."""
    result = pob._send_command("get_build", {"format": "xml"})
    root = ET.fromstring(result.get("xml") or result.get("build") or result.get("data"))
    items = {}
    for item in root.iter("Item"):
        text = re.sub(r"\{[^}]*\}", "", item.text or "")
        lines = [ln.strip() for ln in text.splitlines()]
        items[item.get("id")] = [ln for ln in lines if ln and not ln.startswith("Unique ID")]
    item_sets = root.find("Items")
    active = item_sets.get("activeItemSet")
    chosen = next((s for s in item_sets.iter("ItemSet") if s.get("id") == active), item_sets)
    gear = {s.get("name"): items.get(s.get("itemId"), []) for s in chosen.iter("Slot")}
    gear = {slot: lines for slot, lines in gear.items() if lines}
    skills = sorted(
        " + ".join(f"{g.get('nameSpec')} ({g.get('level')})" for g in sk.iter("Gem"))
        for sk in root.iter("Skill")
        if sk.find("Gem") is not None and not sk.get("source")
    )
    return pob._send_command("get_calcs"), gear, skills, root.find("Build").get("mainSocketGroup")


def wait_import(pob, success, timeout=30):
    """Poll until PoB reports `success`; raise with PoB's own message otherwise."""
    status = ""
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.5)
        state = pob._send_command("import_get_state")
        status = re.sub(r"\^(x[0-9A-Fa-f]{6}|\d)", "", state.get("status", ""))
        if success in status:
            return state
        if state.get("mode") not in ("IMPORTING", "DOWNLOADCHARLIST"):
            raise SystemExit(f"Import stopped: {status} (mode {state.get('mode')})")
    raise SystemExit(f"Import timed out: {status}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--build", default="Titan", help="name the open PoB build must have")
    ap.add_argument("--character", help="default: the character last imported into this build")
    ap.add_argument("--wait", type=float, default=30, help="seconds to wait for PoB to answer")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    with awake_pob(args.wait) as pob:
        refresh(pob, args)


def refresh(pob, args):
    """Check the open build, re-import the character and print the differences."""
    name = pob.ping().get("build_name")
    if name != args.build:
        raise SystemExit(f"Open build is {name!r}, not {args.build!r}; nothing was changed.")

    before = snapshot(pob)
    pob._send_command("import_download_list")
    state = wait_import(pob, "Character list successfully retrieved")
    if args.character:
        pob._send_command("import_select_char", {"name": args.character})
    else:
        index = state.get("sel_index")
        chosen = next((c for c in state["characters"] if c["index"] == index), {})
        detail = re.sub(r"\^(x[0-9A-Fa-f]{6}|\d)", "", chosen.get("detail") or "")
        print(f"Character: {chosen.get('name')} ({detail})")
        if before[0].get("ascendancy", "") not in detail:
            raise SystemExit("Selected character's class differs from the build; use --character.")
    # Tree before items: the reverse order can crash PoB (see commands.lua).
    pob._send_command("import_run", {"what": "tree"})
    wait_import(pob, "Passive tree and jewels successfully imported")
    pob._send_command("import_run", {"what": "items"})
    wait_import(pob, "Items and skills successfully imported")
    time.sleep(1.5)  # let PoB recalculate
    after = snapshot(pob)

    print(f"Main socket group: {before[3]} -> {after[3]} ({after[0].get('MainSkill')})")
    changed = False
    for key in STATS:
        a, b = before[0].get(key), after[0].get(key)
        if a != b:
            changed = True
            print(f"  {key}: {a} -> {b}")
    for slot in sorted(set(before[1]) | set(after[1])):
        a, b = before[1].get(slot), after[1].get(slot)
        if a != b:
            changed = True
            print(
                f"\n[{slot}]\n  was: {' | '.join(a or ['empty'])}\n  now: {' | '.join(b or ['empty'])}"
            )
    for label, a, b in (("-", before[2], after[2]), ("+", after[2], before[2])):
        for group in a:
            if group not in b:
                changed = True
                print(f"  skill {label} {group}")
    print("\nREFRESHED" + ("" if changed else ": no differences since the last import"))


if __name__ == "__main__":
    try:
        main()
    except (PoBConnectionError, PoBCommandError) as e:
        raise SystemExit(f"Path of Building error: {e}")
