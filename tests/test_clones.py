"""Tests for finding the installed clones and their state."""
import json
import os
from unittest.mock import MagicMock, patch

import pytest

from resources.lib.data import clones

_MAIN = '''<?xml version="1.0" encoding="UTF-8"?>
<addon id="{id}" name="{name}" version="{version}" provider-name="Rouzax">
</addon>
'''


def _addon(root, folder, addon_id=None, name='Kids', version='1.12.0', text=None,
           easytv=True):
    path = os.path.join(root, folder)
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, 'addon.xml'), 'w', encoding='utf-8') as f:
        f.write(text if text is not None
                else _MAIN.format(id=addon_id or folder, name=name, version=version))
    if easytv:
        # Every clone carries EasyTV's own code.
        os.makedirs(os.path.join(path, 'resources', 'lib'), exist_ok=True)
        open(os.path.join(path, 'resources', 'lib', 'utils.py'), 'w').close()
    return path


def test_installed_clones_lists_only_clones(tmp_path):
    root = str(tmp_path)
    _addon(root, 'script.easytv', name='EasyTV')
    _addon(root, 'script.easytv.zed', name='zed')
    _addon(root, 'script.easytv.kids', name='Kids', version='1.11.0')
    _addon(root, 'script.easymovie.x', name='Movies')
    _addon(root, 'script.easytv.Bad', name='Bad')
    os.makedirs(os.path.join(root, 'script.easytv.empty'))
    assert clones.installed_clones(root) == [
        clones.Clone('script.easytv.kids', 'Kids', '1.11.0'),
        clones.Clone('script.easytv.zed', 'zed', '1.12.0'),
    ]


def test_installed_clones_without_folder_is_empty(tmp_path):
    assert clones.installed_clones(str(tmp_path / 'nope')) == []


@pytest.mark.parametrize('text', [
    'not xml', '<addon id="script.easytv.kids" name="Kids"/>',
    '<addon id="script.easytv.other" name="Kids" version="1.12.0"/>',
    '<other id="script.easytv.kids" name="Kids" version="1.12.0"/>',
])
def test_clone_with_broken_addon_xml_is_skipped(tmp_path, text):
    _addon(str(tmp_path), 'script.easytv.kids', text=text)
    assert clones.installed_clones(str(tmp_path)) == []
    assert clones.read_clone('script.easytv.kids', str(tmp_path)) is None


def test_read_clone(tmp_path):
    _addon(str(tmp_path), 'script.easytv.kids', name='  [B]Kids ')
    assert clones.read_clone('script.easytv.kids', str(tmp_path)) == clones.Clone(
        'script.easytv.kids', 'BKids', '1.12.0')
    assert clones.read_clone('script.easytv.none', str(tmp_path)) is None
    assert clones.read_clone('script.easytv/../x', str(tmp_path)) is None


def test_label_codes_are_dropped_from_names():
    assert clones.clean_name('[COLOR red]Kids[/COLOR]', 'x') == 'COLOR redKids/COLOR'
    assert clones.clean_name(' \x00\n ', 'fallback') == 'fallback'
    assert clones.clean_name('\ud800ok', 'x') == 'ok'
    assert clones.clean_name('a' * 100, 'x') == 'a' * 64


def test_settings_mtime_without_file_is_zero(tmp_path):
    with patch('xbmcvfs.translatePath', return_value=str(tmp_path) + '/'):
        assert clones.settings_mtime('script.easytv.kids') == 0
        folder = tmp_path / 'script.easytv.kids'
        folder.mkdir()
        (folder / 'settings.xml').write_text('<settings/>')
        assert clones.settings_mtime('script.easytv.kids') == os.stat(
            folder / 'settings.xml').st_mtime_ns
        assert clones.settings_mtime('script.easytv/../x') == 0


@pytest.mark.parametrize('version, works, expected', [
    ('1.12.0', True, clones.READY),
    ('1.11.0', True, clones.OTHER_VERSION),
    ('1.12.0', False, clones.DISABLED),
    ('1.11.0', False, clones.DISABLED),
])
def test_availability_of_each_state(tmp_path, version, works, expected):
    _addon(str(tmp_path), 'script.easytv.kids', version=version)
    addon = MagicMock(side_effect=None if works else RuntimeError('no add-on'))
    with patch.object(clones, '_addons_dir', return_value=str(tmp_path)), \
            patch('xbmcaddon.Addon', addon):
        assert clones.availability('script.easytv.kids', '1.12.0') == expected


def test_a_clone_being_updated_counts_as_another_version_without_asking_kodi(tmp_path):
    _addon(str(tmp_path), 'script.easytv.kids', version='1.12.0')
    addon = MagicMock(side_effect=RuntimeError('Kodi logs an error for this'))
    home = MagicMock()
    home.getProperty.side_effect = lambda key: '1' if key == 'EasyTV.CloneUpdating.script.easytv.kids' else ''
    with patch.object(clones, '_addons_dir', return_value=str(tmp_path)), \
            patch('xbmcaddon.Addon', addon), patch('xbmcgui.Window', return_value=home):
        assert clones.availability('script.easytv.kids', '1.12.0') == clones.OTHER_VERSION
    addon.assert_not_called()


def test_availability_of_a_missing_clone(tmp_path):
    with patch.object(clones, '_addons_dir', return_value=str(tmp_path)):
        assert clones.availability('script.easytv.kids', '1.12.0') == clones.MISSING
        _addon(str(tmp_path), 'script.easytv.kids', text='broken')
        assert clones.availability('script.easytv.kids', '1.12.0') == clones.MISSING
        assert clones.availability('bad id', '1.12.0') == clones.MISSING


def test_availability_never_raises(tmp_path):
    with patch.object(clones, '_addons_dir', side_effect=OSError('boom')):
        assert clones.availability('script.easytv.kids', '1.12.0') == clones.MISSING


@pytest.mark.parametrize("name", ["Kids", "Kids.", "...Kids", "Ki..ds", "My Show (2024)", "!!!",
                                  "...", "x" * 150, "Ünïcode"])
def test_every_clone_name_gives_a_valid_id(name):
    from resources.lib.data.settings_sync import is_clone_id
    assert is_clone_id("script.easytv." + clones.clone_suffix(name))


def test_clone_suffix_keeps_plain_names():
    assert clones.clone_suffix("Season Premiere") == "season_premiere"
    assert clones.clone_suffix("!!!") == "clone"


def test_other_addon_with_a_clone_like_id_is_not_a_clone(tmp_path):
    root = str(tmp_path)
    _addon(root, 'script.easytv.kids')
    _addon(root, 'script.easytv.testhelper', name='EasyTV test helper', easytv=False)
    assert [c.addon_id for c in clones.installed_clones(root)] == ['script.easytv.kids']
    assert clones.read_clone('script.easytv.testhelper', root) is None


class _Main:
    def __init__(self, value):
        self.values = {'shared_clones': value}

    def getSetting(self, key):
        return self.values.get(key, '')

    def setSetting(self, key, value):
        self.values[key] = value


@pytest.mark.parametrize('shared, expected', [
    (True, ['script.easytv.kids', 'script.easytv.news']),
    (False, ['script.easytv.news']),
])
def test_set_clone_shared_changes_one_id(tmp_path, monkeypatch, shared, expected):
    for cid in ('script.easytv.kids', 'script.easytv.news'):
        _addon(str(tmp_path), cid)
    main = _Main('["script.easytv.news", "script.easytv.gone"]')
    monkeypatch.setattr(clones, '_addons_dir', lambda: str(tmp_path))
    monkeypatch.setattr(clones, 'fresh_addon', lambda: main)
    clones.set_clone_shared('script.easytv.kids', shared)
    assert json.loads(main.values['shared_clones']) == expected


def test_set_clone_shared_keeps_a_listed_clone_without_folder(tmp_path, monkeypatch):
    main = _Main('["script.easytv.news"]')
    monkeypatch.setattr(clones, '_addons_dir', lambda: str(tmp_path))
    monkeypatch.setattr(clones, 'fresh_addon', lambda: main)
    clones.set_clone_shared('script.easytv.kids', True, listed=['script.easytv.news'])
    assert main.values['shared_clones'] == '["script.easytv.kids", "script.easytv.news"]'
