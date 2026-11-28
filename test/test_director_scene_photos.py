import json
from pathlib import Path

import numpy as np
import pytest

from app.services import director_scene_photos as photos


SCRIPT = """[Escena 1: El callejón]
Arbolito: Che, acá no hay nadie.

Empresario: Esto es una trampa.

VOZ EN OFF: Mientras tanto, en la cueva.

Robin: Batman, mirá esto.
Batman: Ya lo vi.

La ciudad queda en silencio.
"""


def _write_png(path: Path, color=(10, 80, 200), size=(80, 40)) -> Path:
    import cv2

    width, height = size
    image = np.zeros((height, width, 3), dtype=np.uint8)
    image[:, :] = color
    path.parent.mkdir(parents=True, exist_ok=True)
    assert cv2.imwrite(str(path), image)
    return path


def test_scene_photo_slots_use_blank_line_blocks():
    slots = photos.scene_photo_slots(SCRIPT)
    assert [slot["index"] for slot in slots] == [1, 2, 3, 4, 5]
    assert slots[0]["first_line"].startswith("Arbolito:")
    assert "trampa" in slots[1]["first_line"]
    assert slots[2]["first_line"].startswith("VOZ EN OFF")
    assert not slots[0]["first_line"].lower().startswith("[escena")


def test_resolve_scene_photo_wins_over_background(tmp_path: Path):
    bg = _write_png(tmp_path / "background.jpg", color=(1, 2, 3))
    scene = _write_png(tmp_path / "scene_02.png", color=(9, 8, 7))
    photos.save_manifest(
        tmp_path,
        {"background": bg.name, "scenes": {"2": scene.name}},
    )
    path, kind = photos.resolve_scene_photo(tmp_path, 2)
    assert kind == "scene"
    assert path == scene
    path, kind = photos.resolve_scene_photo(tmp_path, 1)
    assert kind == "background"
    assert path == bg
    assert photos.resolve_scene_photo(tmp_path, 9)[1] == "background"
    empty = tmp_path / "empty"
    empty.mkdir()
    assert photos.resolve_scene_photo(empty, 1) == (None, None)


def test_save_upload_and_summary(tmp_path: Path):
    one = photos.save_upload(
        data=_write_png(tmp_path / "src1.png").read_bytes(),
        filename="street.png",
        folder=tmp_path,
        scene_index=1,
    )
    photos.save_upload(
        data=_write_png(tmp_path / "src3.png", color=(4, 5, 6)).read_bytes(),
        filename="cave.jpg",
        folder=tmp_path,
        scene_index=3,
    )
    photos.save_upload(
        data=_write_png(tmp_path / "srcb.png", color=(7, 7, 7)).read_bytes(),
        filename="bg.webp.png",
        folder=tmp_path,
        background=True,
    )
    assert one.name == "scene_01.png"
    assert photos.summary_text(tmp_path) == (
        "escenas 1 y 3, y un fondo global (se usa en las que no tienen foto propia)"
    )
    photos.clear_photo(folder=tmp_path, scene_index=1)
    photos.clear_photo(folder=tmp_path, scene_index=3)
    assert photos.summary_text(tmp_path) == "fondo global (todas las escenas)"
    photos.clear_photo(folder=tmp_path, background=True)
    assert photos.summary_text(tmp_path) == ""


def test_prepare_first_frame_cover_crops_to_aspect(tmp_path: Path):
    source = _write_png(tmp_path / "wide.png", color=(0, 255, 0), size=(400, 100))
    dest = tmp_path / "framed.png"
    saved = photos.prepare_first_frame(source, dest, 352, 640)
    import cv2

    image = cv2.imread(str(saved), cv2.IMREAD_COLOR)
    assert image is not None
    assert image.shape[1] == 352
    assert image.shape[0] == 640
    # Cover of a very wide green image into portrait should stay green in the crop.
    assert int(image[:, :, 1].mean()) > 200


def test_materialize_copies_into_task_dir(tmp_path: Path, monkeypatch):
    session = tmp_path / "session"
    session.mkdir()
    photos.save_upload(
        data=_write_png(session / "in.png").read_bytes(),
        filename="in.png",
        folder=session,
        scene_index=4,
    )
    task_root = tmp_path / "task"
    monkeypatch.setattr(photos, "task_photos_dir", lambda _tid: task_root)
    dest = photos.materialize_for_task("fake-task", session_dir=session)
    assert dest == task_root
    assert (dest / "scene_04.png").is_file()
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["scenes"]["4"] == "scene_04.png"
    path, kind = photos.resolve_scene_photo(dest, 4)
    assert kind == "scene"
    assert path is not None and path.is_file()
