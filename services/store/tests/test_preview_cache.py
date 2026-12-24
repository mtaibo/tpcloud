"""Previews live on the files disk (CACHE_DIR); the ones made before that are moved to it."""

import os
import stat

import pytest

from app import media
from app.routes.files import _thumb_cache_path


@pytest.fixture
def moved(tmp_path, monkeypatch):
    old = tmp_path / "data" / "media"
    old.mkdir(parents=True)
    cache = tmp_path / "files" / ".tpcloud-cache"
    monkeypatch.setattr(media, "OLD_MEDIA_DIR", old)
    monkeypatch.setenv("CACHE_DIR", str(cache))
    new = media._media_dir()
    assert new == cache / "media"
    monkeypatch.setattr(media, "MEDIA_DIR", new)
    monkeypatch.setattr(media, "_KEY_ROOTS", [(new, "/app/data/media"), (old, "/app/data/media")])
    return old, new, cache


def test_the_cache_is_only_stores(moved):
    assert stat.S_IMODE(moved[2].stat().st_mode) == 0o700


def test_old_previews_are_found_then_moved_with_their_thumbnails(moved, tmp_path):
    old, new, _ = moved
    video = tmp_path / "clip.mov"
    video.write_bytes(b"video")
    name = media._cache_path(video, "poster1280", "jpg").name
    assert media._cache_path(video, "poster1280", "jpg") == new / name
    (old / name).write_bytes(b"poster")
    os.utime(old / name, (1_700_000_000, 1_700_000_000))
    (old / "half.tmp.mp4").write_bytes(b"x")

    before = media._cache_path(video, "poster1280", "jpg")
    assert before == old / name
    thumb = _thumb_cache_path(before, 200)
    media.move_old_cache(grace=0)
    after = media._cache_path(video, "poster1280", "jpg")
    assert after == new / name and after.read_bytes() == b"poster"
    assert _thumb_cache_path(after, 200) == thumb, "its thumbnails would be made again"
    assert not old.exists()
    assert [f.name for f in new.iterdir()] == [name]
    media.move_old_cache(grace=0)  # nothing left to do


def test_without_room_nothing_is_touched(moved, monkeypatch):
    old, new, _ = moved
    (old / "a.jpg").write_bytes(b"x")
    monkeypatch.setattr(media.shutil, "disk_usage", lambda _: type("U", (), {"free": 1024})())
    media.move_old_cache(grace=0)
    assert (old / "a.jpg").exists() and not list(new.iterdir())


def test_a_disk_it_cant_write_to_falls_back(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("CACHE_DIR", str(tmp_path / "file" / "cache"))
    assert media._media_dir() == media.OLD_MEDIA_DIR
