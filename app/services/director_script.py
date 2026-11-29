"""Parse cinematic scripts: spoken lines vs visual directions vs on-screen text."""

from __future__ import annotations

import re
from typing import Any

from app.services import director_scenes

_MARKDOWN = re.compile(r"(\*\*|__|`)|^\s{0,3}#{1,6}\s+")
_BULLET = re.compile(r"^\s*[-*•]\s+")
_TIMING = re.compile(
    r"\(\s*(?:\d+\s*[-–—]\s*\d+|\d+)\s*(?:s|seg(?:undos?)?|sec(?:onds?)?)?\s*\)",
    re.IGNORECASE,
)
_ONLY_TIMING = re.compile(
    r"^\s*(?:\d+\s*[-–—]\s*\d+|\d+)\s*(?:s|seg(?:undos?)?|sec(?:onds?)?)?\s*$",
    re.IGNORECASE,
)
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_QUOTE = re.compile(r'^[«"“]+|[»"”]+$')

# Labels whose payload is a visual direction (never spoken).
_VISUAL = {
    "visual",
    "visuales",
    "imagen",
    "imágenes",
    "imagenes",
    "plano",
    "planos",
    "acción",
    "accion",
    "action",
    "cámara",
    "camara",
    "camera",
    "corte",
    "cut",
    "cortes",
    "dirección",
    "direccion",
    "direction",
    "fx",
    "sound",
    "sonido",
    "música",
    "musica",
    "music",
    "nota",
    "note",
    "notas",
    "cortes rapidos",
    "cortes rápidos",
    "corte rapido",
    "corte rápido",
    "insertos",
    "b-roll",
    "broll",
    "b roll",
}
# Labels whose payload is on-screen text (not spoken).
_ONSCREEN = {
    "texto en pantalla",
    "texto",
    "titular",
    "título",
    "titulo",
    "title",
    "super",
    "overlay",
    "on screen",
    "on-screen",
    "onscreen",
    "lower third",
    "placa",
    "carton",
    "cartón",
    "leyenda",
    "texto final",
    "end card",
    "endcard",
    "cierre",
    "logo",
}
# Narrator: spoken, without the label, no lip-sync.
_NARRATOR = {
    "voz en off",
    "voz en off.",
    "voz off",
    "voice over",
    "voice-over",
    "voiceover",
    "vo",
    "v.o.",
    "v.o",
    "narrador",
    "narradora",
    "narration",
    "narración",
    "narracion",
    "off",
    "voz",
}

_LABEL_LINE = re.compile(
    r"^\s*(?:\[(?P<bracket>[^\]]{1,48})\]|(?P<name>[A-Za-zÁÉÍÓÚÜÑáéíóúüñ][\wÁÉÍÓÚÜÑáéíóúüñ .'’\-]{0,46}))\s*:\s*(?P<text>.*)$"
)


def _norm_label(value: str) -> str:
    text = re.sub(r"\s+", " ", (value or "").strip().lower())
    text = text.replace(".", "")
    return text


def _clean_line(line: str) -> str:
    text = _MARKDOWN.sub("", str(line or ""))
    text = _BULLET.sub("", text)
    text = _TIMING.sub("", text)
    text = text.strip()
    text = _QUOTE.sub("", text).strip()
    return text


def _is_rule(line: str) -> bool:
    return bool(_RULE.match(line or ""))


def _classify_label(label: str) -> str | None:
    key = _norm_label(label)
    if not key:
        return None
    if key in _VISUAL:
        return "visual"
    if key in _ONSCREEN:
        return "onscreen"
    if key in _NARRATOR:
        return "narration"
    return "speech"


def _parse_label(line: str) -> tuple[str, str, str] | None:
    """Return (kind, label, rest) if this line starts a labelled block."""
    raw = _clean_line(line)
    if not raw:
        return None
    match = _LABEL_LINE.match(raw)
    if match:
        label = (match.group("bracket") or match.group("name") or "").strip()
        rest = (match.group("text") or "").strip()
        kind = _classify_label(label)
        if kind:
            return kind, label, rest
        return None
    # Bare header only for known visual / on-screen / narrator labels.
    # Never treat a free sentence as a speaker name.
    bare = raw.rstrip(":").strip()
    kind = _classify_label(bare)
    if kind and kind != "speech":
        return kind, bare, ""
    return None


def _is_scene_title(line: str) -> bool:
    cleaned = _clean_line(line)
    return director_scenes.is_scene_title_line(cleaned) or director_scenes.is_scene_title_line(line)


def _title_text(line: str) -> str:
    cleaned = _clean_line(line)
    cleaned = re.sub(
        r"^\s*\[?\s*(?:escena|scene)\s*\d+\s*[-—–:.]?\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned.strip(" ]")



def _has_cinematic_markers(script: str) -> bool:
    """True when the script uses explicit scene headings or --- separators."""
    titles = 0
    for raw in str(script or "").splitlines():
        if _is_rule(raw) or _is_rule(_clean_line(raw)):
            return True
        if _is_scene_title(raw) or _is_scene_title(_clean_line(raw)):
            titles += 1
            if titles >= 2:
                return True
    return False


def parse_cinematic_script(script: str) -> list[dict[str, Any]]:
    """Split a script into scenes with spoken, visual, and on-screen parts."""
    lines = str(script or "").replace("\r\n", "\n").split("\n")
    strict_scenes = _has_cinematic_markers(script)
    scenes: list[dict[str, Any]] = []

    def new_scene(title: str = "") -> dict[str, Any]:
        scene = {
            "index": len(scenes) + 1,
            "title": title,
            "visual": [],
            "onscreen": [],
            "speech": [],
        }
        scenes.append(scene)
        return scene

    def scene_has_content(scene: dict[str, Any] | None) -> bool:
        if not scene:
            return False
        return bool(scene.get("title") or scene.get("visual") or scene.get("onscreen") or scene.get("speech"))

    def next_significant(start: int) -> str:
        for peek in lines[start:]:
            if _is_rule(peek) or _is_rule(_clean_line(peek)):
                return "---"
            cleaned = _clean_line(peek)
            if not cleaned or _ONLY_TIMING.match(cleaned):
                continue
            if _is_scene_title(peek) or _is_scene_title(cleaned):
                return "title"
            labelled = _parse_label(peek)
            if labelled:
                return labelled[0]
            return "text"
        return "eof"

    current = new_scene()
    mode: str | None = None
    mode_label = ""
    started = False

    def current_scene() -> dict[str, Any]:
        nonlocal current, started
        if current is None:
            current = new_scene()
        started = True
        return current

    def flush_mode() -> None:
        nonlocal mode, mode_label
        mode = None
        mode_label = ""

    def append_text(bucket: list[str], text: str) -> None:
        text = text.strip()
        if text:
            bucket.append(text)

    for index, raw in enumerate(lines):
        if _is_rule(raw) or _is_rule(_clean_line(raw)):
            flush_mode()
            if started:
                current = new_scene()
                started = False
            continue
        cleaned = _clean_line(raw)
        # Document headings like "# FLUUIX" are not spoken and not a scene.
        if re.match(r"^\s*#+(?!\s*(?:escena|scene)\b)", raw or "", re.IGNORECASE):
            continue
        if not cleaned or _ONLY_TIMING.match(cleaned):
            if not cleaned:
                upcoming = next_significant(index + 1)
                has_character_speech = any(
                    (item.get("speaker") or "").strip() and not item.get("narration")
                    for item in (current or {}).get("speech") or []
                )
                if upcoming in {"title", "---"}:
                    flush_mode()
                    if started:
                        current = new_scene()
                        started = False
                elif strict_scenes:
                    # Keep the current mode so a body line after a blank
                    # ("Voz en off:\n\n\"texto\"") is still captured.
                    if upcoming in {"visual", "onscreen", "narration", "speech", "title", "---", "eof"}:
                        flush_mode()
                elif upcoming == "speech" and scene_has_content(current):
                    flush_mode()
                    current = new_scene()
                    started = False
                elif upcoming == "narration" and has_character_speech:
                    # A new VO block after dialogue is its own scene.
                    flush_mode()
                    current = new_scene()
                    started = False
                elif upcoming == "text" and scene_has_content(current) and mode not in {
                    "visual",
                    "onscreen",
                    "narration",
                }:
                    flush_mode()
                    current = new_scene()
                    started = False
                elif upcoming in {"visual", "onscreen", "narration", "eof"}:
                    flush_mode()
            continue
        if _is_scene_title(raw) or _is_scene_title(cleaned):
            title = _title_text(raw)
            if started:
                current = new_scene(title)
            else:
                current["title"] = title or current.get("title") or ""
            flush_mode()
            started = True
            continue

        if re.match(r"^\d+\.\s+\S", cleaned):
            scene = current_scene()
            mode = "visual"
            mode_label = ""
            append_text(scene["visual"], cleaned)
            continue

        labelled = _parse_label(raw)
        if labelled:
            kind, label, rest = labelled
            scene = current_scene()
            mode_label = label
            if kind == "speech":
                if rest:
                    scene["speech"].append(
                        {"speaker": label, "text": rest, "narration": False}
                    )
                mode = "speech_cont"
            elif kind == "narration":
                if rest:
                    scene["speech"].append(
                        {"speaker": label, "text": rest, "narration": True}
                    )
                mode = "narration"
            elif kind == "visual":
                mode = "visual"
                if rest:
                    append_text(scene["visual"], rest)
            elif kind == "onscreen":
                mode = "onscreen"
                if rest:
                    append_text(scene["onscreen"], rest)
            continue

        scene = current_scene()
        if mode == "visual":
            append_text(scene["visual"], cleaned)
        elif mode == "onscreen":
            append_text(scene["onscreen"], cleaned)
        elif mode == "narration":
            scene["speech"].append(
                {"speaker": mode_label or "VOZ EN OFF", "text": cleaned, "narration": True}
            )
        elif mode == "speech_cont":
            if scene["speech"] and scene["speech"][-1].get("speaker") == mode_label:
                scene["speech"][-1]["text"] = (scene["speech"][-1]["text"] + " " + cleaned).strip()
            else:
                scene["speech"].append(
                    {"speaker": mode_label, "text": cleaned, "narration": False}
                )
        else:
            scene["speech"].append({"speaker": "", "text": cleaned, "narration": False})

    cleaned_scenes = []
    for scene in scenes:
        if scene_has_content(scene):
            cleaned_scenes.append(scene)
    for index, scene in enumerate(cleaned_scenes, start=1):
        scene["index"] = index
    return cleaned_scenes



def spoken_narration(script: str) -> str:
    """Plain spoken text for TTS and subtitles (no labels, directions, or titles)."""
    parts: list[str] = []
    for scene in parse_cinematic_script(script):
        lines = [item["text"].strip() for item in scene.get("speech") or [] if item.get("text", "").strip()]
        if lines:
            parts.append(" ".join(lines))
    return "\n\n".join(parts).strip()


def spoken_dialogue_script(script: str) -> str:
    """Keep `Nombre: réplica` for character TTS; drop directions and titles."""
    lines: list[str] = []
    for scene in parse_cinematic_script(script):
        if lines:
            lines.append("")
        for item in scene.get("speech") or []:
            text = (item.get("text") or "").strip()
            if not text:
                continue
            speaker = (item.get("speaker") or "").strip()
            if speaker:
                lines.append(f"{speaker}: {text}")
            else:
                lines.append(text)
    return "\n".join(lines).strip()


def visual_brief(scene: dict[str, Any]) -> str:
    """Short visual description for a MiniMax prompt, from title, directions and cast."""
    bits: list[str] = []
    title = (scene.get("title") or "").strip()
    if title:
        bits.append(title)
    bits.extend(str(item).strip() for item in scene.get("visual") or [] if str(item).strip())
    speakers = []
    for item in scene.get("speech") or []:
        name = (item.get("speaker") or "").strip()
        if name and not item.get("narration") and _classify_label(name) == "speech":
            if name not in speakers:
                speakers.append(name)
    if speakers:
        bits.append("Characters: " + ", ".join(speakers))
    onscreen = [str(item).strip() for item in scene.get("onscreen") or [] if str(item).strip()]
    if onscreen:
        bits.append("On-screen text (do not speak): " + " | ".join(onscreen))
    return ". ".join(bits).strip()


def visual_briefs(script: str) -> list[str]:
    return [visual_brief(scene) for scene in parse_cinematic_script(script)]


def prompt_seed(script: str, index: int, fallback: str = "") -> str:
    """Seed for scene_prompt_via_llm: parsed visuals first, then the keyword."""
    briefs = visual_briefs(script)
    brief = briefs[index] if 0 <= index < len(briefs) else ""
    parts = [part for part in (brief, fallback) if str(part or "").strip()]
    # Dedup if they are the same
    seen: list[str] = []
    for part in parts:
        text = str(part).strip()
        if text and text not in seen:
            seen.append(text)
    return " | ".join(seen)


def terms_source(script: str) -> str:
    """Text to feed keyword generation: visuals + spoken, no labels."""
    chunks: list[str] = []
    for scene in parse_cinematic_script(script):
        brief = visual_brief(scene)
        spoken = " ".join(
            item["text"] for item in scene.get("speech") or [] if item.get("text")
        )
        piece = " ".join(part for part in (brief, spoken) if part)
        if piece:
            chunks.append(piece)
    return "\n\n".join(chunks).strip() or str(script or "").strip()


def is_narrator_name(name: str) -> bool:
    return _classify_label(name) == "narration"
