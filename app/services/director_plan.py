"""Structured per-scene plan: LLM understanding with regex fallback."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

PLAN_VERSION = 1
PLAN_FILENAME = "director_plan.json"
GENERATE_FROM_SCRIPT = ""  # empty slug: describe the character from the script

NARRATOR_ES = "es-AR-ElenaNeural-Female"
DEFAULT_ES = "es-AR-TomasNeural-Male"
NARRATOR_EN = "en-US-JennyNeural-Female"
DEFAULT_EN = "en-US-GuyNeural-Male"
CLONED_VOICE = "chatterbox:cloned-Male"

_Complete = Callable[..., tuple[str, str, str]]

_LABEL_LEAK = re.compile(
    r"^\s*(?:voz(?:\s+en\s+off)?|voice[\s-]*over|narrador[ae]?|visual|texto(?:\s+en\s+pantalla)?|"
    r"texto\s+final|escena|scene|cortes?\s+r[aá]pidos?)\s*:?\s*$",
    re.IGNORECASE,
)


def script_hash(script: str) -> str:
    normalized = "\n".join(line.rstrip() for line in str(script or "").replace("\r\n", "\n").split("\n")).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _slug(name: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower())
    return text.strip("-")


def is_narrator(name: str) -> bool:
    try:
        from app.services import director_script

        if director_script.is_narrator_name(name):
            return True
    except Exception:
        pass
    try:
        from app.services.director_lipsync import is_voice_over_name

        if is_voice_over_name(name):
            return True
    except Exception:
        pass
    key = _slug(name).replace("-", " ")
    return key in {"", "narrator", "voz", "vo"} or key.startswith("voz ")


def empty_plan(script: str = "", source: str = "regex") -> dict[str, Any]:
    return {
        "version": PLAN_VERSION,
        "script_hash": script_hash(script),
        "source": source,
        "language": None,
        "characters": [],
        "scenes": [],
    }


def session_plan_dir() -> Path:
    from app.utils import utils

    path = Path(utils.storage_dir("sessions", create=True)) / "current" / "plans"
    path.mkdir(parents=True, exist_ok=True)
    return path


def plan_path(folder: str | Path, digest: str | None = None) -> Path:
    root = Path(folder)
    if digest:
        return root / f"director_plan_{digest}.json"
    return root / PLAN_FILENAME


def load_cached_plan(folder: str | Path | None, script: str) -> dict[str, Any] | None:
    if not folder:
        return None
    root = Path(folder)
    digest = script_hash(script)
    for path in (plan_path(root, digest), plan_path(root)):
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("script_hash") == digest and data.get("scenes"):
            return data
    return None


def save_plan(folder: str | Path, plan: dict[str, Any]) -> Path:
    root = Path(folder)
    root.mkdir(parents=True, exist_ok=True)
    digest = str(plan.get("script_hash") or "")
    payload = json.dumps(plan, ensure_ascii=False, indent=2)
    path = plan_path(root)
    path.write_text(payload, encoding="utf-8")
    if digest:
        plan_path(root, digest).write_text(payload, encoding="utf-8")
    return path


def _speech_item(speaker: str, text: str, on_camera: bool | None = None) -> dict[str, Any] | None:
    spoken = re.sub(r"\s+", " ", str(text or "")).strip()
    if not spoken or _LABEL_LEAK.match(spoken):
        return None
    name = str(speaker or "").strip()
    if _LABEL_LEAK.match(name) and not spoken:
        return None
    narration = is_narrator(name)
    if on_camera is None:
        on_camera = bool(name) and not narration
    return {
        "speaker": name,
        "text": spoken,
        "on_camera": bool(on_camera) and not narration,
        "narration": narration,
    }


def plan_from_regex(script: str) -> dict[str, Any]:
    from app.services import director_script, script_language

    parsed = director_script.parse_cinematic_script(script)
    plan = empty_plan(script, "regex")
    plan["language"] = script_language.detect_script_language(script)
    names: dict[str, dict[str, Any]] = {}
    scenes: list[dict[str, Any]] = []
    for block in parsed:
        speech = []
        on_camera: list[str] = []
        for item in block.get("speech") or []:
            row = _speech_item(
                item.get("speaker") or "",
                item.get("text") or "",
                on_camera=not item.get("narration"),
            )
            if not row:
                continue
            speech.append(row)
            if row["on_camera"] and row["speaker"]:
                if row["speaker"] not in on_camera:
                    on_camera.append(row["speaker"])
                names.setdefault(
                    _slug(row["speaker"]) or row["speaker"],
                    {"name": row["speaker"], "visual": "", "role": "character"},
                )
        visual = [str(item).strip() for item in (block.get("visual") or []) if str(item).strip()]
        onscreen = [str(item).strip() for item in (block.get("onscreen") or []) if str(item).strip()]
        title = str(block.get("title") or "").strip()
        setting = visual[0] if visual else title
        scene = {
            "index": len(scenes) + 1,
            "title": title,
            "setting": setting,
            "visual": " ".join(visual),
            "camera": "",
            "mood": "",
            "onscreen": onscreen,
            "characters_on_camera": on_camera,
            "speech": speech,
            "prompt": "",
        }
        scene["prompt"] = literal_prompt(scene, plan_characters=list(names.values()))
        scenes.append(scene)
    plan["scenes"] = scenes
    plan["characters"] = list(names.values())
    return plan


def _extract_json_object(text: str) -> dict[str, Any] | None:
    raw = str(text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(raw[start : end + 1])
            if isinstance(data, dict):
                return data
        except Exception:
            return None
    return None


def _plan_prompt(script: str) -> str:
    return (
        "You are a film director's assistant. Read the script (any format: cinematic, "
        "screenplay, dialogue, narration, mixed Spanish/English) and return ONLY a JSON object:\n"
        "{\n"
        '  "language": "es" or "en",\n'
        '  "characters": [{"name": "Batman", "visual": "short appearance"}],\n'
        '  "scenes": [{\n'
        '    "title": "", "setting": "where", "visual": "what we see, concrete and literal",\n'
        '    "camera": "", "mood": "", "onscreen_text": ["..."],\n'
        '    "characters_on_camera": ["Batman"],\n'
        '    "speech": [{"speaker": "Batman" or "NARRATOR", "text": "spoken words only", "on_camera": true}]\n'
        "  }]\n"
        "}\n"
        "Rules:\n"
        "- Do not invent spoken lines. Copy dialogue and narration verbatim, without speaker labels or stage directions.\n"
        "- Visual directions, camera notes, timings like (0-10 segundos), markdown, ESCENA/Scene titles and '---' are NOT spoken.\n"
        "- VOZ EN OFF / VO / Narrator / Voz: are off-camera narration (on_camera=false, speaker NARRATOR).\n"
        "- A scene may have no one on camera (narration over images). Still describe the setting literally.\n"
        "- Named roles (Batman, Robin, etc.) get a brief typical appearance unless the script describes otherwise.\n"
        "- Split by the script's own scenes when marked (ESCENA, Scene, ---); otherwise by blank-line beats.\n"
        "- JSON only, no preamble.\n\n"
        "SCRIPT:\n"
        f"{script}"
    )


def plan_from_llm(script: str, complete: _Complete | None = None) -> dict[str, Any]:
    if complete is None:
        from app.services.comfyui_director import complete_text

        complete = complete_text
    text, provider, model = complete(_plan_prompt(script), role="bible", keep_ollama_loaded=False)
    data = _extract_json_object(text)
    if not data:
        raise ValueError(f"El modelo ({provider} {model}) no devolvió un JSON de plan.")
    return _normalize_llm_plan(data, script, source="llm")


def _normalize_llm_plan(data: dict[str, Any], script: str, source: str = "llm") -> dict[str, Any]:
    plan = empty_plan(script, source)
    language = str(data.get("language") or "").strip().lower()
    plan["language"] = language if language in {"es", "en"} else None
    characters = []
    seen = set()
    for raw in data.get("characters") or []:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or "").strip()
        if not name or is_narrator(name) or _slug(name) in seen:
            continue
        seen.add(_slug(name))
        characters.append({
            "name": name,
            "visual": str(raw.get("visual") or raw.get("appearance") or "").strip(),
            "role": str(raw.get("role") or "character"),
        })
    scenes = []
    for raw in data.get("scenes") or []:
        if not isinstance(raw, dict):
            continue
        speech = []
        on_camera: list[str] = []
        listed = raw.get("characters_on_camera") or raw.get("on_camera") or []
        if isinstance(listed, str):
            listed = [part.strip() for part in listed.split(",") if part.strip()]
        for item in raw.get("speech") or []:
            if not isinstance(item, dict):
                continue
            row = _speech_item(
                item.get("speaker") or item.get("name") or "",
                item.get("text") or item.get("line") or "",
                item.get("on_camera"),
            )
            if not row:
                continue
            speech.append(row)
            if row["on_camera"] and row["speaker"] and row["speaker"] not in on_camera:
                on_camera.append(row["speaker"])
        for name in listed:
            name = str(name).strip()
            if name and not is_narrator(name) and name not in on_camera:
                on_camera.append(name)
        onscreen = raw.get("onscreen") or raw.get("onscreen_text") or raw.get("on_screen_text") or []
        if isinstance(onscreen, str):
            onscreen = [onscreen] if onscreen.strip() else []
        onscreen = [str(item).strip() for item in onscreen if str(item).strip()]
        scene = {
            "index": len(scenes) + 1,
            "title": str(raw.get("title") or "").strip(),
            "setting": str(raw.get("setting") or "").strip(),
            "visual": str(raw.get("visual") or raw.get("description") or "").strip(),
            "camera": str(raw.get("camera") or "").strip(),
            "mood": str(raw.get("mood") or "").strip(),
            "onscreen": onscreen,
            "characters_on_camera": on_camera,
            "speech": speech,
            "prompt": str(raw.get("prompt") or "").strip(),
        }
        scenes.append(scene)
        for name in on_camera:
            if _slug(name) not in seen and not is_narrator(name):
                seen.add(_slug(name))
                characters.append({"name": name, "visual": "", "role": "character"})
    plan["characters"] = characters
    for scene in scenes:
        if not scene.get("prompt"):
            scene["prompt"] = literal_prompt(scene, plan_characters=characters)
    plan["scenes"] = scenes
    return plan


def _spoken_set(plan: dict[str, Any]) -> set[str]:
    found = set()
    for scene in plan.get("scenes") or []:
        for item in scene.get("speech") or []:
            text = re.sub(r"\s+", " ", str(item.get("text") or "")).strip().lower()
            if text:
                found.add(text)
    return found


def merge_plans(llm_plan: dict[str, Any], regex_plan: dict[str, Any], script: str) -> dict[str, Any]:
    """Prefer the LLM structure; keep regex speech that was dropped and never speak labels."""
    from app.services import director_script

    plan = llm_plan if (llm_plan.get("scenes")) else regex_plan
    if not plan.get("language"):
        plan["language"] = regex_plan.get("language")
    allowed = set(_spoken_set(regex_plan))
    regex_spoken = director_script.spoken_narration(script)
    # Drop leaked labels / visual leftovers from LLM speech.
    for scene in plan.get("scenes") or []:
        cleaned = []
        for item in scene.get("speech") or []:
            text = str(item.get("text") or "").strip()
            lowered = text.lower()
            if _LABEL_LEAK.match(text) or "voz en off" in lowered[:20]:
                continue
            if lowered.startswith(("visual:", "texto:", "escena ", "scene ")):
                continue
            cleaned.append(item)
        scene["speech"] = cleaned
        if not scene.get("prompt"):
            scene["prompt"] = literal_prompt(scene, plan_characters=plan.get("characters") or [])
    # If the LLM omitted a regex spoken line, attach it to the last narrator/open scene.
    have = _spoken_set(plan)
    missing = []
    for scene in regex_plan.get("scenes") or []:
        for item in scene.get("speech") or []:
            key = re.sub(r"\s+", " ", item["text"]).strip().lower()
            if key and key not in have:
                missing.append(item)
                have.add(key)
    if missing and plan.get("scenes"):
        target = plan["scenes"][-1]
        for item in missing:
            target.setdefault("speech", []).append(item)
    # Last safety: if the plan speaks almost nothing but regex has speech, use regex.
    plan_spoken = spoken_from_plan(plan)
    if regex_spoken and len(plan_spoken) < max(20, len(regex_spoken) * 0.4):
        return regex_plan
    plan["source"] = plan.get("source") or "llm"
    return plan


def understand_script(
    script: str,
    *,
    cache_dir: str | Path | None = None,
    use_llm: bool = True,
    force: bool = False,
    complete: _Complete | None = None,
) -> dict[str, Any]:
    """Return a structured plan. Regex is always computed; LLM fills gaps when available."""
    script = str(script or "")
    regex_plan = plan_from_regex(script)
    primary = Path(cache_dir) if cache_dir else None
    session = None
    try:
        session = session_plan_dir()
    except Exception:
        session = None
    if not force:
        for folder in (primary, session):
            if folder is None:
                continue
            cached = load_cached_plan(folder, script)
            if cached:
                if primary is not None and folder != primary:
                    try:
                        save_plan(primary, cached)
                    except Exception:
                        pass
                return cached
    plan = regex_plan
    if use_llm and script.strip():
        try:
            llm_plan = plan_from_llm(script, complete=complete)
            plan = merge_plans(llm_plan, regex_plan, script)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"script plan LLM failed, using regex: {exc}")
            plan = regex_plan
            plan["llm_error"] = str(exc)
    for folder in (primary, session):
        if folder is None:
            continue
        try:
            save_plan(folder, plan)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"could not cache script plan in {folder}: {exc}")
    return plan


def appearance_for(name: str, plan_characters: list[dict[str, Any]] | None = None) -> str:
    key = _slug(name)
    for char in plan_characters or []:
        if _slug(char.get("name") or "") == key:
            return str(char.get("visual") or "").strip()
    return ""


def literal_prompt(
    scene: dict[str, Any],
    *,
    plan_characters: list[dict[str, Any]] | None = None,
    cast: dict[str, str] | None = None,
) -> str:
    """Concrete English/Spanish visual prompt from the scene plan, not keyword terms."""
    bits: list[str] = []
    setting = str(scene.get("setting") or "").strip()
    visual = str(scene.get("visual") or "").strip()
    if visual:
        bits.append(visual.rstrip("."))
    elif setting:
        bits.append(setting.rstrip("."))
    on_camera = [str(name).strip() for name in (scene.get("characters_on_camera") or []) if str(name).strip()]
    if not on_camera:
        for item in scene.get("speech") or []:
            if item.get("on_camera") and item.get("speaker"):
                name = str(item["speaker"]).strip()
                if name not in on_camera:
                    on_camera.append(name)
    for name in on_camera:
        desc = appearance_for(name, plan_characters)
        mapped = (cast or {}).get(name) or (cast or {}).get(_slug(name)) or ""
        if mapped:
            try:
                from app.services import director_characters

                char = director_characters.load_character(mapped)
                if char and getattr(char, "name", None):
                    extra = f'Use the cloned face of "{char.name}" for {name}'
                    desc = f"{desc}. {extra}".strip(". ")
            except Exception:
                pass
        if desc:
            bits.append(f"{name}: {desc}")
        else:
            bits.append(f"{name}, appearance as described or typically expected for this character")
    mood = str(scene.get("mood") or "").strip()
    camera = str(scene.get("camera") or "").strip()
    if camera:
        bits.append(camera.rstrip("."))
    if mood:
        bits.append(mood.rstrip("."))
    onscreen = [str(item).strip() for item in (scene.get("onscreen") or []) if str(item).strip()]
    if onscreen:
        bits.append("On-screen typography (do not speak, no other captions): " + " | ".join(onscreen))
    if not on_camera:
        if not visual and not setting:
            vo = next((str(item.get("text") or "").strip() for item in (scene.get("speech") or []) if str(item.get("text") or "").strip()), "")
            if vo:
                bits.insert(0, "Illustrative cinematic images for this narration: " + vo[:220].rstrip("."))
        bits.append("No portrait of a presenter unless the scene already requires incidental people")
    elif not visual and not setting:
        bits.insert(0, "Cinematic medium shot of " + " and ".join(on_camera) + ", acting out this beat of the script")
    text = ". ".join(part for part in bits if part).strip()
    if not text:
        text = "Cinematic shot that literally illustrates this beat of the script"
    return text


def refresh_prompts(plan: dict[str, Any], cast: dict[str, str] | None = None) -> dict[str, Any]:
    for scene in plan.get("scenes") or []:
        scene["prompt"] = literal_prompt(
            scene,
            plan_characters=plan.get("characters") or [],
            cast=cast,
        )
    return plan


def spoken_from_plan(plan: dict[str, Any]) -> str:
    parts = []
    for scene in plan.get("scenes") or []:
        lines = [str(item.get("text") or "").strip() for item in scene.get("speech") or [] if str(item.get("text") or "").strip()]
        if lines:
            parts.append(" ".join(lines))
    return "\n\n".join(parts).strip()


def dialogue_script_from_plan(plan: dict[str, Any]) -> str:
    lines = []
    for scene in plan.get("scenes") or []:
        for item in scene.get("speech") or []:
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            speaker = str(item.get("speaker") or "").strip() or ("NARRATOR" if item.get("narration") else "")
            if speaker:
                lines.append(f"{speaker}: {text}")
            else:
                lines.append(f"NARRATOR: {text}")
        if lines and lines[-1] != "":
            lines.append("")
    return "\n".join(lines).strip()


def terms_from_plan(plan: dict[str, Any]) -> list[str]:
    terms = []
    for scene in plan.get("scenes") or []:
        prompt = str(scene.get("prompt") or "").strip()
        if not prompt:
            prompt = literal_prompt(scene, plan_characters=plan.get("characters") or [])
        terms.append(prompt)
    return terms


def parse_cast_mapping(raw: Any) -> dict[str, str]:
    if isinstance(raw, dict):
        return {str(key).strip(): str(value or "").strip() for key, value in raw.items() if str(key).strip()}
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return parse_cast_mapping(data)
    except Exception:
        pass
    mapping: dict[str, str] = {}
    for part in text.split(","):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip()
        if key:
            mapping[key] = value.strip()
    return mapping


def dump_cast_mapping(mapping: dict[str, str] | None) -> str:
    clean = {str(key).strip(): str(value or "").strip() for key, value in (mapping or {}).items() if str(key).strip()}
    return json.dumps(clean, ensure_ascii=False) if clean else ""


def mapping_lookup(mapping: dict[str, str] | None, name: str) -> str:
    if not mapping or not name:
        return ""
    if name in mapping:
        return str(mapping[name] or "").strip()
    key = _slug(name)
    for cand, value in mapping.items():
        if _slug(cand) == key:
            return str(value or "").strip()
    return ""


def on_camera_character(scene: dict[str, Any], mapping: dict[str, str] | None):
    """First *cast* character who is on camera in this scene (for PuLID)."""
    if not mapping:
        return None
    from app.services import director_characters

    names = [str(item).strip() for item in (scene.get("characters_on_camera") or []) if str(item).strip()]
    for item in scene.get("speech") or []:
        if item.get("on_camera") and item.get("speaker"):
            name = str(item["speaker"]).strip()
            if name and name not in names:
                names.append(name)
    for name in names:
        slug = mapping_lookup(mapping, name)
        if not slug:
            continue
        char = director_characters.load_character(slug)
        if char:
            return char
    return None


def unused_protagonist_warning(protagonist_slugs: list[str], mapping: dict[str, str] | None) -> str | None:
    mapped = {str(value).strip() for value in (mapping or {}).values() if str(value).strip()}
    leftover = [slug for slug in protagonist_slugs if slug and slug not in mapped]
    if not leftover:
        return None
    from app.services import director_characters

    names = []
    for slug in leftover:
        char = director_characters.load_character(slug)
        names.append(char.name if char else slug)
    shown = ", ".join(names)
    return (
        f"Tenés a {shown} elegido como protagonista, pero no está asignado a ningún "
        "personaje del guion. En 🎬 Reparto asignalo, o dejá «Generar según el guion»: "
        "si no lo asignás, no se va a clonar en ninguna escena."
    )


def narrator_voice(language: str | None, default_voice: str = "") -> str:
    default_voice = str(default_voice or "").strip()
    lang = (language or "").split("-")[0].lower()
    if lang == "en":
        pick = NARRATOR_EN
        other = DEFAULT_EN
    else:
        pick = NARRATOR_ES
        other = DEFAULT_ES
    # Keep the narrator distinct from the chosen default when possible.
    if default_voice and _slug(default_voice).startswith(_slug(pick)):
        return other
    return pick


def default_voice(language: str | None, preferred: str = "") -> str:
    preferred = str(preferred or "").strip()
    if preferred:
        return preferred
    lang = (language or "").split("-")[0].lower()
    return DEFAULT_EN if lang == "en" else DEFAULT_ES


def voice_for_speaker(
    speaker: str,
    *,
    language: str | None,
    default: str = "",
    mapping: dict[str, str] | None = None,
) -> str:
    if is_narrator(speaker):
        return narrator_voice(language, default)
    slug = mapping_lookup(mapping, speaker)
    if slug:
        try:
            from app.services import director_characters

            char = director_characters.load_character(slug)
            if char and char.voice_ref and Path(char.voice_ref).is_file():
                return CLONED_VOICE
        except Exception:
            pass
    return default_voice(language, default)


def pulid_allowed(scene: dict[str, Any], mapping: dict[str, str] | None) -> bool:
    char = on_camera_character(scene, mapping)
    return bool(char and getattr(char, "face_ref", None))
