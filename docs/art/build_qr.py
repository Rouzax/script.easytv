"""Draw the QR code of EasyTV's manual that the "Manual and help" window shows.

Writes resources/skins/Default/media/easytv/manual-qr.png. Run it again only
when the manual's address changes; the image is committed. Needs segno
(pinned: segno==1.6.1, pure Python), used for this script only and never
shipped. This folder is under docs/, which the packaged add-on excludes.

    python3 docs/art/build_qr.py
"""
from __future__ import annotations

import os

# The manual's address, encoded in the QR code; resources/lib/ui/help_window.py
# shows it written out, and tests/test_help_window.py checks the two agree.
MANUAL_URL = "https://rouzax.github.io/script.easytv/docs/"

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(_ROOT, "resources", "skins", "Default", "media", "easytv", "manual-qr.png")


def manual_qr(out: str) -> None:
    """Black on white with the 4-module quiet zone phones need, whatever the
    theme colours around it. Level M at least (segno raises it when that costs no
    size), so glare or a dirty screen does not stop a phone reading it."""
    # Dev-only; see the module docstring.
    import segno  # pyright: ignore[reportMissingImports]

    segno.make(MANUAL_URL, error="m", micro=False).save(
        out, kind="png", scale=9, border=4, dark="#000000", light="#ffffff")


if __name__ == "__main__":
    manual_qr(OUT)
    print(OUT)
