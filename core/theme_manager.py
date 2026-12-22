"""Theme Pack loader, validator, and iframe-safe asset resolver for WebUI 3.0."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

THEME_SCHEMA_V2 = "inner_habitat.theme/2"
TODS = ("dawn", "day", "dusk", "night")
ALLOWED_ASSET_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".avif"}


def validate_theme_manifest(raw: Any) -> list[str]:
    errs: list[str] = []
    if not isinstance(raw, dict):
        return ["manifest must be a JSON object"]
    for req in ("schema", "id", "stage", "palette", "hotspots"):
        if req not in raw:
            errs.append(f"missing field: {req}")
    if raw.get("schema") != THEME_SCHEMA_V2:
        errs.append(f"unsupported schema: {raw.get('schema')!r}")
    stage = raw.get("stage") or {}
    asp = stage.get("aspect")
    if not isinstance(asp, (int, float)) or not (0.4 <= float(asp) <= 4.0):
        errs.append("stage.aspect must be between 0.4 and 4.0")
    pal = raw.get("palette") or {}
    for tod in TODS:
        if not isinstance(pal.get(tod), dict):
            errs.append(f"missing palette.{tod}")
    hs = raw.get("hotspots")
    if not isinstance(hs, list) or not hs:
        errs.append("hotspots must be a non-empty list")
    else:
        for i, h in enumerate(hs):
            if not isinstance(h, dict) or not h.get("id") or not h.get("drawer"):
                errs.append(f"hotspots[{i}] invalid")
                continue
            for ax in ("x", "y"):
                v = h.get(ax)
                if not isinstance(v, (int, float)) or not (0.0 <= float(v) <= 1.0):
                    errs.append(f"hotspots[{i}].{ax} must be in [0, 1]")
    return errs


class ThemeManager:
    """Manages built-in themes (views/.../themes/) and user packs (plugin_data/themes/)."""

    def __init__(self, *, builtin_root: Path, user_root: Path | None = None) -> None:
        self.builtin_root = Path(builtin_root)
        self.user_root = Path(user_root) if user_root else None
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def list_packs(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        roots: list[tuple[Path | None, str]] = [(self.builtin_root, "builtin"), (self.user_root, "user")]
        for root, scope in roots:
            if root is None or not root.is_dir():
                continue
            for child in sorted(root.iterdir()):
                tf = child / "theme.json"
                if not child.is_dir() or not tf.is_file():
                    continue
                try:
                    raw = json.loads(tf.read_text(encoding="utf-8-sig"))
                except Exception:
                    continue
                errs = validate_theme_manifest(raw)
                out.append(
                    {
                        "id": str(raw.get("id") or child.name),
                        "scope": scope,
                        "title": (raw.get("meta") or {}).get("title") or {"zh-CN": child.name},
                        "valid": len(errs) == 0,
                        "problems": errs,
                    }
                )
        return out

    def _load_manifest(self, theme_id: str) -> tuple[dict[str, Any] | None, Path | None, str]:
        tid = str(theme_id or "neutral").strip() or "neutral"
        if ".." in tid or "/" in tid or "\\" in tid:
            tid = "neutral"
        for root, scope in ((self.user_root, "user"), (self.builtin_root, "builtin")):
            if root is None:
                continue
            tf = root / tid / "theme.json"
            if tf.is_file():
                try:
                    raw = json.loads(tf.read_text(encoding="utf-8-sig"))
                    if isinstance(raw, dict) and not validate_theme_manifest(raw):
                        return raw, root / tid, scope
                except Exception:
                    pass
        if tid != "neutral":
            return self._load_manifest("neutral")
        return None, None, "builtin"

    @staticmethod
    def _resolve_asset_entry(rel: str, *, pack_dir: Path | None, pack_id: str, scope: str) -> dict[str, Any] | None:
        if not rel or pack_dir is None:
            return None
        norm = str(rel).replace("\\", "/").lstrip("/")
        if ".." in norm.split("/"):
            return None
        target = (pack_dir / norm).resolve()
        try:
            target.relative_to(pack_dir.resolve())
        except Exception:
            return None
        if not target.is_file() or target.suffix.lower() not in ALLOWED_ASSET_EXT:
            return None
        if scope == "builtin":
            return {"kind": "url", "url": f"./themes/{pack_id}/{norm}"}
        # User custom pack under plugin_data/themes/: serve safely via bridge.apiGet("media", {path})
        return {"kind": "bridge_media", "path": target.as_posix()}

    def build_theme_payload(self, theme_id: str = "neutral", *, persona_name: str = "星伴") -> dict[str, Any]:
        tid = str(theme_id or "neutral").strip() or "neutral"
        raw, pack_dir, scope = self._load_manifest(tid)
        if raw is None:
            return {
                "schema": THEME_SCHEMA_V2,
                "id": tid,
                "scope": "builtin",
                "persona_name": persona_name,
                "renderer": "webgl3d",
                "stage": {"aspect": 1.5633},
                "rooms": {k: {"image": None} for k in TODS},
                "character": {"states": {"idle": {"image": None}, "pat": {"image": None}}},
                "hotspots": [],
                "corners": [],
                "__assets": {},
                "available_packs": self.list_packs(),
            }

        eff_id = str(raw.get("id") or tid)
        assets_map: dict[str, dict[str, Any]] = {}
        rooms = raw.get("rooms") or {}
        for tod in TODS:
            rel = str((rooms.get(tod) or {}).get("image") or "").strip()
            if rel:
                res = self._resolve_asset_entry(rel, pack_dir=pack_dir, pack_id=eff_id, scope=scope)
                if res:
                    assets_map[rel] = res

        char = raw.get("character") or {}
        for st_name, st_val in (char.get("states") or {}).items():
            rel = str((st_val or {}).get("image") or "").strip()
            if rel:
                res = self._resolve_asset_entry(rel, pack_dir=pack_dir, pack_id=eff_id, scope=scope)
                if res:
                    assets_map[rel] = res

        for ex_val in (raw.get("extras") or {}).values():
            rel = str((ex_val or {}).get("image") or "").strip() if isinstance(ex_val, dict) else ""
            if rel:
                res = self._resolve_asset_entry(rel, pack_dir=pack_dir, pack_id=eff_id, scope=scope)
                if res:
                    assets_map[rel] = res

        return {
            **raw,
            "scope": scope,
            "persona_name": persona_name,
            "__assets": assets_map,
            "available_packs": self.list_packs(),
        }
