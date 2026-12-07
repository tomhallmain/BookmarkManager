"""AppInfoCache against the per-test app data dir."""
import json
import os

import pytest

from bookmarks_manager.persistence.app_info_cache import AppInfoCache, CACHE_FILENAME


@pytest.fixture
def cache_file(tmp_path):
    return tmp_path / "app_data" / CACHE_FILENAME


def test_values_survive_a_restart(cache_file):
    cache = AppInfoCache()
    cache.set("browser", "Chrome")
    cache.set("threshold", 0.6)

    assert cache.store() is True

    restarted = AppInfoCache()
    assert restarted.get("browser") == "Chrome"
    assert restarted.get("threshold") == 0.6
    assert restarted.get("missing", "default") == "default"


def test_unchanged_cache_is_not_written(cache_file):
    cache = AppInfoCache()

    assert cache.store(only_if_changed=True) is None
    assert not cache_file.exists()

    cache.set("key", 1)
    assert cache.store(only_if_changed=True) is True
    cache.set("key", 1)  # same value
    assert not cache.has_changes


def test_remove_drops_the_key():
    cache = AppInfoCache()
    cache.set("key", None)

    assert cache.remove("key")
    assert not cache.remove("key")
    assert cache.get("key", "absent") == "absent"


def test_wiped_cache_is_not_stored(cache_file):
    cache = AppInfoCache()
    cache.set("key", 1)
    cache.store()
    cache.wipe_instance()

    assert cache.store() is None
    assert AppInfoCache().get("key") == 1


def test_failed_write_keeps_the_old_file(cache_file, monkeypatch):
    cache = AppInfoCache()
    cache.set("key", 1)
    cache.store()
    cache.set("key", 2)

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    assert cache.store() is False

    assert json.loads(cache_file.read_text(encoding="utf-8"))["info"] == {"key": 1}
    assert cache.has_changes
    assert [p.name for p in cache_file.parent.iterdir() if p.suffix == ".tmp"] == []


def test_broken_file_falls_back_to_backup(cache_file):
    cache = AppInfoCache()
    cache.set("key", "good")
    cache.store()
    AppInfoCache()  # loading the main file copies it to the first backup
    cache_file.write_text("{ broken", encoding="utf-8")

    assert AppInfoCache().get("key") == "good"


def test_wrong_structure_is_rejected(cache_file):
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps({"info": ["not", "a", "dict"]}), encoding="utf-8")

    cache = AppInfoCache()

    assert cache.get("info") is None
    cache.set("key", 1)  # still usable


def test_backups_are_rotated_and_capped(cache_file):
    cache = AppInfoCache()
    cache.set("key", 1)
    cache.store()
    for _ in range(AppInfoCache.NUM_BACKUPS + 2):
        AppInfoCache()

    backups = sorted(p.name for p in cache_file.parent.iterdir() if ".bak" in p.name)
    assert len(backups) == AppInfoCache.NUM_BACKUPS
