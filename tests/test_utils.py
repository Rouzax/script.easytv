"""Tests for resources/lib/utils.py — core utilities."""
from unittest.mock import MagicMock

import pytest

from resources.lib.utils import (
    compare_versions,
    get_logger,
    is_clone,
    json_query,
    parse_lastplayed_date,
    parse_show_id_list,
    parse_version,
    runtime_converter,
    sanitize_filename,
)

# ── parse_version ────────────────────────────────────────────────────

class TestParseVersion:
    def test_release(self):
        assert parse_version("1.2.3") == (1, 2, 3, 2, 0)

    def test_alpha(self):
        assert parse_version("1.2.3~alpha2") == (1, 2, 3, 0, 2)

    def test_beta(self):
        assert parse_version("1.2.3~beta1") == (1, 2, 3, 1, 1)

    def test_invalid_raises(self):
        with pytest.raises(ValueError):
            parse_version("not-a-version")

    def test_empty_raises(self):
        with pytest.raises(ValueError):
            parse_version("")

    def test_ordering_alpha_lt_beta_lt_release(self):
        alpha = parse_version("1.0.0~alpha1")
        beta = parse_version("1.0.0~beta1")
        release = parse_version("1.0.0")
        assert alpha < beta < release

    def test_alpha_numbering(self):
        a1 = parse_version("1.0.0~alpha1")
        a2 = parse_version("1.0.0~alpha2")
        assert a1 < a2


# ── compare_versions ─────────────────────────────────────────────────

class TestCompareVersions:
    def test_equal(self):
        assert compare_versions("1.2.3", "1.2.3") == 0

    def test_greater(self):
        assert compare_versions("1.2.4", "1.2.3") == 1

    def test_less(self):
        assert compare_versions("1.2.3", "1.2.4") == -1

    def test_prerelease_less_than_release(self):
        assert compare_versions("1.2.3~beta1", "1.2.3") == -1

    def test_alpha_less_than_beta(self):
        assert compare_versions("1.2.3~alpha1", "1.2.3~beta1") == -1


# ── sanitize_filename ────────────────────────────────────────────────

class TestSanitizeFilename:
    def test_spaces_to_underscores(self):
        assert sanitize_filename("hello world") == "hello_world"

    def test_lowercased(self):
        assert sanitize_filename("HELLO") == "hello"

    def test_special_chars_removed(self):
        result = sanitize_filename("test!@#$%file")
        assert "!" not in result
        assert "@" not in result
        assert "#" not in result

    def test_preserves_safe_chars(self):
        result = sanitize_filename("file-name_v1.0(beta)")
        assert result == "file-name_v1.0(beta)"

    def test_empty_input(self):
        assert sanitize_filename("") == ""

    def test_all_invalid(self):
        assert sanitize_filename("!!!") == ""

    def test_strips_whitespace(self):
        assert sanitize_filename("  test  ") == "test"


# ── runtime_converter ────────────────────────────────────────────────

class TestRuntimeConverter:
    def test_hhmmss(self):
        assert runtime_converter("1:30:00") == 5400

    def test_mmss(self):
        assert runtime_converter("45:30") == 2730

    def test_empty(self):
        assert runtime_converter("") == 0

    def test_invalid(self):
        assert runtime_converter("not-a-time") == 0

    def test_seconds_only(self):
        assert runtime_converter("120") == 120


# ── parse_lastplayed_date ────────────────────────────────────────────

class TestParseLastplayedDate:
    def test_valid_date(self):
        result = parse_lastplayed_date("2024-03-15 20:30:00")
        assert result > 0

    def test_empty_returns_zero(self):
        assert parse_lastplayed_date("") == 0.0

    def test_invalid_returns_zero(self):
        assert parse_lastplayed_date("not-a-date") == 0.0

    def test_none_returns_zero(self):
        # The function checks 'if not date_string' which handles None too
        assert parse_lastplayed_date(None) == 0.0


# ── invalidate_icon_cache ───────────────────────────────────────────

class TestInvalidateIconCache:
    """Tests for invalidate_icon_cache()."""

    def test_queries_textures_and_removes_each(self, mocker):
        """Cache invalidation should query matching textures then remove each."""
        mocker.patch('resources.lib.utils.xbmcaddon')
        mock_json = mocker.patch('resources.lib.utils.json_query')
        mock_json.return_value = {
            "textures": [
                {"textureid": 10},
                {"textureid": 20},
            ]
        }
        from resources.lib.utils import invalidate_icon_cache
        invalidate_icon_cache('script.easytv')

        # First call: GetTextures query
        get_call = mock_json.call_args_list[0]
        assert get_call[0][0]['method'] == 'Textures.GetTextures'
        assert get_call[0][0]['params']['filter']['value'] == 'script.easytv'

        # Subsequent calls: RemoveTexture for each ID
        remove_calls = mock_json.call_args_list[1:]
        assert len(remove_calls) == 2
        assert remove_calls[0][0][0]['params']['textureid'] == 10
        assert remove_calls[1][0][0]['params']['textureid'] == 20

    def test_no_textures_found(self, mocker):
        """No errors when texture cache has no matching entries."""
        mocker.patch('resources.lib.utils.xbmcaddon')
        mock_json = mocker.patch('resources.lib.utils.json_query')
        mock_json.return_value = {"textures": []}
        from resources.lib.utils import invalidate_icon_cache
        invalidate_icon_cache('script.easytv')
        assert mock_json.call_count == 1  # Only the GetTextures query


# ── set_custom_icon ─────────────────────────────────────────────────

class TestSetCustomIcon:
    """Tests for set_custom_icon() with preset selection."""

    def test_preset_selection_copies_bundled_icon(self, mocker):
        """Selecting a preset copies bundled icon to addon root."""
        mock_addon = mocker.MagicMock()
        mock_addon.getAddonInfo.side_effect = lambda k: {
            'path': '/addon', 'id': 'script.easytv', 'profile': '/profile'
        }[k]
        mocker.patch('resources.lib.utils.xbmcaddon.Addon', return_value=mock_addon)
        mocker.patch('resources.lib.ui.dialogs.show_select', return_value=2)  # Ember
        mock_copy = mocker.patch('resources.lib.utils.xbmcvfs.copy', return_value=True)
        mocker.patch('resources.lib.utils.xbmcvfs.exists', return_value=True)
        mocker.patch('resources.lib.utils.os.makedirs')
        mocker.patch('resources.lib.utils.lang', side_effect=lambda x, **kw: str(x))

        from resources.lib.utils import set_custom_icon
        result = set_custom_icon('script.easytv')

        assert result is True
        # Should copy the ember icon to icon.png
        copy_calls = mock_copy.call_args_list
        # Backup call + main copy call
        main_copy = [c for c in copy_calls if c[0][1] == '/addon/icon.png']
        assert len(main_copy) == 1
        assert 'icon-ember.png' in main_copy[0][0][0]

    def test_cancelled_selection_returns_false(self, mocker):
        """Cancelling the dialog returns False without copying."""
        mock_addon = mocker.MagicMock()
        mock_addon.getAddonInfo.side_effect = lambda k: {
            'path': '/addon', 'id': 'script.easytv', 'profile': '/profile'
        }[k]
        mocker.patch('resources.lib.utils.xbmcaddon.Addon', return_value=mock_addon)
        mocker.patch('resources.lib.ui.dialogs.show_select', return_value=-1)  # Cancelled
        mock_copy = mocker.patch('resources.lib.utils.xbmcvfs.copy')
        mocker.patch('resources.lib.utils.lang', side_effect=lambda x, **kw: str(x))

        from resources.lib.utils import set_custom_icon
        result = set_custom_icon('script.easytv')

        assert result is False
        mock_copy.assert_not_called()

    def test_browse_option_opens_file_browser(self, mocker):
        """Selecting Browse opens the file browser dialog."""
        mock_addon = mocker.MagicMock()
        mock_addon.getAddonInfo.side_effect = lambda k: {
            'path': '/addon', 'id': 'script.easytv', 'profile': '/profile'
        }[k]
        mocker.patch('resources.lib.utils.xbmcaddon.Addon', return_value=mock_addon)
        mocker.patch('resources.lib.ui.dialogs.show_select', return_value=4)  # Browse...
        mock_browse_dialog = mocker.MagicMock()
        mock_browse_dialog.browse.return_value = '/custom/my_icon.png'
        mocker.patch('resources.lib.utils.xbmcgui.Dialog', return_value=mock_browse_dialog)
        mocker.patch('resources.lib.utils.xbmcvfs.copy', return_value=True)
        mocker.patch('resources.lib.utils.xbmcvfs.exists', return_value=True)
        mocker.patch('resources.lib.utils.os.makedirs')
        mocker.patch('resources.lib.utils.lang', side_effect=lambda x, **kw: str(x))

        from resources.lib.utils import set_custom_icon
        result = set_custom_icon('script.easytv')

        assert result is True
        mock_browse_dialog.browse.assert_called_once()


    def test_browsed_non_utf8_path_is_rejected_without_copying(self, mocker):
        """xbmcvfs.copy segfaults Kodi on a path holding a lone surrogate
        (a file name that is not valid UTF-8), so such a pick is refused."""
        mock_addon = mocker.MagicMock()
        mock_addon.getAddonInfo.side_effect = lambda k: {
            'path': '/addon', 'id': 'script.easytv', 'profile': '/profile'
        }[k]
        mocker.patch('resources.lib.utils.xbmcaddon.Addon', return_value=mock_addon)
        mocker.patch('resources.lib.ui.dialogs.show_select', return_value=4)  # Browse...
        mock_browse_dialog = mocker.MagicMock()
        mock_browse_dialog.browse.return_value = b'/custom/ic\xf4ne.png'.decode(
            'utf-8', 'surrogateescape'
        )
        mocker.patch('resources.lib.utils.xbmcgui.Dialog', return_value=mock_browse_dialog)
        mock_copy = mocker.patch('resources.lib.utils.xbmcvfs.copy', return_value=True)
        mocker.patch('resources.lib.utils.os.makedirs')
        mocker.patch('resources.lib.utils.lang', side_effect=lambda x, **kw: str(x))

        from resources.lib.utils import set_custom_icon
        result = set_custom_icon('script.easytv')

        assert result is False
        mock_copy.assert_not_called()


# ── is_clone ─────────────────────────────────────────────────────────

def _addon(addon_id):
    """Create a mock addon with a specific id."""
    a = MagicMock()
    a.getAddonInfo.return_value = addon_id
    return a


def test_is_clone_false_for_main_addon():
    """is_clone returns False for the main addon."""
    assert is_clone(_addon('script.easytv')) is False


def test_is_clone_true_for_clone_addon():
    """is_clone returns True for a clone addon."""
    assert is_clone(_addon('script.easytv.kids')) is True


# ── parse_show_id_list ───────────────────────────────────────────────

class TestParseShowIdList:
    def test_dict_format(self):
        assert sorted(parse_show_id_list("{'367': 'A', '42': 'B'}")) == [42, 367]

    def test_old_list_format(self):
        assert sorted(parse_show_id_list("[367, 42]")) == [42, 367]

    def test_none_string(self):
        assert parse_show_id_list("none") == []

    def test_empty_string(self):
        assert parse_show_id_list("") == []

    def test_empty_list_string(self):
        assert parse_show_id_list("[]") == []

    def test_malformed(self):
        assert parse_show_id_list("{not valid") == []


# ── json_query ───────────────────────────────────────────────────────

class TestJsonQueryInvalidUtf8:
    """Kodi hands JSON-RPC text to Python with ``surrogateescape``, so a raw
    non-UTF-8 byte in the library arrives as a lone surrogate. Kodi segfaults
    when such a string is passed back into its API (``Window.setProperty``),
    so every string json_query returns must be encodable as UTF-8."""

    # What executeJSONRPC returns for a title stored as Latin-1 b"Pok\xe9mon".
    KODI_RESPONSE = b'{"result": {"title": "Pok\xe9mon"}}'.decode(
        "utf-8", "surrogateescape"
    )

    def test_lone_surrogate_becomes_replacement_character(self, mocker):
        mocker.patch("xbmc.executeJSONRPC", return_value=self.KODI_RESPONSE)
        result = json_query({"method": "VideoLibrary.GetEpisodeDetails"})
        assert result["title"] == "Pok\ufffdmon"
        result["title"].encode("utf-8")

    def test_valid_non_ascii_is_unchanged(self, mocker):
        mocker.patch(
            "xbmc.executeJSONRPC",
            return_value='{"result": {"title": "Pok\u00e9mon \u2603"}}',
        )
        result = json_query({"method": "VideoLibrary.GetEpisodeDetails"})
        assert result["title"] == "Pok\u00e9mon \u2603"

    @pytest.fixture
    def debug_lines(self, monkeypatch):
        """Enable debug logging and collect the lines written to the log file."""
        from resources.lib.utils import StructuredLogger
        lines = []
        monkeypatch.setattr(StructuredLogger, "_initialized", True)
        monkeypatch.setattr(StructuredLogger, "_debug_enabled", True)
        monkeypatch.setattr(StructuredLogger, "_write_to_file",
                            lambda self, level, msg: lines.append((level, msg)))
        return lines

    @staticmethod
    def _respond(mocker, raw):
        mocker.patch("xbmc.executeJSONRPC",
                     return_value=raw.decode("utf-8", "surrogateescape"))

    def test_replacement_is_logged_with_owning_item(self, mocker, debug_lines):
        self._respond(mocker,
                      b'{"result": {"episodes": [{"episodeid": 7, "title": "Pilot"},'
                      b' {"episodeid": 812, "tvshowid": 4, "title": "Pok\xe9mon",'
                      b' "plot": "ok"}]}}')
        json_query({"method": "VideoLibrary.GetEpisodes"})
        assert len(debug_lines) == 1
        level, msg = debug_lines[0]
        assert level == "DEBUG"
        assert "event=jsonrpc.invalid_utf8" in msg
        assert "method=VideoLibrary.GetEpisodes" in msg
        assert "field=result.episodes[1].title" in msg
        assert "episodeid=812" in msg
        assert "tvshowid=4" in msg

    def test_replacement_in_list_names_the_enclosing_item(self, mocker, debug_lines):
        self._respond(mocker,
                      b'{"result": {"tvshows": [{"tvshowid": 3, "title": "Dark",'
                      b' "genre": ["Crime", "Dr\xe9ma"]}]}}')
        json_query({"method": "VideoLibrary.GetTVShows"})
        _level, msg = debug_lines[0]
        assert "field=result.tvshows[0].genre[1]" in msg
        assert "tvshowid=3" in msg
        assert "item=Dark" in msg

    def test_clean_response_logs_nothing(self, mocker, debug_lines):
        self._respond(mocker,
                      '{"result": {"episodes": [{"title": "Pok\u00e9mon \ufffd"}]}}'.encode())
        json_query({"method": "VideoLibrary.GetEpisodes"})
        assert debug_lines == []


# ── StructuredLogger ─────────────────────────────────────────────────

class TestLoggerInvalidUtf8:
    """xbmc.log is a Kodi string API too: a lone surrogate in a logged value
    (a filesystem path from Dialog.browse, an info label) would crash Kodi."""

    def test_lone_surrogate_in_value_is_logged_as_utf8(self, mocker):
        kodi_log = mocker.patch("xbmc.log")
        path = b"/media/Pok\xe9mon".decode("utf-8", "surrogateescape")
        get_logger("test").info("Export started", event="export.start", location=path)
        logged = kodi_log.call_args[0][0]
        logged.encode("utf-8")
        assert "location=/media/Pok" in logged


class TestLangFallback:
    """A clone installed without a Kodi restart has no texts of its own yet."""

    @staticmethod
    def _addons(monkeypatch, texts):
        from resources.lib import utils
        made = []

        class Addon:
            def __init__(self, addon_id=None):
                self._id = addon_id or 'script.easytv.kids'
                made.append(self._id)

            def getAddonInfo(self, key):
                return self._id if key == 'id' else ''

            def getLocalizedString(self, string_id):
                return texts.get(self._id, {}).get(string_id, '')
        monkeypatch.setattr(utils, '_addon', None)
        monkeypatch.setattr(utils, '_main_addon', None)
        monkeypatch.setattr(utils.xbmcaddon, 'Addon', Addon)
        return made

    def test_clone_text_falls_back_to_the_main_addon(self, monkeypatch):
        from resources.lib import utils
        made = self._addons(monkeypatch, {'script.easytv': {32001: 'Main text'}})
        assert utils.lang(32001) == 'Main text'
        assert utils.lang(32001) == 'Main text'
        # One cached main add-on, not one per text.
        assert made.count('script.easytv') == 1

    def test_clone_keeps_its_own_text(self, monkeypatch):
        from resources.lib import utils
        self._addons(monkeypatch, {'script.easytv.kids': {32001: 'Own text'},
                                   'script.easytv': {32001: 'Main text'}})
        assert utils.lang(32001) == 'Own text'

    def test_main_addon_does_not_fall_back(self, monkeypatch):
        from resources.lib import utils
        made = self._addons(monkeypatch, {})
        assert utils.lang(32001, 'script.easytv') == ''
        assert made == ['script.easytv']
