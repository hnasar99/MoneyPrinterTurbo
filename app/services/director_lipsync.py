"""Lip-sync MiniMax clips to per-scene Chatterbox audio with MuseTalk 1.5."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any, Iterable

import requests
from loguru import logger

from app.services.comfyui_director import (
    DirectorError,
    free_comfyui_memory,
    repo_root,
    unload_chatterbox,
    unload_ollama_models,
)
from app.services import generation_progress

MUSETALK_URL_DEFAULT = "http://127.0.0.1:4124"
MUSETALK_SERVE_SCRIPT = repo_root() / "scripts" / "musetalk_serve.sh"
SEGMENTS_NAME = "audio_segments.json"
STATUS_FILENAME = "lipsync_status.json"
_ESTIMATED_SECONDS_PER_CLIP = 70.0
REASON_ES = {
    "applied": "Lip-sync aplicado.",
    "no_face": "No se detectó una cara usable en el clip; se dejó el plano original.",
    "musetalk_error": "MuseTalk falló; se dejó el plano original alineado al audio.",
    "no_protagonist_dialogue": "En esta escena no habla el protagonista; se omitió el lip-sync.",
    "voice_over_only": "La escena es solo voz en off; no hace falta lip-sync.",
    "no_audio": "No queda audio para este clip; se dejó el plano original.",
    "skipped": "Se omitió el lip-sync; se dejó el plano original.",
}
_VOICE_OVER_NAMES = {
    "voz en off",
    "voz en off.",
    "voice over",
    "voice-over",
    "voiceover",
    "narrator",
    "narrador",
    "narradora",
    "narracion",
    "narración",
}


def _duration(path: str | Path) -> float:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    try:
        value = float((result.stdout or "").strip())
    except ValueError:
        value = 0.0
    return value if value > 0 else 0.0


media_duration = _duration


def write_audio_segments(task_dir: str | Path, segments: list[dict[str, Any]]) -> Path:
    path = Path(task_dir) / SEGMENTS_NAME
    path.write_text(json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_audio_segments(task_dir: str | Path, audio_path: str | Path) -> list[dict[str, Any]]:
    manifest = Path(task_dir) / SEGMENTS_NAME
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"could not read audio segments: {exc}")
    duration = _duration(audio_path)
    return [{"path": str(audio_path), "start": 0.0, "end": duration, "duration": duration}]


def extract_audio_slice(source: str | Path, dest: Path, start: float, duration: float) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-ss",
        f"{max(0.0, start):.3f}",
        "-i",
        str(source),
        "-t",
        f"{max(0.2, duration):.3f}",
        "-ac",
        "1",
        "-ar",
        "16000",
        str(dest),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0 or not dest.is_file():
        raise DirectorError(
            "No pude recortar el audio de la escena: " + (result.stderr or "")[-300:]
        )
    return dest


def extend_video_to_duration(video: str | Path, dest: Path, seconds: float) -> Path:
    """Ping-pong (forward + reverse) the clip until it covers the audio length."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    current = _duration(video)
    if current <= 0:
        raise DirectorError(f"No pude leer la duración del clip: {video}")
    if current >= seconds - 0.05:
        if dest.resolve() != Path(video).resolve():
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(video),
                    "-t",
                    f"{seconds:.3f}",
                    "-an",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    str(dest),
                ],
                check=False,
                capture_output=True,
            )
            if dest.is_file() and dest.stat().st_size > 1000:
                return dest
        return Path(video)
    # Build a forward+reverse cycle, then loop it.
    work = dest.parent / f"{dest.stem}_cycle.mp4"
    result = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(video),
            "-filter_complex",
            "[0:v]reverse[r];[0:v][r]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(work),
        ],
        capture_output=True,
        text=True,
    )
    source = work if result.returncode == 0 and work.is_file() else Path(video)
    loops = max(1, int(seconds / max(_duration(source), 0.2) + 1))
    result = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-stream_loop",
            str(loops),
            "-i",
            str(source),
            "-t",
            f"{seconds:.3f}",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(dest),
        ],
        capture_output=True,
        text=True,
    )
    if work.is_file() and work != dest:
        work.unlink(missing_ok=True)
    if result.returncode != 0 or not dest.is_file():
        raise DirectorError(
            "No pude alargar el clip hasta la duración del audio: "
            + (result.stderr or "")[-300:]
        )
    return dest


def unload_musetalk() -> None:
    try:
        response = requests.post(f"{MUSETALK_URL_DEFAULT}/free", timeout=10)
        if response.status_code >= 400:
            logger.warning(f"MuseTalk /free returned HTTP {response.status_code}")
    except requests.RequestException as exc:
        logger.debug(f"musetalk /free skipped: {exc}")


def ensure_musetalk_server(timeout: float = 20.0) -> str:
    try:
        response = requests.get(f"{MUSETALK_URL_DEFAULT}/health", timeout=2)
        if response.ok:
            return MUSETALK_URL_DEFAULT
    except requests.RequestException:
        pass
    if not MUSETALK_SERVE_SCRIPT.is_file():
        raise DirectorError(f"No encuentro el script de MuseTalk: {MUSETALK_SERVE_SCRIPT}")
    log_path = Path.home() / "Videos/musetalk/server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_handle = open(log_path, "ab")
    subprocess.Popen(
        ["sh", str(MUSETALK_SERVE_SCRIPT)],
        stdout=log_handle,
        stderr=log_handle,
        start_new_session=True,
        cwd=str(Path.home() / "Videos/musetalk"),
    )
    deadline = time.time() + timeout
    last_error = "timeout"
    while time.time() < deadline:
        try:
            response = requests.get(f"{MUSETALK_URL_DEFAULT}/health", timeout=2)
            if response.ok:
                logger.info(f"MuseTalk server ready at {MUSETALK_URL_DEFAULT}")
                return MUSETALK_URL_DEFAULT
            last_error = f"HTTP {response.status_code}"
        except requests.RequestException as exc:
            last_error = str(exc)
        time.sleep(0.5)
    raise DirectorError(
        f"No pude levantar MuseTalk en {MUSETALK_URL_DEFAULT}: {last_error}. Revisá {log_path}"
    )


def _assign_segments_to_clips(
    video_paths: list[str],
    segments: list[dict[str, Any]],
    audio_path: str | Path,
) -> list[tuple[str, Path, float]]:
    """Return (video, audio_file_for_scene, target_seconds) for each clip."""
    pairs: list[tuple[str, Path, float]] = []
    usable = []
    for item in segments:
        duration = float(item.get("duration") or 0.0)
        if duration <= 0 and item.get("end") is not None:
            duration = max(0.0, float(item["end"]) - float(item.get("start") or 0.0))
        path = Path(str(item.get("path") or ""))
        if duration <= 0:
            continue
        usable.append({**item, "duration": duration, "path": path})
    if len(usable) == len(video_paths):
        for video, item in zip(video_paths, usable):
            audio = item["path"] if item["path"].is_file() else Path(audio_path)
            if audio == Path(audio_path) and (item.get("start") or 0) or item.get("end"):
                # slice later if we only have the master file
                pairs.append((video, audio, float(item["duration"])))
            else:
                pairs.append((video, audio, float(item["duration"])))
        return pairs
    # One audio for many clips (or vice versa): split the master sequentially.
    total_audio = _duration(audio_path)
    if total_audio <= 0:
        raise DirectorError("No pude leer la duración del audio para el lip-sync.")
    if len(video_paths) == 1:
        return [(video_paths[0], Path(audio_path), total_audio)]
    cursor = 0.0
    for index, video in enumerate(video_paths):
        remaining_clips = len(video_paths) - index
        remaining_audio = max(0.0, total_audio - cursor)
        if remaining_audio < 0.15:
            break
        clip_len = _duration(video) or (remaining_audio / max(1, remaining_clips))
        length = min(clip_len, remaining_audio)
        length = max(0.4, length) if remaining_audio >= 0.4 else remaining_audio
        pairs.append((video, Path(audio_path), length))
        cursor += length
    return pairs



def _reason_es(code: str, detail: str = "") -> str:
    if code == "musetalk_error":
        return (
            "MuseTalk no pudo sincronizar este clip; "
            "se dejó el plano original alineado al audio."
        )
    return REASON_ES.get(code, REASON_ES["skipped"])


def empty_lipsync_status(total: int = 0) -> dict[str, Any]:
    return {
        "version": 1,
        "updated_at": time.time(),
        "clip_total": total,
        "clips": [],
        "warnings": [],
        "applied": 0,
        "skipped": 0,
        "fallback": 0,
    }


def write_lipsync_status(task_dir: str | Path, status: dict[str, Any]) -> Path:
    status = dict(status)
    status["updated_at"] = time.time()
    clips = status.get("clips") or []
    status["applied"] = sum(1 for item in clips if item.get("status") == "applied")
    status["skipped"] = sum(1 for item in clips if item.get("status") == "skipped")
    status["fallback"] = sum(1 for item in clips if item.get("status") == "fallback")
    path = Path(task_dir) / STATUS_FILENAME
    path.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        from app.services import state as sm

        sm.state.patch_task(
            Path(task_dir).name,
            lipsync_status=status,
            lipsync_warnings=status.get("warnings") or [],
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"could not patch lipsync status into task state: {exc}")
    return path


def load_lipsync_status(task_dir: str | Path) -> dict[str, Any] | None:
    path = Path(task_dir) / STATUS_FILENAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _publish_clip_progress(
    *,
    index: int,
    total: int,
    status: str,
    reason_es: str,
    remaining_attempts: int,
) -> None:
    generation_progress.detail(
        clip_index=index,
        clip_total=total,
        clip_status=status,
        message=reason_es,
        eta_seconds=round(remaining_attempts * _ESTIMATED_SECONDS_PER_CLIP, 1),
    )


def normalize_speaker(name: str) -> str:
    return " ".join(str(name or "").lower().replace("_", " ").replace("-", " ").split())


def is_voice_over_name(name: str) -> bool:
    return normalize_speaker(name) in _VOICE_OVER_NAMES


def _protagonist_keys(protagonists: Iterable[Any] | None) -> set[str]:
    keys: set[str] = set()
    for item in protagonists or []:
        if isinstance(item, dict):
            values = [item.get("slug"), item.get("name")]
        else:
            values = [getattr(item, "slug", None), getattr(item, "name", None)]
        for value in values:
            key = normalize_speaker(str(value or ""))
            if key:
                keys.add(key)
    return keys


def _speaker_matches_protagonist(speaker: str, keys: set[str]) -> bool:
    name = normalize_speaker(speaker)
    if not name or not keys:
        return False
    if name in keys:
        return True
    return any(len(key) >= 3 and (key in name or name in key) for key in keys)


def _clip_skip_reason(
    *,
    speakers: list[str],
    protagonist_keys: set[str],
    mapping_exists: bool,
) -> str | None:
    if speakers and all(is_voice_over_name(name) for name in speakers):
        return "voice_over_only"
    if mapping_exists and speakers and not any(
        _speaker_matches_protagonist(name, protagonist_keys) for name in speakers
    ):
        return "no_protagonist_dialogue"
    return None


def _speakers_for_index(script: str, index: int, scenes: list[dict[str, Any]] | None) -> list[str]:
    if scenes and index - 1 < len(scenes):
        raw = scenes[index - 1].get("speakers")
        if isinstance(raw, list) and raw:
            return [str(item) for item in raw]
    if script:
        try:
            from app.services.director_scenes import scene_dialogue_blocks

            blocks = scene_dialogue_blocks(script)
            if index - 1 < len(blocks):
                return list(blocks[index - 1].get("speakers") or [])
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"could not parse scene speakers: {exc}")
    return []


def clip_has_usable_face(video: str | Path, analyzer=None, *, samples: int = 8) -> bool:
    """Chequeo barato con InsightFace (AntelopeV2). Si el detector falla, no se descarta el clip."""
    try:
        from app.services import director_face

        analyzer = analyzer or director_face._face_analyzer()
        for _, _, frame in director_face._iter_sample_frames(Path(video), max_frames=samples):
            if frame is None:
                continue
            faces = analyzer.get(frame) or []
            height, width = frame.shape[:2]
            frame_area = max(1, width * height)
            for face in faces:
                score = float(getattr(face, "det_score", 0) or 0)
                if score < 0.40:
                    continue
                bbox = getattr(face, "bbox", None)
                if bbox is not None and len(bbox) >= 4:
                    box_w = abs(float(bbox[2]) - float(bbox[0]))
                    box_h = abs(float(bbox[3]) - float(bbox[1]))
                    if box_w < 28 or box_h < 28:
                        continue
                    if (box_w * box_h) < frame_area * 0.004:
                        continue
                return True
        return False
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"pre-chequeo de cara falló ({exc}); se intenta MuseTalk igual")
        return True


def playable_duration(path: str | Path) -> float:
    """Duración realmente reproducible (min(contenedor, fotogramas/fps))."""
    path = Path(path)
    container = _duration(path)
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_frames,avg_frame_rate,duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    frames_seconds = 0.0
    try:
        payload = json.loads(result.stdout or "{}")
        stream = (payload.get("streams") or [{}])[0]
        frames = stream.get("nb_frames")
        rate = str(stream.get("avg_frame_rate") or "")
        if frames not in (None, "N/A", "") and "/" in rate:
            num, den = rate.split("/", 1)
            fps = float(num) / float(den or 1)
            if fps > 0:
                frames_seconds = int(frames) / fps
        elif frames not in (None, "N/A", ""):
            try:
                frames_seconds = float(stream.get("duration") or 0)
            except (TypeError, ValueError):
                frames_seconds = 0.0
    except Exception:
        frames_seconds = 0.0
    values = [value for value in (container, frames_seconds) if value and value > 0]
    return min(values) if values else 0.0


def output_covers_target(path: str | Path, target: float, *, min_ratio: float = 0.8) -> bool:
    if target <= 0:
        return Path(path).is_file()
    return playable_duration(path) >= (target * min_ratio) - 0.05


def mux_aligned_clip(video: str | Path, audio: str | Path, dest: Path, seconds: float) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(video),
            "-i",
            str(audio),
            "-t",
            f"{max(0.2, seconds):.3f}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            "-movflags",
            "+faststart",
            str(dest),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not dest.is_file() or dest.stat().st_size < 1000:
        raise DirectorError(
            "No pude alinear el clip con el audio: " + (result.stderr or "")[-300:]
        )
    return dest


def _aligned_fallback(
    *,
    video: str | Path,
    extended: Path,
    audio_slice: Path,
    dest: Path,
    seconds: float,
) -> Path:
    source = extended if extended.is_file() else Path(video)
    try:
        if not extended.is_file():
            source = extend_video_to_duration(video, dest.parent / "extended.mp4", seconds)
        return mux_aligned_clip(source, audio_slice, dest, seconds)
    except DirectorError as exc:
        logger.warning(f"no pude alinear el fallback de {Path(video).name}: {exc}")
        return Path(video)


def lipsync_clips(
    video_paths: list[str],
    *,
    audio_path: str | Path,
    task_dir: str | Path,
    timeout: int = 600,
    script: str = "",
    scenes: list[dict[str, Any]] | None = None,
    protagonists: Iterable[Any] | None = None,
) -> list[str]:
    """Sincroniza cada clip con su tramo de audio. Un fallo por clip no aborta el video."""
    if not video_paths:
        return video_paths
    audio = Path(audio_path)
    if not audio.is_file():
        raise DirectorError(f"No encuentro el audio para el lip-sync: {audio}")
    dest_dir = Path(task_dir)
    segments = load_audio_segments(dest_dir, audio)
    pairs = _assign_segments_to_clips(video_paths, segments, audio)
    paired_videos = {item[0] for item in pairs}
    total = len(video_paths)
    status = empty_lipsync_status(total)
    write_lipsync_status(dest_dir, status)
    generation_progress.stage("lipsync")

    protagonist_keys = _protagonist_keys(protagonists)
    mapping_exists = False
    if protagonist_keys:
        for index in range(1, total + 1):
            speakers = _speakers_for_index(script, index, scenes)
            if any(_speaker_matches_protagonist(name, protagonist_keys) for name in speakers):
                mapping_exists = True
                break

    analyzer = None
    try:
        from app.services import director_face

        analyzer = director_face._face_analyzer()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"no pude cargar InsightFace para el pre-chequeo: {exc}")

    planned: list[dict[str, Any]] = []
    remaining_attempts = 0
    pair_by_video = {video: (segment_audio, seconds) for video, segment_audio, seconds in pairs}
    for index, video in enumerate(video_paths, start=1):
        speakers = _speakers_for_index(script, index, scenes)
        skip = None
        if video not in pair_by_video:
            skip = "no_audio"
        else:
            skip = _clip_skip_reason(
                speakers=speakers,
                protagonist_keys=protagonist_keys,
                mapping_exists=mapping_exists,
            )
        will_try = skip is None
        if will_try:
            remaining_attempts += 1
        planned.append({
            "index": index,
            "video": video,
            "speakers": speakers,
            "skip": skip,
            "will_try": will_try,
        })

    generation_progress.detail(
        clip_index=0,
        clip_total=total,
        eta_seconds=remaining_attempts * _ESTIMATED_SECONDS_PER_CLIP,
    )

    synced: list[str] = []
    runtime_prepared = False
    server_ready = False
    cursor = 0.0
    try:
        for plan in planned:
            index = plan["index"]
            video = plan["video"]
            record: dict[str, Any] = {
                "index": index,
                "of": total,
                "video": Path(video).name,
                "source": str(video),
                "output": str(video),
                "status": "skipped",
                "reason": plan["skip"] or "skipped",
                "reason_es": "",
                "seconds": _duration(video),
                "speakers": plan["speakers"],
            }

            def _commit(status_name: str, reason: str, output: str, detail: str = "") -> None:
                record["status"] = status_name
                record["reason"] = reason
                record["reason_es"] = _reason_es(reason, detail)
                record["output"] = output
                status["clips"].append(record)
                if status_name in {"skipped", "fallback"} and reason != "no_audio":
                    status["warnings"].append({
                        "code": "lipsync_fallback" if status_name == "fallback" else "lipsync_skipped",
                        "clip": index,
                        "reason": reason,
                        "message": record["reason_es"],
                    })
                write_lipsync_status(dest_dir, status)
                nonlocal remaining_attempts
                if plan["will_try"]:
                    remaining_attempts = max(0, remaining_attempts - 1)
                    plan["will_try"] = False
                _publish_clip_progress(
                    index=index,
                    total=total,
                    status=status_name,
                    reason_es=record["reason_es"],
                    remaining_attempts=remaining_attempts,
                )
                logger.info(f"lip-sync clip {index}/{total}: {status_name} ({record['reason_es']})")

            if plan["skip"]:
                _commit("skipped", plan["skip"], str(video))
                synced.append(str(video))
                # Keep the master-audio cursor in sync with assigned slices
                # even when this clip is not sent to MuseTalk.
                if video in pair_by_video:
                    segment_audio, seconds = pair_by_video[video]
                    if segment_audio.resolve() == audio.resolve() and len(pairs) != 1:
                        cursor += seconds
                continue

            segment_audio, seconds = pair_by_video[video]
            work = dest_dir / f"lipsync_{index:02d}"
            work.mkdir(parents=True, exist_ok=True)
            slice_path = segment_audio
            try:
                if segment_audio.resolve() == audio.resolve() and len(pairs) != 1:
                    slice_path = work / "line.wav"
                    extract_audio_slice(audio, slice_path, cursor, seconds)
                    cursor += seconds
                elif _duration(segment_audio) <= 0:
                    slice_path = work / "line.wav"
                    extract_audio_slice(audio, slice_path, 0.0, seconds)
                target = max(seconds, _duration(slice_path) or seconds)
                record["seconds"] = target
                extended = work / "extended.mp4"
                extend_video_to_duration(video, extended, target)
            except DirectorError as exc:
                _commit("fallback", "musetalk_error", str(video), str(exc))
                synced.append(str(video))
                continue

            aligned_dest = dest_dir / f"{Path(video).stem}_aligned.mp4"
            source_video = extended if extended.is_file() else Path(video)

            if analyzer is not None and not clip_has_usable_face(source_video, analyzer):
                aligned = _aligned_fallback(
                    video=video,
                    extended=extended,
                    audio_slice=slice_path,
                    dest=aligned_dest,
                    seconds=target,
                )
                _commit("skipped", "no_face", str(aligned))
                synced.append(str(aligned))
                continue

            try:
                if not runtime_prepared:
                    unload_ollama_models()
                    unload_chatterbox()
                    free_comfyui_memory()
                    runtime_prepared = True
                if not server_ready:
                    ensure_musetalk_server()
                    server_ready = True
                output = dest_dir / f"{Path(video).stem}_lipsync.mp4"
                logger.info(f"MuseTalk lip-sync clip {index}: {video} + {slice_path} -> {output}")
                response = requests.post(
                    f"{MUSETALK_URL_DEFAULT}/lipsync",
                    json={
                        "video": str(extended if extended.is_file() else video),
                        "audio": str(slice_path),
                        "output": str(output),
                    },
                    timeout=timeout,
                )
                if response.status_code >= 400:
                    raise DirectorError(
                        f"MuseTalk falló (HTTP {response.status_code}): {response.text[:500]}"
                    )
                payload = response.json() if response.content else {}
                if not output.is_file() or output.stat().st_size < 1000:
                    raise DirectorError(f"MuseTalk no escribió el clip: {payload}")
                trimmed = dest_dir / f"{Path(video).stem}_lipsync_trim.mp4"
                audio_len = _duration(slice_path) or target
                result = subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-v",
                        "error",
                        "-i",
                        str(output),
                        "-i",
                        str(slice_path),
                        "-t",
                        f"{audio_len:.3f}",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        "-c:a",
                        "aac",
                        "-shortest",
                        str(trimmed),
                    ],
                    capture_output=True,
                    text=True,
                )
                final = trimmed if result.returncode == 0 and trimmed.is_file() else output
                if not output_covers_target(final, audio_len):
                    raise DirectorError(
                        f"MuseTalk dejó un clip demasiado corto o incompleto "
                        f"({playable_duration(final):.2f}s reproducible de {audio_len:.2f}s)"
                    )
                _commit("applied", "applied", str(final))
                synced.append(str(final))
                logger.info(
                    f"lip-sync clip {index} ready in {final} "
                    f"({playable_duration(final):.2f}s)"
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"lip-sync falló en {Path(video).name}: {exc}")
                aligned = _aligned_fallback(
                    video=video,
                    extended=extended,
                    audio_slice=slice_path,
                    dest=aligned_dest,
                    seconds=target,
                )
                _commit("fallback", "musetalk_error", str(aligned), str(exc))
                synced.append(str(aligned))
    finally:
        if server_ready:
            unload_musetalk()
        if runtime_prepared:
            free_comfyui_memory()
        write_lipsync_status(dest_dir, status)
        logger.info(
            f"lip-sync terminado: aplicados={status['applied']}, "
            f"omitidos={status['skipped']}, fallback={status['fallback']}"
        )
    return synced
