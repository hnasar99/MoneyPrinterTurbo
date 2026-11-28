"""Retomar una tarea del director desde materiales ya renderizados.

Reutiliza los clips de escena y el audio/srt existentes, corre el lip-sync
con fallback por clip, y combina el video final en el mismo directorio.
No vuelve a llamar a MiniMax ni a Chatterbox.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from loguru import logger

from app.models import const
from app.models.schema import VideoParams
from app.services.comfyui_director import DirectorError
from app.services import director_lipsync, generation_progress
from app.services import state as sm
from app.utils import utils

_SCENE_CLIP = re.compile(
    r"^(?:comfyui_)?(?P<task>.+)_(?P<index>\d{2})\.mp4$",
    re.IGNORECASE,
)


def task_directory(task_id: str | Path) -> Path:
    return Path(utils.task_dir(str(task_id)))


def load_script_data(task_dir: str | Path) -> dict[str, Any]:
    path = Path(task_dir) / "script.json"
    if not path.is_file():
        raise DirectorError(f"No encuentro script.json en {path.parent}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DirectorError(f"script.json inválido: {exc}") from exc
    if not isinstance(data, dict):
        raise DirectorError("script.json no tiene el formato esperado")
    return data


def params_from_script(data: dict[str, Any]) -> VideoParams:
    raw = data.get("params") or {}
    if not isinstance(raw, dict):
        raw = {}
    return VideoParams.model_validate(raw)


def find_scene_clips(task_dir: str | Path, task_id: str | None = None) -> list[Path]:
    """Clips concatenados de escena (no subclips MiniMax ni derivados de lip-sync)."""
    folder = Path(task_dir)
    task_id = task_id or folder.name
    exact = re.compile(
        rf"^(?:comfyui_)?{re.escape(task_id)}_(\d{{2}})\.mp4$",
        re.IGNORECASE,
    )
    found: list[tuple[int, Path]] = []
    for path in folder.iterdir():
        if not path.is_file() or path.suffix.lower() != ".mp4":
            continue
        match = exact.fullmatch(path.name)
        if not match:
            continue
        found.append((int(match.group(1)), path))
    found.sort()
    return [path for _, path in found]


def can_resume_from_materials(task_dir: str | Path, task_id: str | None = None) -> bool:
    folder = Path(task_dir)
    if not (folder / "script.json").is_file():
        return False
    if not (folder / "audio.mp3").is_file():
        return False
    return bool(find_scene_clips(folder, task_id=task_id or folder.name))


def _should_run_lipsync(task_dir: Path, params: VideoParams, explicit: bool | None) -> bool:
    if explicit is not None:
        return bool(explicit)
    try:
        from app.services.comfyui_director import comfyui_settings

        if comfyui_settings().get("lip_sync"):
            return True
    except Exception:
        pass
    if any(task_dir.glob("lipsync_*")):
        return True
    if any(task_dir.glob("*pulid*.png")):
        return True
    if (task_dir / director_lipsync.STATUS_FILENAME).is_file():
        return True
    source = str(getattr(params, "video_source", "") or "")
    return source == "comfyui"


def _protagonists():
    try:
        from app.services.comfyui_director import protagonists_from_settings

        return protagonists_from_settings() or []
    except Exception:
        return []


def resume_from_materials(
    task_id: str,
    *,
    use_lipsync: bool | None = None,
) -> dict[str, Any]:
    """Reanuda desde materiales: lip-sync (con fallback) + combine → final-*.mp4."""
    task_dir = task_directory(task_id)
    if not can_resume_from_materials(task_dir, task_id=task_id):
        raise DirectorError(
            "No hay materiales suficientes para retomar esta tarea "
            "(hacen falta clips de escena, audio.mp3 y script.json)."
        )

    data = load_script_data(task_dir)
    params = params_from_script(data)
    clips = [str(path) for path in find_scene_clips(task_dir, task_id=task_id)]
    audio = task_dir / "audio.mp3"
    subtitle = task_dir / "subtitle.srt"
    script = str(data.get("script") or getattr(params, "video_script", "") or "")
    terms = data.get("search_terms") or []

    logger.info(
        f"retomando tarea {task_id}: {len(clips)} clips de escena, "
        f"audio={audio.name}"
    )
    sm.state.update_task(
        task_id,
        state=const.TASK_STATE_PROCESSING,
        progress=40,
        failed_stage="",
        error="",
        video_subject=(
            getattr(params, "video_subject", "")
            or script[:80]
            or task_id
        ),
    )

    from app.services.task import generate_final_videos

    warnings: list[dict[str, Any]] = []
    try:
        existing = sm.state.get_task(task_id) or {}
        if isinstance(existing.get("warnings"), list):
            warnings = [item for item in existing["warnings"] if isinstance(item, dict)]
    except Exception:
        warnings = []

    with generation_progress.task_scope(task_id):
        if _should_run_lipsync(task_dir, params, use_lipsync):
            generation_progress.stage("lipsync")
            sm.state.update_task(task_id, progress=42)
            clips = director_lipsync.lipsync_clips(
                clips,
                audio_path=audio,
                task_dir=task_dir,
                script=script,
                protagonists=_protagonists(),
            )
            status = director_lipsync.load_lipsync_status(task_dir) or {}
            warnings.extend(status.get("warnings") or [])
        else:
            logger.info("lip-sync desactivado al retomar; se combinan los clips existentes")

        sm.state.update_task(task_id, progress=50)
        generation_progress.stage("combine")
        audio_duration = director_lipsync.media_duration(audio)
        if audio_duration <= 0:
            raise DirectorError(f"No pude leer la duración de {audio}")
        generated = generate_final_videos(
            task_id,
            params,
            clips,
            str(audio),
            str(subtitle) if subtitle.is_file() else "",
            audio_duration,
        )

    if isinstance(generated, tuple) and len(generated) >= 3:
        final_paths, combined_paths, gen_warnings = generated[:3]
    elif isinstance(generated, dict):
        final_paths = generated.get("videos") or []
        combined_paths = generated.get("combined_videos") or []
        gen_warnings = generated.get("warnings") or []
    else:
        raise DirectorError("No pude combinar el video final al retomar la tarea.")

    if not final_paths:
        raise DirectorError("No se generó el video final al retomar la tarea.")

    merged: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for item in list(gen_warnings or []) + list(warnings):
        if not isinstance(item, dict):
            continue
        key = (item.get("code"), item.get("clip"), item.get("message"))
        if key in seen:
            continue
        merged.append(item)
        seen.add(key)
    status = director_lipsync.load_lipsync_status(task_dir)
    result = {
        "task_id": task_id,
        "state": const.TASK_STATE_COMPLETE,
        "progress": 100,
        "videos": list(final_paths),
        "combined_videos": list(combined_paths),
        "audio_file": str(audio),
        "audio_duration": audio_duration,
        "subtitle_path": str(subtitle) if subtitle.is_file() else "",
        "materials": clips,
        "warnings": merged or None,
        "lipsync_status": status,
    }
    sm.state.update_task(task_id, state=const.TASK_STATE_COMPLETE, progress=100, **{
        key: value for key, value in result.items() if key != "task_id"
    })
    logger.info(f"tarea {task_id} retomada; videos={result.get('videos')}")
    return result
