"""Tests for UI entry point module."""

from unittest.mock import MagicMock, patch

import pytest


def test_signal_force_sync_sets_flag_when_enabled():
    from resources.lib.ui import main
    window = MagicMock()
    with patch.object(main, 'get_bool_setting', return_value=True):
        main._signal_force_sync_on_open(window)
    window.setProperty.assert_called_once_with('EasyTV.force_sync', '1')


def test_signal_force_sync_noop_when_disabled():
    from resources.lib.ui import main
    window = MagicMock()
    with patch.object(main, 'get_bool_setting', return_value=False):
        main._signal_force_sync_on_open(window)
    window.setProperty.assert_not_called()


def test_ui_main_importable():
    """Verify the UI main module can be imported."""
    from resources.lib.ui.main import main
    assert callable(main)


def test_main_entry_importable():
    """Verify main_entry is importable."""
    from resources.lib.ui.main import main_entry
    assert callable(main_entry)


def test_handle_special_modes_importable():
    """Verify _handle_special_modes is importable."""
    from resources.lib.ui.main import _handle_special_modes
    assert callable(_handle_special_modes)


def test_check_service_running_importable():
    """Verify _check_service_running is importable."""
    from resources.lib.ui.main import _check_service_running
    assert callable(_check_service_running)


def test_handle_version_mismatch_importable():
    """Verify _handle_version_mismatch is importable."""
    from resources.lib.ui.main import _handle_version_mismatch
    assert callable(_handle_version_mismatch)


def test_get_population_importable():
    """Verify _get_population is importable."""
    from resources.lib.ui.main import _get_population
    assert callable(_get_population)


def test_get_skin_setting_importable():
    """Verify _get_skin_setting is importable."""
    from resources.lib.ui.main import _get_skin_setting
    assert callable(_get_skin_setting)


@pytest.mark.parametrize('path', ['none', '', None])
def test_default_playlist_without_a_choice_stops_with_a_message(path):
    from resources.lib.ui import main
    dialog = MagicMock()
    with patch.object(main, 'lang', side_effect=lambda i: f'#{i}'), \
            pytest.raises(SystemExit):
        main._get_population(True, '1', '1', path, [], dialog, MagicMock(), 'Kids')
    dialog.ok.assert_called_once_with('Kids', '#32910')


def test_ask_each_time_is_unchanged():
    from resources.lib.ui import main
    with patch.object(main, 'show_playlist_selection', return_value='p.xsp'):
        assert main._get_population(True, '1', '0', 'none', [], MagicMock(),
                                    MagicMock()) == {'playlist': 'p.xsp'}


def test_opening_a_clone_asks_for_a_check():
    from resources.lib.ui import main
    window = MagicMock()
    asked = []

    def setting(sid, addon_id=None):
        asked.append((sid, addon_id))
        return addon_id == 'script.easytv'
    with patch.object(main, 'get_bool_setting', side_effect=setting):
        main._signal_force_sync_on_open(window)
    assert asked == [('multi_instance_sync', 'script.easytv')]
    window.setProperty.assert_called_once_with('EasyTV.force_sync', '1')


def test_clone_newer_than_the_service_is_offered_the_update():
    from resources.lib.ui import main
    window = MagicMock()
    window.getProperty.side_effect = lambda k: {'EasyTV.Version': '1.12.0'}.get(k, '')
    with patch.object(main, 'PROP_VERSION', 'EasyTV.Version'), \
            patch.object(main, 'show_confirm', return_value=False) as confirm, \
            patch.object(main, 'lang', return_value='x'):
        ok = main._handle_version_mismatch(
            main.parse_version('1.13.0'), '1.13.0', 'script.easytv.kids', '/p', 'Kids',
            window, MagicMock(), MagicMock())
    assert ok is False
    confirm.assert_called_once()
