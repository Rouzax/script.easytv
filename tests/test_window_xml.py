"""Structural rules for the shipped window XML."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

SKIN_DIR = Path(__file__).resolve().parent.parent / "resources/skins/Default/1080i"
WINDOWS = sorted(SKIN_DIR.glob("script-easytv-*.xml"))

# Containers Kodi fills from Python in onInit: they are empty when the window
# opens and Kodi moves focus to the default control.
_ITEM_CONTAINERS = {"list", "fixedlist", "wraplist", "panel"}


def test_windows_are_found():
    assert WINDOWS


@pytest.mark.parametrize("path", WINDOWS, ids=lambda p: p.name)
def test_default_control_is_never_an_item_list(path):
    # Kodi focuses the default control before onInit adds the items, so a list
    # there cannot take focus: kodi.log gets "Control N in window 13000 has
    # been asked to focus, but it can't" on every open. Python moves focus to
    # the list once it is filled.
    root = ET.parse(path).getroot()
    default = root.findtext("defaultcontrol")
    if default is None:
        return
    types = {c.get("id"): c.get("type") for c in root.iter("control")}
    assert types.get(default.strip()) not in _ITEM_CONTAINERS, (
        path.name, default, types.get(default.strip()))
