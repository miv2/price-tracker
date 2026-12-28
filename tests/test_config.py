"""config.json 로딩 테스트."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tracker.config import DEFAULT_SOURCE_URL, Config, ConfigError, load_config


def write_config(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def test_missing_file_uses_defaults(tmp_path: Path):
    config = load_config(tmp_path / "config.json")
    assert config == Config()
    assert config.source_url == DEFAULT_SOURCE_URL


def test_empty_object_uses_same_defaults(tmp_path: Path):
    path = write_config(tmp_path, {})
    assert load_config(path) == Config()


def test_reads_all_options(tmp_path: Path):
    path = write_config(
        tmp_path,
        {
            "source_url": "https://example.com/event",
            "exclude_keywords": ["제모", "  "],
            "bulk_change_threshold": 20,
            "min_items_ratio": 0.8,
            "timeout_seconds": 10,
            "retries": 1,
            "retry_delay_seconds": 0,
            "repo_url": "https://github.com/example/price-tracker/",
        },
    )
    config = load_config(path)
    assert config.source_url == "https://example.com/event"
    assert config.exclude_keywords == ("제모",)
    assert config.bulk_change_threshold == 20
    assert config.min_items_ratio == 0.8
    assert config.timeout_seconds == 10
    assert config.retries == 1
    assert config.repo_url == "https://github.com/example/price-tracker"


@pytest.mark.parametrize(
    "data",
    [
        {"source_url": "ftp://example.com"},
        {"exclude_keywords": "제모"},
        {"bulk_change_threshold": 0},
        {"min_items_ratio": 0},
        {"min_items_ratio": 1.5},
        {"timeout_seconds": 0},
        {"retries": -1},
        {"retry_delay_seconds": -1},
        {"retries": "3"},
        {"repo_url": "not-a-url"},
    ],
)
def test_invalid_values_raise(tmp_path: Path, data: dict):
    path = write_config(tmp_path, data)
    with pytest.raises(ConfigError):
        load_config(path)


def test_invalid_json_raises(tmp_path: Path):
    path = tmp_path / "config.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_reads_renames_as_aliases(tmp_path: Path):
    path = write_config(
        tmp_path,
        {
            "renames": [
                {
                    "category": "리제반",
                    "from": "리제반PN 1cc",
                    "to_category": "비타란",
                    "to": "비타란 1cc",
                },
                {"category": "스킨케어", "from": "플라필 or 밀크필 1회", "to": "플라필 1회"},
            ]
        },
    )
    config = load_config(path)
    assert config.renames[0].from_category == "리제반"
    assert config.renames[0].to_category == "비타란"
    assert config.aliases == {
        ("리제반", "리제반PN 1cc"): ("비타란", "비타란 1cc"),
        ("스킨케어", "플라필 or 밀크필 1회"): ("스킨케어", "플라필 1회"),
    }
    assert Config().aliases == {}


@pytest.mark.parametrize(
    "renames",
    [
        "not-a-list",
        ["not-an-object"],
        [{"category": "A", "from": "old", "to_category": "B"}],
        [{"category": "A", "from": "old", "to": "new", "to_category": 1}],
        [{"category": "A", "from": "", "to": "new"}],
        [{"category": "A", "from": "same", "to": "same"}],
        [
            {"category": "A", "from": "old", "to": "new"},
            {"category": "A", "from": "old", "to": "other"},
        ],
    ],
)
def test_invalid_renames_raise(tmp_path: Path, renames: object):
    path = write_config(tmp_path, {"renames": renames})
    with pytest.raises(ConfigError):
        load_config(path)
