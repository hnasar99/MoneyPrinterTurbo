"""Per-scene duration planning and render-time estimates for the director fork."""

from __future__ import annotations

import json
import math
import re
from typing import Any

MIN_CLIP_SECONDS = 3.0
MAX_CLIP_SECONDS = 5.0
MAX_SCENE_SECONDS = 60.0
MAX_CLIPS_PER_SCENE = 12  # 12 × 5 s = 60 s
# MiniMax workflow hard cap in frame_length(): 3600 frames at 24 fps = 150 s
# per single job, but the director path clamps each job to 3–5 s for a 12 GB GPU.
MAX_SINGLE_JOB_FRAMES = 3600
FPS = 24.0
NARRATION_MARGIN = 0.6  # extra seconds so the mouth/visuals cover the line
VISUAL_ONLY_SECONDS = 3.5

# Smoke on this machine (2026-11-28): 138.82 s MiniMax for a 3.04 s clip;
# 269.35 s end-to-end for a 5.42 s lip-synced result (TTS + PuLID + MiniMax + MuseTalk).
SMOKE_MINIMAX_SECONDS = 138.82
SMOKE_MINIMAX_CLIP_SECONDS = 3.04
SMOKE_PULID_SECONDS = 36.71
SMOKE_TTS_PER_AUDIO_SECOND = 29.64 / 5.47
SMOKE_LIPSYNC_PER_AUDIO_SECOND = 63.56 / 5.47


def estimate_narration_seconds(text: str, voice_rate: float = 1.0) -> float:
    """Estimate spoken length from the scene's own text (not a uniform share)."""
    normalized = re.sub(r"\s+", " ", str(text or "")).strip()
    if not normalized:
        return 0.0
    script_chars = re.findall(
        r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]",
        normalized,
    )
    remaining = re.sub(
        r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]",
        " ",
        normalized,
    )
    words = re.findall(r"\b[\w]+(?:[-'’][\w]+)*\b", remaining, re.UNICODE)
    punctuation = len(re.findall(r"[,，.。!?！？;；:：]", normalized))
    base = len(script_chars) / 4.2 + len(words) / 2.6 + punctuation * 0.12
    if base <= 0:
        return 0.0
    return base / max(float(voice_rate or 1.0), 0.1)


# Scene titles: not dialogue, not speech, stripped before TTS.
# [Escena 1: título], [Escena 1 - título], ESCENA 1 — ..., Scene 2: ...
SCENE_TITLE_LINE = re.compile(
    r"""^\s*(?:
        \[\s*(?:Escena|Scene)\b[^\]]*\]
        |(?:ESCENA|SCENE)\s+\d+\s*[-—–:.].*
    )\s*$""",
    re.IGNORECASE | re.VERBOSE,
)


def is_scene_title_line(line: str) -> bool:
    return bool(SCENE_TITLE_LINE.match(str(line or "")))


def strip_scene_titles(script: str) -> str:
    """Drop scene-title lines so TTS and subtitles never read them."""
    kept: list[str] = []
    for line in str(script or "").splitlines():
        if is_scene_title_line(line):
            continue
        kept.append(line)
    text = "\n".join(kept)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text


def spoken_text_from_block(block: str) -> str:
    """Spoken narration in one scene block: titles out, `Nombre:` keeps only the line."""
    try:
        from app.services import director_script

        parsed = director_script.parse_cinematic_script(block)
        if parsed:
            return director_script.spoken_narration(block)
    except Exception:
        pass
    parts: list[str] = []
    try:
        from app.services import director_characters
    except Exception:
        director_characters = None  # type: ignore
    for line in str(block or "").splitlines():
        raw = line.strip()
        if not raw or is_scene_title_line(raw):
            continue
        parsed = None
        if director_characters is not None:
            try:
                parsed = director_characters.parse_dialogue_line(raw)
            except Exception:
                parsed = None
        if parsed:
            spoken = (parsed[1] or "").strip()
            if spoken:
                parts.append(spoken)
        else:
            parts.append(raw)
    return " ".join(parts).strip()


def scene_dialogue_blocks(script: str) -> list[dict[str, Any]]:
    """Bloques de escena con parlantes (para decidir lip-sync por diálogo del protagonista)."""
    try:
        from app.services import director_script

        parsed = director_script.parse_cinematic_script(script)
        if parsed and any(
            scene.get("speech") or scene.get("visual") or scene.get("title")
            for scene in parsed
        ):
            blocks = []
            for scene in parsed:
                speakers = [
                    item["speaker"]
                    for item in scene.get("speech") or []
                    if item.get("speaker")
                ]
                raw_lines = []
                title = (scene.get("title") or "").strip()
                if title:
                    raw_lines.append(f"[Escena {scene.get('index')}: {title}]")
                for item in scene.get("speech") or []:
                    speaker = (item.get("speaker") or "").strip()
                    spoken = (item.get("text") or "").strip()
                    if speaker and spoken:
                        raw_lines.append(f"{speaker}: {spoken}")
                    elif spoken:
                        raw_lines.append(spoken)
                if not raw_lines:
                    for item in scene.get("visual") or []:
                        if str(item).strip():
                            raw_lines.append(str(item).strip())
                blocks.append(
                    {
                        "raw": "\n".join(raw_lines).strip(),
                        "text": " ".join(
                            item["text"] for item in scene.get("speech") or [] if item.get("text")
                        ).strip(),
                        "speakers": speakers,
                    }
                )
            if blocks:
                return blocks
    except Exception:
        pass
    blocks: list[dict[str, Any]] = []
    try:
        from app.services import director_characters
    except Exception:
        director_characters = None  # type: ignore
    for raw in [part.strip() for part in re.split(r"\n\s*\n", script or "") if part.strip()]:
        speakers: list[str] = []
        for raw_line in raw.splitlines():
            line = raw_line.strip()
            if not line or is_scene_title_line(line):
                continue
            parsed = None
            if director_characters is not None:
                try:
                    parsed = director_characters.parse_dialogue_line(line)
                except Exception:
                    parsed = None
            if parsed:
                speakers.append(parsed[0])
        blocks.append({
            "raw": raw,
            "text": spoken_text_from_block(raw),
            "speakers": speakers,
        })
    return blocks



def script_units(script: str) -> list[str]:
    """Split the script into narration units.

    Blank-line-separated blocks are scenes (one block = one scene), regardless
    of how many `Nombre:` lines a block has. Scene titles are not speech.
    Fall back to dialogue / sentences only when there is a single block.
    """
    text = str(script or "").strip()
    if not text:
        return []
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if len(paragraphs) >= 2:
        return [spoken_text_from_block(part) for part in paragraphs]
    spoken = spoken_text_from_block(text)
    try:
        from app.services import director_characters

        dialogue: list[str] = []
        for line in text.splitlines():
            if is_scene_title_line(line):
                continue
            parsed = director_characters.parse_dialogue_line(line)
            if parsed:
                line_spoken = (parsed[1] or "").strip()
                if line_spoken:
                    dialogue.append(line_spoken)
        # A single "Etiqueta:" line is not a dialogue script; keep
        # sentence splits so each remaining beat can get its own duration.
        if len(dialogue) >= 2:
            return dialogue
    except Exception:
        pass
    if spoken:
        sentences = [
            part.strip()
            for part in re.split(r"(?<=[\.\!\?…])\s+", spoken)
            if part.strip()
        ]
        if len(sentences) >= 2:
            return sentences
        return [spoken]
    return []


def _pack_units(terms: list[str], units: list[str]) -> list[dict[str, Any]]:
    if not terms:
        terms = [f"Escena {index + 1}" for index in range(len(units) or 1)]
    if not units:
        return [{"term": term, "text": "", "visual_only": True} for term in terms]
    if len(units) == len(terms):
        return [
            {
                "term": term,
                "text": unit,
                "visual_only": not str(unit or "").strip(),
            }
            for term, unit in zip(terms, units)
        ]
    if len(units) > len(terms):
        base, remainder = divmod(len(units), len(terms))
        scenes = []
        cursor = 0
        for index, term in enumerate(terms):
            take = base + (1 if index < remainder else 0)
            chunk = units[cursor : cursor + take]
            cursor += take
            scenes.append(
                {
                    "term": term,
                    "text": " ".join(chunk).strip(),
                    "visual_only": not chunk,
                }
            )
        return scenes
    scenes = []
    for index, term in enumerate(terms):
        if index < len(units):
            scenes.append({"term": term, "text": units[index], "visual_only": False})
        else:
            scenes.append({"term": term, "text": "", "visual_only": True})
    return scenes


def _clamp_scene(seconds: float) -> float:
    return max(MIN_CLIP_SECONDS, min(MAX_SCENE_SECONDS, float(seconds)))


def plan_scene_durations(
    script: str,
    terms: list[str],
    *,
    voice_rate: float = 1.0,
    overrides: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Pre-calculate a distinct duration for each scene from its narration text."""
    clean_terms = [str(term).strip() for term in terms if str(term).strip()]
    units = script_units(script)
    if not clean_terms and units:
        clean_terms = [
            (unit[:70] + "…") if len(unit) > 70 else unit for unit in units
        ]
    allocated = _pack_units(clean_terms, units)
    overrides = overrides or {}
    planned: list[dict[str, Any]] = []
    for index, item in enumerate(allocated):
        if item["visual_only"] or not str(item.get("text") or "").strip():
            auto = VISUAL_ONLY_SECONDS
        else:
            auto = estimate_narration_seconds(item["text"], voice_rate) + NARRATION_MARGIN
        auto = _clamp_scene(auto)
        key = item["term"]
        manual = False
        seconds = auto
        if key in overrides:
            seconds = _clamp_scene(overrides[key])
            manual = abs(seconds - auto) > 0.05
        elif str(index) in overrides:
            seconds = _clamp_scene(overrides[str(index)])
            manual = abs(seconds - auto) > 0.05
        planned.append(
            {
                "index": index,
                "term": item["term"],
                "text": item.get("text") or "",
                "visual_only": bool(item.get("visual_only")),
                "auto_seconds": round(auto, 1),
                "seconds": round(seconds, 1),
                "manual": manual,
            }
        )
    return planned


def parse_saved_durations(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        data = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
    else:
        return []
    if not isinstance(data, list):
        return []
    parsed = []
    for item in data:
        if not isinstance(item, dict):
            continue
        term = str(item.get("term") or "").strip()
        try:
            seconds = float(item.get("seconds") or 0)
        except (TypeError, ValueError):
            continue
        if not term or seconds <= 0:
            continue
        parsed.append(
            {
                "term": term,
                "seconds": _clamp_scene(seconds),
                "manual": bool(item.get("manual")),
                "auto_seconds": _clamp_scene(item.get("auto_seconds") or seconds),
            }
        )
    return parsed


def overrides_from_saved(saved: list[dict[str, Any]]) -> dict[str, float]:
    return {
        item["term"]: float(item["seconds"])
        for item in saved
        if item.get("manual") and item.get("term")
    }


def clip_sizes_for_duration(seconds: float, preferred_clip: float = MAX_CLIP_SECONDS) -> list[float]:
    """Split a scene's target length into MiniMax jobs of 3–5 seconds."""
    target = _clamp_scene(seconds)
    preferred = min(MAX_CLIP_SECONDS, max(MIN_CLIP_SECONDS, float(preferred_clip or MAX_CLIP_SECONDS)))
    sizes: list[float] = []
    remaining = target
    while remaining > 0.05 and len(sizes) < MAX_CLIPS_PER_SCENE:
        if remaining <= MAX_CLIP_SECONDS + 0.05:
            sizes.append(_clamp_scene(remaining) if remaining >= MIN_CLIP_SECONDS else MIN_CLIP_SECONDS)
            break
        take = preferred
        leftover = remaining - take
        if 0 < leftover < MIN_CLIP_SECONDS:
            take = max(MIN_CLIP_SECONDS, remaining - MIN_CLIP_SECONDS)
        take = min(MAX_CLIP_SECONDS, max(MIN_CLIP_SECONDS, take))
        sizes.append(round(take, 2))
        remaining = round(remaining - take, 2)
    return sizes or [MIN_CLIP_SECONDS]


def estimate_render_seconds(
    scenes: list[dict[str, Any]],
    *,
    lip_sync: bool = False,
    pulid: bool = False,
    preferred_clip: float = MAX_CLIP_SECONDS,
) -> dict[str, Any]:
    sizes: list[float] = []
    audio_total = 0.0
    for scene in scenes:
        seconds = float(scene.get("seconds") or 0)
        audio_total += seconds
        sizes.extend(clip_sizes_for_duration(seconds, preferred_clip))
    minimax = sum(
        SMOKE_MINIMAX_SECONDS * (size / SMOKE_MINIMAX_CLIP_SECONDS) for size in sizes
    )
    tts = audio_total * SMOKE_TTS_PER_AUDIO_SECOND
    pulid_s = SMOKE_PULID_SECONDS if pulid else 0.0
    lipsync_s = (audio_total * SMOKE_LIPSYNC_PER_AUDIO_SECOND) if lip_sync else 0.0
    total = tts + pulid_s + minimax + lipsync_s
    return {
        "clips": len(sizes),
        "clip_sizes": sizes,
        "video_seconds": round(audio_total, 1),
        "render_seconds": round(total),
        "minutes": max(1, int(math.ceil(total / 60))),
        "lip_sync": lip_sync,
        "pulid": pulid,
    }


def format_duration_label(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"{seconds:.1f} s"
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes} min {rest} s"
