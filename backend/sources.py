"""Checkpoint 9 - load a dataset from a URL (Kaggle, Hugging Face, or a direct file link).

    python sources.py https://huggingface.co/datasets/<owner>/<name>    # download + list files
    python main.py --url https://www.kaggle.com/datasets/<owner>/<slug> "question"

Downloading from the internet is the riskiest input this app has. So, the same
rule as guard.py applies: the code decides, with hard limits checked BEFORE work:
  * only known hosts (no fetching internal addresses such as http://localhost:8080 or
    cloud metadata endpoints = no SSRF on a hosted demo);
  * a size cap (checked from file listings up front where the host allows it);
  * a cap on the number of files, and only file types we can load;
  * file names reduced to their base name (no ../../ path tricks).
The downloaded files then go through the SAME database.ingest as an upload.
"""

from __future__ import annotations

import argparse
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from config import settings
from database import SUPPORTED_SUFFIXES

MAX_FILES = 20
DIRECT_HOSTS = {"raw.githubusercontent.com", "gist.githubusercontent.com", "huggingface.co"}


class SourceError(ValueError):
    """The URL is not supported, too big, or has no loadable files. Message is user-facing."""


@dataclass(frozen=True)
class Source:
    kind: str      # "huggingface" | "kaggle" | "direct"
    ref: str       # repo id, dataset handle, or the URL itself
    label: str     # short human name, shown in the UI and chat history


def parse(url: str) -> Source:
    """Recognise a dataset URL. Pure function: no network, so it's fully unit-tested."""
    url = url.strip()
    parsed = urlparse(url if "://" in url else f"https://{url}")
    if parsed.scheme != "https":
        raise SourceError("Only https:// links are supported.")
    host = (parsed.hostname or "").lower().removeprefix("www.")
    parts = [p for p in parsed.path.split("/") if p]

    if host == "huggingface.co" and len(parts) >= 3 and parts[0] == "datasets" and "resolve" not in parts:
        repo = f"{parts[1]}/{parts[2]}"
        return Source("huggingface", repo, f"HF: {repo}")
    if host == "kaggle.com" and len(parts) >= 3 and parts[0] == "datasets":
        handle = f"{parts[1]}/{parts[2]}"
        return Source("kaggle", handle, f"Kaggle: {handle}")
    if host in DIRECT_HOSTS and Path(parsed.path).suffix.lower() in SUPPORTED_SUFFIXES:
        return Source("direct", parsed.geturl(), f"File: {Path(parsed.path).name}")
    raise SourceError(
        "Unsupported link. Use a Hugging Face dataset (huggingface.co/datasets/owner/name), "
        "a Kaggle dataset (kaggle.com/datasets/owner/name), or a direct .csv/.xlsx/.parquet link "
        f"on {', '.join(sorted(DIRECT_HOSTS))}.")


def _pick(names_sizes: list[tuple[str, int]], max_bytes: int) -> list[str]:
    """Choose the loadable files and enforce the caps BEFORE downloading."""
    files = [(n, s) for n, s in names_sizes if Path(n).suffix.lower() in SUPPORTED_SUFFIXES]
    if not files:
        raise SourceError(f"No loadable files found (need {', '.join(sorted(SUPPORTED_SUFFIXES))}).")
    if len(files) > MAX_FILES:
        raise SourceError(f"This dataset has {len(files)} data files; the limit is {MAX_FILES}.")
    total = sum(s for _, s in files)
    if total > max_bytes:
        raise SourceError(f"Dataset is {total / 1e6:.0f} MB; the limit is {max_bytes / 1e6:.0f} MB.")
    return [n for n, _ in files]


def _safe_copy(src: Path, dest_dir: Path, taken: set[str]) -> Path:
    name = Path(src.name).name
    stem, n = Path(name).stem, 1
    while name in taken:  # two files called train.csv in different folders
        n += 1
        name = f"{stem}_{n}{Path(src.name).suffix}"
    taken.add(name)
    dest = dest_dir / name
    shutil.copyfile(src, dest)
    return dest


def _huggingface(repo: str, dest: Path, max_bytes: int) -> list[Path]:
    from huggingface_hub import HfApi, hf_hub_download
    from huggingface_hub.errors import HfHubHTTPError

    api = HfApi()
    try:
        entries = [e for e in api.list_repo_tree(repo, repo_type="dataset", recursive=True)
                   if getattr(e, "size", None) is not None]
    except HfHubHTTPError as e:
        raise SourceError(f"Could not open Hugging Face dataset '{repo}': {e}") from e
    wanted = _pick([(e.path, e.size) for e in entries], max_bytes)
    taken: set[str] = set()
    return [_safe_copy(Path(hf_hub_download(repo, f, repo_type="dataset")), dest, taken) for f in wanted]


def _kaggle(handle: str, dest: Path, max_bytes: int) -> list[Path]:
    import kagglehub  # uses KAGGLE_USERNAME / KAGGLE_KEY (or ~/.kaggle/kaggle.json) if present

    try:
        folder = Path(kagglehub.dataset_download(handle))
    except Exception as e:
        raise SourceError(f"Could not download Kaggle dataset '{handle}': {e}. Public datasets may need "
                          "KAGGLE_USERNAME and KAGGLE_KEY in .env (kaggle.com -> Settings -> API).") from e
    found = [p for p in folder.rglob("*") if p.is_file()]
    # Kaggle has no cheap size listing, so the cap is checked after download, before loading.
    wanted = set(_pick([(str(p), p.stat().st_size) for p in found], max_bytes))
    taken: set[str] = set()
    return [_safe_copy(p, dest, taken) for p in found if str(p) in wanted]


def _direct(url: str, dest: Path, max_bytes: int) -> list[Path]:
    import requests

    target = dest / Path(urlparse(url).path).name
    try:
        with requests.get(url, stream=True, timeout=30, allow_redirects=False) as r:
            r.raise_for_status()
            size = 0
            with target.open("wb") as f:
                for chunk in r.iter_content(1 << 20):
                    size += len(chunk)
                    if size > max_bytes:  # stream + count: never trust Content-Length alone
                        raise SourceError(f"File is larger than the {max_bytes / 1e6:.0f} MB limit.")
                    f.write(chunk)
    except requests.RequestException as e:
        raise SourceError(f"Download failed: {e}") from e
    return [target]


def download(url: str, dest: Path, *, max_mb: int = settings.max_download_mb) -> tuple[Source, list[Path]]:
    """Download the dataset behind `url` into `dest`. Returns (source, local files)."""
    source = parse(url)
    dest.mkdir(parents=True, exist_ok=True)
    fetch = {"huggingface": _huggingface, "kaggle": _kaggle, "direct": _direct}[source.kind]
    return source, fetch(source.ref, dest, max_mb * 1_000_000)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download a dataset from Kaggle / Hugging Face / a direct link.")
    parser.add_argument("url")
    parser.add_argument("--to", type=Path, default=settings.data_dir / "downloads")
    args = parser.parse_args()
    folder = args.to / re.sub(r"\W+", "_", parse(args.url).ref)
    source, files = download(args.url, folder)
    print(f"{source.label}: {len(files)} file(s)")
    for f in files:
        print(f"  {f}  ({f.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
