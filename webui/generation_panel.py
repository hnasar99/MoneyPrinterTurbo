"""Live generation progress for 🎬 Generar video (top-of-tab panel)."""

from __future__ import annotations

import os
from typing import Any, Mapping

import streamlit as st

from app.models import const
from app.utils import utils

STAGE_ORDER = [
    "queued",
    "preparing",
    "script",
    "terms",
    "audio",
    "subtitle",
    "materials",
    "lipsync",
    "combine",
]

STAGE_LABELS = {
    "queued": "En cola",
    "preparing": "Preparando",
    "script": "Guion",
    "terms": "Palabras clave",
    "audio": "Audio",
    "subtitle": "Subtítulos",
    "materials": "MiniMax",
    "lipsync": "🎬 Lip-sync",
    "combine": "🎬 Combinando el video",
    "rendering": "🎬 Combinando el video",
    "submitting": "Enviando el trabajo",
    "checking": "Consultando el trabajo",
    "remote_queued": "En cola remota",
    "generating": "Generando",
    "generated": "Generación remota lista",
    "downloading": "Descargando",
    "verifying": "Verificando",
}

LIPSYNC_STATUS_LABELS = {
    "applied": "aplicado",
    "skipped": "omitido",
    "fallback": "fallback",
}

_PHASE_ALIASES = {"rendering": "combine"}


def normalize_phase(phase: str) -> str:
    return _PHASE_ALIASES.get(str(phase or ""), str(phase or ""))


def stage_label(phase: str) -> str:
    key = normalize_phase(phase) or phase
    return STAGE_LABELS.get(key) or STAGE_LABELS.get(phase) or "Generando video"


def format_clock(seconds: float | int | None) -> str:
    total = max(0, int(seconds or 0))
    return f"{total // 60:02d}:{total % 60:02d}"


def load_lipsync_status(task_id: str, task: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    status = (task or {}).get("lipsync_status") if task else None
    if isinstance(status, dict) and status.get("clips"):
        return status
    try:
        from app.services.director_lipsync import load_lipsync_status as load_file

        return load_file(utils.task_dir(task_id))
    except Exception:
        return None


def can_resume_task(task_id: str) -> bool:
    try:
        from app.services.director_resume import can_resume_from_materials

        return can_resume_from_materials(utils.task_dir(task_id), task_id=task_id)
    except Exception:
        return False


def format_warning(warning: Any) -> str | None:
    if not isinstance(warning, Mapping):
        text = str(warning or "").strip()
        return text or None
    message = (
        warning.get("message")
        or warning.get("reason_es")
        or warning.get("error")
        or ""
    )
    message = str(message).strip()
    code = str(warning.get("code") or "")
    clip = warning.get("clip")
    if code in {"lipsync_fallback", "lipsync_skipped"} and message:
        prefix = f"Clip {clip}: " if clip else ""
        return prefix + message
    if code == "batch_materials_reused":
        return (
            f"En el video {warning.get('video_index', '')} se reutilizaron "
            f"{warning.get('count', 0)} materiales."
        )
    if code == "sonilo_bgm_failed":
        return f"Falló la música de Sonilo en el video {warning.get('video_index', '')}."
    if code == "elevenlabs_bgm_failed":
        return f"Falló la música de ElevenLabs en el video {warning.get('video_index', '')}."
    return message or (str(warning) if warning else None)


def render_stage_list(activity: Mapping[str, Any]) -> None:
    phase = normalize_phase(activity.get("phase") or "")
    if not phase:
        return
    known = [key for key in STAGE_ORDER if key in STAGE_LABELS]
    if phase not in known:
        st.markdown(f"**🎬 Etapa:** {stage_label(phase)}")
        return
    current_index = known.index(phase)
    lines: list[str] = []
    for index, key in enumerate(known):
        label = STAGE_LABELS[key]
        if key == "materials" and phase == "materials":
            scene = activity.get("scene_index")
            scene_total = activity.get("scene_total")
            clip = activity.get("clip_index")
            clip_total = activity.get("clip_total")
            if scene and scene_total:
                label = f"MiniMax  escena {int(scene)}/{int(scene_total)}"
                if clip and clip_total:
                    label += f"  clip {int(clip)}/{int(clip_total)}"
        if key == "lipsync" and phase == "lipsync":
            clip = activity.get("clip_index")
            clip_total = activity.get("clip_total")
            if clip_total:
                label = f"🎬 Lip-sync  clip {int(clip or 0)}/{int(clip_total)}"
        if index < current_index:
            mark = "✓"
        elif index == current_index:
            mark = "→"
        else:
            mark = "○"
        weight = "**" if index == current_index else ""
        lines.append(f"{mark} {weight}{label}{weight}")
    st.markdown("\n".join(f"- {line}" for line in lines))


def render_lipsync_rows(status: Mapping[str, Any] | None) -> None:
    clips = (status or {}).get("clips") if isinstance(status, Mapping) else None
    if not clips:
        return
    st.markdown("**🎬 Lip-sync por clip**")
    for item in clips:
        if not isinstance(item, Mapping):
            continue
        index = item.get("index") or "?"
        total = item.get("of") or ""
        of = f"/{total}" if total else ""
        state = str(item.get("status") or "skipped")
        label = LIPSYNC_STATUS_LABELS.get(state, state)
        reason = str(item.get("reason_es") or "").strip()
        line = f"- Clip {index}{of}: **{label}**"
        if reason:
            line += f" — {reason}"
        st.markdown(line)


def render_task_warnings(task: Mapping[str, Any] | None, status: Mapping[str, Any] | None = None) -> None:
    seen: set[str] = set()
    items: list[Any] = []
    if task:
        items.extend(task.get("warnings") or [])
        items.extend(task.get("lipsync_warnings") or [])
    if status:
        items.extend(status.get("warnings") or [])
    for warning in items:
        text = format_warning(warning)
        if not text or text in seen:
            continue
        seen.add(text)
        st.warning(text)


def render_technical_logs(task_id: str) -> None:
    from app.services import webui_task
    from app.config import config

    if config.ui.get("hide_log", False):
        return
    records = webui_task.get_task_logs(task_id)
    if not records:
        return
    with st.expander("🎬 Detalle técnico", expanded=False):
        st.code("\n".join(records))
