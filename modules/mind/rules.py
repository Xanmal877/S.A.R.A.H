"""The data of what she keeps (keep.json), read once."""
import json
from pathlib import Path

RULES = json.loads(Path(__file__).with_name("keep.json").read_text(encoding="utf-8"))
