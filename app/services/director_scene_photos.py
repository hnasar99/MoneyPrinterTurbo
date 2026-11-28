"""Fotos de escena para el primer fotograma MiniMax (img2video)."""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from app.utils import utils

logger = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
ALLOWED_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
CURRENT_SESSION = "current"


def scene_photo_slots(script: str) -> list[dict[str, Any]]:
    """One slot per blank-line block of the current script."""
    from app.services import director_scenes

    text = str(script or "").strip()
    if not text:
        return []
    blocks = director_scenes.scene_dialogue_blocks(text)
    slots: list[dict[str, Any]] = []
    for index, block in enumerate(blocks, start=1):
        raw = str(block.get("raw") or "")
        slots.append(
            {
                "index": index,
                "first_line": first_display_line(raw),
                "text": str(block.get("text") or ""),
                "raw": raw,
            }
        )
    return slots


def first_display_line(raw: str, limit: int = 120) -> str:
    from app.services.director_scenes import is_scene_title_line

    for line in str(raw or "").splitlines():
        stripped = line.strip()
        if not stripped or is_scene_title_line(stripped):
            continue
        if len(stripped) > limit:
            return stripped[: limit - 1].rstrip() + "…"
        return stripped
    return ""


def photos_dir(session_id: str | None = None) -> Path:
    sid = str(session_id or CURRENT_SESSION).strip() or CURRENT_SESSION
    path = Path(utils.storage_dir("sessions", create=True)) / sid / "scene_photos"
    path.mkdir(parents=True, exist_ok=True)
    return path


def task_photos_dir(task_id: str) -> Path:
    path = Path(utils.task_dir(task_id)) / "scene_photos"
    path.mkdir(parents=True, exist_ok=True)
    return path


def empty_manifest() -> dict[str, Any]:
    return {"background": None, "scenes": {}}


def load_manifest(folder: Path | None = None) -> dict[str, Any]:
    root = Path(folder) if folder is not None else photos_dir()
    path = root / MANIFEST_NAME
    data = empty_manifest()
    if not path.is_file():
        return data
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return data
    if not isinstance(loaded, dict):
        return data
    background = loaded.get("background")
    data["background"] = str(background) if background else None
    scenes = loaded.get("scenes") or {}
    if isinstance(scenes, dict):
        cleaned: dict[str, str] = {}
        for key, value in scenes.items():
            if str(value or "").strip():
                cleaned[str(key)] = str(value)
        data["scenes"] = cleaned
    return data


def save_manifest(folder: Path, manifest: dict[str, Any]) -> Path:
    root = Path(folder)
    root.mkdir(parents=True, exist_ok=True)
    path = root / MANIFEST_NAME
    payload = {
        "background": manifest.get("background") or None,
        "scenes": dict(manifest.get("scenes") or {}),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _safe_suffix(filename: str) -> str:
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix in ALLOWED_SUFFIXES:
        return suffix
    return ".png"


def save_upload(
    *,
    data: bytes,
    filename: str,
    folder: Path | None = None,
    scene_index: int | None = None,
    background: bool = False,
) -> Path:
    if not data:
        raise ValueError("La foto está vacía.")
    root = Path(folder) if folder is not None else photos_dir()
    root.mkdir(parents=True, exist_ok=True)
    suffix = _safe_suffix(filename)
    if background:
        stem = "background"
    else:
        if scene_index is None or int(scene_index) < 1:
            raise ValueError("Falta el número de escena.")
        stem = f"scene_{int(scene_index):02d}"
    # Drop previous file for this slot (maybe a different extension).
    for old in root.glob(f"{stem}.*"):
        if old.name == MANIFEST_NAME:
            continue
        try:
            old.unlink()
        except OSError:
            pass
    dest = root / f"{stem}{suffix}"
    dest.write_bytes(data)
    manifest = load_manifest(root)
    if background:
        manifest["background"] = dest.name
    else:
        manifest.setdefault("scenes", {})[str(int(scene_index))] = dest.name
    save_manifest(root, manifest)
    return dest


def clear_photo(
    *,
    folder: Path | None = None,
    scene_index: int | None = None,
    background: bool = False,
) -> None:
    root = Path(folder) if folder is not None else photos_dir()
    manifest = load_manifest(root)
    if background:
        name = manifest.get("background")
        manifest["background"] = None
    else:
        key = str(int(scene_index or 0))
        name = (manifest.get("scenes") or {}).pop(key, None)
    save_manifest(root, manifest)
    if name:
        path = root / str(name)
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass


def resolve_scene_photo(
    folder: Path | None,
    scene_index: int,
) -> tuple[Path | None, str | None]:
    """Return (path, kind) for a scene. Per-scene photo wins over the global background."""
    if folder is None:
        return None, None
    root = Path(folder)
    if not root.is_dir():
        return None, None
    manifest = load_manifest(root)
    name = (manifest.get("scenes") or {}).get(str(int(scene_index)))
    if name:
        path = root / str(name)
        if path.is_file():
            return path, "scene"
    background = manifest.get("background")
    if background:
        path = root / str(background)
        if path.is_file():
            return path, "background"
    return None, None


def scenes_with_photos(manifest: dict[str, Any] | None = None, folder: Path | None = None) -> dict[str, Any]:
    data = manifest if manifest is not None else load_manifest(folder)
    scene_keys = sorted(
        (int(key) for key in (data.get("scenes") or {}) if str(key).isdigit()),
    )
    return {
        "scenes": scene_keys,
        "background": bool(data.get("background")),
    }


def _join_es(numbers: list[int]) -> str:
    labels = [str(item) for item in numbers]
    if not labels:
        return ""
    if len(labels) == 1:
        return labels[0]
    if len(labels) == 2:
        return f"{labels[0]} y {labels[1]}"
    return ", ".join(labels[:-1]) + f" y {labels[-1]}"


def summary_text(folder: Path | None = None) -> str:
    info = scenes_with_photos(folder=folder)
    scenes = info["scenes"]
    has_bg = info["background"]
    if scenes and has_bg:
        return (
            f"escenas {_join_es(scenes)}"
            ", y un fondo global (se usa en las que no tienen foto propia)"
        )
    if scenes:
        noun = "escena" if len(scenes) == 1 else "escenas"
        return f"{noun} {_join_es(scenes)}"
    if has_bg:
        return "fondo global (todas las escenas)"
    return ""


def materialize_for_task(task_id: str, session_dir: str | Path | None = None) -> Path:
    """Copy session photos into the task dir (gitignored). Prefer existing task photos."""
    dest = task_photos_dir(task_id)
    existing = dest / MANIFEST_NAME
    if existing.is_file() and (load_manifest(dest).get("scenes") or load_manifest(dest).get("background")):
        return dest
    source = Path(session_dir) if session_dir else photos_dir()
    if not source.is_dir() or source.resolve() == dest.resolve():
        return dest
    if not (source / MANIFEST_NAME).is_file() and not any(source.iterdir()):
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        if not item.is_file():
            continue
        target = dest / item.name
        if item.suffix.lower() == ".json" or item.suffix.lower() in ALLOWED_SUFFIXES:
            shutil.copy2(item, target)
    if not (dest / MANIFEST_NAME).is_file():
        save_manifest(dest, load_manifest(source))
    return dest


def _read_bgr(path: Path) -> np.ndarray:
    import cv2

    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is not None and image.size:
        return image
    try:
        from PIL import Image
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"No pude leer la foto: {path}") from exc
    with Image.open(path) as handle:
        rgb = handle.convert("RGB")
        array = np.array(rgb)
    import cv2

    return cv2.cvtColor(array, cv2.COLOR_RGB2BGR)


def cover_resize(image: np.ndarray, width: int, height: int) -> np.ndarray:
    """Resize/crop with cover (fill the frame, center crop)."""
    import cv2

    width = max(1, int(width))
    height = max(1, int(height))
    source_h, source_w = image.shape[:2]
    if source_h < 1 or source_w < 1:
        raise ValueError("La foto no tiene un tamaño válido.")
    scale = max(width / source_w, height / source_h)
    new_w = max(width, int(round(source_w * scale)))
    new_h = max(height, int(round(source_h * scale)))
    interpolation = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    resized = cv2.resize(image, (new_w, new_h), interpolation=interpolation)
    x0 = max(0, (new_w - width) // 2)
    y0 = max(0, (new_h - height) // 2)
    crop = resized[y0 : y0 + height, x0 : x0 + width]
    if crop.shape[0] != height or crop.shape[1] != width:
        canvas = np.zeros((height, width, image.shape[2]), dtype=image.dtype)
        h = min(height, crop.shape[0])
        w = min(width, crop.shape[1])
        canvas[:h, :w] = crop[:h, :w]
        return canvas
    return crop


def prepare_first_frame(source: str | Path, destination: str | Path, width: int, height: int) -> Path:
    import cv2

    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    image = _read_bgr(Path(source))
    framed = cover_resize(image, width, height)
    if not cv2.imwrite(str(dest), framed):
        raise ValueError(f"No pude guardar el primer fotograma en {dest}")
    return dest
