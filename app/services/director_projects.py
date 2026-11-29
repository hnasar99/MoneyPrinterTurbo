"""Proyectos del director: carpetas en storage/projects, sin base de datos."""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

import toml
from loguru import logger

from app.utils import utils

try:
    from zoneinfo import ZoneInfo

    LOCAL_TZ = ZoneInfo("America/Buenos_Aires")
except Exception:  # noqa: BLE001
    LOCAL_TZ = None

CURRENT_NAME = ".current"
PROJECT_TOML = "project.toml"
PHOTOS_DIR = "photos"
THUMBNAIL_NAME = "thumbnail.jpg"
FINAL_VIDEO = re.compile(r"^final-(?P<index>\d+)\.(?P<ext>mp4|mov|mkv|webm)$", re.I)
STATUS_DONE = "terminado"
STATUS_FAILED = "fallido"
STATUS_PARTIAL = "a medias"
PARAM_KEYS = (
    "video_subject",
    "video_script",
    "video_terms",
    "video_aspect",
    "video_source",
    "video_concat_mode",
    "video_transition_mode",
    "video_fit_mode",
    "video_clip_duration",
    "video_clip_speed",
    "video_count",
    "video_language",
    "voice_name",
    "voice_volume",
    "voice_rate",
    "bgm_type",
    "bgm_file",
    "bgm_volume",
    "subtitle_enabled",
    "subtitle_position",
    "subtitle_display_mode",
    "subtitle_animation",
    "custom_position",
    "font_name",
    "font_size",
    "text_fore_color",
    "text_background_color",
    "rounded_subtitle_background",
    "stroke_color",
    "stroke_width",
    "video_script_prompt",
    "custom_system_prompt",
    "paragraph_number",
)


def now_iso() -> str:
    if LOCAL_TZ is not None:
        return datetime.now(LOCAL_TZ).replace(microsecond=0).isoformat()
    return datetime.now().replace(microsecond=0).isoformat()


def projects_root() -> Path:
    path = Path(utils.storage_dir("projects", create=True))
    path.mkdir(parents=True, exist_ok=True)
    return path


def project_dir(slug: str) -> Path:
    return projects_root() / str(slug)


def slugify(name: str) -> str:
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text or "proyecto"


def unique_slug(name: str, reserved: str | None = None) -> str:
    base = slugify(name)
    slug = base
    index = 2
    while (project_dir(slug).exists() and slug != reserved) or slug in {CURRENT_NAME, ""}:
        slug = f"{base}-{index}"
        index += 1
    return slug


def current_slug() -> str:
    path = projects_root() / CURRENT_NAME
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8").strip()


def set_current_slug(slug: str | None) -> None:
    path = projects_root() / CURRENT_NAME
    if not slug:
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass
        return
    path.write_text(str(slug).strip() + "\n", encoding="utf-8")


def empty_project(name: str, slug: str | None = None) -> dict[str, Any]:
    stamp = now_iso()
    return {
        "name": str(name or "Proyecto").strip() or "Proyecto",
        "slug": slug or slugify(name),
        "created_at": stamp,
        "updated_at": stamp,
        "script": "",
        "keywords": "",
        "bible_file": "",
        "bible_inline": "",
        "cast_mode": "generic",
        "protagonists": "",
        "cast_mapping": {},
        "lip_sync": False,
        "scene_durations": "",
        "params": {},
        "versions": [],
    }


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _clean(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if hasattr(value, "value"):
        return value.value
    return value


def params_from_object(params: Any) -> dict[str, Any]:
    if params is None:
        return {}
    if isinstance(params, dict):
        raw = params
    elif hasattr(params, "model_dump"):
        raw = params.model_dump()
    elif hasattr(params, "dict"):
        raw = params.dict()
    else:
        raw = {}
    data: dict[str, Any] = {}
    for key in PARAM_KEYS:
        if key in raw and raw[key] is not None:
            data[key] = _clean(raw[key])
    terms = data.get("video_terms")
    if isinstance(terms, (list, tuple)):
        data["video_terms"] = ", ".join(str(item).strip() for item in terms if str(item).strip())
    return data



def _clean_mapping(value: Any) -> dict[str, str]:
    try:
        from app.services.director_plan import parse_cast_mapping

        return parse_cast_mapping(value)
    except Exception:
        if isinstance(value, dict):
            return {str(k): str(v or "") for k, v in value.items() if str(k).strip()}
        return {}


def snapshot_from_settings(
    *,
    params: Any = None,
    settings: dict[str, Any] | None = None,
    script: str | None = None,
    keywords: str | None = None,
) -> dict[str, Any]:
    settings = dict(settings or {})
    param_data = params_from_object(params)
    text = script if script is not None else str(param_data.get("video_script") or "")
    terms = keywords if keywords is not None else str(param_data.get("video_terms") or "")
    bible_file = str(settings.get("bible") or "")
    bible_inline = ""
    if bible_file:
        try:
            from app.services.comfyui_director import resolve_bible_path

            path = resolve_bible_path(bible_file)
            if path.is_file():
                bible_inline = path.read_text(encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"could not snapshot bible: {exc}")
    return {
        "script": text,
        "keywords": terms,
        "bible_file": bible_file,
        "bible_inline": bible_inline,
        "cast_mode": str(settings.get("cast_mode") or "generic"),
        "protagonists": str(settings.get("protagonists") or ""),
        "cast_mapping": _clean_mapping(settings.get("cast_mapping")),
        "lip_sync": bool(settings.get("lip_sync", False)),
        "scene_durations": str(settings.get("scene_durations") or ""),
        "params": param_data,
    }


def _normalize(data: dict[str, Any], *, slug: str, folder: Path | None = None) -> dict[str, Any]:
    project = empty_project(str(data.get("name") or slug), slug)
    project.update({key: data[key] for key in project if key in data})
    project["slug"] = slug
    project["name"] = str(data.get("name") or slug)
    project["script"] = str(data.get("script") or "")
    project["keywords"] = str(data.get("keywords") or "")
    project["bible_file"] = str(data.get("bible_file") or "")
    project["bible_inline"] = str(data.get("bible_inline") or "")
    project["cast_mode"] = str(data.get("cast_mode") or "generic")
    project["protagonists"] = str(data.get("protagonists") or "")
    project["cast_mapping"] = _clean_mapping(data.get("cast_mapping"))
    project["lip_sync"] = bool(data.get("lip_sync", False))
    project["scene_durations"] = str(data.get("scene_durations") or "")
    params = data.get("params") or {}
    project["params"] = params_from_object(params) if not isinstance(params, dict) else params_from_object(params)
    if project["script"] and not project["params"].get("video_script"):
        project["params"]["video_script"] = project["script"]
    if project["keywords"] and not project["params"].get("video_terms"):
        project["params"]["video_terms"] = project["keywords"]
    versions = data.get("versions") or []
    project["versions"] = [dict(item) for item in versions if isinstance(item, dict)]
    project["_folder"] = str(folder) if folder is not None else str(project_dir(slug))
    return project


def load_project(slug: str) -> dict[str, Any]:
    folder = project_dir(slug)
    path = folder / PROJECT_TOML
    if not path.is_file():
        raise FileNotFoundError(f"No encuentro el proyecto {slug}")
    raw = toml.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"project.toml inválido en {slug}")
    project = _normalize(raw, slug=slug, folder=folder)
    project["versions"] = [refresh_version(item) for item in project["versions"]]
    return project


def write_project(project: dict[str, Any]) -> Path:
    slug = str(project.get("slug") or "")
    if not slug:
        raise ValueError("El proyecto no tiene slug.")
    folder = project_dir(slug)
    folder.mkdir(parents=True, exist_ok=True)
    payload = {key: project.get(key) for key in (
        "name",
        "slug",
        "created_at",
        "updated_at",
        "script",
        "keywords",
        "bible_file",
        "bible_inline",
        "cast_mode",
        "protagonists",
        "cast_mapping",
        "lip_sync",
        "scene_durations",
        "params",
        "versions",
    )}
    payload["updated_at"] = project.get("updated_at") or now_iso()
    text = toml.dumps(_clean(payload))
    path = folder / PROJECT_TOML
    path.write_text(text, encoding="utf-8")
    return path


def save_project(
    slug: str,
    snapshot: dict[str, Any] | None = None,
    *,
    photos_dir: str | Path | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    folder = project_dir(slug)
    if (folder / PROJECT_TOML).is_file():
        project = load_project(slug)
    else:
        project = empty_project(name or slug, slug)
    if name:
        project["name"] = name
    if snapshot:
        for key in (
            "script",
            "keywords",
            "bible_file",
            "bible_inline",
            "cast_mode",
            "protagonists",
            "cast_mapping",
            "lip_sync",
            "scene_durations",
            "params",
        ):
            if key in snapshot:
                project[key] = snapshot[key]
    if project.get("script") and project.get("params") is not None:
        project.setdefault("params", {})["video_script"] = project["script"]
    if project.get("keywords"):
        project.setdefault("params", {})["video_terms"] = project["keywords"]
    if photos_dir:
        copy_photos_into_project(photos_dir, folder / PHOTOS_DIR)
    project["updated_at"] = now_iso()
    write_project(project)
    maybe_update_thumbnail(project)
    return load_project(slug)


def create_project(
    name: str,
    snapshot: dict[str, Any] | None = None,
    *,
    photos_dir: str | Path | None = None,
) -> dict[str, Any]:
    slug = unique_slug(name)
    project = empty_project(name, slug)
    write_project(project)
    return save_project(slug, snapshot, photos_dir=photos_dir, name=name)


def list_projects() -> list[dict[str, Any]]:
    ensure_seed_projects()
    items: list[dict[str, Any]] = []
    root = projects_root()
    if not root.is_dir():
        return items
    for folder in root.iterdir():
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        if not (folder / PROJECT_TOML).is_file():
            continue
        try:
            project = load_project(folder.name)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"skipping broken project {folder.name}: {exc}")
            continue
        items.append(project)
    items.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
    return items


def duplicate_project(slug: str) -> dict[str, Any]:
    source = load_project(slug)
    name = f"{source['name']} (copia)"
    new_slug = unique_slug(name)
    dest = project_dir(new_slug)
    src_folder = Path(source["_folder"])
    if src_folder.is_dir():
        shutil.copytree(src_folder, dest, dirs_exist_ok=True)
    project = load_project(new_slug) if (dest / PROJECT_TOML).is_file() else empty_project(name, new_slug)
    project["name"] = name
    project["slug"] = new_slug
    project["created_at"] = now_iso()
    project["updated_at"] = project["created_at"]
    write_project(project)
    return load_project(new_slug)


def delete_project(slug: str) -> None:
    folder = project_dir(slug)
    if folder.is_dir():
        shutil.rmtree(folder)
    if current_slug() == slug:
        set_current_slug(None)


def photos_folder(slug: str) -> Path:
    path = project_dir(slug) / PHOTOS_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def copy_photos_into_project(source: str | Path, dest: str | Path) -> Path:
    src = Path(source)
    target = Path(dest)
    target.mkdir(parents=True, exist_ok=True)
    if not src.is_dir():
        return target
    for item in src.iterdir():
        if not item.is_file():
            continue
        if item.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".json"}:
            continue
        shutil.copy2(item, target / item.name)
    return target


def copy_photos_to_session(slug: str, dest: str | Path) -> Path:
    from app.services import director_scene_photos

    target = Path(dest)
    target.mkdir(parents=True, exist_ok=True)
    # Replace previous session photos so an opened project does not keep leftovers.
    for item in list(target.iterdir()):
        if item.is_file():
            try:
                item.unlink()
            except OSError:
                pass
    source = project_dir(slug) / PHOTOS_DIR
    if source.is_dir():
        copy_photos_into_project(source, target)
    else:
        director_scene_photos.save_manifest(target, director_scene_photos.empty_manifest())
    return target


def existing_task_dir(task_id: str) -> Path | None:
    if not task_id:
        return None
    path = Path(utils.storage_dir()) / "tasks" / str(task_id)
    return path if path.is_dir() else None


def find_final_video(task_dir: str | Path) -> Path | None:
    folder = Path(task_dir)
    if not folder.is_dir():
        return None
    found: list[tuple[int, Path]] = []
    for item in folder.iterdir():
        match = FINAL_VIDEO.fullmatch(item.name)
        if match and item.is_file():
            found.append((int(match.group("index")), item))
    if not found:
        return None
    found.sort()
    return found[0][1]


def video_duration(path: str | Path) -> float:
    try:
        from app.services.director_lipsync import playable_duration

        return float(playable_duration(path) or 0.0)
    except Exception:  # noqa: BLE001
        return 0.0


def lipsync_summary(task_id: str) -> str:
    folder = existing_task_dir(task_id)
    if folder is None:
        return ""
    path = folder / "lipsync_status.json"
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    clips = data.get("clips") or []
    counts: dict[str, int] = {}
    for item in clips:
        status = str(item.get("status") or "").strip() or "desconocido"
        counts[status] = counts.get(status, 0) + 1
    if not counts:
        return ""
    labels = {"applied": "aplicado", "skipped": "omitido", "fallback": "fallback"}
    parts = []
    for key, count in counts.items():
        noun = labels.get(key, key)
        parts.append(f"{count} {noun}")
    return ", ".join(parts)


def infer_status(task_id: str) -> dict[str, Any]:
    folder = existing_task_dir(task_id)
    result = {
        "status": STATUS_FAILED,
        "final_mp4": "",
        "duration": 0.0,
        "lipsync_summary": lipsync_summary(task_id),
        "can_resume": False,
    }
    if folder is None:
        return result
    final = find_final_video(folder)
    if final is not None:
        result["status"] = STATUS_DONE
        result["final_mp4"] = final.name
        result["duration"] = round(video_duration(final), 2)
        return result
    try:
        from app.services.director_resume import can_resume_from_materials

        resumable = can_resume_from_materials(folder, task_id=task_id)
    except Exception:  # noqa: BLE001
        resumable = False
    result["can_resume"] = bool(resumable)
    if resumable:
        result["status"] = STATUS_PARTIAL
    return result


def refresh_version(version: dict[str, Any]) -> dict[str, Any]:
    item = dict(version)
    task_id = str(item.get("task_id") or "")
    if not task_id:
        return item
    inferred = infer_status(task_id)
    item["status"] = inferred["status"]
    if inferred["final_mp4"]:
        item["final_mp4"] = inferred["final_mp4"]
    if inferred["duration"]:
        item["duration"] = inferred["duration"]
    if inferred["lipsync_summary"]:
        item["lipsync_summary"] = inferred["lipsync_summary"]
    item["can_resume"] = inferred["can_resume"] or inferred["status"] in {STATUS_PARTIAL, STATUS_FAILED} and inferred["can_resume"]
    if inferred["status"] == STATUS_PARTIAL:
        item["can_resume"] = True
    elif inferred["status"] == STATUS_DONE:
        item["can_resume"] = False
    else:
        item["can_resume"] = bool(inferred["can_resume"])
    return item


def next_version_id(versions: list[dict[str, Any]]) -> str:
    highest = 0
    for item in versions:
        match = re.fullmatch(r"v(\d+)", str(item.get("id") or ""), flags=re.I)
        if match:
            highest = max(highest, int(match.group(1)))
    return f"v{highest + 1}"


def register_version(slug: str, task_id: str) -> dict[str, Any]:
    project = load_project(slug)
    task_id = str(task_id)
    for index, existing in enumerate(project["versions"]):
        if str(existing.get("task_id") or "") == task_id:
            project["versions"][index] = refresh_version(existing)
            project["updated_at"] = now_iso()
            write_project(project)
            maybe_update_thumbnail(project)
            return project["versions"][index]
    inferred = infer_status(task_id)
    version = {
        "id": next_version_id(project["versions"]),
        "task_id": task_id,
        "status": inferred["status"],
        "created_at": now_iso(),
        "final_mp4": inferred["final_mp4"],
        "duration": inferred["duration"],
        "lipsync_summary": inferred["lipsync_summary"],
        "can_resume": inferred["can_resume"],
    }
    # A just-submitted task has no final yet: treat as in progress.
    if inferred["status"] == STATUS_FAILED and not inferred["can_resume"]:
        folder = existing_task_dir(task_id)
        if folder is not None and not any(folder.glob("*.mp4")):
            version["status"] = STATUS_PARTIAL
    project["versions"].append(version)
    project["updated_at"] = version["created_at"]
    write_project(project)
    maybe_update_thumbnail(project)
    return version


def find_project_for_task(task_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    if not task_id:
        return None
    root = projects_root()
    if not root.is_dir():
        return None
    for folder in root.iterdir():
        if not folder.is_dir() or not (folder / PROJECT_TOML).is_file():
            continue
        try:
            project = load_project(folder.name)
        except Exception:
            continue
        for version in project.get("versions") or []:
            if str(version.get("task_id") or "") == str(task_id):
                return project, version
    return None


def version_label(task_id: str) -> str:
    found = find_project_for_task(task_id)
    if not found:
        return ""
    project, version = found
    ident = version.get("id") or ""
    name = project.get("name") or project.get("slug")
    if ident:
        return f"🎬 Proyecto {name} · {ident}"
    return f"🎬 Proyecto {name}"


def maybe_update_thumbnail(project: dict[str, Any]) -> Path | None:
    folder = Path(project.get("_folder") or project_dir(project["slug"]))
    dest = folder / THUMBNAIL_NAME
    # Prefer the newest finished version.
    for version in reversed(list(project.get("versions") or [])):
        task_id = str(version.get("task_id") or "")
        task = existing_task_dir(task_id)
        if task is None:
            continue
        final = find_final_video(task)
        if final is None:
            continue
        if extract_thumbnail(final, dest):
            return dest
    return dest if dest.is_file() else None


def extract_thumbnail(video: str | Path, dest: str | Path) -> bool:
    import subprocess

    destination = Path(dest)
    destination.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "ffmpeg",
        "-y",
        "-ss",
        "1",
        "-i",
        str(video),
        "-frames:v",
        "1",
        "-q:v",
        "3",
        str(destination),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and destination.is_file() and destination.stat().st_size > 0


def thumbnail_path(slug: str) -> Path | None:
    path = project_dir(slug) / THUMBNAIL_NAME
    return path if path.is_file() else None


def default_name_from_script(script: str, fallback: str = "Proyecto") -> str:
    from app.services.director_scene_photos import first_display_line

    line = first_display_line(script, limit=48)
    return line or fallback


def format_when(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return text
    if parsed.tzinfo is None and LOCAL_TZ is not None:
        parsed = parsed.replace(tzinfo=LOCAL_TZ)
    elif parsed.tzinfo is not None and LOCAL_TZ is not None:
        parsed = parsed.astimezone(LOCAL_TZ)
    months = (
        "ene", "feb", "mar", "abr", "may", "jun",
        "jul", "ago", "sep", "oct", "nov", "dic",
    )
    month = months[parsed.month - 1]
    return f"{parsed.day} {month} {parsed.year}, {parsed.strftime('%H:%M')}"


def format_duration(seconds: float) -> str:
    try:
        value = float(seconds or 0)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    total = int(round(value))
    minutes, secs = divmod(total, 60)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def apply_director_settings(project: dict[str, Any]) -> None:
    from app.config import config

    def persist(key: str, value: Any) -> None:
        try:
            config.update_config_nonblocking(config.comfyui, key, value)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"could not persist {key}: {exc}")

    bible = str(project.get("bible_file") or "").strip()
    if not bible and project.get("bible_inline"):
        bible_path = project_dir(project["slug"]) / "bible.toml"
        bible_path.write_text(str(project["bible_inline"]), encoding="utf-8")
        try:
            bible = str(bible_path.relative_to(Path(utils.root_dir())))
        except ValueError:
            bible = str(bible_path)
    if bible:
        persist("bible", bible)
    persist("cast_mode", project.get("cast_mode") or "generic")
    persist("protagonists", project.get("protagonists") or "")
    try:
        from app.services.director_plan import dump_cast_mapping, parse_cast_mapping

        persist("cast_mapping", dump_cast_mapping(parse_cast_mapping(project.get("cast_mapping"))))
    except Exception:
        persist("cast_mapping", project.get("cast_mapping") or "")
    persist("lip_sync", bool(project.get("lip_sync", False)))
    persist("scene_durations", project.get("scene_durations") or "")


BATMAN_TASK_ID = "0d4adc30-f965-425c-8cc1-d1d288a3d1f8"
BATMAN_NAME = "Fluuix Batman"
BATMAN_SLUG = "fluuix-batman"


def ensure_seed_projects() -> None:
    try:
        import_fluuix_batman()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"could not import Fluuix Batman project: {exc}")


def import_fluuix_batman(
    *,
    task_id: str = BATMAN_TASK_ID,
    name: str = BATMAN_NAME,
    script_path: str | Path | None = None,
    keywords_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Idempotent: crea o actualiza el proyecto semilla si la tarea existe."""
    folder = existing_task_dir(task_id)
    if folder is None:
        return None
    root = Path(utils.storage_dir())
    script_file = Path(script_path) if script_path else root / "guiones" / "fluuix_batman.txt"
    keywords_file = (
        Path(keywords_path) if keywords_path else root / "guiones" / "fluuix_batman_keywords.txt"
    )
    script = script_file.read_text(encoding="utf-8") if script_file.is_file() else ""
    keywords = keywords_file.read_text(encoding="utf-8").strip() if keywords_file.is_file() else ""
    params: dict[str, Any] = {}
    script_json = folder / "script.json"
    if script_json.is_file():
        try:
            payload = json.loads(script_json.read_text(encoding="utf-8"))
            params = params_from_object(payload.get("params") or {})
        except (OSError, json.JSONDecodeError):
            params = {}
    if script:
        params["video_script"] = script
    if keywords:
        params["video_terms"] = keywords
    params.setdefault("video_subject", name)
    params.setdefault("video_source", "comfyui")
    snapshot = {
        "script": script or str(params.get("video_script") or ""),
        "keywords": keywords or str(params.get("video_terms") or ""),
        "bible_file": "bibles/example.toml",
        "bible_inline": "",
        "cast_mode": "generic",
        "protagonists": "alex-smoke",
        "lip_sync": True,
        "scene_durations": "",
        "params": params,
    }
    bible = Path(utils.root_dir()) / "bibles" / "example.toml"
    if bible.is_file():
        snapshot["bible_inline"] = bible.read_text(encoding="utf-8")
    slug = BATMAN_SLUG
    dest = project_dir(slug)
    if (dest / PROJECT_TOML).is_file():
        project = save_project(slug, snapshot, name=name)
    else:
        project = empty_project(name, slug)
        # Use the task's final timestamp when possible.
        created = now_iso()
        final = find_final_video(folder)
        if final is not None:
            try:
                stamp = datetime.fromtimestamp(final.stat().st_mtime, tz=LOCAL_TZ)
                created = stamp.replace(microsecond=0).isoformat()
            except Exception:
                pass
        project["created_at"] = created
        project["updated_at"] = created
        write_project(project)
        project = save_project(slug, snapshot, name=name)
    if not any(str(item.get("task_id")) == task_id for item in project.get("versions") or []):
        register_version(slug, task_id)
        project = load_project(slug)
    else:
        write_project(project)  # statuses already refreshed by load
        maybe_update_thumbnail(project)
        project = load_project(slug)
    return project
