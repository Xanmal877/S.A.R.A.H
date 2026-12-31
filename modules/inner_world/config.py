"""Opt-in from hive_config.json ("inner_world": {"enabled": true}); off by default."""
import logging


def inner_world_enabled() -> bool:
    try:
        from modules.hive.config import load_config

        section = load_config().get("inner_world")
        return isinstance(section, dict) and section.get("enabled") is True
    except Exception as e:  # noqa: BLE001 - config must never break startup
        logging.getLogger("inner_world").debug("Inner world stays off: %s", e)
        return False
