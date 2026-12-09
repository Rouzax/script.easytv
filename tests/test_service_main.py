"""Tests for service entry point module."""


def test_service_main_importable():
    """Verify the service main module can be imported."""
    from resources.lib.service.main import main
    assert callable(main)


def test_get_device_name_returns_string():
    """Verify _get_device_name returns a string."""
    from resources.lib.service.main import _get_device_name
    result = _get_device_name()
    assert isinstance(result, str)
    assert len(result) > 0


def test_get_kodi_version_returns_string():
    """Verify _get_kodi_version returns a string."""
    from resources.lib.service.main import _get_kodi_version
    result = _get_kodi_version()
    assert isinstance(result, str)


class _Home:
    def __init__(self) -> None:
        self.props = {}

    def getProperty(self, name):
        return self.props.get(name, "")

    def setProperty(self, name, value):
        self.props[name] = value

    def clearProperty(self, name):
        self.props.pop(name, None)


def _run_main_with(monkeypatch, daemon_cls):
    from unittest.mock import MagicMock

    from resources.lib.constants import PROP_SERVICE_RUNNING
    from resources.lib.service import main as service_main

    home = _Home()
    monkeypatch.setattr(service_main.xbmcgui, "Window", lambda _id: home)
    # The stubs' Addon reports an empty version, which main() rejects before
    # it creates the daemon.
    addon = MagicMock()
    addon.getAddonInfo.side_effect = lambda key: "1.12.0" if key == "version" else ""
    monkeypatch.setattr(service_main.xbmcaddon, "Addon", lambda *a: addon)
    monkeypatch.setattr(service_main, "ServiceDaemon", daemon_cls)
    log = MagicMock()
    monkeypatch.setattr(service_main, "get_logger", lambda _name: log)
    service_main.main()
    return home.getProperty(PROP_SERVICE_RUNNING), log


def test_a_crash_during_startup_clears_the_starting_status(monkeypatch):
    # The UI reads 'starting' as "wait, the service is coming up" and never
    # offers the restart prompt, so a stuck 'starting' blocks EasyTV until
    # Kodi restarts.
    from resources.lib.constants import PROP_SERVICE_RUNNING

    class _Daemon:
        def __init__(self, addon, logger):
            from resources.lib.service import main as service_main
            service_main.xbmcgui.Window(10000).setProperty(PROP_SERVICE_RUNNING, "starting")

        def load_initial_settings(self):
            pass

        def initialize(self):
            raise RuntimeError("library unavailable")

    status, log = _run_main_with(monkeypatch, _Daemon)

    assert status == ""
    assert log.exception.call_args.kwargs["event"] == "service.crash"


def test_a_crash_in_the_loop_clears_the_running_status(monkeypatch):
    from resources.lib.constants import PROP_SERVICE_RUNNING

    class _Daemon:
        def __init__(self, addon, logger):
            pass

        def load_initial_settings(self):
            pass

        def initialize(self):
            pass

        def run(self):
            from resources.lib.service import main as service_main
            service_main.xbmcgui.Window(10000).setProperty(PROP_SERVICE_RUNNING, "true")
            raise RuntimeError("boom")

    status, _log = _run_main_with(monkeypatch, _Daemon)
    assert status == ""


# Loading the database library (pymysql and its ssl import) takes seconds on a
# low-power box while Kodi itself is still starting. Loaded on a thread from
# the moment the service starts, it overlaps the settings reads instead of
# delaying the first refresh.

def _run_main_recording(monkeypatch, sync_on):
    """Whether the library load had started when the daemon was created."""
    import threading

    from resources.lib.service import main as service_main

    loading = threading.Event()
    seen = {}

    class _Daemon:
        def __init__(self, addon, logger):
            # Runs on its own thread: wait briefly instead of racing it.
            seen["loading"] = loading.wait(2.0)

        def load_initial_settings(self):
            pass

        def initialize(self):
            pass

        def run(self):
            pass

    monkeypatch.setattr(service_main, "get_bool_setting",
                        lambda setting_id: sync_on)
    monkeypatch.setattr(service_main, "_import_shared_db",
                        lambda log: loading.set())
    _run_main_with(monkeypatch, _Daemon)
    return seen["loading"]


def test_the_database_library_loads_while_the_daemon_reads_settings(monkeypatch):
    assert _run_main_recording(monkeypatch, sync_on=True) is True


def test_without_sync_the_database_library_is_not_loaded(monkeypatch):
    import threading

    from resources.lib.service import main as service_main

    started = []
    monkeypatch.setattr(service_main.threading, "Thread",
                        lambda *a, **k: started.append(k) or threading.Thread())
    monkeypatch.setattr(service_main, "get_bool_setting", lambda setting_id: False)
    service_main._start_shared_db_warmup(None)
    assert started == []


def test_a_failed_library_load_is_only_logged(monkeypatch):
    import sys
    from unittest.mock import MagicMock

    from resources.lib.service import main as service_main

    monkeypatch.setitem(sys.modules, "resources.lib.data.shared_db", None)
    log = MagicMock()
    service_main._import_shared_db(log)
    assert log.debug.call_args.kwargs["event"] == "service.db_warmup_failed"


def test_a_library_load_reports_its_duration(monkeypatch):
    from unittest.mock import MagicMock

    from resources.lib.service import main as service_main

    log = MagicMock()
    service_main._import_shared_db(log)
    kwargs = log.debug.call_args.kwargs
    assert kwargs["event"] == "service.db_warmup"
    assert kwargs["duration_ms"] >= 0
