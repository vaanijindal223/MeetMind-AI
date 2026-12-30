"""Configuration loading (env vars + .env + Streamlit secrets). No hardcoded keys."""
from __future__ import annotations
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env")
except Exception:
    pass

_SECRETS_OK = None  # probed once: st.secrets may be unavailable (local dev / no secrets set)

def _get(key, default=""):
    global _SECRETS_OK
    if _SECRETS_OK is None:
        try:
            import streamlit as st
            _ = dict(st.secrets)  # raises in bare mode / when no secrets configured
            _SECRETS_OK = True
        except Exception:
            _SECRETS_OK = False
    if _SECRETS_OK:
        try:
            import streamlit as st
            if key in st.secrets:
                return str(st.secrets[key])
        except Exception:
            pass
    return os.getenv(key, default)

def get_config() -> dict:
    return {
        "app_name": _get("APP_NAME", "MeetMind AI"),
        "app_env": _get("APP_ENV", "development"),
        "google_api_key": _get("GOOGLE_API_KEY", ""),
        "gemini_model": _get("GEMINI_MODEL", "gemini-3.5-flash-lite"),  # 2.5-flash retired (404) per Google error 2026-12-30
        "embedding_model": _get("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001"),
        "mcp_mode": _get("MCP_MODE", "mock").lower(),  # mock|real|local_json (legacy) — canonicalised in mcp_client
        "mcp_timeout": float(_get("MCP_TIMEOUT_SEC", "30") or 30),
        "public_demo": _get("PUBLIC_DEMO", "false").lower() in ("1", "true", "yes"),
        "kept_mcp_url": _get("KEPT_MCP_URL", ""),
        "kept_mcp_transport": _get("KEPT_MCP_TRANSPORT", ""),
        "kept_mcp_token": _get("KEPT_MCP_TOKEN", ""),
        "database_path": str(BASE_DIR / _get("DATABASE_PATH", "./data/meetmind.db").replace("./", "")),
        "chroma_path": str(BASE_DIR / _get("CHROMA_PATH", "./data/chroma").replace("./", "")),
        "chunk_size": int(_get("CHUNK_SIZE", "400") or 400),
        "chunk_overlap": int(_get("CHUNK_OVERLAP", "60") or 60),
        "top_k": int(_get("TOP_K", "5") or 5),
        "max_retries": int(_get("MAX_RETRIEVAL_RETRIES", "1") or 1),
        "log_level": _get("LOG_LEVEL", "INFO"),
        "sample_meetings_path": str(BASE_DIR / "data" / "sample_meetings.json"),
    }

CONFIG = get_config()

def is_public_demo() -> bool:
    """Live public-demo flag (checks CONFIG dict mutations AND current env so
    Streamlit reruns and tests observe changes immediately)."""
    if CONFIG.get("public_demo"):
        return True
    return os.getenv("PUBLIC_DEMO", "").strip().lower() in ("1", "true", "yes")

def has_gemini_key() -> bool:
    return bool(CONFIG.get("google_api_key"))

def validate_config() -> list[str]:
    warnings = []
    if not CONFIG["google_api_key"]:
        warnings.append("GOOGLE_API_KEY not set — app runs in extractive/local-embedding mode (no Gemini calls).")
    if CONFIG["mcp_mode"] in ("real", "real_kept") and not CONFIG["kept_mcp_url"]:
        warnings.append("MCP_MODE=real but KEPT_MCP_URL is empty — configure real Kept MCP endpoint.")
    return warnings
