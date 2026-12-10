#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#

"""
EasyTV User Interface Components.

This package provides UI functionality:
- main.py: UI entry point logic (called from default.py)
- browse_window.py: BrowseWindow class (main episode list window)
- context_menu.py: ContextMenuWindow class (right-click menu)
- dialogs.py: Dialog helper functions (error dialogs, playlist selection)
"""
from __future__ import annotations

from typing import Mapping, Optional

import xbmcaddon
import xbmcgui

from resources.lib.constants import PROP_THEME_PREVIEW, SETTING_THEME, THEME_COLORS

HOME_WINDOW_ID = 10000


def publish_colors(colors: Mapping[str, str]) -> None:
    """Put a theme palette on the Home window, where the skin XML reads it.

    Colours are read as Window(Home).Property(EasyTV.*), never from the
    window itself: Kodi expands a colour's $INFO without a window context, so
    an unqualified Window.Property() is read from whichever window is on top.
    A library write redraws the Videos window behind an EasyTV dialog, and for
    that frame its accent, frame and heading colours would come back empty.
    """
    home = xbmcgui.Window(HOME_WINDOW_ID)
    for prop, value in colors.items():
        home.setProperty(prop, value)


def theme_index(addon: xbmcaddon.Addon) -> str:
    """The THEME_COLORS key to show: the preview tool's, else the add-on's setting."""
    preview = xbmcgui.Window(HOME_WINDOW_ID).getProperty(PROP_THEME_PREVIEW)
    if preview in THEME_COLORS:
        return preview
    theme = addon.getSetting(SETTING_THEME)
    return theme if theme in THEME_COLORS else '0'


def theme_colors(addon_id: Optional[str] = None) -> Mapping[str, str]:
    """The palette of an add-on's theme (None means the calling add-on)."""
    addon = xbmcaddon.Addon(addon_id) if addon_id else xbmcaddon.Addon()
    return THEME_COLORS[theme_index(addon)]


def publish_theme(addon_id: Optional[str] = None) -> None:
    """Publish the theme chosen in an add-on's settings before a window opens.

    The Home window is shared by the main add-on and every clone, so each
    window publishes again before it opens, with the theme of the add-on it
    belongs to (``addon_id``; None means the calling add-on).
    """
    publish_colors(theme_colors(addon_id))
