"""
Installing a clone another device shares, and updating one, from the
Shared settings window. Kodi is faked as in test_clone_create.
"""
import json
import os
from unittest.mock import MagicMock

import pytest
import xbmc
import xbmcaddon
import xbmcvfs

from resources.lib.data import clone_builder as cb
from resources.lib.data import clones
from resources.lib.data import shared_settings_view as view
from resources.lib.data.shared_db import Device
from resources.lib.ui import clone_install as ci
from resources.lib.ui import shared_settings_model as model
from tests.test_clone_create import MAIN, PL, REPO_ICONS, CreateKodi
from tests.test_clone_scripts import CLONE_ID
from tests.test_shared_settings_window import CLONE_LABELS, text

ROWS = {'theme': ('3', 4), 'user_playlist_path': (PL + 'Kids.xsp', 5),
        'playlist_source': ('1', 6), 'icon_choice': ('built-in:icon-ember.png', 7)}


@pytest.fixture
def kodi(tmp_path, monkeypatch):
    from resources.lib import utils
    monkeypatch.setattr(utils, '_addon', None)
    monkeypatch.setattr(utils, '_main_addon', None)
    k = CreateKodi(tmp_path, monkeypatch)
    k.files = set()
    monkeypatch.setattr(xbmcvfs, 'exists', lambda path: path in k.files, raising=False)
    monkeypatch.setattr(clones, '_addons_dir', lambda: str(k.addons))
    # Nothing in an install may reach the database.
    for name in ('read_clone_share', 'read_rows', 'read_devices'):
        monkeypatch.setattr(view, name, _no_database)
    return k


def _no_database(*args, **kwargs):
    raise AssertionError('database read during an install')


def _install(kodi, rows=ROWS):
    return ci.install_clone(CLONE_ID, 'Kids', rows)


def _device(box, clones_, name='Den'):
    return Device(box, name, frozenset(), clones_)


# --- what is offered ----------------------------------------------------------

def test_own_rows_and_bad_ids_are_not_offered():
    devices = [_device('me', {'script.easytv.mine': 'Mine'}),
               _device('den', {'script.easytv.kids': 'Kids', 'script.easytv/../x': 'Bad',
                               'script.easytv.news': 'News', 'other.addon': 'X'})]
    missing = model.missing_clones(devices, 'me', {'script.easytv.news'})
    assert missing == {'script.easytv.kids': 'Kids'}


def test_missing_clones_are_in_name_order_with_names_that_belong():
    devices = [_device('den', {'script.easytv.zoo': 'Zoo', 'script.easytv.kids_tv': 'News'}),
               _device('bed', {'script.easytv.kids_tv': 'Kids TV',
                               'script.easytv.art': '[B]Art[/B]'})]
    assert list(model.missing_clones(devices, 'me', set()).items()) == [
        ('script.easytv.art', 'Art'), ('script.easytv.kids_tv', 'Kids TV'),
        ('script.easytv.zoo', 'Zoo')]


def test_name_from_the_id_when_none_belongs():
    devices = [_device('den', {'script.easytv.kids_tv': 'News'})]
    assert model.missing_clones(devices, 'me', set()) == {'script.easytv.kids_tv': 'Kids Tv'}


def test_missing_rows_say_not_installed_or_name_in_use():
    rows = model.missing_rows({'script.easytv.a': 'A', 'script.easytv.b': 'B'},
                              {'script.easytv.b'}, [], 'me', text)
    assert [(r.group, r.name, r.state) for r in rows] == [
        ('script.easytv.a', 'A', 'Not installed'),
        ('script.easytv.b', 'B', 'Name in use on this device')]


def test_install_question_shows_the_id():
    change = model.install_change(CLONE_ID, 'Kids', ROWS, CLONE_LABELS, text)
    assert change.kind == 'install' and change.action == 'Install'
    assert change.message.endswith('Add-on id: ' + CLONE_ID)


def test_install_shows_the_shared_values():
    change = model.install_change(CLONE_ID, 'Kids', ROWS, CLONE_LABELS, text)
    lines = {line.name: line.before for line in change.lines}
    assert lines['Theme'] == 'Nightfall'
    assert lines['Smart playlist'] == 'Kids'


def test_label_codes_are_stripped_from_the_preview():
    # A valid playlist name may hold brackets; they must not reach a label.
    rows = {'user_playlist_path': (PL + '[COLOR red]x.xsp', 2)}
    change = model.install_change(CLONE_ID, 'Kids', rows, CLONE_LABELS, text)
    shown = [line.before for line in change.lines]
    assert shown == ['COLOR redx']


def test_refused_playlists_are_not_shown():
    rows = {'user_playlist_path': (PL + '[COLOR red]x[/COLOR].xsp', 2),
            'movie_user_playlist_path': ('smb://host/[B]y[/B].xsp', 3)}
    change = model.install_change(CLONE_ID, 'Kids', rows, CLONE_LABELS, text)
    assert change.lines == []


def test_name_in_use_is_shown_without_install():
    change = model.install_change(CLONE_ID, 'Kids', ROWS, CLONE_LABELS, text, in_use=True)
    assert change.action == '' and change.lines == []


def test_install_without_a_read_offers_nothing():
    change = model.install_change(CLONE_ID, 'Kids', None, CLONE_LABELS, text)
    assert change.action == ''


@pytest.mark.parametrize('is_on', [True, False])
def test_outdated_clone_offers_only_the_update(is_on):
    change = model.clone_change('Kids', 'other_version', is_on, None, False, {}, CLONE_LABELS,
                                text)
    assert change.kind == 'update' and change.action == 'Update'
    assert change.turn_on is None
    assert change.message.startswith('This copy is from another EasyTV version.')


def test_disabled_shared_clone_can_still_be_turned_off():
    change = model.clone_change('Kids', 'disabled', True, None, False, {}, CLONE_LABELS, text)
    assert change.kind == 'switch' and change.turn_on is False


# --- the folder ---------------------------------------------------------------

def test_folder_states(kodi, tmp_path):
    assert clones.folder_state('script.easytv.free') == clones.FREE
    (kodi.addons / 'script.easytv.other').mkdir()
    assert clones.folder_state('script.easytv.other') == clones.TAKEN
    broken = kodi.addons / 'script.easytv.broken' / 'resources' / 'lib'
    broken.mkdir(parents=True)
    (broken / 'utils.py').write_text('')
    assert clones.folder_state('script.easytv.broken') == clones.OURS
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    os.symlink(outside, kodi.addons / 'script.easytv.link')
    assert clones.folder_state('script.easytv.link') == clones.TAKEN


# --- installing ---------------------------------------------------------------

def test_install_order(kodi, monkeypatch):
    events = []
    real_make, real_rename, real_icon = cb._make, cb.os.rename, ci.set_clone_icon
    monkeypatch.setattr(cb, '_make', lambda *a: (events.append('build'), real_make(*a)))

    def rename(src, dst):
        if dst == str(kodi.clone):
            events.append('swap')
        real_rename(src, dst)
    monkeypatch.setattr(cb.os, 'rename', rename)
    monkeypatch.setattr(ci, 'set_clone_icon', lambda *a: (events.append('icon'), real_icon(*a)))
    real_builtin = kodi._builtin
    monkeypatch.setattr(xbmc, 'executebuiltin', lambda c, w=False: (
        events.append('register') if c == 'UpdateLocalAddons' else None, real_builtin(c, w)))
    kodi.values[MAIN]['shared_clones'] = json.dumps([CLONE_ID])
    Addon = xbmcaddon.Addon

    class Watched(Addon):
        def setSetting(self, key, value):
            if self._id == MAIN and key == 'shared_clones':
                events.append('switch' if CLONE_ID in json.loads(value) else 'release')
            elif self._id == CLONE_ID and key in ('theme',):
                events.append('values')
            elif self._id == CLONE_ID and key in ('playlist_source',):
                events.append('choices')
            super().setSetting(key, value)
    monkeypatch.setattr(xbmcaddon, 'Addon', Watched)
    assert _install(kodi)
    assert events == ['build', 'release', 'swap', 'register', 'values', 'choices', 'icon',
                      'switch']


def test_installed_clone_has_the_values_choices_and_icon(kodi):
    kodi.files.add(PL + 'Kids.xsp')
    assert _install(kodi)
    values = kodi.values[CLONE_ID]
    assert values['theme'] == '3' and values['user_playlist_path'] == PL + 'Kids.xsp'
    with open(os.path.join(REPO_ICONS, 'icon-ember.png'), 'rb') as f:
        assert (kodi.clone / 'icon.png').read_bytes() == f.read()
    assert kodi.shared == [CLONE_ID]
    assert kodi.messages == ['#32931']


def test_install_before_the_first_check_does_not_wait(kodi):
    kodi.properties['EasyTV.Sync.ClonesReady'] = ''
    kodi.service_answers = False
    kodi.files.add(PL + 'Kids.xsp')
    assert _install(kodi)
    assert sum(ms for ms in kodi.slept if ms == ci._JOIN_POLL_MS) == 0
    assert kodi.messages == ['#32931\n#32935']


def test_failed_install_switches_nothing_on(kodi):
    os.remove(kodi.source / 'resources' / 'addon_clone.xml')
    assert not _install(kodi)
    assert kodi.shared == [] and not kodi.clone.exists()
    assert kodi.messages == ['#32934']


def test_failed_build_leaves_the_switch(kodi):
    kodi.values[MAIN]['shared_clones'] = json.dumps([CLONE_ID])
    os.remove(kodi.source / 'resources' / 'addon_clone.xml')
    assert not _install(kodi)
    assert kodi.values[MAIN]['shared_clones'] == json.dumps([CLONE_ID])


def test_failed_swap_puts_the_switch_back(kodi, monkeypatch):
    # The switch goes off just before the swap; a swap that then fails
    # must not leave it off, as the message says nothing was changed.
    kodi.values[MAIN]['shared_clones'] = json.dumps([CLONE_ID])

    def build(*args, before_swap, **kwargs):
        before_swap()
        raise ci.CloneBuildError('swap failed')
    monkeypatch.setattr(ci, 'build_clone', build)
    assert not _install(kodi)
    assert kodi.values[MAIN]['shared_clones'] == json.dumps([CLONE_ID])
    assert kodi.messages == ['#32934']


def test_failed_registration_puts_the_switch_back(kodi, monkeypatch):
    kodi.values[MAIN]['shared_clones'] = json.dumps([CLONE_ID])
    monkeypatch.setattr(ci, 'register_clone', lambda *a: False)
    assert not _install(kodi)
    assert kodi.values[MAIN]['shared_clones'] == json.dumps([CLONE_ID])
    assert not kodi.clone.exists()


def test_failed_install_logs_no_row_text(kodi, monkeypatch):
    # The values did not go in; sharing still brings them, as the join takes them.
    log = MagicMock()
    monkeypatch.setattr(ci, 'log', log)
    monkeypatch.setattr(ci, 'adopt_shared_clone',
                        lambda *a: (_ for _ in ()).throw(ValueError('secret row text')))
    kodi.files.add(PL + 'Kids.xsp')
    assert _install(kodi)
    assert 'secret row text' not in str(log.mock_calls)
    assert any(c.kwargs.get('event') == 'clone.install_fail' for c in log.error.call_args_list)
    assert kodi.shared == [CLONE_ID]
    # Nothing was written, so no playlist either.
    assert kodi.messages == ['#32931\n#32932\n#32923']


def test_stop_during_install_leaves_the_switch_off(kodi, monkeypatch):
    monkeypatch.setattr(ci, 'adopt_shared_clone', lambda *a: (_ for _ in ()).throw(SystemExit()))
    with pytest.raises(SystemExit):
        _install(kodi)
    assert kodi.shared == []
    assert kodi.clone.is_dir()


def test_stop_during_register_removes_the_new_folder(kodi, monkeypatch):
    monkeypatch.setattr(ci, 'register_clone', lambda *a: (_ for _ in ()).throw(SystemExit()))
    with pytest.raises(SystemExit):
        _install(kodi)
    assert not kodi.clone.exists()
    assert kodi.shared == []


def test_clone_kodi_does_not_enable_is_removed_again(kodi):
    kodi.scan_works = False
    assert not _install(kodi)
    assert not kodi.clone.exists()
    assert kodi.shared == []
    assert kodi.messages == ['#32934']


def test_install_replaces_a_broken_folder(kodi):
    lib = kodi.clone / 'resources' / 'lib'
    lib.mkdir(parents=True)
    (lib / 'utils.py').write_text('')
    assert _install(kodi)
    assert (kodi.clone / 'addon.xml').is_file()


def test_install_leaves_another_clones_folder_alone(kodi):
    lib = kodi.clone / 'resources' / 'lib'
    lib.mkdir(parents=True)
    (lib / 'utils.py').write_text('keep')
    (kodi.clone / 'addon.xml').write_text('<addon id="script.easytv.news" name="News" '
                                          'version="1.0.0"/>')
    assert not _install(kodi)
    assert (lib / 'utils.py').read_text() == 'keep'


@pytest.mark.parametrize('kind', ['addon', 'link'])
def test_install_leaves_a_non_easytv_addon_alone(kodi, tmp_path, kind):
    if kind == 'addon':
        kodi.clone.mkdir()
        (kodi.clone / 'addon.xml').write_text('<addon id="script.easytv.kids"/>')
    else:
        outside = tmp_path / 'outside'
        (outside / 'resources' / 'lib').mkdir(parents=True)
        (outside / 'resources' / 'lib' / 'utils.py').write_text('keep')
        os.symlink(outside, kodi.clone)
    assert not _install(kodi)
    assert kodi.clone.exists()
    assert kodi.shared == []


def test_reinstall_with_old_settings(kodi):
    # Settings left by an earlier install keep their own choices.
    kodi.values[CLONE_ID] = {'theme': '1', 'user_playlist_path': PL + 'Mine.xsp',
                             'icon_choice': 'built-in:icon-nightfall.png'}
    kodi.files.add(PL + 'Kids.xsp')
    assert _install(kodi)
    values = kodi.values[CLONE_ID]
    assert values['theme'] == '3'
    assert values['user_playlist_path'] == PL + 'Mine.xsp'
    assert values['icon_choice'] == 'built-in:icon-nightfall.png'
    with open(os.path.join(REPO_ICONS, 'icon-nightfall.png'), 'rb') as f:
        assert (kodi.clone / 'icon.png').read_bytes() == f.read()


def test_missing_playlist_is_mentioned(kodi):
    assert _install(kodi)
    assert kodi.messages == ['#32931\n#32932']


def test_missing_movie_playlist_is_mentioned(kodi):
    rows = dict(ROWS, movie_user_playlist_path=(PL + 'Films.xsp', 8))
    kodi.files.add(PL + 'Kids.xsp')
    assert _install(kodi, rows)
    assert kodi.messages == ['#32931\n#32933']


def test_written_setting_that_does_not_stick_is_reported(kodi):
    kodi.files.add(PL + 'Kids.xsp')
    kodi.no_stick.add((CLONE_ID, 'theme'))
    assert _install(kodi)
    assert kodi.messages == ['#32931\n#32923']


# --- updating -----------------------------------------------------------------

def _old_clone(kodi):
    kodi.clone.mkdir()
    (kodi.clone / 'addon.xml').write_text(
        f'<addon id="{CLONE_ID}" name="Kids" version="1.0.0"/>')
    kodi.enabled[CLONE_ID] = True


def test_update_keeps_the_switch(kodi):
    _old_clone(kodi)
    kodi.values[MAIN]['shared_clones'] = json.dumps([CLONE_ID])
    assert ci.update_installed_clone(CLONE_ID, 'Kids')
    assert kodi.values[MAIN]['shared_clones'] == json.dumps([CLONE_ID])
    assert 'version="%s"' % kodi.version in (kodi.clone / 'addon.xml').read_text()
    assert kodi.messages == ['#32149']


def test_update_of_a_running_clone_asks_to_close_it(kodi):
    _old_clone(kodi)
    kodi.properties[f'EasyTV.Running.{CLONE_ID}'] = 'true'
    assert not ci.update_installed_clone(CLONE_ID, 'Kids')
    assert 'version="1.0.0"' in (kodi.clone / 'addon.xml').read_text()
    assert kodi.messages == ['#32929']


def test_failed_update_keeps_the_old_clone(kodi):
    _old_clone(kodi)
    os.remove(kodi.source / 'resources' / 'addon_clone.xml')
    assert not ci.update_installed_clone(CLONE_ID, 'Kids')
    assert 'version="1.0.0"' in (kodi.clone / 'addon.xml').read_text()
    assert kodi.messages == ['#32148\n#32141']


def test_running_marker_is_set_while_a_clone_runs(kodi):
    from resources.lib.utils import clone_running, is_clone_running
    with clone_running(CLONE_ID):
        assert is_clone_running(CLONE_ID)
    assert not is_clone_running(CLONE_ID)
    with clone_running(MAIN):
        assert not is_clone_running(MAIN)


# --- ids RunScript cannot pass on ----------------------------------------------

@pytest.mark.parametrize('addon_id, ok', [
    ('script.easytv.kids_(tv)', True), ('script.easytv.x)y', True),
    ('script.easytv.kids_(tv', False), ('script.easytv.a(b)(c', False)])
def test_ids_with_an_unclosed_bracket_are_not_runscript_safe(addon_id, ok):
    # Kodi 22 merges every RunScript argument after an unclosed "(" into one.
    assert clones.runscript_safe(addon_id) is ok


def test_install_refuses_an_id_runscript_cannot_pass(kodi, monkeypatch):
    built = []
    monkeypatch.setattr(ci, 'build_clone', lambda *a, **k: built.append(a))
    assert not ci.install_clone('script.easytv.kids_(tv', 'Kids (TV', ROWS)
    assert built == []
    assert kodi.messages == ['#32934']
    assert not (kodi.addons / 'script.easytv.kids_(tv').exists()


def test_unusable_id_is_shown_without_install():
    change = model.install_change('script.easytv.kids_(tv', 'Kids (TV', ROWS, CLONE_LABELS, text,
                                  unusable=True)
    assert change.action == '' and change.message == text(32939)


# --- Kodi's own default for an empty playlist ----------------------------------

def test_missing_playlist_is_mentioned_over_kodis_none(kodi):
    # Kodi reports an unset playlist setting as its default, "none".
    kodi.values[CLONE_ID] = {'user_playlist_path': 'none', 'movie_user_playlist_path': 'none'}
    assert _install(kodi)
    assert kodi.messages == ['#32931\n#32932']


def test_preview_shows_no_playlist_for_none():
    rows = {'user_playlist_path': ('none', 2), 'movie_user_playlist_path': ('', 3)}
    change = model.install_change(CLONE_ID, 'Kids', rows, CLONE_LABELS, text)
    assert [line.name for line in change.lines
            if line.name in ('Smart playlist', 'Movie smart playlist')] == []
