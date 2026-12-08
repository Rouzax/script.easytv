"""Tests for the synced-settings rules: groups, validation, list merge."""
import ast
from unittest.mock import patch

from resources.lib.data import settings_sync as ss


def test_groups_hold_the_tracking_settings():
    assert ss.GROUPS == {ss.TRACKING: ('random_order_shows', 'include_positioned_specials')}
    assert ss.SHOW_DICT_KEYS == frozenset({'random_order_shows'})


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


def test_rejects_list_format():
    assert ss.validate_value('random_order_shows', '[5, 7]') is None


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
    assert ss.validate_value('theme', '1') is None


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
