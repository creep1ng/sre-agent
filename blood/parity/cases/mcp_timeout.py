"""A tool call over 30 s is a 504. The bound is fixed, so this case takes a minute."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "support"))
import grafana
import harness

harness.wait_longer()
SETTINGS = {"GRAFANA_MCP_ENDPOINT": grafana.start(["ok"]), "MCP_GRAFANA_SERVER_TOKEN": grafana.TOKEN}
SETUP_SQL = grafana.OWNER
STEPS = [grafana.metrics(ENV["DEMO_HUMAN_API_KEY"], "slow", 504)]
