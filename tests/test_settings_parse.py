"""Tests for _parse_show_setting (now in resources/lib/utils.py)."""
from resources.lib.utils import _parse_show_setting


class TestParseShowSetting:
    def test_new_dict_format(self):
        result, needs_migration = _parse_show_setting("{'367': 'The Alienist'}")
        assert result == {"367": "The Alienist"}
        assert needs_migration is False

    def test_old_list_format(self):
        result, needs_migration = _parse_show_setting("[367, 42]")
        assert result == {"367": "", "42": ""}
        assert needs_migration is True

    def test_empty_string(self):
        result, needs_migration = _parse_show_setting("")
        assert result == {}
        assert needs_migration is False

    def test_empty_list(self):
        result, needs_migration = _parse_show_setting("[]")
        assert result == {}
        assert needs_migration is False

    def test_empty_dict(self):
        result, needs_migration = _parse_show_setting("{}")
        assert result == {}
        assert needs_migration is False

    def test_none_string(self):
        result, needs_migration = _parse_show_setting("none")
        assert result == {}
        assert needs_migration is False

    def test_invalid_syntax(self):
        result, needs_migration = _parse_show_setting("not valid python")
        assert result == {}
        assert needs_migration is False

    def test_dict_keys_become_strings(self):
        result, _ = _parse_show_setting("{367: 'Show A', 42: 'Show B'}")
        assert "367" in result
        assert "42" in result

    def test_multiple_shows_dict(self):
        result, needs_migration = _parse_show_setting(
            "{'100': 'Show A', '200': 'Show B', '300': 'Show C'}"
        )
        assert len(result) == 3
        assert needs_migration is False

    def test_non_numeric_keys_are_dropped(self):
        assert _parse_show_setting("{'abc': 'x', '5': 'Five'}") == ({'5': 'Five'}, False)

    def test_non_numeric_list_items_are_dropped(self):
        assert _parse_show_setting("[1, 'x', 2]") == ({'1': '', '2': ''}, True)

    def test_non_string_titles_become_strings(self):
        assert _parse_show_setting("{7: None, 8: 3}") == ({'7': '', '8': '3'}, False)

    def test_pathological_input_yields_empty(self):
        # ast.literal_eval raises MemoryError on this input, not ValueError.
        assert _parse_show_setting('-' * 200000 + '1') == ({}, False)


class _FakeWindow:
    def __init__(self):
        self.props = {}

    def getProperty(self, key):
        return self.props.get(key, "")

    def setProperty(self, key, value):
        self.props[key] = value

    def clearProperty(self, key):
        self.props.pop(key, None)


def _settings_xml_defaults():
    """Every setting's <default> from settings.xml, as Kodi would return it."""
    from pathlib import Path
    from xml.etree import ElementTree as ET

    root = ET.parse(Path(__file__).resolve().parent.parent / "resources/settings.xml").getroot()
    return {
        node.get("id"): (node.findtext("default") or "")
        for node in root.iter("setting")
        if node.get("id")
    }


class _FakeAddon:
    def __init__(self, values):
        self.values = {**_settings_xml_defaults(), **values}

    def getSetting(self, key):
        return self.values.get(key, "")

    def getSettingBool(self, key):
        return self.values.get(key, "") == "true"

    def getSettingInt(self, key):
        return int(self.values.get(key) or 0)

    def setSetting(self, id, value):  # Kodi passes the key as id=
        self.values[id] = value


def test_load_settings_survives_bad_show_lists():
    # A show list with a non-numeric id used to raise ValueError in
    # load_settings, which stops the service at start.
    from unittest.mock import MagicMock

    from resources.lib.service.settings import load_settings

    addon = _FakeAddon({"random_order_shows": "{'abc': 'x'}", "selection": "{'x1': 'y'}"})
    settings = load_settings(firstrun=True, window=_FakeWindow(), addon=addon, logger=MagicMock())
    assert settings.random_order_shows == []
    assert settings.selection == []
