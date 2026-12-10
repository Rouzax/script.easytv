"""Theme colours are published on the Home window and read from there."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List

import pytest

from resources.lib import ui
from resources.lib.constants import THEME_COLORS

SKIN_DIR = Path(__file__).resolve().parent.parent / "resources/skins/Default/1080i"


class _Home:
    def __init__(self) -> None:
        self.props: Dict[str, str] = {}

    def setProperty(self, name: str, value: str) -> None:
        self.props[name] = value

    def getProperty(self, name: str) -> str:
        return self.props.get(name, "")


class _Addon:
    def __init__(self, theme: str) -> None:
        self._theme = theme

    def getSetting(self, key: str) -> str:
        return self._theme if key == "theme" else ""


@pytest.fixture
def home(monkeypatch) -> _Home:
    window = _Home()
    opened: List[int] = []
    monkeypatch.setattr(ui.xbmcgui, "Window",
                        lambda window_id: opened.append(window_id) or window)
    window.opened = opened  # type: ignore[attr-defined]
    return window


def _use_addon(monkeypatch, themes: Dict[str, str]) -> List[object]:
    asked: List[object] = []

    def addon(addon_id=None):
        asked.append(addon_id)
        return _Addon(themes.get(addon_id or "", themes.get("", "0")))

    monkeypatch.setattr(ui.xbmcaddon, "Addon", addon)
    return asked


def test_publish_theme_puts_the_chosen_colours_on_the_home_window(monkeypatch, home):
    _use_addon(monkeypatch, {"": "2"})
    ui.publish_theme()
    assert set(home.opened) == {10000}  # type: ignore[attr-defined]
    assert home.props == THEME_COLORS["2"]


def test_publish_theme_reads_the_theme_of_the_given_addon(monkeypatch, home):
    asked = _use_addon(monkeypatch, {"": "0", "script.easytv.kids": "3"})
    ui.publish_theme("script.easytv.kids")
    assert asked == ["script.easytv.kids"]
    assert home.props == THEME_COLORS["3"]


@pytest.mark.parametrize("stored", ["", "9", "x"])
def test_publish_theme_falls_back_to_golden_hour(monkeypatch, home, stored):
    _use_addon(monkeypatch, {"": stored})
    ui.publish_theme()
    assert home.props == THEME_COLORS["0"]


def test_theme_preview_property_overrides_the_setting(monkeypatch, home):
    _use_addon(monkeypatch, {"": "2"})
    home.props["EasyTV.ThemePreview"] = "3"
    assert ui.theme_index(_Addon("2")) == "3"
    assert ui.theme_colors() == THEME_COLORS["3"]


@pytest.mark.parametrize("preview", ["", "9", "x"])
def test_theme_index_ignores_an_unknown_preview_value(home, preview):
    home.props["EasyTV.ThemePreview"] = preview
    assert ui.theme_index(_Addon("2")) == "2"


def test_the_theme_setting_is_read_in_one_place():
    # A second reader would miss the preview override.
    root = SKIN_DIR.parents[2]
    readers = [str(p.relative_to(root)) for p in root.rglob("*.py")
               if re.search(r"getSetting\((SETTING_THEME|['\"]theme['\"])", p.read_text(encoding="utf-8"))]
    assert readers == ["lib/ui/__init__.py"]


def test_publish_colors_sets_the_given_palette(home):
    ui.publish_colors(THEME_COLORS["1"])
    assert home.props == THEME_COLORS["1"]


def test_skin_colours_never_read_the_topmost_window():
    # Kodi expands a colour's $INFO without a window context, so an
    # unqualified Window.Property() is read from whichever window is on top.
    # A library write redraws the Videos window behind an EasyTV dialog, and
    # for that frame the accent comes back empty: the frame and focused
    # button draw white and the heading disappears.
    colour = re.compile(
        r'(?:colordiffuse="[^"]*"|<(textcolor|focusedcolor|selectedcolor|disabledcolor|'
        r'shadowcolor|invalidcolor|colordiffuse|color)>[^<]*<)')
    files = sorted(SKIN_DIR.glob("script-easytv-*.xml"))
    assert files
    themed = 0
    for path in files:
        for match in colour.finditer(path.read_text(encoding="utf-8")):
            text = match.group(0)
            assert "Window.Property(" not in text, (path.name, text)
            themed += "Window(Home).Property(EasyTV." in text
    assert themed


def test_theme_keys_are_only_read_from_the_home_window():
    keys = "|".join(re.escape(k) for k in THEME_COLORS["0"])
    unqualified = re.compile(r"Window\.Property\((?:%s)\)" % keys)
    for path in sorted(SKIN_DIR.glob("script-easytv-*.xml")):
        hits = unqualified.findall(path.read_text(encoding="utf-8"))
        assert not hits, (path.name, hits)


def _windows():
    from resources.lib.ui.browse_window import BrowseWindow
    from resources.lib.ui.context_menu import ContextMenuWindow
    from resources.lib.ui.dialogs import (
        ConfirmDialog,
        CountdownDialog,
        SelectDialog,
        ShowSelectorDialog,
    )
    return [ConfirmDialog, CountdownDialog, SelectDialog, ShowSelectorDialog,
            BrowseWindow, ContextMenuWindow]


@pytest.mark.parametrize("cls", _windows(), ids=lambda c: c.__name__)
def test_every_window_publishes_its_theme_before_it_opens(monkeypatch, cls):
    # Publishing in the constructor puts the colours on Home before doModal()
    # draws the first frame, and with the theme of the add-on (or clone)
    # that opens the window.
    published: List[object] = []
    monkeypatch.setattr(ui, "publish_theme",
                        lambda addon_id=None: published.append(addon_id))
    # The dialogs can be opened on behalf of a clone; the browse window and
    # context menu always run inside the add-on that owns them.
    kwargs = {}
    if cls.__module__.endswith(".dialogs"):
        kwargs["addon_id"] = "script.easytv.kids"
    # Kodistubs' windows have no __new__ that accepts the XML arguments, so
    # build the instance first and run the real constructor on it.
    window = object.__new__(cls)
    cls.__init__(window, "script-easytv-confirm.xml", "", **kwargs)
    expected = kwargs.get("addon_id")
    assert published == [expected]
