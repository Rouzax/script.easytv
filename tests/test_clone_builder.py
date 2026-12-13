"""
Building, swapping and registering a clone, on a small add-on tree.

Kodi is faked: the add-on folder places, the Home window (the build lock),
sleeping, the add-on scan, and which add-ons it knows with which version.
"""
import json
import os
from xml.etree import ElementTree as ET

import pytest
import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.constants import PROP_CLONE_UPDATING_PREFIX
from resources.lib.data import clone_builder as cb
from resources.lib.data import clones

KIDS = 'script.easytv.kids'
MAIN_XML = ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<addon id="script.easytv" name="EasyTV" version="1.12.0" provider-name="Rouzax">'
            '<extension point="xbmc.addon.metadata"><summary>EasyTV</summary></extension>'
            '</addon>')
CLONE_XML = ('<?xml version="1.0" encoding="UTF-8"?>\n'
             '<addon id="script.easytv.SANNAME" name="CLONENAME" version="1.0.0">'
             '<extension point="xbmc.addon.metadata"><summary>COMBNAME</summary></extension>'
             '</addon>')
PO_HEADER = '# Addon Name: EasyTV\n# Addon id: script.easytv\n'
SKIN = '<label>$ADDON[script.easytv 32001]</label>'
ID_SCRIPTS = ('selector.py', 'playlists.py', 'update_clone.py', 'episode_exporter.py')


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def _read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class Kodi:
    """The places, window properties and add-on list one build sees."""

    def __init__(self, root, monkeypatch):
        self.addons = root / 'addons'
        self.profile = root / 'profile'
        self.source = self.addons / 'script.easytv'
        self.properties = {}
        self.known = {}          # addon id -> (version, enabled)
        self.scan_waited = False
        self.slept = []
        self.on_scan = lambda: None
        src = str(self.source)
        _write(os.path.join(src, 'addon.xml'), MAIN_XML)
        for name in ('service.py', 'default.py'):
            _write(os.path.join(src, name), "ADDON = 'script.easytv'\n")
        for name in ('icon.png', 'icon_default.png'):
            _write(os.path.join(src, name), name)
        res = os.path.join(src, 'resources')
        _write(os.path.join(res, 'settings.xml'), '<settings/>')
        _write(os.path.join(res, 'settings_clone.xml'),
               '<settings><section id="script.easytv">RunScript(script.easytv,selector)'
               '</section></settings>')
        _write(os.path.join(res, 'addon_clone.xml'), CLONE_XML)
        _write(os.path.join(res, 'clone.py'), '')
        for name in ID_SCRIPTS:
            _write(os.path.join(res, name), "ADDON = 'script.easytv'\n")
        for lang in ('resource.language.en_gb', 'resource.language.nl_nl'):
            _write(os.path.join(res, 'language', lang, 'strings.po'), PO_HEADER)
        _write(os.path.join(res, 'skins', 'Default', '1080i', 'script-easytv-main.xml'), SKIN)
        _write(os.path.join(res, 'lib', 'utils.py'), '')
        _write(os.path.join(res, 'icons', 'icon-nightfall.png'), 'nightfall')
        places = {'special://home/addons': self.addons, 'special://profile': self.profile}

        def translate(path):
            for prefix, folder in places.items():
                if path.startswith(prefix):
                    return os.path.join(str(folder), path[len(prefix):].strip('/'))
            return path

        kodi = self

        class Window:
            def __init__(self, *_):
                pass

            def getProperty(self, key):
                return kodi.properties.get(key, '')

            def setProperty(self, key, value):
                kodi.properties[key] = value

            def clearProperty(self, key):
                kodi.properties.pop(key, None)

        class Addon:
            def __init__(self, addon_id='script.easytv'):
                if addon_id != 'script.easytv' and not kodi.known.get(addon_id, ('', False))[1]:
                    raise RuntimeError(addon_id)

        monkeypatch.setattr(xbmcvfs, 'translatePath', translate)
        monkeypatch.setattr(xbmcgui, 'Window', Window)
        monkeypatch.setattr(xbmcaddon, 'Addon', Addon)
        monkeypatch.setattr(xbmc, 'sleep', self.slept.append)
        monkeypatch.setattr(xbmc, 'executebuiltin', self._builtin)
        monkeypatch.setattr(xbmc, 'executeJSONRPC', self._rpc)

    def target(self, addon_id=KIDS):
        return str(self.addons / addon_id)

    def _builtin(self, command, wait=False):
        if command == 'UpdateLocalAddons':
            self.scan_waited = wait
            self.on_scan()

    def _rpc(self, text):
        request = json.loads(text)
        method, params = request['method'], request.get('params', {})
        addon_id = params.get('addonid')
        if method == 'Addons.GetAddonDetails':
            if addon_id not in self.known:
                return json.dumps({'error': {'code': -32602}})
            version, enabled = self.known[addon_id]
            return json.dumps({'result': {'addon': {
                'addonid': addon_id, 'version': version, 'enabled': enabled}}})
        if method == 'Addons.SetAddonEnabled' and addon_id in self.known:
            self.known[addon_id] = (self.known[addon_id][0], params['enabled'])
        return json.dumps({'result': 'OK' if method != 'Textures.GetTextures'
                           else {'textures': []}})

    def build(self, addon_id=KIDS, name='Kids', **kwargs):
        cb.build_clone(str(self.source), self.target(addon_id), addon_id, name, '1.12.0', **kwargs)


@pytest.fixture
def kodi(tmp_path, monkeypatch):
    return Kodi(tmp_path, monkeypatch)


def _temp_names(kodi):
    temp = kodi.addons / 'temp'
    return sorted(os.listdir(temp)) if temp.is_dir() else []


def test_built_clone_has_its_own_id_everywhere(kodi):
    kodi.build()
    target = kodi.target()
    root = ET.parse(os.path.join(target, 'addon.xml')).getroot()
    assert (root.get('id'), root.get('name'), root.get('version')) == (KIDS, 'Kids', '1.12.0')
    assert root.find('.//summary').text == 'Kids'
    assert 'script.easytv,' not in _read(os.path.join(target, 'resources', 'settings.xml'))
    assert f'RunScript({KIDS},selector)' in _read(os.path.join(target, 'resources', 'settings.xml'))
    for lang in ('resource.language.en_gb', 'resource.language.nl_nl'):
        po = _read(os.path.join(target, 'resources', 'language', lang, 'strings.po'))
        assert po == f'# Addon Name: Kids\n# Addon id: {KIDS}\n'
    for name in ID_SCRIPTS:
        assert _read(os.path.join(target, 'resources', name)) == f"ADDON = '{KIDS}'\n"
    assert _read(os.path.join(target, 'icon.png')) == 'icon_default.png'


def test_built_clone_has_no_service_and_no_creator(kodi):
    kodi.build()
    target = kodi.target()
    assert not os.path.exists(os.path.join(target, 'service.py'))
    assert not os.path.exists(os.path.join(target, 'resources', 'clone.py'))
    assert not os.path.exists(os.path.join(target, 'resources', 'addon_clone.xml'))
    assert not os.path.exists(os.path.join(target, 'resources', 'settings_clone.xml'))


def test_skin_files_are_copied_unchanged(kodi):
    kodi.build()
    skin = os.path.join(kodi.target(), 'resources', 'skins', 'Default', '1080i',
                        'script-easytv-main.xml')
    assert _read(skin) == SKIN


@pytest.mark.parametrize('name', ['Kids, "TV" & co', 'Kids [HD]', 'Wait...', 'é' * 80])
def test_name_with_comma_quote_and_ampersand(kodi, name):
    kodi.build(name=name)
    root = ET.parse(os.path.join(kodi.target(), 'addon.xml')).getroot()
    assert root.get('name') == name
    po = _read(os.path.join(kodi.target(), 'resources', 'language', 'resource.language.en_gb',
                            'strings.po'))
    assert po.startswith(f'# Addon Name: {name}\n')


def test_failed_build_leaves_nothing(kodi):
    os.remove(kodi.source / 'resources' / 'addon_clone.xml')
    with pytest.raises(cb.CloneBuildError):
        kodi.build()
    assert not os.path.exists(kodi.target())
    assert _temp_names(kodi) == []
    assert kodi.properties == {}


@pytest.mark.parametrize('error', [OSError('disk full'), SystemExit()])
@pytest.mark.parametrize('nth', [1, 2])
def test_failed_or_stopped_swap_keeps_the_old_clone(kodi, monkeypatch, error, nth):
    kodi.build(name='Old')
    real = os.rename
    calls = []

    def rename(src, dst):
        calls.append((src, dst))
        if len(calls) == nth:
            raise error
        real(src, dst)
    monkeypatch.setattr(cb.os, 'rename', rename)
    with pytest.raises((cb.CloneBuildError, SystemExit)):
        kodi.build(name='New')
    root = ET.parse(os.path.join(kodi.target(), 'addon.xml')).getroot()
    assert root.get('name') == 'Old'
    assert _temp_names(kodi) == []


def test_failed_put_back_keeps_the_old_clone(kodi, monkeypatch):
    kodi.build(name='Old')
    real = os.rename
    calls = []

    def rename(src, dst):
        calls.append((src, dst))
        if len(calls) >= 2:
            raise OSError('locked')
        real(src, dst)
    monkeypatch.setattr(cb.os, 'rename', rename)
    with pytest.raises(cb.CloneBuildError):
        kodi.build(name='New')
    assert not os.path.isdir(kodi.target())
    kept = kodi.addons / 'temp' / f'easytv-old-{KIDS}' / 'addon.xml'
    assert ET.parse(kept).getroot().get('name') == 'Old'
    assert kodi.properties == {}


def test_briefly_locked_put_back_is_tried_again(kodi, monkeypatch):
    kodi.build(name='Old')
    real = os.rename
    calls = []

    def rename(src, dst):
        name = os.path.basename(src)
        calls.append(name)
        if name.startswith('easytv-build-') or calls.count(name) == 1 and name.startswith('easytv-old-'):
            raise PermissionError('in use')
        real(src, dst)
    monkeypatch.setattr(cb.os, 'rename', rename)
    with pytest.raises(cb.CloneBuildError):
        kodi.build(name='New')
    root = ET.parse(os.path.join(kodi.target(), 'addon.xml')).getroot()
    assert root.get('name') == 'Old'
    assert _temp_names(kodi) == []


def test_locked_file_is_tried_again(kodi, monkeypatch):
    kodi.build(name='Old')
    real = os.rename
    fails = []

    def rename(src, dst):
        if len(fails) < 4:
            fails.append(src)
            raise PermissionError('in use')
        real(src, dst)
    monkeypatch.setattr(cb.os, 'rename', rename)
    kodi.slept.clear()
    kodi.build(name='New')
    assert ET.parse(os.path.join(kodi.target(), 'addon.xml')).getroot().get('name') == 'New'
    assert kodi.slept == [200, 200, 200, 200]


def test_rename_gives_up_after_five_tries(kodi, monkeypatch):
    kodi.build(name='Old')

    def rename(src, dst):
        raise PermissionError('in use')
    monkeypatch.setattr(cb.os, 'rename', rename)
    kodi.slept.clear()
    with pytest.raises(cb.CloneBuildError):
        kodi.build(name='New')
    assert kodi.slept == [200, 200, 200, 200]


def test_leftovers_are_removed_at_the_next_build(kodi):
    for left in ('easytv-build-' + KIDS, 'easytv-old-' + KIDS):
        _write(str(kodi.addons / 'temp' / left / 'x'), 'left over')
    _write(str(kodi.addons / 'temp' / 'some-other-installer' / 'x'), 'not ours')
    kodi.build()
    assert _temp_names(kodi) == ['some-other-installer']


def test_second_build_of_an_id_is_refused(kodi, monkeypatch):
    monkeypatch.setattr(cb.time, 'time', lambda: 1000.0)
    kodi.properties[f'EasyTV.CloneBuild.{KIDS}'] = '990.0'
    with pytest.raises(cb.CloneBuildError):
        kodi.build()
    assert not os.path.exists(kodi.target())


def test_stale_build_lock_is_taken_over(kodi, monkeypatch):
    monkeypatch.setattr(cb.time, 'time', lambda: 10000.0)
    kodi.properties[f'EasyTV.CloneBuild.{KIDS}'] = '10.0'
    kodi.build()
    assert os.path.isdir(kodi.target())
    assert f'EasyTV.CloneBuild.{KIDS}' not in kodi.properties


def test_before_swap_runs_after_the_build_and_before_the_swap(kodi):
    seen = []
    kodi.build(before_swap=lambda: seen.append(
        (os.path.exists(kodi.target()), _temp_names(kodi))))
    assert seen == [(False, ['easytv-build-' + KIDS])]


def test_built_in_icon_is_set_on_an_install(kodi):
    kodi.build()
    cb.set_clone_icon(kodi.target(), KIDS, 'built-in:icon-nightfall.png')
    assert _read(os.path.join(kodi.target(), 'icon.png')) == 'nightfall'
    saved = kodi.profile / 'addon_data' / KIDS / 'custom_icon.png'
    assert saved.read_text() == 'nightfall'


@pytest.mark.parametrize('choice', ['built-in:gone.png', 'built-in:../../addon.xml',
                                    'built-in:icon-nightfall.png/..', 'custom', ''])
def test_icon_outside_the_built_in_set_gives_the_default(kodi, choice):
    kodi.build()
    cb.set_clone_icon(kodi.target(), KIDS, choice)
    assert _read(os.path.join(kodi.target(), 'icon.png')) == 'icon_default.png'


def test_register_waits_for_kodi(kodi):
    def scan():
        kodi.known[KIDS] = ('1.12.0', False)
    kodi.on_scan = scan
    assert cb.register_clone(KIDS, '1.12.0')
    assert kodi.scan_waited
    assert kodi.known[KIDS] == ('1.12.0', True)


def test_register_waits_for_the_new_version(kodi):
    kodi.known[KIDS] = ('1.11.0', True)
    real = kodi.slept.append

    def sleep(ms):
        real(ms)
        if sum(kodi.slept) >= 1000:
            kodi.known[KIDS] = ('1.12.0', kodi.known[KIDS][1])
    xbmc.sleep = sleep
    assert cb.register_clone(KIDS, '1.12.0')
    assert 1000 <= sum(kodi.slept) < 10000


def test_register_gives_up_after_the_timeout(kodi):
    assert not cb.register_clone(KIDS, '1.12.0', timeout_ms=2000)
    assert sum(ms for ms in kodi.slept if ms == cb._FIND_POLL_MS) >= 2000


def test_discarded_clone_leaves_no_folder(kodi):
    kodi.build()
    cb.discard_clone(kodi.target(), KIDS)
    assert not os.path.exists(kodi.target())
    assert _temp_names(kodi) == []


def test_clone_id_for():
    assert clones.clone_id_for('Kids TV') == 'script.easytv.kids_tv'
    assert clones.clone_id_for('!!!') == 'script.easytv.clone'


def test_name_must_belong_to_the_id():
    assert clones.shown_name('script.easytv.kids_tv', 'Kids TV') == 'Kids TV'
    assert clones.shown_name('script.easytv.kids_tv', 'News') == 'Kids Tv'
    assert clones.shown_name('script.easytv.kids_tv', '') == 'Kids Tv'
    long_name = 'Shows for the kids on weekday mornings before school starts again'
    assert len(long_name) > 64
    long_id = clones.clone_id_for(long_name)
    stored = clones.clean_name(long_name, long_id)
    assert len(stored) == 64
    assert clones.shown_name(long_id, stored) == stored
    assert clones.shown_name('script.easytv.news', stored) == 'News'


# --- the update mark -----------------------------------------------------------

def test_a_clone_is_marked_for_the_whole_update(kodi):
    kodi.build()
    marks = []

    def scan():
        marks.append(kodi.properties.get(PROP_CLONE_UPDATING_PREFIX + KIDS))
        kodi.known[KIDS] = ('1.12.0', False)
    kodi.on_scan = scan
    cb.update_clone(str(kodi.source), kodi.target(), KIDS, '1.12.0')
    assert marks == ['1']
    assert PROP_CLONE_UPDATING_PREFIX + KIDS not in kodi.properties


def test_the_update_mark_is_cleared_when_the_update_fails(kodi, monkeypatch):
    def broken(*_args, **_kwargs):
        raise cb.CloneBuildError('disk full')
    monkeypatch.setattr(cb, 'build_clone', broken)
    with pytest.raises(cb.CloneBuildError):
        cb.update_clone(str(kodi.source), kodi.target(), KIDS, '1.12.0')
    assert PROP_CLONE_UPDATING_PREFIX + KIDS not in kodi.properties
