"""Detect the language of a script and compare it with a TTS voice."""

from __future__ import annotations

import re
from typing import Any, Iterable

SPANISH_AZURE_VOICE = "es-AR-TomasNeural-Male"
SPANISH_AZURE_VOICE_LABEL = "es-AR-TomasNeural"

_WORD = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ']+")
_VOICE_LOCALE = re.compile(
    r"(?:^|:)(?P<lang>[a-z]{2})[-_](?P<region>[A-Za-z]{2})[-_]"
)
_ES_CHARS = set("áéíóúñü¿¡ÁÉÍÓÚÑÜ")
_ES_WORDS = {
    "el", "la", "los", "las", "de", "del", "que", "y", "en", "un", "una", "es",
    "por", "con", "no", "para", "como", "más", "mas", "está", "esta", "este",
    "al", "lo", "se", "su", "sus", "pero", "porque", "también", "muy", "hay",
    "hoy", "ya", "o", "si", "sí", "sin", "sobre", "entre", "cuando", "donde",
    "dónde", "qué", "quién", "cómo", "yo", "vos", "tu", "tú", "te", "me",
    "le", "les", "nos", "nuestro", "nuestra", "esto", "eso", "aquí", "ahi",
    "ahí", "así", "tiene", "tienen", "hace", "hacer", "puede", "puede",
    "está", "están", "ser", "son", "era", "fue", "ha", "han", "ni", "e",
    "hasta", "desde", "todo", "todos", "toda", "todas", "cada", "otro",
    "otra", "bien", "mal", "ahora", "después", "antes", "entonces",
}
_EN_WORDS = {
    "the", "and", "of", "to", "in", "is", "for", "that", "with", "on", "as",
    "are", "was", "were", "be", "been", "by", "at", "from", "it", "this",
    "or", "an", "but", "not", "your", "you", "we", "they", "their", "have",
    "has", "had", "will", "can", "about", "into", "more", "if", "when",
    "which", "who", "what", "how", "there", "here", "our", "his", "her",
    "its", "than", "then", "also", "just", "only", "after", "before",
    "because", "over", "up", "out", "so", "no", "yes", "do", "does", "did",
}

_CHATTERBOX_MARKERS = ("chatterbox", "cloned")


def tokenize(text: str) -> list[str]:
    return [token.lower() for token in _WORD.findall(text or "")]


def detect_script_language(text: str) -> str | None:
    """Return ``es`` or ``en`` when the text is long enough to tell, else None."""
    raw = str(text or "").strip()
    tokens = tokenize(raw)
    has_spanish_orthography = any(char in _ES_CHARS for char in raw)
    if len(raw) < 12 or (len(tokens) < 6 and not has_spanish_orthography):
        return None
    spanish = sum(1 for token in tokens if token in _ES_WORDS)
    english = sum(1 for token in tokens if token in _EN_WORDS)
    if has_spanish_orthography:
        spanish += 3
    if spanish == 0 and english == 0:
        return "es" if has_spanish_orthography else None
    if spanish >= english + 1 and (spanish >= 2 or has_spanish_orthography):
        return "es"
    if english >= spanish + 1 and english >= 2:
        return "en"
    if has_spanish_orthography:
        return "es"
    return None


def voice_language(voice_name: str) -> str | None:
    """Language code from a voice id (e.g. ``en-AU-NatashaNeural-Female`` → ``en``)."""
    name = str(voice_name or "").strip()
    if not name:
        return None
    lowered = name.lower()
    if any(marker in lowered for marker in _CHATTERBOX_MARKERS):
        return None
    match = _VOICE_LOCALE.search(name)
    if not match:
        return None
    return match.group("lang").lower()


def language_mismatch(script: str, voice_name: str) -> tuple[str, str] | None:
    """If script and voice languages differ, return ``(script_lang, voice_lang)``."""
    script_lang = detect_script_language(script)
    voice_lang = voice_language(voice_name)
    if not script_lang or not voice_lang:
        return None
    if script_lang == voice_lang:
        return None
    return script_lang, voice_lang


def protagonist_has_voice(protagonists: Iterable[Any] | None) -> bool:
    for item in protagonists or []:
        ref = item.get("voice_ref") if isinstance(item, dict) else getattr(item, "voice_ref", None)
        if ref:
            return True
    return False


def suggested_voice_fix(
    script: str,
    voice_name: str,
    protagonists: Iterable[Any] | None = None,
) -> dict[str, str] | None:
    mismatch = language_mismatch(script, voice_name)
    if not mismatch:
        return None
    script_lang, voice_lang = mismatch
    if script_lang == "es" and protagonist_has_voice(protagonists):
        return {
            "kind": "chatterbox",
            "label": "🎬 Usar Chatterbox (voz del protagonista)",
            "script_lang": script_lang,
            "voice_lang": voice_lang,
        }
    if script_lang == "es":
        return {
            "kind": "azure",
            "voice": SPANISH_AZURE_VOICE,
            "label": f"🎬 Usar voz {SPANISH_AZURE_VOICE_LABEL}",
            "script_lang": script_lang,
            "voice_lang": voice_lang,
        }
    return {
        "kind": "mismatch",
        "label": "",
        "script_lang": script_lang,
        "voice_lang": voice_lang,
    }


def mismatch_message(script_lang: str, voice_lang: str, voice_name: str) -> str:
    names = {"es": "español", "en": "inglés"}
    script_label = names.get(script_lang, script_lang)
    voice_label = names.get(voice_lang, voice_lang)
    shown = voice_name or "esta voz"
    return (
        f"El guion está en {script_label}, pero la voz elegida ({shown}) es en {voice_label}. "
        "Cambiá la voz para que coincida con el idioma del texto."
    )


def normalize_language_choice(selected: str) -> str:
    """Map a UI language value to ``""`` (auto), ``es`` or ``en``."""
    value = str(selected or "").strip().lower().replace("_", "-")
    if not value:
        return ""
    if value.startswith("es"):
        return "es"
    if value.startswith("en"):
        return "en"
    return value.split("-")[0]


def effective_language(script: str, selected: str = "") -> str | None:
    """Forced UI language, or auto-detection from the script."""
    forced = normalize_language_choice(selected)
    if forced in {"es", "en"}:
        return forced
    return detect_script_language(script)
