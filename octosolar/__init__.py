"""Local Victron ESS rule evaluation and recording."""
from pathlib import Path

__version__ = (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="ascii").strip()
