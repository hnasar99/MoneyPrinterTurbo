"""Reproducción y descarga de videos del director en el navegador remoto."""

from __future__ import annotations

import mimetypes
import os
from pathlib import Path

import streamlit as st

from app.utils import utils


def tasks_root() -> Path:
    return Path(os.path.abspath(utils.task_dir()))


def is_safe_task_path(path: str | Path, *, must_exist: bool = True, is_file: bool | None = None) -> bool:
    """Only allow paths inside the tasks directory (no traversal)."""
    try:
        root = tasks_root()
        resolved = Path(os.path.abspath(str(path)))
    except (OSError, TypeError, ValueError):
        return False
    try:
        resolved.relative_to(root)
    except ValueError:
        return False
    if resolved == root:
        return is_file is not True
    if must_exist:
        if is_file is True and not resolved.is_file():
            return False
        if is_file is False and not resolved.is_dir():
            return False
        if is_file is None and not resolved.exists():
            return False
    return True


def resolve_task_video(path: str | Path) -> Path | None:
    if not is_safe_task_path(path, must_exist=True, is_file=True):
        return None
    return Path(os.path.abspath(str(path)))


def storage_display_path(path: str | Path) -> str:
    """Path shown to the user, matching the existing './storage/tasks/...' toast."""
    normalized = os.path.abspath(str(path))
    root = os.path.abspath(utils.task_dir())
    parent = os.path.dirname(root)
    try:
        rel = os.path.relpath(normalized, parent)
    except ValueError:
        return normalized
    return f"./storage/{rel}"


def toast_task_folder(path: str | Path, *, label: str = "Carpeta de la tarea") -> str:
    display = storage_display_path(path)
    st.toast(f"{label}: {display}", icon="📂")
    return display


def render_task_video(
    path: str | Path,
    *,
    key: str,
    download_name: str | None = None,
    close_key: str | None = None,
    close_session_key: str = "task_preview_video_file",
) -> None:
    """Inline player + download for a task video. Call only when the row is expanded."""
    video = resolve_task_video(path)
    if video is None:
        st.warning("No encuentro el video en el servidor.")
        return

    with st.container():
        st.markdown('<div class="director-fork-marker"></div>', unsafe_allow_html=True)
        st.caption("Nuevo (fork director)")
        top = st.columns([5, 1], vertical_alignment="center")
        task_name = video.parent.name
        top[0].caption(f"{video.name} · {task_name}")
        if close_key:
            closed = top[1].button(
                "✕",
                key=close_key,
                use_container_width=True,
                help="Cerrar",
            )
            if closed:
                st.session_state.pop(close_session_key, None)
                return
        st.video(str(video))
        name = download_name or video.name
        mime = mimetypes.guess_type(str(video))[0] or "video/mp4"
        with video.open("rb") as handle:
            st.download_button(
                "🎬 Descargar video",
                data=handle,
                file_name=name,
                mime=mime,
                key=f"director_download_{key}",
                help="Descarga el mp4 en este navegador.",
                on_click="ignore",
                use_container_width=True,
            )
