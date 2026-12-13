"""The service brings copies up to the main add-on's version by itself."""
from __future__ import annotations

from resources.lib.data.clones import DISABLED, OTHER_VERSION, READY, Clone
from resources.lib.service import clone_updater as cu

VERSION = "1.12.0"
KIDS = Clone("script.easytv.kids", "Kids", "1.11.0")
NEWS = Clone("script.easytv.news", "News", "1.11.0")
ART = Clone("script.easytv.art", "Art", VERSION)


class Box:
    """The parts of Kodi the updater looks at, as plain values."""

    def __init__(self, clones=(KIDS, NEWS, ART)):
        self.clones = list(clones)
        self.disabled = set()
        self.running = set()
        self.playing = False
        self.failing = set()
        self.updated = []
        self.notified = []
        self.listed = 0
        self.now = 0.0

    def list_clones(self):
        self.listed += 1
        return list(self.clones)

    def state(self, addon_id, version):
        clone = next(c for c in self.clones if c.addon_id == addon_id)
        if addon_id in self.disabled:
            return DISABLED
        return READY if clone.version == version else OTHER_VERSION

    def update(self, clone):
        if clone.addon_id in self.failing:
            raise RuntimeError("build failed")
        self.updated.append(clone.addon_id)
        self.clones = [Clone(c.addon_id, c.name, VERSION) if c == clone else c
                       for c in self.clones]

    def updater(self):
        return cu.CloneUpdater(
            VERSION, clones=self.list_clones, state=self.state,
            playing=lambda: self.playing, running=lambda a: a in self.running,
            update=self.update, notify=self.notified.append,
            clock=lambda: self.now, start=lambda run: run())


def test_nothing_happens_before_the_start_delay():
    box = Box()
    updater = box.updater()
    box.now = cu.START_DELAY_S - 1
    updater.tick()
    assert box.updated == [] and box.listed == 0


def test_outdated_copies_are_updated_after_the_delay():
    box = Box()
    updater = box.updater()
    box.now = cu.START_DELAY_S
    updater.tick()
    assert box.updated == [KIDS.addon_id, NEWS.addon_id]
    assert box.notified == [2]


def test_a_disabled_copy_is_left_alone():
    box = Box()
    box.disabled.add(KIDS.addon_id)
    updater = box.updater()
    box.now = cu.START_DELAY_S
    updater.tick()
    assert box.updated == [NEWS.addon_id]


def test_nothing_is_updated_while_something_plays():
    box = Box()
    box.playing = True
    updater = box.updater()
    box.now = cu.START_DELAY_S
    updater.tick()
    assert box.updated == [] and box.notified == []
    box.playing = False
    box.now += cu.RETRY_S
    updater.tick()
    assert box.updated == [KIDS.addon_id, NEWS.addon_id]


def test_an_open_copy_waits_for_a_later_pass():
    box = Box()
    box.running.add(KIDS.addon_id)
    updater = box.updater()
    box.now = cu.START_DELAY_S
    updater.tick()
    assert box.updated == [NEWS.addon_id]
    box.now += cu.RETRY_S - 1
    updater.tick()
    assert box.updated == [NEWS.addon_id]
    box.running.clear()
    box.now += 1
    updater.tick()
    assert box.updated == [NEWS.addon_id, KIDS.addon_id]
    assert box.notified == [1, 1]


def test_a_failed_copy_is_not_tried_again_and_the_others_go_on():
    box = Box()
    box.failing.add(KIDS.addon_id)
    updater = box.updater()
    box.now = cu.START_DELAY_S
    updater.tick()
    assert box.updated == [NEWS.addon_id]
    box.failing.clear()
    box.now += cu.RETRY_S
    updater.tick()
    assert box.updated == [NEWS.addon_id]


def test_no_notification_when_nothing_was_updated():
    box = Box()
    box.failing.add(KIDS.addon_id)
    box.failing.add(NEWS.addon_id)
    updater = box.updater()
    box.now = cu.START_DELAY_S
    updater.tick()
    assert box.notified == []


def test_once_every_copy_is_current_it_stops_looking():
    box = Box(clones=[ART])
    updater = box.updater()
    box.now = cu.START_DELAY_S
    updater.tick()
    listed = box.listed
    box.now += 10 * cu.RETRY_S
    updater.tick()
    assert box.listed == listed


def test_a_pass_still_running_is_not_started_twice():
    box = Box()
    started = []
    updater = cu.CloneUpdater(
        VERSION, clones=box.list_clones, state=box.state, playing=lambda: False,
        running=lambda a: False, update=box.update, notify=box.notified.append,
        clock=lambda: box.now, start=started.append)
    box.now = cu.START_DELAY_S
    updater.tick()
    box.now += cu.RETRY_S
    updater.tick()
    assert len(started) == 1


def test_an_error_listing_copies_does_not_stop_later_passes():
    box = Box()
    calls = []

    def broken():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("addons folder unreadable")
        return box.list_clones()
    updater = cu.CloneUpdater(
        VERSION, clones=broken, state=box.state, playing=lambda: False,
        running=lambda a: False, update=box.update, notify=box.notified.append,
        clock=lambda: box.now, start=lambda run: run())
    box.now = cu.START_DELAY_S
    updater.tick()
    box.now += cu.RETRY_S
    updater.tick()
    assert box.updated == [KIDS.addon_id, NEWS.addon_id]


def test_the_notification_counts_the_copies(monkeypatch):
    shown = []
    monkeypatch.setattr(cu, "lang", lambda string_id: {32948: "one", 32949: "%d copies"}[string_id])
    monkeypatch.setattr(cu.xbmcgui, "Dialog", lambda: type("D", (), {
        "notification": lambda self, heading, text, *rest: shown.append(text)})())
    cu._notify(1)
    cu._notify(3)
    assert shown == ["one", "3 copies"]
