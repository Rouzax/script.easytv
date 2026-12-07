"""Structural rules for the shipped window XML."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

SKIN_DIR = Path(__file__).resolve().parent.parent / "resources/skins/Default/1080i"
WINDOWS = sorted(SKIN_DIR.glob("script-easytv-*.xml"))
MEDIA_DIR = SKIN_DIR.parent / "media"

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


def _root(path: Path) -> ET.Element:
    return ET.parse(path).getroot()


# What a colour may be: an ARGB literal, or a theme colour read from the Home
# window (see resources/lib/ui/__init__.py::publish_colors). A named colour
# resolves against the active skin's colors.xml and differs per skin.
_COLOUR = re.compile(
    r"^(?:[0-9A-Fa-f]{8}|\$INFO\[Window\(Home\)\.Property\(EasyTV\.[A-Za-z]+\)\])$")
_COLOUR_TAGS = {"textcolor", "focusedcolor", "selectedcolor", "disabledcolor",
                "shadowcolor", "invalidcolor", "colordiffuse"}


@pytest.mark.parametrize("path", WINDOWS, ids=lambda p: p.name)
def test_colours_are_literals_or_theme_properties(path):
    for element in _root(path).iter():
        values = []
        if element.tag in _COLOUR_TAGS:
            values.append((element.text or "").strip())
        if element.get("colordiffuse") is not None:
            values.append(element.get("colordiffuse", "").strip())
        for value in values:
            assert _COLOUR.match(value), (path.name, element.tag, value)


@pytest.mark.parametrize("path", WINDOWS, ids=lambda p: p.name)
def test_every_texture_ships(path):
    # Only the add-on's own media: a skin-relative texture exists in one skin
    # and is missing, or looks different, in the next.
    for element in _root(path).iter():
        if not element.tag.startswith("texture") and element.tag not in {"imagepath"}:
            continue
        name = (element.text or "").strip()
        if not name or name == "-" or name.startswith("$"):
            continue  # empty, or filled from Python / a ListItem
        assert name.startswith("easytv/"), (path.name, element.tag, name)
        assert (MEDIA_DIR / name).is_file(), (path.name, name)


@pytest.mark.parametrize("path", WINDOWS, ids=lambda p: p.name)
def test_every_button_sets_its_own_text_offset(path):
    # A skin's <default type="button"> fills in what a window leaves out, in
    # add-on windows too: Arctic Zephyr Mod's 30 px offset cuts short labels.
    for control in _root(path).iter("control"):
        if control.get("type") in {"button", "edit"}:
            assert control.findtext("textoffsetx") is not None, (path.name, control.get("id"))


@pytest.mark.parametrize("path", WINDOWS, ids=lambda p: p.name)
def test_no_clickable_control_uses_a_sort_or_view_id(path):
    # WindowXML handles clicks on ids 3 and 4 as its own sort controls and
    # never passes them to onClick. (Id 2 does reach onClick on Kodi 21; the
    # show selector's search box relies on it.)
    for control in _root(path).iter("control"):
        if control.get("type") in {"button", "edit", "radiobutton", "list",
                                   "fixedlist", "wraplist", "panel"}:
            assert control.get("id") not in {"3", "4"}, (path.name, control.get("id"))


@pytest.mark.parametrize("path", WINDOWS, ids=lambda p: p.name)
def test_every_button_can_be_reached(path):
    # A button no navigation leads to can only be clicked with a mouse.
    root = _root(path)
    targets = {(root.findtext("defaultcontrol") or "").strip()}
    for control in root.iter("control"):
        for key in ("onup", "ondown", "onleft", "onright"):
            # A key can have several entries, each with a condition; any is a route.
            targets |= {(nav.text or "").strip() for nav in control.findall(key)}
    # A grouplist moves focus between its own children.
    for group in root.iter("control"):
        if group.get("type") == "grouplist":
            ids = {c.get("id") for c in group.findall("control")}
            if ids & targets or group.get("id") in targets:
                targets |= ids
    for control in root.iter("control"):
        if control.get("type") in ("button", "edit"):
            assert control.get("id") in targets, (path.name, control.get("id"))
