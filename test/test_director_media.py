import os
from pathlib import Path

from webui import director_media


def test_is_safe_task_path_rejects_traversal(tmp_path, monkeypatch):
    tasks = tmp_path / "storage" / "tasks"
    task = tasks / "abcd"
    task.mkdir(parents=True)
    video = task / "final-1.mp4"
    video.write_bytes(b"abc")
    secret = tmp_path / "secret.mp4"
    secret.write_bytes(b"nope")
    monkeypatch.setattr("app.utils.utils.task_dir", lambda: str(tasks))

    assert director_media.is_safe_task_path(video, is_file=True)
    assert director_media.resolve_task_video(video) == video.resolve()
    assert director_media.resolve_task_video(secret) is None
    assert director_media.resolve_task_video(tasks / "abcd" / ".." / ".." / "secret.mp4") is None
    assert director_media.is_safe_task_path(task, is_file=False)
    assert not director_media.is_safe_task_path(task, is_file=True)


def test_storage_display_path(tmp_path, monkeypatch):
    tasks = tmp_path / "storage" / "tasks"
    folder = tasks / "task-id"
    folder.mkdir(parents=True)
    monkeypatch.setattr("app.utils.utils.task_dir", lambda: str(tasks))
    display = director_media.storage_display_path(folder)
    expected = os.path.join(".", "storage", "tasks", "task-id")
    # Function prefixes ./storage/ + relpath from parent of tasks (= storage's parent)
    # relpath(folder, tmp_path) == storage/tasks/task-id, then ./storage/storage/...?
    # toast helper uses dirname(task_dir()) as parent, so parent is tmp_path/storage
    # rel = tasks/task-id, display = ./storage/tasks/task-id
    assert display.replace("\\", "/") == "./storage/tasks/task-id"
    assert expected.replace("\\", "/") == "./storage/tasks/task-id"
