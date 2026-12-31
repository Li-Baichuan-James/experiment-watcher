"""A local, read-only probe. Run from an empty demo directory."""
from pathlib import Path

print("complete" if Path(".demo-complete").is_file() else "running")
