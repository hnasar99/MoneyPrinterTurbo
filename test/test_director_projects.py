from pathlib import Path

import numpy as np
import pytest

from app.services import director_projects as projects
from app.services import director_scene_photos as photos


@pytest.fixture
def root(tmp_path, monkeypatch):
    folder = tmp_path / "projects"
    folder.mkdir()
    monkeypatch.setattr(projects, "projects_root", lambda: folder)
    monkeypatch.setattr(projects, "ensure_seed_projects", lambda: None)
    return folder


def _png(path: Path, color=(20, 80, 180)):
    import cv2

    image = np.zeros((40, 60, 3), dtype=np.uint8)
    image[:, :] = color
    path.parent.mkdir(parents=True, exist_ok=True)
    assert cv2.imwrite(str(path), image)
    return path


def test_save_load_roundtrip(root, tmp_path):
    photo_dir = tmp_path / "session_photos"
    photos.save_upload(
        data=_png(tmp_path / "s1.png").read_bytes(),
        filename="s1.png",
        folder=photo_dir,
        scene_index=2,
    )
    snapshot = {
        "script": "Escena uno.\n\nEscena dos.",
        "keywords": "lluvia, ciudad",
        "bible_file": "bibles/example.toml",
        "bible_inline": "title = 'demo'\n",
        "cast_mode": "generic",
        "protagonists": "alex-smoke",
        "lip_sync": True,
        "scene_durations": '[{"term": "a", "seconds": 8}]',
        "params": {
            "video_subject": "Demo",
            "video_script": "Escena uno.\n\nEscena dos.",
            "video_aspect": "9:16",
            "voice_name": "es-AR-TomasNeural-Male",
            "subtitle_enabled": True,
            "bgm_type": "random",
        },
    }
    created = projects.create_project("Fluuix Demo", snapshot, photos_dir=photo_dir)
    assert created["slug"] == "fluuix-demo"
    assert (root / "fluuix-demo" / "project.toml").is_file()
    assert (root / "fluuix-demo" / "photos" / "scene_02.png").is_file()

    loaded = projects.load_project("fluuix-demo")
    assert loaded["name"] == "Fluuix Demo"
    assert "Escena dos." in loaded["script"]
    assert loaded["keywords"] == "lluvia, ciudad"
    assert loaded["protagonists"] == "alex-smoke"
    assert loaded["lip_sync"] is True
    assert loaded["params"]["voice_name"] == "es-AR-TomasNeural-Male"
    assert loaded["params"]["video_aspect"] == "9:16"
    assert loaded["bible_inline"].startswith("title")


def test_register_version_and_status(root, tmp_path, monkeypatch):
    project = projects.create_project("Prueba versiones")
    task_id = "11111111-2222-3333-4444-555555555555"
    task_dir = tmp_path / "tasks" / task_id
    task_dir.mkdir(parents=True)
    (task_dir / "script.json").write_text('{"script": "hola", "params": {}}', encoding="utf-8")
    (task_dir / "audio.mp3").write_bytes(b"ID3")
    # Scene clip naming used by can_resume_from_materials.
    (task_dir / f"comfyui_{task_id}_01.mp4").write_bytes(b"\x00\x00")
    monkeypatch.setattr(projects, "existing_task_dir", lambda tid: task_dir if tid == task_id else None)
    monkeypatch.setattr(projects, "video_duration", lambda _p: 12.5)
    monkeypatch.setattr(projects, "lipsync_summary", lambda _tid: "1 fallback")
    monkeypatch.setattr(projects, "find_final_video", lambda _d: None)

    version = projects.register_version(project["slug"], task_id)
    assert version["id"] == "v1"
    assert version["status"] == projects.STATUS_PARTIAL
    assert version["can_resume"] is True

    final = task_dir / "final-1.mp4"
    final.write_bytes(b"\x00\x00")
    monkeypatch.setattr(projects, "find_final_video", lambda _d: final)
    again = projects.register_version(project["slug"], task_id)
    assert again["id"] == "v1"  # same task is not a new version
    assert again["status"] == projects.STATUS_DONE
    assert again["duration"] == 12.5
    assert again["lipsync_summary"] == "1 fallback"

    second = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    other = tmp_path / "tasks" / second
    other.mkdir()
    monkeypatch.setattr(projects, "existing_task_dir", lambda tid: other if tid == second else task_dir)
    monkeypatch.setattr(projects, "find_final_video", lambda d: final if Path(d) == task_dir else None)
    v2 = projects.register_version(project["slug"], second)
    assert v2["id"] == "v2"
    loaded = projects.load_project(project["slug"])
    assert [item["id"] for item in loaded["versions"]] == ["v1", "v2"]


def test_duplicate_copies_settings_and_photos(root, tmp_path):
    photo_dir = tmp_path / "photos"
    photos.save_upload(
        data=_png(tmp_path / "bg.png", color=(1, 2, 3)).read_bytes(),
        filename="bg.png",
        folder=photo_dir,
        background=True,
    )
    original = projects.create_project(
        "Original",
        {
            "script": "Hola",
            "keywords": "uno",
            "protagonists": "",
            "cast_mode": "institutional",
            "lip_sync": False,
            "params": {"video_aspect": "16:9", "voice_name": "es-AR-TomasNeural-Male"},
        },
        photos_dir=photo_dir,
    )
    # Pretend a version exists without needing a real task.
    original["versions"] = [
        {
            "id": "v1",
            "task_id": "deadbeef-0000-0000-0000-000000000000",
            "status": "terminado",
            "created_at": projects.now_iso(),
            "final_mp4": "final-1.mp4",
            "duration": 3,
            "lipsync_summary": "",
        }
    ]
    projects.write_project(original)

    cloned = projects.duplicate_project(original["slug"])
    assert cloned["slug"] != original["slug"]
    assert cloned["name"] == "Original (copia)"
    assert cloned["script"] == "Hola"
    assert cloned["cast_mode"] == "institutional"
    assert cloned["params"]["voice_name"] == "es-AR-TomasNeural-Male"
    assert (root / cloned["slug"] / "photos" / "background.png").is_file()
    assert cloned["versions"][0]["task_id"] == "deadbeef-0000-0000-0000-000000000000"
    # Original is untouched.
    assert projects.load_project(original["slug"])["name"] == "Original"


def test_import_task_as_project(root, tmp_path, monkeypatch):
    task_id = "0d4adc30-f965-425c-8cc1-d1d288a3d1f8"
    task_dir = tmp_path / "task"
    task_dir.mkdir()
    (task_dir / "script.json").write_text(
        '{"script": "corto", "params": {"video_aspect": "9:16", "voice_name": "en-AU-NatashaNeural-Female"}}',
        encoding="utf-8",
    )
    final = task_dir / "final-1.mp4"
    final.write_bytes(b"\x00\x00")
    script = tmp_path / "fluuix_batman.txt"
    script.write_text("[Escena 1]\nArbolito: hola\n", encoding="utf-8")
    keywords = tmp_path / "kw.txt"
    keywords.write_text("lluvia neon\n", encoding="utf-8")
    monkeypatch.setattr(projects, "existing_task_dir", lambda tid: task_dir if tid == task_id else None)
    monkeypatch.setattr(projects, "video_duration", lambda _p: 85.83)
    monkeypatch.setattr(projects, "lipsync_summary", lambda _tid: "4 fallback, 1 omitido")
    monkeypatch.setattr(projects, "extract_thumbnail", lambda *_a, **_k: False)

    first = projects.import_fluuix_batman(
        script_path=script,
        keywords_path=keywords,
    )
    assert first is not None
    assert first["name"] == "Fluuix Batman"
    assert first["slug"] == "fluuix-batman"
    assert "Arbolito:" in first["script"]
    assert first["keywords"] == "lluvia neon"
    assert first["versions"][0]["id"] == "v1"
    assert first["versions"][0]["task_id"] == task_id
    assert first["versions"][0]["status"] == projects.STATUS_DONE
    assert first["protagonists"] == "alex-smoke"

    # Idempotent: still a single v1.
    again = projects.import_fluuix_batman(script_path=script, keywords_path=keywords)
    assert len(again["versions"]) == 1
