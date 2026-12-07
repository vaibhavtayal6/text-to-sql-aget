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

    # --- LLM (CP4) ----------------------------------------------------------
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


settings = Settings()


if __name__ == "__main__":
    print(settings)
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
