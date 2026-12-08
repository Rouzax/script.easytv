"""
EasyTV's own setting pickers must not put back values written while they
were open.

Kodi gives every ``xbmcaddon.Addon`` object its own copy of the settings
and a ``setSetting`` through it saves that whole copy. A picker that keeps
the object it made when it opened would therefore undo a value written
meanwhile, such as one settings sync received from another box, and that
undo would then be sent to every box. ``FakeKodi`` models exactly that.
"""
import ast

import pytest
import xbmcaddon


class FakeKodi:
    def __init__(self, **values):
        self.store = dict(values)

    def addon_class(self):
        kodi = self

        class Addon:
            def __init__(self, addon_id=None):
                self._copy = dict(kodi.store)

            def getSetting(self, key):
                return self._copy.get(key, '')

            def setSetting(self, id=None, value=None):
                self._copy[id] = value
                kodi.store.update(self._copy)

            def getAddonInfo(self, key):
                return {'id': 'script.easytv', 'name': 'EasyTV'}.get(key, '/tmp')

        return Addon


@pytest.fixture
def kodi():
    return FakeKodi(include_positioned_specials='true')


def test_genre_picker_keeps_a_value_written_while_open(kodi, monkeypatch):
    from resources import genre_selector

    monkeypatch.setattr(xbmcaddon, 'Addon', kodi.addon_class())
    monkeypatch.setattr(genre_selector, 'fetch_filterable_shows', lambda: [])
    monkeypatch.setattr(genre_selector, 'extract_unique_genres', lambda shows: ['Drama'])
    monkeypatch.setattr(genre_selector, 'lang', lambda *a: 'x')

    def pick(*args, **kwargs):
        kodi.store['include_positioned_specials'] = 'false'
        return [0]

    monkeypatch.setattr(genre_selector, 'show_multi_select', pick)
    genre_selector.Main()

    assert kodi.store['include_positioned_specials'] == 'false'
    assert kodi.store['guided_preset_genres'] == '["Drama"]'


def test_playlist_picker_keeps_a_value_written_while_open(kodi, monkeypatch):
    from resources import playlists

    monkeypatch.setattr(xbmcaddon, 'Addon', kodi.addon_class())

    def pick(**kwargs):
        kodi.store['include_positioned_specials'] = 'false'
        return 'special://profile/playlists/video/Mine.xsp'

    monkeypatch.setattr(playlists, 'show_playlist_selection', pick)
    playlists.Main()

    assert kodi.store['include_positioned_specials'] == 'false'
    assert kodi.store['playlist_file_display'] == 'Mine'


def test_icon_picker_keeps_a_value_written_while_open(kodi, monkeypatch):
    from resources.lib import utils
    from resources.lib.ui import dialogs

    monkeypatch.setattr(xbmcaddon, 'Addon', kodi.addon_class())
    monkeypatch.setattr(utils, 'lang', lambda *a: 'x')
    monkeypatch.setattr(utils.xbmcvfs, 'copy', lambda src, dst: True)
    monkeypatch.setattr(utils.os, 'makedirs', lambda *a, **k: None)

    def pick(*args, **kwargs):
        kodi.store['include_positioned_specials'] = 'false'
        return 0

    monkeypatch.setattr(dialogs, 'show_select', pick)
    assert utils.set_custom_icon()

    assert kodi.store['include_positioned_specials'] == 'false'
    assert kodi.store['icon_choice'].startswith('built-in:')


def _selector(kodi, monkeypatch):
    from resources import selector

    monkeypatch.setattr(xbmcaddon, 'Addon', kodi.addon_class())
    monkeypatch.setattr(selector, 'list_type', 'random_order_shows')
    monkeypatch.setattr(selector, 'lang', lambda *a: '%d shows')
    # The object the selector made when it opened, before the change below.
    monkeypatch.setattr(selector, '__addon__', kodi.addon_class()())
    return selector


SHOWS = [('Alpha', 1, ''), ('Bravo', 2, ''), ('Charlie', 3, '')]


def test_show_selector_keeps_a_show_received_while_open(kodi, monkeypatch):
    kodi.store['random_order_shows'] = "{'1': 'Alpha'}"
    selector = _selector(kodi, monkeypatch)
    # Another box added Charlie while the selector was open; the user adds Bravo.
    kodi.store['random_order_shows'] = "{'1': 'Alpha', '3': 'Charlie'}"
    kodi.store['include_positioned_specials'] = 'false'

    selector._save_settings([1, 2], SHOWS, opened_ids=[1])

    saved = ast.literal_eval(kodi.store['random_order_shows'])
    assert set(saved) == {'1', '2', '3'}
    assert saved['2'] == 'Bravo'
    assert kodi.store['random_order_shows_display'] == '3 shows'
    assert kodi.store['include_positioned_specials'] == 'false'


def test_show_selector_removal_still_removes(kodi, monkeypatch):
    kodi.store['random_order_shows'] = "{'1': 'Alpha', '2': 'Bravo'}"
    selector = _selector(kodi, monkeypatch)

    selector._save_settings([2], SHOWS, opened_ids=[1, 2])

    assert set(ast.literal_eval(kodi.store['random_order_shows'])) == {'2'}


def test_show_selector_saves_its_choice_over_the_old_list_format(kodi, monkeypatch):
    kodi.store['random_order_shows'] = '[1]'
    selector = _selector(kodi, monkeypatch)

    selector._save_settings([2], SHOWS, opened_ids=[1])

    assert ast.literal_eval(kodi.store['random_order_shows']) == {'2': 'Bravo'}
