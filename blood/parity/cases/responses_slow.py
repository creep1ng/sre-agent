"""POST /v1/responses against the clock: the provider timeout and the bound of a retry."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "support"))
import openrouter
from harness import ROUTE, ask

AGENT = ENV["INCIDENT_HARNESS_API_KEY"]
SETTINGS = openrouter.settings(OPENROUTER_TIMEOUT_SECONDS="2")
SETUP_SQL = ROUTE.format("acme/m-1", "acme")
# With 2 s for a call, a retry gets what the first attempt and the 1 s pause left: under 1 s.
STEPS = [ask(AGENT, "slow", 504), ask(AGENT, "503 then slow", 504), ask(AGENT, "503 once", 200)]
