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
