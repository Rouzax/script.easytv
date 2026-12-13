"""
Creating and updating a clone, run for real on a copy of the add-on.

Only Kodi is faked: which add-ons it knows, whether they are enabled, and
its picture cache. The fake registers a new folder as Kodi does: after a
scan, and disabled.
"""
import importlib
import json
import os
import shutil
import sys
from xml.etree import ElementTree as ET

import pytest
import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLONE_ID = 'script.easytv.kids'
ICONS = os.path.join(REPO, 'resources', 'icons')


class FakeKodi:
    def __init__(self, root, monkeypatch, clone_id=CLONE_ID):
        self.clone_id = clone_id
        self.home = root / 'home'
        self.addons = self.home / 'addons'
        self.source = self.addons / 'script.easytv'
        self.clone = self.addons / clone_id
        self.clone_data = root / 'profile' / 'addon_data' / clone_id
        self.settings = {}
        self.enabled = {}
        self.scan_works = True
        self.waited_for_scan = False
        self.removed_textures = []
        self.messages = []
        self.progress_texts = []
        self.properties = {}
        (root / 'temp').mkdir()
        shutil.copytree(os.path.join(REPO, 'resources'), self.source / 'resources',
                        ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('addon.xml', 'default.py', 'service.py', 'icon.png', 'icon_default.png'):
            shutil.copy2(os.path.join(REPO, name), self.source / name)
        self.version = ET.parse(self.source / 'addon.xml').getroot().get('version')
        # What Kodi reports for the clone after a scan: the files' version.
        self.scanned_version = None
        places = {'special://home/addons': self.addons, 'special://temp/': root / 'temp',
                  'special://profile/': root / 'profile'}

        def translate(path):
            for prefix, folder in places.items():
                if path.startswith(prefix):
                    return os.path.join(str(folder), path[len(prefix):].strip('/'))
            return path

        kodi = self

        class Addon:
            def __init__(self, addon_id='script.easytv'):
                if addon_id != 'script.easytv' and not kodi.enabled.get(addon_id):
                    raise RuntimeError(f"Unknown addon id '{addon_id}'.")
                self._id = addon_id

            def getAddonInfo(self, key):
                return {'id': self._id, 'version': kodi.version,
                        'path': str(kodi.source)}.get(key, '')

            def getSetting(self, key):
                return kodi.settings.get(key, '') if self._id == kodi.clone_id else ''

            def getLocalizedString(self, string_id):
                return f'#{string_id}'

            def openSettings(self):
                pass

        class Dialog:
            def ok(self, heading, message):
                kodi.messages.append(message)

        class Progress:
            def create(self, heading, message=''):
                kodi.progress_texts.append(message)

            def update(self, percent, message=None):
                if message is not None:
                    kodi.progress_texts.append(message)

            def close(self):
                pass

            def iscanceled(self):
                return False

        class Window:
            def __init__(self, *args):
                pass

            def setProperty(self, key, value):
                kodi.properties[key] = value

            def getProperty(self, key):
                return kodi.properties.get(key, '')

            def clearProperty(self, key):
                kodi.properties.pop(key, None)

        kodi.typed_name = 'Kids'

        class Keyboard:
            def __init__(self, *args):
                pass

            def doModal(self):
                pass

            def isConfirmed(self):
                return True

            def getText(self):
                return kodi.typed_name

        monkeypatch.setattr(xbmcvfs, 'translatePath', translate)
        monkeypatch.setattr(xbmcaddon, 'Addon', Addon)
        monkeypatch.setattr(xbmcgui, 'Dialog', Dialog)
        monkeypatch.setattr(xbmcgui, 'DialogProgress', Progress)
        monkeypatch.setattr(xbmcgui, 'Window', Window)
        monkeypatch.setattr(xbmc, 'Keyboard', Keyboard, raising=False)
        monkeypatch.setattr(xbmc, 'sleep', lambda ms: None)
        monkeypatch.setattr(xbmc, 'executebuiltin', self._builtin)
        monkeypatch.setattr(xbmc, 'executeJSONRPC', self._rpc)

    def _builtin(self, command, wait=False):
        if command == 'UpdateLocalAddons':
            self.waited_for_scan = wait
            if self.scan_works and self.clone.is_dir():
                self.enabled.setdefault(self.clone_id, False)

    def _rpc(self, text):
        request = json.loads(text)
        method, params = request['method'], request.get('params', {})
        if method == 'Addons.SetAddonEnabled' and params['addonid'] in self.enabled:
            self.enabled[params['addonid']] = params['enabled']
        elif method == 'Addons.GetAddonDetails':
            if params['addonid'] not in self.enabled:
                return json.dumps({'error': {'code': -32602}})
            return json.dumps({'result': {'addon': {
                'addonid': params['addonid'], 'enabled': self.enabled[params['addonid']],
                'version': self.scanned_version or self._files_version()}}})
        elif method == 'Textures.GetTextures':
            assert params['filter']['value'] == self.clone_id
            return json.dumps({'result': {'textures': [{'textureid': 7}]}})
        elif method == 'Textures.RemoveTexture':
            self.removed_textures.append(params['textureid'])
        return json.dumps({'result': 'OK'})

    def _files_version(self):
        try:
            return ET.parse(self.clone / 'addon.xml').getroot().get('version')
        except (OSError, ET.ParseError):
            return ''

    def _run(self, module):
        sys.modules.pop(f'resources.{module}', None)
        script = importlib.import_module(f'resources.{module}')
        try:
            script.Main()
        finally:
            sys.modules.pop(f'resources.{module}', None)

    def create(self, monkeypatch):
        from resources.lib.ui import dialogs
        monkeypatch.setattr(dialogs, 'show_confirm', lambda *a, **k: True)
        self._run('clone')

    def update(self, monkeypatch, name='Kids', argv_name=None):
        """Update a clone made by an older version, started as main.py starts it."""
        self.clone.mkdir(exist_ok=True)
        (self.clone / 'addon.xml').write_text(
            f'<addon id="{self.clone_id}" name="{_attr(name)}" version="1.11.0"/>',
            encoding='utf-8')
        self.enabled[self.clone_id] = True
        # RunScript cuts an unquoted name at a comma.
        argv = argv_name if argv_name is not None else name.split(',')
        monkeypatch.setattr(sys, 'argv', [
            'update_clone.py', str(self.source), str(self.clone), self.clone_id] + argv)
        path = list(sys.path)
        try:
            self._run('update_clone')
        finally:
            sys.path[:] = path


def test_create_and_update_show_translated_progress(kodi, monkeypatch):
    kodi.create(monkeypatch)
    created = list(kodi.progress_texts)
    kodi.progress_texts.clear()
    kodi.update(monkeypatch)
    assert created and kodi.progress_texts
    assert all(text.startswith('#') for text in created + kodi.progress_texts)


@pytest.fixture
def kodi(tmp_path, monkeypatch):
    from resources.lib import utils
    # Cached by an earlier test, or left for a later one.
    monkeypatch.setattr(utils, '_addon', None)
    return FakeKodi(tmp_path, monkeypatch)


def _attr(text):
    return text.replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;')


def _clone_name(kodi):
    return ET.parse(kodi.clone / 'addon.xml').getroot().get('name')


def _built_in(name):
    with open(os.path.join(ICONS, name), 'rb') as f:
        return f.read()


def _default_icon():
    with open(os.path.join(REPO, 'icon_default.png'), 'rb') as f:
        return f.read()


def test_update_restores_a_built_in_icon_without_a_saved_file(kodi, monkeypatch):
    kodi.settings['icon_choice'] = 'built-in:icon-nightfall.png'
    kodi.update(monkeypatch)
    assert (kodi.clone / 'icon.png').read_bytes() == _built_in('icon-nightfall.png')
    # Saved again, so the next update finds it.
    assert (kodi.clone_data / 'custom_icon.png').read_bytes() == _built_in('icon-nightfall.png')


def test_update_keeps_the_users_own_image(kodi, monkeypatch):
    kodi.settings['icon_choice'] = 'custom'
    kodi.clone_data.mkdir(parents=True)
    (kodi.clone_data / 'custom_icon.png').write_bytes(b'mine')
    kodi.update(monkeypatch)
    assert (kodi.clone / 'icon.png').read_bytes() == b'mine'


def test_update_does_not_take_over_the_main_addons_icon(kodi, monkeypatch):
    (kodi.source / 'icon.png').write_bytes(b'the main add-on uses this one')
    kodi.update(monkeypatch)
    assert (kodi.clone / 'icon.png').read_bytes() == _default_icon()
    assert not (kodi.clone_data / 'custom_icon.png').exists()


@pytest.mark.parametrize('choice', [
    'built-in:gone.png', 'built-in:../../addon.xml', 'built-in:', 'custom', ''])
def test_update_uses_the_default_for_an_icon_it_cannot_find(kodi, monkeypatch, choice):
    kodi.settings['icon_choice'] = choice
    kodi.update(monkeypatch)
    assert (kodi.clone / 'icon.png').read_bytes() == _default_icon()
    assert kodi.messages == ['#32149']


def test_update_shows_the_restored_icon_at_once(kodi, monkeypatch):
    kodi.update(monkeypatch)
    assert kodi.removed_textures == [7]


def test_icon_trouble_does_not_stop_an_update(kodi, monkeypatch):
    kodi.settings['icon_choice'] = 'built-in:icon-ember.png'
    kodi.clone_data.parent.mkdir(parents=True)
    kodi.clone_data.write_text('a file where the folder should be')
    kodi.update(monkeypatch)
    assert kodi.messages == ['#32149']
    assert kodi.enabled[CLONE_ID]
    assert kodi.properties[f'EasyTV.UpdateComplete.{CLONE_ID}'] == kodi.version


def test_update_waits_for_the_scan(kodi, monkeypatch):
    kodi.update(monkeypatch)
    assert kodi.waited_for_scan


def test_created_clone_is_enabled_after_the_scan(kodi, monkeypatch):
    kodi.create(monkeypatch)
    assert kodi.waited_for_scan
    assert kodi.enabled[CLONE_ID]
    assert kodi.messages == ['#32920']


def test_created_clone_is_enabled_when_kodi_finds_it_late(kodi, monkeypatch):
    kodi.scan_works = False
    naps = []

    def sleep(ms):
        naps.append(ms)
        if sum(naps) >= 6000:
            kodi.enabled.setdefault(CLONE_ID, False)

    monkeypatch.setattr(xbmc, 'sleep', sleep)
    kodi.create(monkeypatch)
    assert kodi.enabled[CLONE_ID]
    assert kodi.messages == ['#32920']


def test_creating_says_so_when_kodi_does_not_enable_the_clone(kodi, monkeypatch):
    kodi.scan_works = False
    kodi.create(monkeypatch)
    assert kodi.messages == ['#32908']


@pytest.mark.parametrize('clone_id, name', [
    ('script.easytv.kids_dad', 'Kids, Dad'),
    ('script.easytv.kids_hd', 'Kids [HD]'),
    ('script.easytv.' + 'a' * 80, 'A' * 80),
    ('script.easytv.wait...', 'Wait...'),
])
def test_update_from_an_old_clone(tmp_path, monkeypatch, clone_id, name):
    from resources.lib import utils
    monkeypatch.setattr(utils, '_addon', None)
    kodi = FakeKodi(tmp_path, monkeypatch, clone_id)
    kodi.settings['icon_choice'] = 'built-in:icon-ember.png'
    kodi.update(monkeypatch, name)
    root = ET.parse(kodi.clone / 'addon.xml').getroot()
    assert (root.get('id'), root.get('name'), root.get('version')) == (clone_id, name, kodi.version)
    assert (kodi.clone / 'icon.png').read_bytes() == _built_in('icon-ember.png')
    assert kodi.messages == ['#32149']


def test_update_takes_the_name_from_the_arguments_without_addon_xml(kodi, monkeypatch):
    kodi.clone.mkdir()
    kodi.enabled[CLONE_ID] = True
    monkeypatch.setattr(sys, 'argv', [
        'update_clone.py', str(kodi.source), str(kodi.clone), CLONE_ID, 'Kids'])
    path = list(sys.path)
    try:
        kodi._run('update_clone')
    finally:
        sys.path[:] = path
    assert _clone_name(kodi) == 'Kids'


def test_update_sets_the_flag_also_after_a_timeout(kodi, monkeypatch):
    kodi.scanned_version = '1.11.0'  # Kodi keeps reporting the old version
    kodi.update(monkeypatch)
    assert kodi.properties[f'EasyTV.UpdateComplete.{CLONE_ID}'] == kodi.version
    assert kodi.messages == ['#32149']


def test_failed_update_keeps_the_old_clone(kodi, monkeypatch):
    import os as real_os
    os.remove(kodi.source / 'resources' / 'addon_clone.xml')
    kodi.update(monkeypatch)
    assert _clone_name(kodi) == 'Kids'
    assert real_os.path.isfile(kodi.clone / 'addon.xml')
    assert kodi.messages == ['#32148\n#32141']
