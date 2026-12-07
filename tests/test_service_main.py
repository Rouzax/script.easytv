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
