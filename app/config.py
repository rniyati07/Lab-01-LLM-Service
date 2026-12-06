"""Centralized configuration for the LLM service."""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


# Load local environment variables.
# Existing system variables take precedence for cloud deployment.
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)


def required_env(name: str) -> str:
    """Retrieve a required environment variable."""
    value = os.getenv(name, "").strip()

    if not value:
        raise ValueError(f"Missing environment variable: {name}")

    return value


def positive_int(name: str, default: int) -> int:
    """Retrieve and validate a positive integer setting."""
    value = int(os.getenv(name, str(default)))

    if value <= 0:
        raise ValueError(f"{name} must be positive")

    return value


@dataclass(frozen=True)
class ProviderConfig:
    """Configuration for an individual LLM provider."""

    name: str
    base_url: str
    model: str
    api_key: str = field(repr=False)


# Provider order determines the fallback priority.
PROVIDERS = (
    ProviderConfig(
        name="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        model=required_env("GEMINI_MODEL"),
        api_key=required_env("GEMINI_API_KEY"),
    ),
    ProviderConfig(
        name="groq",
        base_url="https://api.groq.com/openai/v1",
        model=required_env("GROQ_MODEL"),
        api_key=required_env("GROQ_API_KEY"),
    ),
    ProviderConfig(
        name="nvidia",
        base_url="https://integrate.api.nvidia.com/v1",
        model=required_env("NVIDIA_MODEL"),
        api_key=required_env("NVIDIA_API_KEY"),
    ),
)


# Request configuration
CONNECT_TIMEOUT_SECONDS = positive_int("CONNECT_TIMEOUT_SECONDS", 5)
FIRST_TOKEN_TIMEOUT_SECONDS = positive_int("FIRST_TOKEN_TIMEOUT_SECONDS", 15)
PROVIDER_TIMEOUT_SECONDS = positive_int("PROVIDER_TIMEOUT_SECONDS", 30)
REQUEST_TIMEOUT_SECONDS = positive_int("REQUEST_TIMEOUT_SECONDS", 75)

MAX_INPUT_CHARS = positive_int("MAX_INPUT_CHARS", 3000)
CHAT_MAX_TOKENS = positive_int("CHAT_MAX_TOKENS", 512)
EXTRACT_MAX_TOKENS = positive_int("EXTRACT_MAX_TOKENS", 256)
MAX_CONCURRENT_REQUESTS = positive_int("MAX_CONCURRENT_REQUESTS", 2)

# Cache configuration
CACHE_MAX_SIZE = positive_int("CACHE_MAX_SIZE", 256)
CACHE_TTL_SECONDS = positive_int("CACHE_TTL_SECONDS", 1800)

# Logging configuration
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# Browser origins are opt-in and matched exactly by CORSMiddleware.
CORS_ALLOWED_ORIGINS = tuple(
    origin.strip()
    for origin in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
)
if any(
    not re.fullmatch(r"https?://(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]+)?", origin)
    for origin in CORS_ALLOWED_ORIGINS
):
    raise ValueError("CORS_ALLOWED_ORIGINS must contain exact origins without paths or wildcards.")
