"""
Opening EasyTV must not load code only creating or installing clones uses.

Run in a fresh interpreter: the test session has imported everything.
"""
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Needed only by the clone mode and the Shared settings window.
CLONE_ONLY = (
    'resources.lib.ui.clone_install',
    'resources.lib.data.clone_builder',
    'resources.lib.data.clone_choices',
    'resources.lib.data.clones',
    'resources.lib.data.settings_sync',
)


def test_opening_does_not_load_the_clone_code():
    code = ('import sys; sys.path.insert(0, sys.argv[1]); import resources.lib.ui.main; '
            'print("\\n".join(sys.modules))')
    result = subprocess.run([sys.executable, '-c', code, REPO], capture_output=True,
                            text=True, check=True,
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
    loaded = set(result.stdout.split())
    assert 'resources.lib.ui.main' in loaded
    assert loaded.isdisjoint(CLONE_ONLY), sorted(loaded.intersection(CLONE_ONLY))
