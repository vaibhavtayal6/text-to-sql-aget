"""Checkpoint 9 tests: URL parsing and download guards (no network)."""

import pytest

from sources import SourceError, _pick, _safe_copy, parse


@pytest.mark.parametrize("url,kind,ref", [
    ("https://huggingface.co/datasets/scikit-learn/iris", "huggingface", "scikit-learn/iris"),
    ("huggingface.co/datasets/owner/name/tree/main", "huggingface", "owner/name"),
    ("https://www.kaggle.com/datasets/uciml/iris", "kaggle", "uciml/iris"),
    ("https://www.kaggle.com/datasets/uciml/iris/data", "kaggle", "uciml/iris"),
    ("https://raw.githubusercontent.com/a/b/main/data/sales.csv", "direct",
     "https://raw.githubusercontent.com/a/b/main/data/sales.csv"),
])
def test_parse(url, kind, ref):
    source = parse(url)
    assert (source.kind, source.ref) == (kind, ref)


@pytest.mark.parametrize("url", [
    "http://huggingface.co/datasets/a/b",          # not https
    "https://169.254.169.254/latest/meta-data.csv",  # cloud metadata: SSRF
    "https://localhost:8000/data.csv",
    "https://example.com/data.csv",                # unknown host
    "https://raw.githubusercontent.com/a/b/main/script.py",  # not a data file
    "https://www.kaggle.com/competitions/titanic",
])
def test_parse_rejects(url):
    with pytest.raises(SourceError):
        parse(url)


def test_pick_enforces_limits():
    assert _pick([("a.csv", 10), ("README.md", 5), ("b.parquet", 10)], 100) == ["a.csv", "b.parquet"]
    with pytest.raises(SourceError, match="limit"):
        _pick([("a.csv", 200)], 100)
    with pytest.raises(SourceError, match="No loadable"):
        _pick([("a.json", 1)], 100)
    with pytest.raises(SourceError, match="data files"):
        _pick([(f"{i}.csv", 1) for i in range(50)], 100)


def test_safe_copy_dedupes_names(tmp_path):
    (tmp_path / "x").mkdir(), (tmp_path / "y").mkdir(), (tmp_path / "out").mkdir()
    for d in "xy":
        (tmp_path / d / "train.csv").write_text("a\n1\n")
    taken = set()
    names = [_safe_copy(tmp_path / d / "train.csv", tmp_path / "out", taken).name for d in "xy"]
    assert names == ["train.csv", "train_2.csv"]
