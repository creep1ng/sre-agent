"""A provider 503 that took over 5 s is not retried, though the 8 s timeout leaves room for it."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "support"))
import openrouter
from harness import ROUTE, ask

SETTINGS = openrouter.settings(OPENROUTER_TIMEOUT_SECONDS="8")
SETUP_SQL = ROUTE.format("acme/m-1", "acme")
STEPS = [ask(ENV["INCIDENT_HARNESS_API_KEY"], "late 503", 503)]
