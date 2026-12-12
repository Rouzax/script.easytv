"""Tests for the synced-settings rules: groups, validation, list merge."""
import ast
import json
import os
import re
import xml.etree.ElementTree as et
from unittest.mock import MagicMock, patch

import pytest

from resources.lib.data import settings_sync as ss

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_groups_in_order_with_the_tracking_settings_first():
    assert list(ss.GROUPS) == ['tracking', 'look', 'filter', 'playlist', 'prompts', 'guided',
                               'launch']
    assert ss.GROUPS[ss.TRACKING] == ('random_order_shows', 'include_positioned_specials')
    assert ss.GROUPS[ss.LOOK] == ('theme', 'view_style', 'sort_by', 'sort_reverse',
                                  'limit_shows', 'window_length')
    assert ss.SHOW_DICT_KEYS == frozenset({'random_order_shows', 'selection'})


def _xml_settings(name):
    """Setting id -> its element, for one settings file."""
    root = et.parse(os.path.join(_ROOT, 'resources', name)).getroot()
    return {s.get('id'): s for s in root.iter('setting')}


@pytest.mark.parametrize('name', ['settings.xml', 'settings_clone.xml'])
def test_every_setting_is_synced_once_or_never(name):
    synced = [k for keys in ss.GROUPS.values() for k in keys]
    assert len(synced) == len(set(synced))
    assert not set(synced) & ss.NEVER_SYNCED
    for sid, element in _xml_settings(name).items():
        if name == 'settings_clone.xml' and sid not in ss.CLONE_KEYS and sid in synced:
            continue
        exempt = (sid in ss.NEVER_SYNCED or element.get('type') == 'action'
                  or sid.endswith('_display') or sid in ss.GROUP_SWITCHES.values())
        assert (sid in synced) != exempt, sid


def test_every_synced_setting_exists():
    assert ss.SYNCED_IDS <= set(_xml_settings('settings.xml'))


def test_switches_are_hidden_settings_that_start_off():
    settings = _xml_settings('settings.xml')
    assert list(ss.GROUP_SWITCHES) == [g for g in ss.GROUPS if g != ss.TRACKING]
    for group, switch in ss.GROUP_SWITCHES.items():
        assert switch == f'sync_group_{group}'
        assert settings[switch].get('type') == 'boolean'
        assert settings[switch].findtext('level') == '4'
        assert settings[switch].findtext('default') == 'false'
        assert switch not in _xml_settings('settings_clone.xml')


def test_group_names_are_strings():
    po = open(os.path.join(_ROOT, 'resources', 'language', 'resource.language.en_gb',
                           'strings.po'), encoding='utf-8').read()
    assert list(ss.GROUP_NAME_IDS) == list(ss.GROUPS)
    for string_id in ss.GROUP_NAME_IDS.values():
        assert f'msgctxt "#{string_id}"' in po


def test_rules_match_settings_xml():
    """Every value Kodi's settings screen can store passes, its neighbours do not."""
    settings = _xml_settings('settings.xml')
    for sid in ss.SYNCED_IDS - ss.SHOW_DICT_KEYS - ss.GENRE_LIST_KEYS:
        element = settings[sid]
        if element.get('type') == 'boolean':
            assert ss.validate_value(sid, 'true') == 'true', sid
            assert ss.validate_value(sid, '1') is None, sid
            continue
        assert element.get('type') == 'integer', sid
        options = [int(o.text or '') for o in element.iter('option')]
        low = min(options) if options else int(element.findtext('constraints/minimum') or '')
        high = max(options) if options else int(element.findtext('constraints/maximum') or '')
        for value in range(low, high + 1):
            assert ss.validate_value(sid, str(value)) == str(value), (sid, value)
        assert ss.validate_value(sid, str(low - 1)) is None, sid
        assert ss.validate_value(sid, str(high + 1)) is None, sid
        assert ss.validate_value(sid, element.findtext('default')) is not None, sid


@pytest.mark.parametrize('sid, raw', [
    ('theme', '7'), ('length', '0'), ('window_length', '99'), ('unwatched_ratio', '101'),
    ('theme', '05'), ('theme', ' 1'), ('theme', '1.0'), ('theme', '+1'), ('theme', ''),
    ('theme', '\u0661'), ('theme', '9' * 5000), ('view_style', 'true'), ('view_style', '32073'),
    ('theme', None), ('theme', 1)])
def test_rejects_ints_out_of_range_or_not_canonical(sid, raw):
    assert ss.validate_value(sid, raw) is None


def test_rejects_bad_bools():
    for bad in ('yes', 'True', ''):
        assert ss.validate_value('nextprompt', bad) is None


def test_genre_lists():
    def check(raw):
        return ss.validate_value('guided_preset_genres', raw)
    assert check('none') == 'none'
    assert check('') == 'none'
    assert check('[]') == 'none'
    assert check('["Drama","Comedy"]') == '["Drama", "Comedy"]'
    assert check(json.dumps(['Komödie'])) == json.dumps(['Komödie'])
    assert check(json.dumps(['x' * 64])) is not None
    assert check(json.dumps([f'g{i}' for i in range(200)])) is not None
    for bad in (json.dumps(['x' * 65]), json.dumps(['']), json.dumps(['a\nb']),
                '["\\ud800"]', json.dumps([f'g{i}' for i in range(201)]), '[1]', '{"a": 1}',
                '"Drama"', 'Drama', '[' * 200_000):
        assert check(bad) is None, bad[:30]


def test_selection_is_a_show_dict():
    assert ss.validate_value('selection', "{'7': 'B', 5: 'A'}") == "{'5': 'A', '7': 'B'}"
    assert ss.validate_value('selection', 'none') == '{}'
    assert ss.validate_value('selection', '[5]') == "{'5': ''}"


def test_active_groups_follow_switches():
    on = {'sync_group_guided', 'sync_group_look'}
    addon = MagicMock()
    addon.getSetting.side_effect = lambda sid: 'true' if sid in on else 'false'
    assert ss.active_groups(addon) == ['tracking', 'look', 'guided']
    on.clear()
    assert ss.active_groups(addon) == ['tracking']


def test_bool_accepts_true_false_only():
    assert ss.validate_value('include_positioned_specials', 'true') == 'true'
    assert ss.validate_value('include_positioned_specials', 'false') == 'false'
    for bad in ('True', 'yes', '1', '', None, 1, True):
        assert ss.validate_value('include_positioned_specials', bad) is None, bad


def test_show_dict_is_reserialised():
    assert (ss.validate_value('random_order_shows', "{'5': 'Show', 7: 'Other'}")
            == "{'5': 'Show', '7': 'Other'}")
    assert ss.validate_value('random_order_shows', 'none') == '{}'
    assert ss.validate_value('random_order_shows', '{}') == '{}'


def test_show_dict_keys_sorted_numerically():
    assert (ss.validate_value('random_order_shows', "{'10': 'B', '9': 'A'}")
            == "{'9': 'A', '10': 'B'}")


def test_old_list_form_is_accepted():
    # Clones last saved before 1.2.3 still hold their lists as bare ids.
    assert ss.validate_value('random_order_shows', '[367, 42]') == "{'42': '', '367': ''}"
    assert ss.validate_value('selection', '[367, "x"]') is None
    assert ss.validate_value('selection', '[0]') is None
    assert ss.validate_value('selection', '[True]') is None
    assert ss.validate_value('selection', str(list(range(1, 5002)))) is None


def test_rejects_non_int_keys_and_non_str_titles():
    assert ss.validate_value('random_order_shows', "{'x': 'A'}") is None
    assert ss.validate_value('random_order_shows', "{'5': 5}") is None
    assert ss.validate_value('random_order_shows', "{True: 'A'}") is None


def test_rejects_overlong_title():
    assert ss.validate_value('random_order_shows', str({'5': 'x' * 256})) is None
    assert ss.validate_value('random_order_shows', str({'5': 'x' * 255})) is not None


def test_rejects_non_string_and_garbage():
    for bad in (None, 5, b"{}", "{'5': ", "__import__('os')"):
        assert ss.validate_value('random_order_shows', bad) is None, bad


def test_rejects_more_than_5000_entries():
    ok = str({str(i): 'T' for i in range(1, 5001)})
    too_many = str({str(i): 'T' for i in range(1, 5002)})
    assert ss.validate_value('random_order_shows', ok) is not None
    assert ss.validate_value('random_order_shows', too_many) is None


def test_rejects_oversized_text_before_parsing():
    raw = "{" + " " * (ss.MAX_VALUE_CHARS - 2) + "}" + " "
    assert len(raw) == 2_000_001
    with patch.object(ast, 'literal_eval', side_effect=AssertionError("parsed")):
        assert ss.validate_value('random_order_shows', raw) is None


def test_pathological_nesting_is_rejected_not_raised():
    assert ss.validate_value('random_order_shows', "[" * 200_000) is None


def test_rejects_unknown_setting_id():
    assert ss.validate_value('startup', 'true') is None
    assert ss.validate_value('sync_group_look', 'true') is None


def test_parse_show_dict():
    assert ss.parse_show_dict("{'5': 'Show'}") == {'5': 'Show'}
    assert ss.parse_show_dict('{}') == {}


def _d(*ids):
    return {str(i): f'T{i}' for i in ids}


def test_merge_applies_only_the_users_edit():
    current = _d(2, 4)
    current['4'] = 'New title'
    merged = ss.merge_show_dict(shared=_d(1, 2, 3), snapshot=_d(1, 2), current=current)
    assert merged == {'2': 'T2', '3': 'T3', '4': 'New title'}


def test_concurrent_adds_merge():
    assert ss.merge_show_dict(_d(1, 9), _d(1), _d(1, 8)) == _d(1, 8, 9)


def test_huge_or_negative_ids_are_rejected_not_raised():
    for raw in ("{'" + "9" * 5000 + "': 'A'}", "{" + "9" * 5000 + ": 'A'}",
                "{-5: 'A'}", "{'0': 'A'}", "{2147483648: 'A'}", "{'12345678901': 'A'}"):
        assert ss.validate_value('random_order_shows', raw) is None, raw[:20]


def test_titles_kodi_cannot_take_are_rejected():
    for title in ('\ud800', 'A\udfffB', 'A\x00B', 'A\nB'):
        assert ss.validate_value('random_order_shows', str({'5': title})) is None, repr(title)
    assert ss.validate_value('random_order_shows', str({'5': 'Café Ünïcode 東京'})) is not None


# --- EasyTV's own rewrites -------------------------------------------------

@pytest.fixture
def hook_log():
    calls = []
    ss.set_local_write_hook(lambda sid, value, moves: calls.append(('hook', sid, value, moves)))
    yield calls
    ss.set_local_write_hook(None)


def test_local_write_updates_hook_before_setting(hook_log):
    addon = MagicMock()
    addon.setSetting.side_effect = lambda sid, value: hook_log.append(('set', sid, value))
    ss.local_write(addon, 'random_order_shows', "{'5': 'A'}")
    assert hook_log == [('hook', 'random_order_shows', "{'5': 'A'}", {}),
                        ('set', 'random_order_shows', "{'5': 'A'}")]


def test_local_write_passes_id_moves(hook_log):
    ss.local_write(MagicMock(), 'random_order_shows', "{'9': 'A'}", {'5': '9'})
    assert hook_log[0][3] == {'5': '9'}


def test_local_write_without_hook_only_sets():
    ss.set_local_write_hook(None)
    addon = MagicMock()
    ss.local_write(addon, 'random_order_shows', '{}')
    addon.setSetting.assert_called_once_with('random_order_shows', '{}')


def test_local_write_ignores_unsynced_ids_for_hook(hook_log):
    addon = MagicMock()
    ss.local_write(addon, 'startup', 'true')
    assert hook_log == []
    addon.setSetting.assert_called_once_with('startup', 'true')


# A user's own edit must reach the other boxes, so the show and genre pickers
# write directly; the service sees it as a user change and sends it.
_ALLOWED = {os.path.join('resources', 'lib', 'data', 'settings_sync.py'),
            os.path.join('resources', 'selector.py'),
            os.path.join('resources', 'genre_selector.py')}


def test_no_synced_setsetting_outside_helper():
    synced = [k for keys in ss.GROUPS.values() for k in keys]
    pattern = re.compile(r"setSetting\((?:id\s*=\s*)?['\"](%s)['\"]" % "|".join(synced))
    hits = []
    for folder, _dirs, files in os.walk(os.path.join(_ROOT, 'resources')):
        for name in files:
            if not name.endswith('.py'):
                continue
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, _ROOT)
            if rel in _ALLOWED:
                continue
            with open(path, encoding='utf-8') as fh:
                for n, line in enumerate(fh, 1):
                    if pattern.search(line):
                        hits.append(f"{rel}:{n}")
    assert hits == []


# The button the settings screen shows for a list setting it cannot show itself.
_LIST_BUTTONS = {
    'random_order_shows': 'select_random_order_shows',
    'selection': 'select_shows',
    'guided_preset_genres': 'guided_preset_genres_action',
    'guided_preset_ignore_genres': 'guided_preset_ignore_genres_action',
}


def test_synced_settings_help_names_their_group():
    path = os.path.join(_ROOT, 'resources/language/resource.language.en_gb/strings.po')
    with open(path, encoding='utf-8') as f:
        strings = dict(re.findall(r'msgctxt "#(\d+)"\nmsgid "(.*)"', f.read()))
    main = _xml_settings('settings.xml')
    expected = {}
    for group, keys in ss.GROUPS.items():
        name = strings[str(ss.GROUP_NAME_IDS[group])]
        sentence = ('Shared with your other devices when multi-instance sync is on.'
                    if group == ss.TRACKING else
                    f"Shared with your other devices if '{name}' is on in Shared settings.")
        expected.update({_LIST_BUTTONS.get(key, key): sentence for key in keys})
    for sid, element in main.items():
        text = strings.get(element.get('help') or '', '')
        if sid in expected:
            assert text.endswith(' ' + expected[sid]), sid
        else:
            assert 'Shared with your other devices' not in text, sid
    for sid, element in _xml_settings('settings_clone.xml').items():
        # A clone's settings belong to the clone and are not shared.
        assert 'Shared with your other devices' not in strings.get(element.get('help') or '', ''), sid


def test_launch_is_its_own_group_and_off_by_default():
    assert ss.GROUPS[ss.LAUNCH] == ('primary_function',)
    assert ss.GROUP_SWITCHES[ss.LAUNCH] == 'sync_group_launch'
    assert ss.GROUP_NAME_IDS[ss.LAUNCH] == 32500
    assert 'primary_function' not in ss.NEVER_SYNCED
    for value in ('0', '1', '2'):
        assert ss.validate_value('primary_function', value) == value
    assert ss.validate_value('primary_function', '3') is None
    assert _xml_settings('settings.xml')['sync_group_launch'].findtext('default') == 'false'


def test_clone_keys_match_settings_clone_xml():
    clone = _xml_settings('settings_clone.xml')
    expected = tuple(k for keys in ss.GROUPS.values() for k in keys if k in clone)
    assert ss.CLONE_KEYS == expected
    assert 'primary_function' in ss.CLONE_KEYS


def test_every_clone_setting_is_synced_or_local():
    for sid, element in _xml_settings('settings_clone.xml').items():
        local = (sid in ss.NEVER_SYNCED or element.get('type') == 'action'
                 or sid.endswith('_display'))
        assert (sid in ss.CLONE_KEYS) != local, sid


def test_sync_markers_are_hidden_and_local():
    for name in ('settings.xml', 'settings_clone.xml'):
        joined = _xml_settings(name)['sync_joined']
        assert joined.get('type') == 'boolean' and joined.findtext('default') == 'false'
        assert joined.findtext('level') == '4'
    shared = _xml_settings('settings.xml')['shared_clones']
    assert shared.get('type') == 'string' and shared.findtext('default') == '[]'
    assert 'shared_clones' not in _xml_settings('settings_clone.xml')
    assert {'sync_joined', 'shared_clones'} <= ss.NEVER_SYNCED


@pytest.mark.parametrize('addon_id', [
    'script.easytv', 'script.easytv.', 'script.easytv...x', 'script.easytv.kids.',
    'script.easytv.A', "script.easytv.a'b", 'script.easytv.a/b', 'script.easytv.a\n',
    'script.easytv.' + 'a' * 87, 'script.easymovie.a', None, 5, 'xscript.easytv.a',
])
def test_bad_clone_ids_are_refused(addon_id):
    assert not ss.is_clone_id(addon_id)


@pytest.mark.parametrize('addon_id', [
    'script.easytv.easytv_-_ask_me', 'script.easytv.kids(2)', 'script.easytv.a.b',
    'script.easytv.' + 'a' * 86,
])
def test_good_clone_ids_are_accepted(addon_id):
    assert ss.is_clone_id(addon_id)


@pytest.mark.parametrize('raw, expected', [
    ('', []), ('x', []), ('{}', []), ('null', []),
    ('[1, "script.easytv.a", "script.easytv.a"]', ['script.easytv.a']),
    ('["script.easytv.b", "script.easytv.a", "script.easytv"]',
     ['script.easytv.a', 'script.easytv.b']),
])
def test_shared_clone_ids_ignores_junk(raw, expected):
    addon = MagicMock()
    addon.getSetting.side_effect = lambda sid: raw if sid == 'shared_clones' else ''
    assert ss.shared_clone_ids(addon) == expected


def test_shared_clones_value_round_trips():
    value = ss.shared_clones_value(['script.easytv.b', 'script.easytv.a', 'script.easytv.a'])
    assert json.loads(value) == ['script.easytv.a', 'script.easytv.b']
    addon = MagicMock()
    addon.getSetting.return_value = value
    assert ss.shared_clone_ids(addon) == ['script.easytv.a', 'script.easytv.b']
