"""User settings: default project folder and engine folder.

Settings live outside any project, in the usual per-user folder:
  Windows  %APPDATA%\\Orchestrator\\settings.json
  macOS    ~/Library/Application Support/Orchestrator/settings.json
  Linux    $XDG_CONFIG_HOME/orchestrator/settings.json (default ~/.config)

Every function accepts the platform, environment and home folder so tests never
touch the real user folders.
"""
import json
import os
import sys
from pathlib import Path, PurePath

from ..core.util import write_json

SETTINGS_FILE = 'settings.json'
ENGINE_DIR = Path(__file__).resolve().parents[2]


def settings_dir(platform=None, env=None, home=None):
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    home = Path.home() if home is None else Path(home)
    if platform == 'win32':
        appdata = env.get('APPDATA')
        base = Path(appdata) if appdata else home / 'AppData' / 'Roaming'
        return base / 'Orchestrator'
    if platform == 'darwin':
        return home / 'Library' / 'Application Support' / 'Orchestrator'
    xdg = env.get('XDG_CONFIG_HOME')
    # The XDG specification ignores relative values.
    base = Path(xdg) if xdg and PurePath(xdg).is_absolute() else home / '.config'
    return base / 'orchestrator'


def settings_path(platform=None, env=None, home=None):
    return settings_dir(platform, env, home) / SETTINGS_FILE


def load_settings(path):
    """Tolerant reading: a missing, empty or damaged file means no settings."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(path, data):
    write_json(path, data)


def default_instance(path):
    value = load_settings(path).get('default_instance')
    return Path(value) if isinstance(value, str) and value.strip() else None


def set_default_instance(path, instance):
    data = load_settings(path)
    data['default_instance'] = str(Path(instance).resolve())
    save_settings(path, data)
    return data
