"""Forty requests at once against one Blood backend whose month has room for three.

    SRE_ROOT=... python3 parity/cases/support/race.py

The harness sends one request at a time, so it cannot show that the monthly advisory lock keeps
two requests from spending the same money. Every provider call here times out at an unknown cost,
so its reservation stays: three are admitted (504) and 37 refused (429)."""
import concurrent.futures, runpy, sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.argv = ["parity.py"]
P = runpy.run_path(str(HERE.parents[1] / "parity.py"), run_name="parity")
import openrouter
from openrouter import CATALOGS, endpoint

# A prompt of 5 bytes is bounded by 69 tokens, and 31 tokens of output complete the 100 it may cost.
CATALOGS["m-1"] = lambda m: [endpoint(m, prompt="0.001", completion="0.001", max_completion_tokens=31)]
openrouter.ANSWERS["never"] = lambda b, n: openrouter.error(504)
P["snapshot"]()
backend = P["Backend"]("blood", "race", openrouter.settings(OPENROUTER_MANAGEMENT_API_KEY=openrouter.MANAGEMENT))
try:
    P["psql"](backend.database, "UPDATE resources SET concrete_model = 'acme/m-1', inference_provider = 'acme' WHERE resource_type = 'llm_model'; UPDATE consumption_limit_policies SET monthly_usd_limit = 0.35")
    headers = {"Authorization": "Bearer " + P["ENV"]["INCIDENT_HARNESS_API_KEY"]}
    one = lambda _: backend.send("POST", "/v1/responses", {"model": "triage-agent", "input": "never"}, headers)[0]
    with concurrent.futures.ThreadPoolExecutor(40) as pool:
        answers = Counter(pool.map(one, range(40)))
    held = P["psql"](backend.database, "SELECT count(*), sum(usd_exposure) <= 0.35 FROM consumption_reservations").strip()
finally:
    backend.stop()
    backend.drop()
print(dict(answers), held)
