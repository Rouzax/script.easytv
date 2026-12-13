"""
Creating a clone and offering to share it, run for real on a copy of the add-on.

Kodi is faked as in test_clone_scripts; on top, the add-ons' settings, the
service's answers on the Home window, the yes/no questions, and the one
read of the shared database.
"""
import json
import os

import pytest
import xbmc
import xbmcaddon

from resources.lib.data import shared_settings_view as view
from resources.lib.data.shared_db import Device
from resources.lib.ui import dialogs
from tests.test_clone_scripts import CLONE_ID, FakeKodi

MAIN = 'script.easytv'
PL = 'special://profile/playlists/video/'
REPO_ICONS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          'resources', 'icons')


class CreateKodi(FakeKodi):
    def __init__(self, root, monkeypatch):
        super().__init__(root, monkeypatch)
        self.monkeypatch = monkeypatch
        self.values = {MAIN: {}, CLONE_ID: {}}
        self.no_stick = set()
        self.answers = []
        self.questions = []
        self.reads = []
        self.read_result = ([], {})
        self.slept = []
        self.properties.update({'EasyTV.Sync.State': 'ok', 'EasyTV.Sync.Box': 'me',
                                'EasyTV.Sync.ClonesReady': 'true'})
        self.service_answers = True
        kodi = self

        class Addon:
            def __init__(self, addon_id=MAIN):
                if addon_id != MAIN and not kodi.enabled.get(addon_id):
                    raise RuntimeError(f"Unknown addon id '{addon_id}'.")
                self._id = addon_id

            def getAddonInfo(self, key):
                return {'id': self._id, 'version': kodi.version,
                        'path': str(kodi.source)}.get(key, '')

            def getSetting(self, key):
                return kodi.values.setdefault(self._id, {}).get(key, '')

            def setSetting(self, key, value):
                if (self._id, key) in kodi.no_stick:
                    return
                kodi.values.setdefault(self._id, {})[key] = value
                if self._id == MAIN and key == 'shared_clones' and kodi.service_answers:
                    # The service joins or leaves at once.
                    kodi.properties['EasyTV.Sync.Clones'] = ','.join(json.loads(value))

            def getLocalizedString(self, string_id):
                return f'#{string_id}'

            def openSettings(self):
                kodi.messages.append('openSettings')

        def confirm(heading, message, *args, **kwargs):
            kodi.questions.append(message)
            return kodi.answers.pop(0) if kodi.answers else False

        def read(addon_id, keys, cancelled=lambda: False):
            kodi.reads.append((addon_id, tuple(keys)))
            return kodi.read_result

        monkeypatch.setattr(xbmcaddon, 'Addon', Addon)
        monkeypatch.setattr(dialogs, 'show_confirm', confirm)
        monkeypatch.setattr(view, 'read_clone_share', read)
        monkeypatch.setattr(xbmc, 'sleep', self.slept.append)

    @property
    def shared(self):
        raw = self.values[MAIN].get('shared_clones', '')
        return json.loads(raw) if raw else []

    def make(self, *answers):
        """Create the clone 'Kids', answering the questions in order."""
        self.answers = [True, *answers]
        self._run('clone')


@pytest.fixture
def kodi(tmp_path, monkeypatch):
    from resources.lib import utils
    monkeypatch.setattr(utils, '_addon', None)
    monkeypatch.setattr(utils, '_main_addon', None)
    return CreateKodi(tmp_path, monkeypatch)


def _other(clones):
    return Device('other', 'Living room', frozenset(), clones)


def test_no_question_without_sync(kodi):
    kodi.properties['EasyTV.Sync.State'] = ''
    kodi.make()
    assert len(kodi.questions) == 1
    assert kodi.reads == []
    assert kodi.shared == []
    assert kodi.messages == ['#32920']


def test_no_question_for_an_id_that_cannot_be_shared(kodi, monkeypatch):
    from resources.lib.data import clones
    long_id = 'script.easytv.' + 'a' * 100
    monkeypatch.setattr(clones, 'clone_id_for', lambda name: long_id)
    kodi.clone = kodi.addons / long_id
    kodi.clone_id = long_id
    kodi.make()
    assert len(kodi.questions) == 1
    assert kodi.shared == []


def test_yes_switches_the_new_clone_on(kodi):
    kodi.make(True)
    assert kodi.questions[1] == '#32921'
    assert kodi.shared == [CLONE_ID]
    assert kodi.messages == ['#32920']


def test_no_leaves_the_clone_unshared(kodi):
    kodi.make(False)
    assert kodi.shared == []
    assert kodi.messages == ['#32920']


@pytest.mark.parametrize('answer', [True, False])
def test_leftover_switch_is_cleared_first(kodi, answer):
    # A clone with this name was shared before it was removed.
    kodi.values[MAIN]['shared_clones'] = json.dumps([CLONE_ID])
    order = []
    real = kodi._builtin

    def builtin(command, wait=False):
        if command == 'UpdateLocalAddons':
            order.append(('scan', list(kodi.shared)))
        real(command, wait)
    kodi.monkeypatch.setattr(xbmc, 'executebuiltin', builtin)
    kodi.make(answer)
    assert order[0] == ('scan', [])
    assert kodi.shared == ([CLONE_ID] if answer else [])


def test_name_shared_elsewhere_asks_to_use_those_settings(kodi):
    kodi.read_result = ([_other({CLONE_ID: 'Kids'})], {'theme': ('3', 4)})
    kodi.make(True)
    assert kodi.questions[1] == '#32922'
    assert kodi.values[CLONE_ID]['theme'] == '3'
    assert kodi.shared == [CLONE_ID]


def test_own_device_does_not_count_as_elsewhere(kodi):
    kodi.read_result = ([Device('me', 'Here', frozenset(), {CLONE_ID: 'Kids'})], {})
    kodi.make(True)
    assert kodi.questions[1] == '#32921'


def test_using_the_shared_settings_also_applies_the_choices(kodi, monkeypatch):
    import xbmcvfs
    playlist = PL + 'Kids.xsp'
    monkeypatch.setattr(xbmcvfs, 'exists', lambda path: path == playlist, raising=False)
    kodi.read_result = ([_other({CLONE_ID: 'Kids'})], {
        'user_playlist_path': (playlist, 2), 'playlist_source': ('1', 3),
        'icon_choice': ('built-in:icon-ember.png', 4)})
    kodi.make(True)
    values = kodi.values[CLONE_ID]
    assert values['user_playlist_path'] == playlist
    assert values['playlist_file_display'] == 'Kids'
    assert values['playlist_source'] == '1'
    assert values['icon_choice'] == 'built-in:icon-ember.png'
    with open(os.path.join(REPO_ICONS, 'icon-ember.png'), 'rb') as f:
        assert (kodi.clone / 'icon.png').read_bytes() == f.read()


def test_declining_the_shared_settings_applies_nothing(kodi):
    kodi.read_result = ([_other({CLONE_ID: 'Kids'})], {'theme': ('3', 4)})
    kodi.make(False)
    assert 'theme' not in kodi.values[CLONE_ID]
    assert kodi.shared == []


def test_unreachable_database_asks_the_plain_question_at_once(kodi):
    kodi.properties['EasyTV.Sync.State'] = 'unreachable'
    kodi.read_result = None
    kodi.make(True)
    assert kodi.reads == []
    assert kodi.questions[1] == '#32921'
    assert kodi.shared == [CLONE_ID]


def test_failed_read_asks_the_plain_question(kodi):
    kodi.read_result = None
    kodi.make(True)
    assert kodi.questions[1] == '#32921'


def test_no_join_wait_while_unreachable(kodi):
    kodi.properties['EasyTV.Sync.State'] = 'unreachable'
    kodi.service_answers = False
    kodi.make(True)
    from resources.lib.ui import clone_install
    assert sum(ms for ms in kodi.slept if ms == clone_install._JOIN_POLL_MS) == 0


def test_no_join_wait_before_the_first_check(kodi):
    kodi.properties['EasyTV.Sync.ClonesReady'] = ''
    kodi.service_answers = False
    kodi.make(True)
    from resources.lib.ui import clone_install
    assert sum(ms for ms in kodi.slept if ms == clone_install._JOIN_POLL_MS) == 0
    assert kodi.shared == [CLONE_ID]


def test_switching_on_waits_for_the_service(kodi):
    kodi.service_answers = False
    kodi.make(True)
    from resources.lib.ui import clone_install
    waited = sum(ms for ms in kodi.slept if ms == clone_install._JOIN_POLL_MS)
    assert waited >= clone_install.JOIN_WAIT_MS


def test_turning_on_drops_clones_without_a_folder(kodi):
    kodi.values[MAIN]['shared_clones'] = json.dumps(['script.easytv.gone'])
    kodi.make(True)
    assert kodi.shared == [CLONE_ID]


def test_written_setting_that_does_not_stick_is_reported(kodi):
    kodi.read_result = ([_other({CLONE_ID: 'Kids'})], {'theme': ('3', 4)})
    kodi.no_stick.add((CLONE_ID, 'theme'))
    kodi.make(True)
    assert kodi.messages == ['#32920\n#32923']


def test_clone_kodi_does_not_enable_asks_nothing(kodi):
    kodi.scan_works = False
    kodi.make(True)
    assert len(kodi.questions) == 1
    assert kodi.shared == []
    assert kodi.messages == ['#32908']


def test_main_returns_instead_of_exiting(kodi):
    kodi.answers = [False]
    kodi._run('clone')
    assert kodi.questions and not os.path.exists(kodi.clone)


def test_name_with_an_unclosed_bracket_is_refused(kodi):
    # Kodi's RunScript would merge every later argument into the id, so
    # the clone could never update itself.
    kodi.typed_name = 'Kids (TV'
    kodi.make()
    assert kodi.messages == ['#32944']
    assert not any(kodi.addons.glob('script.easytv.kids_*'))


def test_name_with_closed_brackets_is_made(kodi):
    kodi.typed_name = 'Kids (TV)'
    kodi.properties['EasyTV.Sync.State'] = ''
    kodi.clone = kodi.addons / 'script.easytv.kids_(tv)'
    kodi.clone_id = 'script.easytv.kids_(tv)'
    kodi.make()
    assert kodi.messages == ['#32920']
    assert kodi.clone.is_dir()


def test_name_in_use_does_not_open_the_settings(kodi):
    kodi.clone.mkdir()
    kodi.make()
    assert kodi.messages == ['#32145']


# --- the clone mode -----------------------------------------------------------

class Mode:
    def __init__(self, monkeypatch, outcome):
        from resources import clone
        self.calls = []
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(xbmc, 'executebuiltin',
                            lambda command, wait=False: self.calls.append((command, wait)))
        # Kodi is not stopping (the stub's Monitor says it is).
        monitor = type('Monitor', (), {'abortRequested': lambda self: False})()
        monkeypatch.setattr(xbmc, 'Monitor', lambda: monitor)

        def run():
            self.calls.append('Main')
            if outcome == 'fail':
                raise RuntimeError('boom')
        monkeypatch.setattr(clone, 'Main', run)


@pytest.mark.parametrize('outcome', ['no', 'fail'])
def test_settings_reopen_once_after_no_cancel_name_in_use_and_failure(monkeypatch, outcome):
    from unittest.mock import MagicMock

    from resources.lib.ui import main
    mode = Mode(monkeypatch, outcome)
    addon = MagicMock()
    addon.getAddonInfo.return_value = MAIN
    if outcome == 'fail':
        with pytest.raises(RuntimeError):
            main._handle_special_modes('clone', addon, MagicMock())
    else:
        main._handle_special_modes('clone', addon, MagicMock())
    reopens = [c for c in mode.calls if isinstance(c, tuple) and 'OpenSettings' in c[0]]
    assert len(reopens) == 1


def test_settings_screen_is_closed_before_creating(monkeypatch):
    from unittest.mock import MagicMock

    from resources.lib.ui import main
    mode = Mode(monkeypatch, 'no')
    addon = MagicMock()
    addon.getAddonInfo.return_value = MAIN
    main._handle_special_modes('clone', addon, MagicMock())
    assert mode.calls[0] == ('Dialog.Close(all,true)', True)
    assert mode.calls[1] == 'Main'


def test_settings_do_not_reopen_while_kodi_stops(monkeypatch):
    from unittest.mock import MagicMock

    from resources.lib.ui import main
    mode = Mode(monkeypatch, 'no')
    monitor = MagicMock()
    monitor.abortRequested.return_value = True
    monkeypatch.setattr(xbmc, 'Monitor', lambda: monitor)
    addon = MagicMock()
    addon.getAddonInfo.return_value = MAIN
    main._handle_special_modes('clone', addon, MagicMock())
    assert not [c for c in mode.calls if isinstance(c, tuple) and 'OpenSettings' in c[0]]


def test_clone_button_closes_the_settings_screen():
    import xml.etree.ElementTree as ET
    root = ET.parse(os.path.join(os.path.dirname(REPO_ICONS), 'settings.xml')).getroot()
    button = root.find(".//setting[@id='clone']/control")
    assert button.findtext('close') == 'true'


# --- the one read -------------------------------------------------------------

def _with_the_real_factory(fake, monkeypatch):
    """Put a fake database in place, still set up by the real factory."""
    from resources.lib.data import shared_db
    fake.for_advertised = classmethod(shared_db.SharedDatabase.for_advertised.__func__)
    monkeypatch.setattr(shared_db, 'SharedDatabase', fake)


def test_both_reads_use_one_connection_without_schema_setup(monkeypatch):
    made = []

    class DB:
        def __init__(self):
            made.append(self)
            self.calls = []
            self._schema_initialized = False
            self.closed = False

        def is_available(self):
            assert self._schema_initialized
            assert self._easytv_db_name == 'easytv_db' and self._table_prefix == ''
            return True

        def get_devices(self):
            self.calls.append('devices')
            return [_other({CLONE_ID: 'Kids'})]

        def get_setting_rows(self, addon_id, keys, since_rev=0):
            self.calls.append(('rows', addon_id, tuple(keys)))
            return {'theme': ('1', 2)}

        def close(self):
            self.closed = True
    _with_the_real_factory(DB, monkeypatch)
    home = {'EasyTV.SharedDB.db_name': 'easytv_db', 'EasyTV.SharedDB.table_prefix': ''}
    monkeypatch.setattr(view, '_home_property', home.get)
    devices, rows = view.read_clone_share(CLONE_ID, ['theme'])
    assert len(made) == 1
    assert made[0].calls == ['devices', ('rows', CLONE_ID, ('theme',))]
    assert made[0].closed
    assert rows == {'theme': ('1', 2)} and devices[0].box_id == 'other'


def test_read_refuses_a_prefix_the_service_never_advertises(monkeypatch):
    from resources.lib.data import shared_db
    for name, result in (('is_available', True), ('get_devices', []),
                         ('get_setting_rows', {}), ('close', None)):
        monkeypatch.setattr(shared_db.SharedDatabase, name,
                            lambda *a, _r=result, **k: _r)
    home = {'EasyTV.SharedDB.db_name': 'easytv_db',
            'EasyTV.SharedDB.table_prefix': 'x; DROP TABLE t; --'}
    monkeypatch.setattr(view, '_home_property', home.get)
    assert view.read_clone_share(CLONE_ID, ['theme']) is None


def test_read_without_an_advertised_database_is_none(monkeypatch):
    monkeypatch.setattr(view, '_home_property', lambda key: '')
    assert view.read_clone_share(CLONE_ID, ['theme']) is None


def test_cancelled_read_asks_the_plain_question(monkeypatch):

    class DB:
        def __init__(self):
            self.rows_read = False

        def is_available(self):
            return True

        def get_devices(self):
            return []

        def get_setting_rows(self, *args):
            raise AssertionError('read after cancel')

        def close(self):
            pass
    _with_the_real_factory(DB, monkeypatch)
    monkeypatch.setattr(view, '_home_property', {'EasyTV.SharedDB.db_name': 'x'}.get)
    assert view.read_clone_share(CLONE_ID, ['theme'], cancelled=lambda: True) is None


def test_failed_read_is_none_and_logged_without_row_text(monkeypatch):
    from unittest.mock import MagicMock


    class DB:
        def is_available(self):
            return True

        def get_devices(self):
            raise ValueError('secret row text')

        def close(self):
            pass
    _with_the_real_factory(DB, monkeypatch)
    monkeypatch.setattr(view, '_home_property', {'EasyTV.SharedDB.db_name': 'x'}.get)
    log = MagicMock()
    monkeypatch.setattr(view, 'log', log)
    assert view.read_clone_share(CLONE_ID, ['theme']) is None
    assert 'secret row text' not in str(log.mock_calls)
