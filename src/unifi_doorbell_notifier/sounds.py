"""Sound lookup in freedesktop sound themes.

A sound is either a file path or a name from the XDG sound theme
specification (e.g. "bell", "phone-incoming-call"), looked up in the
configured theme, the themes it inherits from, and finally "freedesktop".
"""

from __future__ import annotations

import configparser
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_THEME = "freedesktop"
EXTENSIONS = (".oga", ".ogg", ".wav")


def is_name(sound: str) -> bool:
    """A sound without a "/" is a theme sound name, otherwise a path."""
    return "/" not in sound


def _base_dirs() -> list[Path]:
    home = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [Path(home) / "sounds",
            *(Path(d) / "sounds" for d in dirs.split(":") if d)]


def theme_exists(theme: str) -> bool:
    return any((base / theme).is_dir() for base in _base_dirs())


def _read_index(theme_dir: Path) -> configparser.ConfigParser | None:
    index = theme_dir / "index.theme"
    if not index.is_file():
        return None
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    try:
        cp.read(index, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError) as e:
        log.warning("cannot read %s: %s", index, e)
        return None
    return cp if cp.has_section("Sound Theme") else None


def _theme_dirs(theme: str) -> tuple[list[Path], list[str]]:
    """Return the directories holding theme's sounds and its parents."""
    dirs: list[Path] = []
    parents: list[str] = []
    for base in _base_dirs():
        tdir = base / theme
        if not tdir.is_dir():
            continue
        cp = _read_index(tdir)
        subdirs = ["stereo"]
        if cp:
            st = cp["Sound Theme"]
            listed = [d.strip() for d in st.get("Directories", "").split(",")]
            subdirs = [d for d in listed if d] or subdirs
            for p in st.get("Inherits", "").split(","):
                if p.strip() and p.strip() not in parents:
                    parents.append(p.strip())
        dirs += [tdir / d for d in subdirs]
        dirs.append(tdir)
    return dirs, parents


def _search_path(theme: str) -> list[Path]:
    """Directories to search, in priority order, following inheritance."""
    path: list[Path] = []
    todo, done = [theme], set()
    while todo:
        t = todo.pop(0)
        if t in done:
            continue
        done.add(t)
        dirs, parents = _theme_dirs(t)
        path += dirs
        todo += parents
        if not todo and DEFAULT_THEME not in done:
            todo.append(DEFAULT_THEME)
    return path


def lookup(name: str, theme: str = DEFAULT_THEME) -> Path | None:
    """Return the file of the sound called name, or None."""
    for d in _search_path(theme):
        for ext in EXTENSIONS:
            f = d / f"{name}{ext}"
            if f.is_file():
                return f
    return None


def resolve(sound: str, theme: str = DEFAULT_THEME) -> Path | None:
    """Return the file to play for sound (a path or a theme sound name)."""
    if is_name(sound):
        return lookup(sound, theme)
    path = Path(sound).expanduser()
    return path if path.is_file() else None


def available(theme: str = DEFAULT_THEME) -> dict[str, Path]:
    """Return every sound name of theme (and its parents) and its file."""
    found: dict[str, Path] = {}
    for d in _search_path(theme):
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for f in entries:
            if f.suffix in EXTENSIONS and f.is_file():
                found.setdefault(f.stem, f)
    return dict(sorted(found.items()))
