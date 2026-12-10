"""The "Manual and help" entry: the settings action, its dispatch, the window
and the QR code image it shows."""
from __future__ import annotations

import importlib.util
import struct
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

_ROOT = Path(__file__).resolve().parent.parent
_SKIN = _ROOT / "resources/skins/Default/1080i/script-easytv-help.xml"
_QR = _ROOT / "resources/skins/Default/media/easytv/manual-qr.png"
_URL = "https://rouzax.github.io/script.easytv/docs/"
_SCALE = 9


def _build_qr() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_qr", _ROOT / "docs/art/build_qr.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- settings and dispatch ---------------------------------------------------

def _first_setting(path: Path) -> ET.Element:
    root = ET.parse(path).getroot()
    category = root.find("./section/category")
    assert category is not None
    setting = category.find("./group/setting")
    assert setting is not None
    return setting


def test_manual_is_the_first_setting_in_main_and_clone_settings():
    for name in ("settings.xml", "settings_clone.xml"):
        setting = _first_setting(_ROOT / "resources" / name)
        assert setting.get("id") == "manual", name
        assert setting.get("type") == "action", name
        assert setting.findtext("data") == "RunScript(script.easytv,manual)", name
        control = setting.find("control")
        assert control is not None and control.findtext("close") == "true", name


def test_manual_mode_opens_the_window_for_the_calling_addon(monkeypatch):
    from resources.lib.ui import help_window, main

    opened = []
    monkeypatch.setattr(help_window, "show_help", lambda addon_id: opened.append(addon_id))
    monkeypatch.setattr(main.xbmc, "executebuiltin", lambda cmd: None)
    addon = MagicMock()
    addon.getAddonInfo.side_effect = lambda key: "script.easytv.kids" if key == "id" else ""
    main._handle_special_modes("manual", addon, MagicMock())
    assert opened == ["script.easytv.kids"]


def test_manual_mode_reopens_the_settings_afterwards(monkeypatch):
    from resources.lib.ui import help_window, main

    calls = []
    monkeypatch.setattr(help_window, "show_help", lambda addon_id: calls.append("help"))
    monkeypatch.setattr(main.xbmc, "executebuiltin", calls.append)
    addon = MagicMock()
    addon.getAddonInfo.side_effect = lambda key: "script.easytv" if key == "id" else ""
    main._handle_special_modes("manual", addon, MagicMock())
    assert calls[0] == "help"
    assert any("Addon.OpenSettings(script.easytv)" in c for c in calls[1:])


# --- the window -----------------------------------------------------------------

def test_the_shown_address_is_the_qr_target_without_its_scheme():
    from resources.lib.ui import help_window

    assert help_window.MANUAL_URL == _URL
    assert help_window.MANUAL_URL == "https://" + help_window.MANUAL_ADDRESS


def test_help_properties_carry_the_texts_and_the_address(monkeypatch):
    from resources.lib.ui import help_window

    # The stubs return empty strings; the ids are what the window depends on.
    monkeypatch.setattr(help_window, "lang", lambda string_id: f"s{string_id}")
    monkeypatch.setattr(help_window.xbmc, "getLocalizedString", lambda string_id: f"k{string_id}")
    assert help_window.help_properties() == {
        "EasyTV.Help.Heading": "s32820",
        "EasyTV.Help.Message": "s32821",
        "EasyTV.Help.Url": help_window.MANUAL_ADDRESS,
        "EasyTV.Help.Close": "k15067",
    }


def test_the_window_strings_exist():
    po = (_ROOT / "resources/language/resource.language.en_gb/strings.po").read_text(encoding="utf-8")
    for string_id in (32818, 32819, 32820, 32821):
        assert f'msgctxt "#{string_id}"' in po


def test_show_help_sets_every_property_and_waits_for_the_window(monkeypatch):
    from resources.lib.ui import help_window

    made = []

    class _Window:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.props = {}
            self.modal = False
            made.append(self)

        def setProperty(self, key, value):
            self.props[key] = value

        def doModal(self):
            self.modal = True

    monkeypatch.setattr(help_window, "HelpWindow", _Window)
    monkeypatch.setattr(help_window, "_dialog_script_path", lambda addon_id: "/addon/path")
    published = []
    monkeypatch.setattr(help_window.ui, "publish_theme", published.append)
    help_window.show_help("script.easytv.kids")
    window = made[0]
    assert window.args[:3] == ("script-easytv-help.xml", "/addon/path", "Default")
    assert window.props == help_window.help_properties()
    assert window.modal
    assert published == ["script.easytv.kids"]


def test_close_button_and_back_close_the_window():
    from resources.lib.constants import ACTION_NAV_BACK, ACTION_PREVIOUS_MENU
    from resources.lib.ui import help_window

    for trigger in ("click", ACTION_PREVIOUS_MENU, ACTION_NAV_BACK):
        window = help_window.HelpWindow.__new__(help_window.HelpWindow)
        window.close = MagicMock()
        if trigger == "click":
            window.onClick(help_window.CLOSE)
        else:
            action = MagicMock()
            action.getId.return_value = trigger
            window.onAction(action)
        window.close.assert_called_once()


def test_skin_reads_the_window_properties_and_the_qr_image():
    xml = _SKIN.read_text(encoding="utf-8")
    for prop in ("Heading", "Message", "Url", "Close"):
        assert f"Window.Property(EasyTV.Help.{prop})" in xml
    assert "easytv/manual-qr.png" in xml
    from resources.lib.ui import help_window
    assert f'id="{help_window.CLOSE}"' in xml


# --- the QR image ---------------------------------------------------------------

def _png(path: Path) -> tuple[int, int, list[list[int]]]:
    """Width, height and the grey value of every pixel (8-bit grey or palette)."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, header, palette = 8, b"", b"", b""
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            header = body
        elif kind == b"PLTE":
            palette = body
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    width, height, depth, colour = struct.unpack(">IIBB", header[:10])
    assert colour in (0, 3) and depth in (1, 2, 4, 8), "unexpected PNG layout"
    raw = zlib.decompress(idat)
    row = (width * depth + 7) // 8
    assert len(raw) == height * (row + 1)
    pixels: list[list[int]] = []
    line = bytes(row)
    for y in range(height):
        kind = raw[y * (row + 1)]
        assert kind in (0, 2), "a PNG row filter this reader lacks"
        body = raw[y * (row + 1) + 1:(y + 1) * (row + 1)]
        line = body if kind == 0 else bytes((a + b) & 255 for a, b in zip(body, line))
        per = 8 // depth
        values = [(byte >> (8 - depth * (k + 1))) & ((1 << depth) - 1)
                  for byte in line for k in range(per)][:width]
        if colour == 3:
            pixels.append([palette[v * 3] if palette[v * 3:v * 3 + 3] in
                           (b"\x00\x00\x00", b"\xff\xff\xff") else -1 for v in values])
        else:
            top = (1 << depth) - 1
            pixels.append([v * 255 // top for v in values])
    return width, height, pixels


def test_the_qr_image_is_a_square_of_black_and_white_only():
    width, height, pixels = _png(_QR)
    assert width == height >= 300
    assert {v for row in pixels for v in row} == {0, 255}


def test_the_qr_image_has_a_four_module_white_quiet_zone():
    width, _, pixels = _png(_QR)
    edge = 4 * _SCALE
    assert width % _SCALE == 0
    for y, row in enumerate(pixels):
        if y < edge or y >= width - edge:
            assert set(row) == {255}, y
        else:
            assert set(row[:edge]) == {255} and set(row[-edge:]) == {255}, y


def test_build_qr_encodes_the_exact_url_at_level_m(monkeypatch, tmp_path):
    from resources.lib.ui import help_window

    art = _build_qr()
    assert art.MANUAL_URL == _URL == help_window.MANUAL_URL
    fake = MagicMock()
    monkeypatch.setitem(sys.modules, "segno", fake)
    art.manual_qr(str(tmp_path / "qr.png"))
    assert fake.make.call_args.args == (_URL,)
    assert fake.make.call_args.kwargs["error"] == "m"
    save = fake.make.return_value.save
    assert save.call_args.kwargs["border"] == 4
    assert save.call_args.kwargs["scale"] == _SCALE
