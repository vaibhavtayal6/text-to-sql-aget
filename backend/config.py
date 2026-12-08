"""Central configuration.

Why one settings object?
    Every tunable value (paths, LLM model, safety limits) lives in ONE place.
    Code never hard-codes them, and any value can be overridden with an
    environment variable or a `.env` file without touching code (12-factor).

Why a frozen dataclass and not a dict?
    - Typos fail loudly (`settings.db_pth` -> AttributeError).
    - `frozen=True`: nothing can mutate config at runtime by accident
      (e.g. the agent loosening its own row limit).

Run `python config.py` to print the active settings and verify your Gemini key.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

_HERE = Path(__file__).resolve().parent
# Reads KEY=value lines from .env into os.environ (real env vars win).
# Secrets stay out of code and out of git (.env is in .gitignore).
load_dotenv(_HERE / ".env")


@dataclass(frozen=True)
class Settings:
    # --- data (CP1) ---------------------------------------------------------
    db_path: Path = Path(os.getenv("T2S_DB_PATH", _HERE / "warehouse.db"))

    # --- query safety / cost guards (CP2) -----------------------------------
    # Max rows returned to the agent. The LLM needs a sample to reason about,
    # not 1M rows; huge results also blow up the context window and the bill.
    max_rows: int = int(os.getenv("T2S_MAX_ROWS", "200"))
    # Wall-clock budget per query; enforced INSIDE SQLite, so it really stops.
    query_timeout_s: float = float(os.getenv("T2S_QUERY_TIMEOUT_S", "5"))
    # Static guard: reject before running if the plan estimates more row
    # visits than this (catches accidental cartesian products instantly).
    max_scan_rows: int = int(os.getenv("T2S_MAX_SCAN_ROWS", "10000000"))
    # Prompt-injected or runaway-generated SQL text gets rejected above this size.
    max_sql_chars: int = int(os.getenv("T2S_MAX_SQL_CHARS", "20000"))

    # --- LLM (CP4, CP8) -----------------------------------------------------
    # "gemini" (cloud API) or "ollama" (a model on THIS machine: no data leaves it).
    llm_provider: str = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    # Ollama serves an OpenAI-compatible API, so LM Studio / llama.cpp / vLLM work too.
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:7b")
    # repr=False: printing `settings` (in logs, tracebacks) never leaks the key.
    gemini_api_key: str | None = field(default=os.getenv("GEMINI_API_KEY"), repr=False)
    # Flash-Lite: fast (~1 s/step) and cheap, and it handles this task well. For harder
    # analytical questions try GEMINI_MODEL=gemini-3.8-flash (slower; was overloaded when we tested).
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    # Tried in order when the main model is overloaded (503/504) or over quota (429).
    # Models DO go down; a fallback chain keeps the app answering.
    gemini_fallback_models: tuple[str, ...] = tuple(
        m.strip() for m in os.getenv("GEMINI_FALLBACK_MODELS", "gemini-3.1-flash-lite,gemini-3.5-flash").split(",")
        if m.strip())

    # --- schema retrieval (CP3) ---------------------------------------------
    # Max tables handed to the LLM per question (join "bridge" tables may add a few).
    schema_top_k: int = int(os.getenv("T2S_SCHEMA_TOP_K", "3"))
    # Used for semantic table search when a key is set; lexical search works without it.
    gemini_embed_model: str = os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")

    # --- tools + agent loop (CP4, CP5) --------------------------------------
    # Rows of a query result shown to the LLM. The UI still gets all max_rows;
    # the model only needs enough to write its answer.
    tool_preview_rows: int = int(os.getenv("T2S_TOOL_PREVIEW_ROWS", "50"))
    # Stop conditions: the loop ends at the FIRST one hit. The LLM never decides alone.
    agent_max_steps: int = int(os.getenv("T2S_AGENT_MAX_STEPS", "8"))             # LLM calls
    agent_max_failures: int = int(os.getenv("T2S_AGENT_MAX_FAILURES", "4"))       # consecutive tool errors
    agent_max_tokens: int = int(os.getenv("T2S_AGENT_MAX_TOKENS", "200000"))      # spend budget per question
    agent_timeout_s: float = float(os.getenv("T2S_AGENT_TIMEOUT_S", "180"))       # wall clock per question

    # --- app: history + URL import (CP9, CP10) --------------------------------
    # Chats, and one warehouse per chat, live here (gitignored).
    data_dir: Path = Path(os.getenv("T2S_DATA_DIR", _HERE / "data"))
    max_download_mb: int = int(os.getenv("T2S_MAX_DOWNLOAD_MB", "300"))
    max_table_rows: int = int(os.getenv("T2S_MAX_TABLE_ROWS", "2000000"))   # bigger files are truncated on load
    # Public demo protection: questions per user per hour (0 = unlimited).
    max_questions_per_hour: int = int(os.getenv("T2S_MAX_QUESTIONS_PER_HOUR", "0"))
    # Guests (no account) get a smaller budget: they cost API quota but can't be contacted.
    guest_questions_per_hour: int = int(os.getenv("T2S_GUEST_QUESTIONS_PER_HOUR", "20"))
    guests_per_ip_per_hour: int = int(os.getenv("T2S_GUESTS_PER_IP_PER_HOUR", "20"))

    # --- API + accounts (CP12) -------------------------------------------------
    session_days: float = float(os.getenv("T2S_SESSION_DAYS", "14"))
    # True in production (HTTPS): the browser then sends the session cookie only over TLS.
    cookie_secure: bool = os.getenv("T2S_COOKIE_SECURE", "false").lower() == "true"
    # Only needed when the browser calls the API directly (no Next.js proxy in between).
    cors_origins: tuple[str, ...] = tuple(o.strip() for o in os.getenv(
        "T2S_CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip())
    chats_page_size: int = int(os.getenv("T2S_CHATS_PAGE_SIZE", "20"))   # "show last N, load more"


settings = Settings()


def ollama_models(timeout: float = 2.0) -> list[str] | None:
    """Models installed in the local Ollama, or None if it isn't running."""
    import requests

    try:
        response = requests.get(f"{settings.ollama_base_url}/api/tags", timeout=timeout)
        response.raise_for_status()
    except requests.RequestException:
        return None
    return sorted(m["name"] for m in response.json().get("models", []))


if __name__ == "__main__":
    print(settings)
    local = ollama_models()
    if local is None:
        print(f"Ollama: not reachable at {settings.ollama_base_url} (install: https://ollama.com/download)")
    else:
        status = "OK" if settings.ollama_model in local else f"NOT PULLED - run: ollama pull {settings.ollama_model}"
        print(f"Ollama: running. model '{settings.ollama_model}': {status}\n  installed: {', '.join(local) or '-'}")
    if settings.llm_provider == "ollama":
        raise SystemExit(0)
    if not settings.gemini_api_key:
        raise SystemExit("GEMINI_API_KEY is not set: copy .env.example to .env and paste your key.")
    from google import genai  # imported here so the rest of the project doesn't need it at import time

    client = genai.Client(api_key=settings.gemini_api_key)
    models = list(client.models.list())

    def usable(action: str) -> list[str]:
        return sorted(m.name.removeprefix("models/") for m in models if action in (m.supported_actions or []))

    print("Gemini key works.")
    for label, configured, action, env in [("chat", settings.gemini_model, "generateContent", "GEMINI_MODEL"),
                                           ("embedding", settings.gemini_embed_model, "embedContent", "GEMINI_EMBED_MODEL")]:
        names = usable(action)
        status = "OK" if configured in names else f"NOT AVAILABLE for this key - set {env}"
        print(f"  {label} model '{configured}': {status}\n    available: {', '.join(names)}")
