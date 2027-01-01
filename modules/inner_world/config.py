"""Her life is on unless hive_config.json says "inner_world": {"enabled": false}.

Every other grant in that section still needs its own explicit entry."""
import logging


def inner_world_enabled() -> bool:
    """A configuration that cannot be read or understood leaves her home off."""
    try:
        from modules.hive.config import load_config, readable

        section = load_config().get("inner_world", {})
        return readable() and isinstance(section, dict) and section.get("enabled", True) is True
    except Exception as e:  # noqa: BLE001 - config must never break startup
        logging.getLogger("inner_world").debug("Inner world stays off: %s", e)
        return False
