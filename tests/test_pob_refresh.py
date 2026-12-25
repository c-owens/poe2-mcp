"""Which character scripts/pob_refresh.py imports over the open build."""

import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from pob_refresh import pick_character  # noqa: E402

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
