"""What scripts/pob_refresh.py imports over the open build, and the penalty it uses."""

import hashlib
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import pob_refresh  # noqa: E402
from pob_refresh import pick_character, resistance_penalty  # noqa: E402

CHARACTERS = [{"name": "First"}, {"name": "Zweit\u00e4"}]


def test_defaults_to_the_character_the_build_came_from():
    last_hash = hashlib.sha1("Zweit\u00e4".encode()).hexdigest()
    assert pick_character(CHARACTERS, last_hash)["name"] == "Zweit\u00e4"


@pytest.mark.parametrize("last_hash", [None, "0" * 40])
def test_refuses_a_build_without_a_matching_character(last_hash):
    with pytest.raises(SystemExit, match="nothing was changed"):
        pick_character(CHARACTERS, last_hash)


def test_requested_character_wins_and_must_exist():
    assert pick_character(CHARACTERS, None, "First")["name"] == "First"
    with pytest.raises(SystemExit, match="not found"):
        pick_character(CHARACTERS, None, "Nobody")


def test_penalty_comes_from_the_active_config_set():
    root = ET.fromstring(
        '<PathOfBuilding2><Config activeConfigSet="2">'
        '<ConfigSet id="1"><Input name="resistancePenalty" number="-10"/></ConfigSet>'
        '<ConfigSet id="2"><Input name="resistancePenalty" number="-40"/></ConfigSet>'
        "</Config></PathOfBuilding2>"
    )
    assert resistance_penalty(root) == -40


@pytest.mark.parametrize("xml", ["<P/>", '<P><Config activeConfigSet="1"/></P>'])
def test_penalty_without_a_setting_is_pobs_default(xml):
    assert resistance_penalty(ET.fromstring(xml)) == -60


class FakePoB:
    """Records commands; importing resets the penalty to PoB's guess, as PoB does."""

    def __init__(self, penalty):
        self.penalty = penalty
        self.sent = []

    def ping(self):
        return {"build_name": "Test"}

    def set_config_input(self, key, value):
        self.sent.append((key, value))
        self.penalty = value

    def _send_command(self, name, params=None):
        self.sent.append((name, (params or {}).get("what")))
        if name == "import_run":
            self.penalty = -40
        if name == "import_get_state":
            status = (
                "Character list successfully retrieved; "
                "Passive tree and jewels successfully imported; "
                "Items and skills successfully imported"
            )
            return {"status": status, "characters": CHARACTERS}
        if name == "get_build":
            digest = hashlib.sha1(b"First").hexdigest()
            return {
                "xml": '<P><Build mainSocketGroup="1"/><Items activeItemSet="1"/>'
                f'<Import lastCharacterHash="{digest}"/><Config activeConfigSet="1">'
                f'<ConfigSet id="1"><Input name="resistancePenalty" number="{self.penalty}"/>'
                "</ConfigSet></Config></P>"
            }
        return {}


@pytest.mark.parametrize(
    "option, line",
    [
        (50, "-50% -> -50% (set by --penalty)"),
        (0, "-50% -> 0% (set by --penalty)"),
        (None, "-50% -> -40% (Path of Building's guess)"),
    ],
)
def test_penalty_is_set_after_the_import_resets_it(monkeypatch, capsys, option, line):
    monkeypatch.setattr(pob_refresh.time, "sleep", lambda seconds: None)
    pob = FakePoB(penalty=-50)
    pob_refresh.refresh(pob, SimpleNamespace(build=None, character=None, penalty=option))
    assert line in capsys.readouterr().out
    assert pob.penalty == (-40 if option is None else -option)
    if option is not None:
        last_import = pob.sent.index(("import_run", "items"))
        assert pob.sent.index(("resistancePenalty", -option)) > last_import
