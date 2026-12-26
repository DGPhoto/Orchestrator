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
UPDATE_SETTINGS = 'supervisor.json'   # in the installation folder: automatic updates (V11)
UPDATE_FOLDER = 'updates'             # in the installation folder: downloaded versions and update records


def installation_folder(code):
    """The installation that the engine in ``code`` belongs to: the folder itself, or, for a version that was
    downloaded into ``<installation>/updates/engines/<version>``, that installation (V11)."""
    code = Path(code)
    if code.parent.name == 'engines' and code.parent.parent.name == UPDATE_FOLDER:
        base = code.parent.parent.parent
        if (base / UPDATE_SETTINGS).is_file() and (base / 'orchestrator' / '__init__.py').is_file():
            return base
    return code


CODE_DIR = Path(__file__).resolve().parents[2]   # the engine this code belongs to
ENGINE_DIR = installation_folder(CODE_DIR)       # the installation: launchers, projects, settings of the updates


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


class UnknownSettings(Exception):
    """The settings file exists but is not settings this version can read: it is never replaced."""


def set_default_instance(path, instance):
    """Record the default project, never losing what the settings file holds (V39, X08).

    A missing file is created without ever replacing one that appears meanwhile. A file that is not a
    JSON object (or cannot be read) raises UnknownSettings and stays exactly as it is. The file is
    replaced only if its bytes are still the ones read and updated here. Settings kept elsewhere through a
    link are updated where they are: the link itself is never replaced by a file."""
    path = Path(os.path.realpath(path))
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = None
    except OSError as ex:
        raise UnknownSettings(str(path)) from ex
    if raw is None:
        data = {}
    else:
        try:
            data = json.loads(raw.decode('utf-8-sig'))
        except (ValueError, RecursionError) as ex:
            raise UnknownSettings(str(path)) from ex
        if not isinstance(data, dict):
            raise UnknownSettings(str(path))
    data['default_instance'] = str(Path(instance).resolve())
    text = (json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is None:
        try:
            with open(path, 'xb') as f:          # never replaces a file that appeared meanwhile
                f.write(text)
        except FileExistsError as ex:
            raise UnknownSettings(str(path)) from ex
        return data
    tmp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    with open(tmp, 'wb') as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    try:
        try:
            now = path.read_bytes()
        except OSError as ex:
            raise UnknownSettings(str(path)) from ex
        if now != raw:
            raise UnknownSettings(str(path))      # changed meanwhile by somebody else: left as it is
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return data
