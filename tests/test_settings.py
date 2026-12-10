"""Tests for the service's validation of stored show selections."""
from unittest.mock import MagicMock, patch

import pytest

from resources.lib.data import settings_sync as ss
from resources.lib.service import settings as svc


@pytest.fixture
def hook_log():
    calls = []
    ss.set_local_write_hook(lambda sid, value, moves: calls.append((sid, value, moves)))
    yield calls
    ss.set_local_write_hook(None)


def _addon(values):
    addon = MagicMock()
    addon.getSetting.side_effect = lambda sid: values.get(sid, '')
    addon.setSetting.side_effect = lambda sid, value: values.__setitem__(sid, value)
    return addon


def _library(*shows):
    return {'tvshows': [{'tvshowid': i, 'title': t} for i, t in shows]}


def test_validate_reports_id_moves():
    _, _, migrated, _, moves = svc._validate_and_migrate_shows(
        'random_order_shows', {'5': 'Show'}, {9: 'Show'}, {'Show': 9}, {9}, MagicMock())
    assert migrated == 1 and moves == {'5': '9'}


def test_validate_reports_no_moves_when_unchanged():
    *_, moves = svc._validate_and_migrate_shows(
        'random_order_shows', {'5': 'Show'}, {5: 'Show'}, {'Show': 5}, {5}, MagicMock())
    assert moves == {}


def test_id_move_reaches_the_hook(hook_log):
    values = {'random_order_shows': "{'5': 'Show'}"}
    with patch.object(svc, 'json_query', return_value=_library((9, 'Show'))), \
            patch.object(svc, 'init_display_settings'):
        svc.validate_show_selections({9}, addon=_addon(values), logger=MagicMock())
    assert hook_log == [('random_order_shows', "{'9': 'Show'}", {'5': '9'})]
    assert values['random_order_shows'] == "{'9': 'Show'}"


def test_local_orphan_removal_is_not_sent(hook_log):
    values = {'random_order_shows': "{'5': 'Gone', '7': 'Kept'}"}
    with patch.object(svc, 'json_query', return_value=_library((7, 'Kept'))), \
            patch.object(svc, 'init_display_settings'):
        svc.validate_show_selections({7}, addon=_addon(values), logger=MagicMock())
    assert hook_log == [('random_order_shows', "{'7': 'Kept'}", {})]


def test_old_format_migration_goes_through_the_hook(hook_log):
    values = {'random_order_shows': '[7]'}
    with patch.object(svc, 'json_query', return_value=_library((7, 'Kept'))):
        svc._migrate_show_setting('random_order_shows', {'7': ''}, _addon(values), MagicMock())
    assert hook_log == [('random_order_shows', "{'7': 'Kept'}", {})]


def test_selection_cleanup_goes_through_local_write_with_moves(hook_log):
    values = {'selection': "{'5': 'Moved', '6': 'Gone'}"}
    with patch.object(svc, 'json_query', return_value=_library((9, 'Moved'))), \
            patch.object(svc, 'init_display_settings'):
        svc.validate_show_selections({9}, addon=_addon(values), logger=MagicMock())
    assert hook_log == [('selection', "{'9': 'Moved'}", {'5': '9'})]
    assert values['selection'] == "{'9': 'Moved'}"


def test_init_display_settings_writes_genre_mirrors():
    values = {'guided_preset_genres': '["Drama", "Sci-Fi"]', 'guided_preset_ignore_genres': 'none',
              'guided_preset_ignore_genres_display': 'Horror'}
    svc.init_display_settings(_addon(values))
    assert values['guided_preset_genres_display'] == 'Drama, Sci-Fi'
    assert values['guided_preset_ignore_genres_display'] == '-'


def test_init_display_settings_writes_only_what_changed():
    values = {}
    svc.init_display_settings(_addon(values))
    addon = _addon(values)
    svc.init_display_settings(addon)
    addon.setSetting.assert_not_called()


# --- load_settings in received mode ----------------------------------------

def _all_settings(values):
    """Addon whose unset numeric settings read as '0'."""
    addon = MagicMock()
    addon.getSetting.side_effect = lambda sid: values.get(sid, '0')
    return addon


def _load(values, old_ids, received_keys=None):
    window = MagicMock()
    props = {"EasyTV.random_order_shows": str(old_ids)}
    window.getProperty.side_effect = lambda k: props.get(k, '')
    window.setProperty.side_effect = lambda k, v: props.__setitem__(k, v)
    calls = MagicMock()
    with patch.object(svc.xbmcaddon, 'Addon', return_value=_all_settings(values)), \
            patch.object(svc, 'json_query', return_value={}):
        settings = svc.load_settings(
            firstrun=False, window=window, logger=MagicMock(),
            on_add_random_show=calls.add, on_reshuffle_random_shows=calls.reshuffle,
            on_store_next_ep=calls.store, on_remove_show=calls.remove,
            on_update_smartplaylist=calls.playlist, shows_with_next_episodes=[],
            received_keys=received_keys)
    return settings, calls


def test_user_added_random_show_is_picked():
    settings, calls = _load({'random_order_shows': "{'5': 'A', '7': 'B'}"}, [5])
    calls.add.assert_called_once_with(7)
    calls.reshuffle.assert_called_once_with([7])
    assert settings.received_random_changes == []


def test_received_random_show_add_does_not_pick():
    settings, calls = _load({'random_order_shows': "{'5': 'A', '7': 'B'}"}, [5],
                            received_keys={'random_order_shows'})
    calls.add.assert_called_once_with(7)
    calls.reshuffle.assert_not_called()
    assert settings.received_random_changes == [7]


def test_received_random_show_removal_writes_nothing():
    settings, calls = _load({'random_order_shows': "{'7': 'B'}"}, [5, 7],
                            received_keys={'random_order_shows'})
    calls.store.assert_not_called()
    calls.remove.assert_not_called()
    assert settings.received_random_changes == [5]


def test_received_other_key_leaves_random_handling_alone():
    settings, calls = _load({'random_order_shows': "{'5': 'A', '7': 'B'}"}, [5],
                            received_keys={'include_positioned_specials'})
    calls.reshuffle.assert_called_once_with([7])
    assert settings.received_random_changes == []
