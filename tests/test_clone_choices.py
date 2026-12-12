"""The playlist and icon choices a shared clone takes to another device."""
import pytest

from resources.lib.data import clone_choices as cc
from resources.lib.utils import ICON_PRESETS

PLAYLISTS = 'special://profile/playlists/video/'
KIDS = PLAYLISTS + 'Kids.xsp'
MOVIES = PLAYLISTS + 'Family films.xsp'
ICON = 'built-in:' + ICON_PRESETS[0]


class Addon:
    def __init__(self, **values):
        self.values = dict(values)
        self.sets = []

    def getSetting(self, key):
        return self.values.get(key, '')

    def setSetting(self, key, value):
        self.sets.append((key, value))
        self.values[key] = value


def _rows(**values):
    return {k: (v, i + 1) for i, (k, v) in enumerate(values.items())}


@pytest.mark.parametrize('key, raw', [
    ('user_playlist_path', PLAYLISTS + '../x.xsp'),
    ('user_playlist_path', PLAYLISTS + '..\\..\\x.xsp'),
    ('user_playlist_path', 'smb://host/x.xsp'),
    ('user_playlist_path', '/x.xsp'),
    ('user_playlist_path', PLAYLISTS + 'a\nb.xsp'),
    ('user_playlist_path', PLAYLISTS + 'a' * 300 + '.xsp'),
    ('user_playlist_path', PLAYLISTS + '\ud800.xsp'),
    ('user_playlist_path', PLAYLISTS + 'a:b.xsp'),
    ('user_playlist_path', PLAYLISTS + 'con.xsp'),
    ('movie_user_playlist_path', PLAYLISTS + 'LPT1.xsp'),
    ('movie_user_playlist_path', PLAYLISTS + 'sub/x.xsp'),
    ('movie_user_playlist_path', PLAYLISTS + 'x.txt'),
    ('icon_choice', 'built-in:../x.png'),
    ('icon_choice', 'built-in:not-a-preset.png'),
    ('icon_choice', 'custom'),
    ('playlist_source', '2'),
    ('playlist_source', None),
    ('icon_choice', b'built-in:x'),
    ('playlist_source', 1),
    ('theme', '1'),
])
def test_bad_choices_are_ignored(key, raw):
    assert cc.valid_choice(key, raw) is None


@pytest.mark.parametrize('key, raw', [
    ('user_playlist_path', KIDS), ('movie_user_playlist_path', MOVIES),
    ('user_playlist_path', ''), ('user_playlist_path', 'none'),
    ('playlist_source', '1'), ('playlist_source', '0'), ('icon_choice', ICON),
    ('icon_choice', ''),
])
def test_good_choices_are_kept(key, raw):
    assert cc.valid_choice(key, raw) == raw


def test_refused_playlist_is_never_looked_up():
    looked = []
    addon = Addon()
    cc.apply_choices(addon, _rows(user_playlist_path='smb://host/x.xsp',
                                  movie_user_playlist_path=PLAYLISTS + '../x.xsp'),
                     lambda path: looked.append(path) or True)
    assert looked == []
    assert addon.sets == []


def test_missing_playlist_still_sets_the_source():
    addon = Addon()
    written = cc.apply_choices(addon, _rows(user_playlist_path=KIDS, playlist_source='1'),
                               lambda path: False)
    assert written == ['playlist_source']
    assert addon.values == {'playlist_source': '1'}


def test_playlist_and_its_display_are_written():
    addon = Addon()
    written = cc.apply_choices(addon, _rows(user_playlist_path=KIDS,
                                            movie_user_playlist_path=MOVIES,
                                            playlist_source='1', icon_choice=ICON),
                               lambda path: True)
    assert written == list(cc.CHOICE_KEYS)
    assert addon.values['playlist_file_display'] == 'Kids'
    assert addon.values['movie_playlist_file_display'] == 'Family films'
    assert addon.values['icon_choice'] == ICON


@pytest.mark.parametrize('empty', ['', 'none', 'empty'])
def test_none_and_empty_count_as_no_choice(empty):
    addon = Addon(user_playlist_path=empty, playlist_source='0')
    written = cc.apply_choices(addon, _rows(user_playlist_path=KIDS, playlist_source='1'),
                               lambda path: True)
    assert written == ['user_playlist_path', 'playlist_source']
    # An empty row fills in nothing.
    addon = Addon()
    assert cc.apply_choices(addon, _rows(user_playlist_path=empty, playlist_source='0',
                                         icon_choice=''), lambda path: True) == []


def test_choices_already_made_are_kept():
    own = PLAYLISTS + 'Own.xsp'
    addon = Addon(user_playlist_path=own, playlist_source='0',
                  icon_choice='built-in:' + ICON_PRESETS[1])
    written = cc.apply_choices(addon, _rows(user_playlist_path=KIDS, playlist_source='1',
                                            icon_choice=ICON), lambda path: True)
    # Its own TV show playlist keeps its source as well.
    assert written == []
    assert addon.values['user_playlist_path'] == own


def test_display_rule_is_shared():
    assert cc.playlist_display(KIDS) == 'Kids'
    assert cc.playlist_display('none') == ''
    assert cc.playlist_display('') == ''
    assert cc.playlist_display('special://profile/playlists/video/a.b') == 'a.b'


def test_empty_choice_counts_as_empty():
    assert cc.is_empty_choice('playlist_source', '0')
    assert cc.is_empty_choice('icon_choice', '')
    assert cc.is_empty_choice('user_playlist_path', 'empty')
    assert not cc.is_empty_choice('playlist_source', '1')
