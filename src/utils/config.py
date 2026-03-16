"""Configuration loader for the Global Issue Scanner.

Loads settings from YAML configuration and environment variables,
providing a singleton Settings object with attribute-style access.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import yaml
from dotenv import load_dotenv


# Resolve project root (two levels up from this file)
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
DEFAULT_CONFIG_PATH = CONFIG_DIR / "settings.yaml"
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"


class _AttrDict(dict):
    """Dictionary subclass that supports attribute-style access.

    Nested dicts are recursively converted so that
    ``settings.claude_api.model`` works as expected.
    """

    def __getattr__(self, key: str) -> Any:
        try:
            value = self[key]
        except KeyError:
            raise AttributeError(
                f"Settings has no attribute '{key}'"
            ) from None
        if isinstance(value, dict) and not isinstance(value, _AttrDict):
            value = _AttrDict(value)
            self[key] = value
        return value

    def __setattr__(self, key: str, value: Any) -> None:
        self[key] = value

    def __delattr__(self, key: str) -> None:
        try:
            del self[key]
        except KeyError:
            raise AttributeError(
                f"Settings has no attribute '{key}'"
            ) from None


class Settings(_AttrDict):
    """Singleton settings object loaded from YAML and .env files.

    Usage::

        from src.utils.config import settings
        model = settings.claude_api.model
        key = get_api_key("NEWSAPI_KEY")
    """

    _instance: Optional[Settings] = None

    def __new__(cls, *args: Any, **kwargs: Any) -> Settings:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    @classmethod
    def reset(cls) -> None:
        """Reset the singleton (useful for testing)."""
        cls._instance = None


def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge *override* into *base*, returning the result."""
    merged = base.copy()
    for key, value in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_settings(
    config_path: str | Path | None = None,
    env_path: str | Path | None = None,
    override: dict[str, Any] | None = None,
) -> Settings:
    """Load configuration from YAML and environment variables.

    Parameters
    ----------
    config_path:
        Path to the YAML configuration file.  Defaults to
        ``config/settings.yaml`` relative to the project root.
    env_path:
        Path to the ``.env`` file.  Defaults to ``.env`` in the
        project root.  If the file does not exist it is silently
        skipped.
    override:
        Optional dictionary of values that take precedence over the
        YAML file.

    Returns
    -------
    Settings
        A singleton :class:`Settings` instance with attribute access.
    """
    config_path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    env_path = Path(env_path) if env_path else DEFAULT_ENV_PATH

    # Load environment variables from .env (does not overwrite existing vars)
    load_dotenv(dotenv_path=env_path, override=False)

    # Load YAML configuration
    if not config_path.exists():
        raise FileNotFoundError(
            f"Configuration file not found: {config_path}"
        )

    with open(config_path, "r", encoding="utf-8") as fh:
        raw: dict[str, Any] = yaml.safe_load(fh) or {}

    if override:
        raw = _deep_merge(raw, override)

    # Inject computed paths as absolutes
    if "database" in raw and "path" in raw["database"]:
        db_path = Path(raw["database"]["path"])
        if not db_path.is_absolute():
            raw["database"]["path"] = str(PROJECT_ROOT / db_path)

    if "output" in raw and "path" in raw["output"]:
        out_path = Path(raw["output"]["path"])
        if not out_path.is_absolute():
            raw["output"]["path"] = str(PROJECT_ROOT / out_path)

    instance = Settings(raw)
    return instance


def get_api_key(name: str) -> str:
    """Retrieve an API key from environment variables.

    Parameters
    ----------
    name:
        The environment variable name (e.g. ``"NEWSAPI_KEY"``).

    Returns
    -------
    str
        The API key value.

    Raises
    ------
    EnvironmentError
        If the variable is not set or is empty.
    """
    value = os.environ.get(name, "").strip()
    if not value:
        raise EnvironmentError(
            f"Required API key '{name}' is not set. "
            f"Add it to your .env file or export it as an environment variable."
        )
    return value


# Module-level convenience: import and use directly.
# Lazy-loaded on first access.
_settings: Settings | None = None


def get_settings() -> Settings:
    """Return the global settings singleton, loading if necessary."""
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


# Allow ``from src.utils.config import settings``
settings = None  # Will be lazily loaded; prefer get_settings() for safety.
