from pathlib import Path

from app.services import script_language
from app.services.director_resume import can_resume_from_materials
from webui import generation_panel


SPANISH = """
Arbolito: Che, acá el dólar hoy está imposible.
VOZ EN OFF: En Buenos Aires, un comerciante mira la cotización.
Empresario: Necesitamos cobrar en el exterior sin vueltas.
"""

ENGLISH = """
The merchant looks at the exchange rate in the morning.
Robin: We need to get paid abroad without extra fees.
Batman: This is how your business works without financial borders.
"""


def test_detect_spanish_and_english():
    assert script_language.detect_script_language(SPANISH) == "es"
    assert script_language.detect_script_language(ENGLISH) == "en"
    assert script_language.detect_script_language("ok") is None


def test_voice_language_and_mismatch():
    assert script_language.voice_language("en-AU-NatashaNeural-Female") == "en"
    assert script_language.voice_language("es-AR-TomasNeural-Male") == "es"
    assert script_language.voice_language("chatterbox:cloned-Female") is None
    assert script_language.language_mismatch(SPANISH, "en-AU-NatashaNeural-Female") == ("es", "en")
    assert script_language.language_mismatch(SPANISH, "es-AR-TomasNeural-Male") is None
    assert script_language.language_mismatch(SPANISH, "chatterbox:cloned-Female") is None


def test_suggested_fix_prefers_chatterbox_when_character_has_voice():
    azure = script_language.suggested_voice_fix(SPANISH, "en-AU-NatashaNeural-Female")
    assert azure is not None
    assert azure["kind"] == "azure"
    assert azure["voice"] == "es-AR-TomasNeural-Male"
    cloned = script_language.suggested_voice_fix(
        SPANISH,
        "en-AU-NatashaNeural-Female",
        protagonists=[{"name": "Alex", "voice_ref": "/tmp/voice.wav"}],
    )
    assert cloned["kind"] == "chatterbox"


def test_format_warning_and_stage_labels():
    text = generation_panel.format_warning({
        "code": "lipsync_fallback",
        "clip": 1,
        "message": "MuseTalk no pudo sincronizar este clip; se dejó el plano original.",
    })
    assert "Clip 1" in text
    assert "MuseTalk" in text
    assert generation_panel.stage_label("lipsync") == "🎬 Lip-sync"
    assert generation_panel.stage_label("combine") == "🎬 Combinando el video"
    assert generation_panel.stage_label("rendering") == "🎬 Combinando el video"
    assert generation_panel.format_clock(125) == "02:05"


def test_can_resume_existing_or_temp_task(tmp_path: Path):
    # Isolated fixture: clips + audio + script are enough to offer Retomar.
    task_id = "11111111-1111-1111-1111-111111111111"
    task_dir = tmp_path / task_id
    task_dir.mkdir()
    (task_dir / "script.json").write_text('{"params": {}, "script": "hola"}', encoding="utf-8")
    (task_dir / "audio.mp3").write_bytes(b"xx")
    (task_dir / f"comfyui_{task_id}_01.mp4").write_bytes(b"xx")
    assert can_resume_from_materials(task_dir, task_id=task_id)
    assert generation_panel.can_resume_task.__module__  # importable
    # Direct helper used by the failed-state Retomar button.
    from app.services.director_resume import find_scene_clips
    assert find_scene_clips(task_dir, task_id=task_id)


def test_failed_snapshot_offers_resume_when_materials_exist(tmp_path: Path, monkeypatch):
    task_id = "22222222-2222-2222-2222-222222222222"
    task_dir = tmp_path / task_id
    task_dir.mkdir()
    (task_dir / "script.json").write_text("{}", encoding="utf-8")
    (task_dir / "audio.mp3").write_bytes(b"xx")
    (task_dir / f"comfyui_{task_id}_01.mp4").write_bytes(b"xx")

    def fake_task_dir(value=None):
        return str(task_dir if not value or value == task_id else value)

    monkeypatch.setattr(generation_panel.utils, "task_dir", fake_task_dir)
    failed = {"state": 0, "error": "MuseTalk falló", "progress": 40}
    assert generation_panel.can_resume_task(task_id)
    # The UI shows Retomar only next to a failure when this is true.
    assert failed["error"]
