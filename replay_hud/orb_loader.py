"""Force-load ORB bot modules from paths.json orb_bot_root only.

Prevents split-brain when another ORB-trading-Bot clone is on sys.path or
orb_config was imported before the correct repo was pinned.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any


def _purge_stale_orb_modules(orb_root: Path) -> None:
    root = orb_root.resolve()
    for name in list(sys.modules.keys()):
        if name != "orb_config" and not name.startswith("orb_"):
            continue
        mod = sys.modules.get(name)
        mod_file = getattr(mod, "__file__", None)
        if not mod_file:
            continue
        try:
            mod_dir = Path(mod_file).resolve().parent
        except OSError:
            del sys.modules[name]
            continue
        if root not in (mod_dir, *mod_dir.parents):
            del sys.modules[name]


def force_orb_import(orb_root: Path) -> dict[str, Any]:
    """Pin sys.path to orb_root, evict stale orb_* modules, return verified snapshot."""
    root = orb_root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"ORB bot repo missing: {root}")

    _purge_stale_orb_modules(root)
    root_str = str(root)
    if root_str in sys.path:
        sys.path.remove(root_str)
    sys.path.insert(0, root_str)

    scripts_dir = str((root / "scripts").resolve())
    if scripts_dir in sys.path:
        sys.path.remove(scripts_dir)
    sys.path.insert(1, scripts_dir)

    import orb_config as config

    cfg_path = Path(config.__file__).resolve()
    if cfg_path.parent != root:
        raise RuntimeError(
            f"orb_config loaded from wrong path: {cfg_path} (expected repo {root})"
        )

    from orb_hud_logic import hud_execution_logic

    snap = dict(hud_execution_logic())
    snap["orb_bot_root"] = root_str
    snap["orb_config_path"] = str(cfg_path)
    version_file = root / "VERSION"
    if version_file.is_file():
        snap["bot_version"] = version_file.read_text(encoding="utf-8").strip()
    return snap


def orb_root_from_paths(paths: dict) -> Path:
    return Path(paths.get("orb_bot_root", r"C:\Users\Trader\Documents\GitHub\ORB-trading-Bot"))