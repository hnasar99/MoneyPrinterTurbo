"""Pestaña 🎬 Proyectos y barra de proyecto en Generar video."""

from __future__ import annotations

from typing import Any, Callable

import streamlit as st

from app.services import comfyui_director, director_projects, director_scene_photos


def snapshot_from_ui(params: Any = None) -> dict[str, Any]:
    settings = comfyui_director.comfyui_settings()
    script = str(st.session_state.get("video_script") or "")
    subject = str(st.session_state.get("video_subject") or "")
    terms = str(st.session_state.get("video_terms") or "")
    snapshot = director_projects.snapshot_from_settings(
        params=params,
        settings=settings,
        script=script,
        keywords=terms,
    )
    if subject and not snapshot.get("params", {}).get("video_subject"):
        snapshot.setdefault("params", {})["video_subject"] = subject
    # Overlay live widget values when no VideoParams object was passed in.
    if params is None:
        live = _params_from_session()
        snapshot["params"] = {**live, **snapshot.get("params", {})}
        if script:
            snapshot["params"]["video_script"] = script
            snapshot["script"] = script
        if terms:
            snapshot["params"]["video_terms"] = terms
            snapshot["keywords"] = terms
        if subject:
            snapshot["params"]["video_subject"] = subject
    return snapshot


def _session_get(key: str, default: Any = None) -> Any:
    if key in st.session_state:
        return st.session_state[key]
    language = st.session_state.get("ui_language") or ""
    localized = f"{key}_{language}" if language else ""
    if localized and localized in st.session_state:
        return st.session_state[localized]
    return default


def _params_from_session() -> dict[str, Any]:
    source = str(_session_get("video_source_select") or "comfyui")
    voice_name = _session_get("speech_synthesis_select_azure-tts-v1") or _session_get(
        "voice_name"
    )
    tts = _session_get("tts_server_select")
    if tts:
        voice_name = _session_get(f"speech_synthesis_select_{tts}", voice_name)
    data = {
        "video_subject": st.session_state.get("video_subject") or "",
        "video_script": st.session_state.get("video_script") or "",
        "video_terms": st.session_state.get("video_terms") or "",
        "video_source": source,
        "video_aspect": _session_get(f"video_aspect_for_{source}") or "9:16",
        "video_concat_mode": _session_get("video_concat_mode_select") or "sequential",
        "video_transition_mode": _session_get("video_transition_mode_select"),
        "video_clip_duration": _session_get("video_clip_duration_select") or 5,
        "video_count": _session_get("video_count_select") or 1,
        "voice_name": voice_name or "",
        "voice_volume": _session_get("voice_volume_select") or 1.0,
        "voice_rate": _session_get("voice_rate_select") or 1.0,
        "bgm_type": _session_get("bgm_type_select") or "random",
        "bgm_file": st.session_state.get("custom_bgm_file_input") or "",
        "bgm_volume": _session_get("bgm_volume_select") or 0.2,
        "subtitle_enabled": bool(st.session_state.get("subtitle_enabled_checkbox", True)),
        "subtitle_position": _session_get("subtitle_position_select") or "bottom",
        "subtitle_display_mode": _session_get("subtitle_display_mode_select") or "sentence",
        "subtitle_animation": _session_get("subtitle_animation_select") or "none",
        "font_name": _session_get("font_name_select") or "",
        "font_size": st.session_state.get("font_size_slider") or 60,
        "text_fore_color": st.session_state.get("font_color_picker") or "#FFFFFF",
        "stroke_color": st.session_state.get("stroke_color_picker") or "#000000",
        "stroke_width": st.session_state.get("stroke_width_slider") or 1.5,
        "video_language": _session_get("script_language_select") or "",
    }
    return {key: value for key, value in data.items() if value is not None}


def _photos_dir() -> str:
    folder = director_scene_photos.photos_dir()
    return str(folder)


def open_project(slug: str, apply_params: Callable[[dict], None]) -> None:
    project = director_projects.load_project(slug)
    params = dict(project.get("params") or {})
    if project.get("script"):
        params["video_script"] = project["script"]
    if project.get("keywords"):
        params["video_terms"] = project["keywords"]
    apply_params(params)
    director_projects.apply_director_settings(project)
    slugs = [
        part.strip()
        for part in str(project.get("protagonists") or "").split(",")
        if part.strip()
    ]
    st.session_state["director_protagonists"] = slugs
    st.session_state["director_cast_mode"] = project.get("cast_mode") or "generic"
    try:
        from app.services.director_plan import parse_cast_mapping

        st.session_state["director_cast_mapping"] = parse_cast_mapping(project.get("cast_mapping"))
    except Exception:
        st.session_state["director_cast_mapping"] = {}
    st.session_state["director_lip_sync"] = bool(project.get("lip_sync", False))
    if project.get("bible_file"):
        st.session_state["director_bible_select"] = project["bible_file"]
    dest = director_projects.copy_photos_to_session(slug, director_scene_photos.photos_dir())
    try:
        from app.config import config

        config.update_config_nonblocking(config.comfyui, "scene_photos_dir", str(dest))
    except Exception:
        pass
    st.session_state["director_scene_photo_nonce_bg"] = int(
        st.session_state.get("director_scene_photo_nonce_bg") or 0
    ) + 1
    director_projects.set_current_slug(slug)
    st.session_state["director_project_slug"] = slug
    versions = project.get("versions") or []
    if versions:
        latest = versions[-1]
        task_id = str(latest.get("task_id") or "")
        if task_id:
            st.session_state["current_generation_task_id"] = task_id
            try:
                st.query_params["generation_task"] = task_id
            except Exception:
                pass
    st.session_state["director_project_flash"] = f"Proyecto «{project['name']}» abierto. Revisá 🎬 Generar video."
    st.rerun()


def save_current_project(params: Any = None, *, create_if_missing: bool = True) -> dict[str, Any] | None:
    slug = st.session_state.get("director_project_slug") or director_projects.current_slug()
    snapshot = snapshot_from_ui(params)
    photos = _photos_dir()
    if not slug:
        if not create_if_missing:
            return None
        name = (
            str(snapshot.get("params", {}).get("video_subject") or "").strip()
            or director_projects.default_name_from_script(snapshot.get("script") or "")
        )
        project = director_projects.create_project(name, snapshot, photos_dir=photos)
        slug = project["slug"]
        st.session_state["director_project_slug"] = slug
        director_projects.set_current_slug(slug)
        return project
    project = director_projects.save_project(slug, snapshot, photos_dir=photos)
    director_projects.set_current_slug(slug)
    st.session_state["director_project_slug"] = slug
    return project


def autosave_and_register(task_id: str, params: Any) -> dict[str, Any] | None:
    project = save_current_project(params, create_if_missing=True)
    if not project:
        return None
    director_projects.register_version(project["slug"], task_id)
    return director_projects.load_project(project["slug"])


def render_projects(*, apply_params: Callable[[dict], None]) -> None:
    st.markdown('<div class="director-fork-marker"></div>', unsafe_allow_html=True)
    st.caption("Nuevo (fork director)")
    st.markdown("**🎬 Proyectos**")
    flash = st.session_state.pop("director_project_flash", None)
    if flash:
        st.success(flash)

    name_col, button_col = st.columns([3, 1])
    with name_col:
        new_name = st.text_input(
            "Nombre del nuevo proyecto",
            key="director_new_project_name",
            placeholder="Ej. Fluuix Batman",
            label_visibility="collapsed",
        )
    with button_col:
        create = st.button("Nuevo proyecto", type="primary", use_container_width=True)
    if create:
        name = (new_name or "").strip() or director_projects.default_name_from_script(
            str(st.session_state.get("video_script") or ""), fallback="Proyecto nuevo"
        )
        project = director_projects.create_project(
            name,
            snapshot_from_ui(),
            photos_dir=_photos_dir(),
        )
        st.session_state["director_new_project_name"] = ""
        open_project(project["slug"], apply_params)

    projects = director_projects.list_projects()
    if not projects:
        st.info("Todavía no hay proyectos. Creá uno nuevo o generá un video: se guarda solo.")
        return

    current = st.session_state.get("director_project_slug") or director_projects.current_slug()
    confirm = st.session_state.get("director_project_confirm_delete") or ""
    for index in range(0, len(projects), 2):
        cols = st.columns(2)
        for column, project in zip(cols, projects[index : index + 2]):
            with column:
                _render_card(project, current=current, confirm=confirm, apply_params=apply_params)


def _render_card(
    project: dict[str, Any],
    *,
    current: str,
    confirm: str,
    apply_params: Callable[[dict], None],
) -> None:
    slug = project["slug"]
    with st.container():
        st.markdown('<div class="director-fork-marker"></div>', unsafe_allow_html=True)
        thumb = director_projects.thumbnail_path(slug)
        if thumb is not None:
            st.image(str(thumb), use_container_width=True)
        title = project.get("name") or slug
        if slug == current:
            st.markdown(f"**{title}** · abierto")
        else:
            st.markdown(f"**{title}**")
        versions = project.get("versions") or []
        when = director_projects.format_when(project.get("updated_at") or project.get("created_at") or "")
        count = len(versions)
        videos = "1 video" if count == 1 else f"{count} videos"
        st.caption(f"{when}  ·  {videos}" if when else videos)

        open_c, dup_c, del_c = st.columns(3)
        if open_c.button("Abrir", key=f"director_project_open_{slug}", use_container_width=True):
            open_project(slug, apply_params)
        if dup_c.button("Duplicar", key=f"director_project_dup_{slug}", use_container_width=True):
            cloned = director_projects.duplicate_project(slug)
            st.session_state["director_project_flash"] = f"Copia creada: {cloned['name']}"
            st.rerun()
        if confirm == slug:
            if del_c.button("Confirmá", key=f"director_project_del_ok_{slug}", use_container_width=True):
                director_projects.delete_project(slug)
                if st.session_state.get("director_project_slug") == slug:
                    st.session_state["director_project_slug"] = ""
                st.session_state["director_project_confirm_delete"] = ""
                st.session_state["director_project_flash"] = f"Proyecto «{title}» borrado."
                st.rerun()
            if st.button("Cancelar", key=f"director_project_del_no_{slug}"):
                st.session_state["director_project_confirm_delete"] = ""
                st.rerun()
        else:
            if del_c.button("Borrar", key=f"director_project_del_{slug}", use_container_width=True):
                st.session_state["director_project_confirm_delete"] = slug
                st.rerun()

        if versions:
            st.caption("Versiones")
            for version in reversed(versions):
                _render_version_row(project, version)


def _version_video_path(version: dict[str, Any]):
    task_id = str(version.get("task_id") or "")
    folder = director_projects.existing_task_dir(task_id)
    if folder is None:
        return None
    name = str(version.get("final_mp4") or "").strip()
    if name:
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return director_projects.find_final_video(folder)


def _render_version_row(project: dict[str, Any], version: dict[str, Any]) -> None:
    ident = version.get("id") or "?"
    status = version.get("status") or ""
    duration = director_projects.format_duration(version.get("duration") or 0)
    lipsync = version.get("lipsync_summary") or ""
    bits = [ident, status]
    if duration:
        bits.append(duration)
    if lipsync:
        bits.append(lipsync)
    st.caption(" · ".join(str(bit) for bit in bits if bit))
    task_id = str(version.get("task_id") or "")
    video_path = _version_video_path(version) if status == director_projects.STATUS_DONE else None
    preview_id = f"{project['slug']}:{ident}"
    if video_path is not None:
        if st.button(
            "🎬 Ver / descargar",
            key=f"director_project_watch_{project['slug']}_{ident}",
        ):
            current = st.session_state.get("director_preview_version")
            st.session_state["director_preview_version"] = (
                "" if current == preview_id else preview_id
            )
        if st.session_state.get("director_preview_version") == preview_id:
            from webui import director_media

            director_media.render_task_video(
                video_path,
                key=f"project_{project['slug']}_{ident}",
                download_name=f"{project.get('name') or project['slug']}-{ident}.mp4",
            )
    if task_id and status in {director_projects.STATUS_PARTIAL, director_projects.STATUS_FAILED} and (
        version.get("can_resume") or director_projects.infer_status(task_id).get("can_resume")
    ):
        if st.button(
            "🎬 Retomar",
            key=f"director_project_resume_{project['slug']}_{ident}",
        ):
            st.session_state["director_project_slug"] = project["slug"]
            director_projects.set_current_slug(project["slug"])
            st.session_state["director_resume_task_id"] = task_id
            st.rerun()


def render_project_bar() -> None:
    slug = st.session_state.get("director_project_slug") or director_projects.current_slug()
    if slug and not st.session_state.get("director_project_slug"):
        st.session_state["director_project_slug"] = slug
    name = ""
    if slug:
        try:
            name = director_projects.load_project(slug).get("name") or slug
        except Exception:
            name = slug
    with st.container():
        st.markdown('<div class="director-fork-marker"></div>', unsafe_allow_html=True)
        st.caption("Nuevo (fork director)")
        left, right = st.columns([4, 1])
        with left:
            if name:
                st.markdown(f"**🎬 Proyecto:** {name}")
            else:
                st.markdown("**🎬 Proyecto:** ninguno (se crea al guardar o al generar)")
        with right:
            if st.button("Guardar", key="director_project_save", use_container_width=True):
                project = save_current_project(create_if_missing=True)
                if project:
                    st.toast(f"🎬 Proyecto «{project['name']}» guardado")
