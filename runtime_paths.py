"""Project data root; frozen app assets live next to GevLive.exe, never in _MEIPASS."""
from pathlib import Path
import sys
ROOT=Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
