#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
The "Manual and help" window opened from the add-on settings: a QR code to
scan with a phone, and the manual's address written out for a keyboard.

The QR image is drawn by docs/art/build_qr.py from the same address, on its
own white square so phones read it in every theme.

Logging:
    Logger: 'ui' (via get_logger)
    Key events: none
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

from typing import Dict, Optional, cast

import xbmc
import xbmcgui

from resources.lib import ui
from resources.lib.constants import (
    ACTION_NAV_BACK,
    ACTION_PREVIOUS_MENU,
    KODI_HOME_WINDOW_ID,
)
from resources.lib.ui.dialogs import _dialog_script_path
from resources.lib.utils import lang

_XML = "script-easytv-help.xml"
CLOSE = 10
# Kodi's own "Close", already translated into every Kodi language.
_KODI_CLOSE = 15067

MANUAL_ADDRESS = "rouzax.github.io/script.easytv/docs/"
MANUAL_URL = "https://" + MANUAL_ADDRESS


def help_properties() -> Dict[str, str]:
    """Every window property the XML reads."""
    return {
        "EasyTV.Help.Heading": lang(32820),
        "EasyTV.Help.Message": lang(32821),
        "EasyTV.Help.Url": MANUAL_ADDRESS,
        "EasyTV.Help.Close": xbmc.getLocalizedString(_KODI_CLOSE),
    }


class HelpWindow(xbmcgui.WindowXMLDialog):
    """Shows the properties ``show_help`` set; Close or Back closes it."""

    def onInit(self) -> None:
        # $INFO does not resolve in a WindowXMLDialog button's focusedcolor,
        # so the theme's colour, published on the Home window, is set here.
        focused = xbmcgui.Window(KODI_HOME_WINDOW_ID).getProperty("EasyTV.ButtonTextFocused")
        button = cast(xbmcgui.ControlButton, self.getControl(CLOSE))
        button.setLabel(xbmc.getLocalizedString(_KODI_CLOSE), focusedColor=focused or None)
        self.setFocusId(CLOSE)

    def onClick(self, controlId: int) -> None:
        if controlId == CLOSE:
            self.close()

    def onAction(self, action: xbmcgui.Action) -> None:
        if action.getId() in (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK):
            self.close()


def show_help(addon_id: Optional[str] = None) -> None:
    """Show the window until the user closes it, in the add-on's theme."""
    window = HelpWindow(_XML, _dialog_script_path(addon_id), "Default", "1080i")
    for key, value in help_properties().items():
        window.setProperty(key, value)
    ui.publish_theme(addon_id)
    window.doModal()
    del window
