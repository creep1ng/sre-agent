#!/bin/bash
set -Eeuo pipefail
# Dedicated-host E2E witness for issue #45. Requires the isolated demo/gateway
# stack, /opt/sre-agent/.env, and root access to Docker and MCP netns counters.
# Emits only sanitized JSON; all credential-bearing environment remains private.
install -d -m 0700 /opt/issue45-private /opt/issue45-evidence
install -d -m 0755 /opt/issue45-evidence-stage
cd /opt/sre-agent
export DEMO_STATE_DIR=/opt/sre-agent/.demo-state
set -a; source .env; set +a
mcp_pid="$(docker inspect -f '{{.State.Pid}}' grafana-mcp)"
netrx() { python3 - "$mcp_pid" <<'PY'
from pathlib import Path
import sys
lines=Path('/proc/'+sys.argv[1]+'/net/dev').read_text().splitlines()[2:]
print(sum(int(line.split(':',1)[1].split()[0]) for line in lines if line.split(':',1)[0].strip()!='lo'))
PY
}
coord="$(mktemp -d /opt/issue45-private/correlated.XXXXXX)"
chown 1000:1000 "$coord"
chmod 0700 "$coord"
trap 'rm -rf "$coord" "${stage:-}"' EXIT
cat > "$coord/coordinated.mjs" <<'JS'
import {access,writeFile} from 'node:fs/promises';
import {runProbe,fetchJson} from '/source/scripts/demo_mcp_gateway_probe.mjs';
const restrictedToken=process.env.RESTRICTED_HARNESS_API_KEY;
let intercepted=0;
const request=async args=>{
  if(args.method==='POST' && args.url.endsWith('/v1/mcp/tools/query_prometheus') && args.token===restrictedToken){
    intercepted++;
    await writeFile('/source/barrier/ready','ready\n');
    const deadline=Date.now()+60000;
    while(Date.now()<deadline){
      try{await access('/source/barrier/go');break;}catch{await new Promise(resolve=>setTimeout(resolve,100));}
    }
    if(Date.now()>=deadline) throw new Error('denied_barrier_timeout');
  }
  return fetchJson(args);
};
const report=await runProbe({gatewayUrl:'http://api:8000',humanToken:process.env.DEMO_HUMAN_API_KEY,restrictedToken,request});
process.stdout.write(JSON.stringify(report)+'\n');
process.exitCode=intercepted===1 && report.status==='pending' ? 2 : 1;
JS
chmod 0644 "$coord/coordinated.mjs"
initial="$(netrx)"
set +e
docker compose --env-file .env -p issue45-gateway -f compose.yaml -f compose.mcp.yaml run --pull never --rm --no-deps -e DEMO_HUMAN_API_KEY -e RESTRICTED_HARNESS_API_KEY -v "$coord:/source/barrier:rw" -v "$coord/coordinated.mjs:/source/coordinated.mjs:ro" harness node /source/coordinated.mjs > /opt/issue45-evidence/gateway-correlated-pending.json 2>/var/log/issue45-correlated-stderr.log &
probe_pid=$!
set -e
ready=0
for i in $(seq 1 600); do
  if test -f "$coord/ready"; then ready=1; break; fi
  if ! kill -0 "$probe_pid" 2>/dev/null; then break; fi
  sleep 0.1
done
if test "$ready" -ne 1; then
  set +e; wait "$probe_pid"; rc=$?; set -e
  printf 'barrier_not_reached probe_exit=%s\n' "$rc"
  sed -n '1,15p' /var/log/issue45-correlated-stderr.log
  exit 1
fi
before="$(netrx)"
if test "$before" -le "$initial"; then
  printf 'counter_positive_control_failed initial=%s before=%s\n' "$initial" "$before"
  touch "$coord/go"
  set +e; wait "$probe_pid"; set -e
  exit 1
fi
touch "$coord/go"
set +e
wait "$probe_pid"
rc=$?
set -e
after="$(netrx)"
printf 'probe_exit=%s initial_rx=%s before_denied_rx=%s after_denied_rx=%s\n' "$rc" "$initial" "$before" "$after"
test "$rc" -eq 2
python3 - "$initial" "$before" "$after" <<'PY'
import json,sys
from pathlib import Path
initial,before,after=map(int,sys.argv[1:])
assert before>initial, 'counter not positive-controlled'
report=json.loads(Path('/opt/issue45-evidence/gateway-correlated-pending.json').read_text())
assert report['status']=='pending' and report['denied']['http_status']==403
rid=report['denied']['request_id']
assert isinstance(rid,str) and len(rid)==36
w={'kind':'upstream-counter','source':'grafana-mcp-netns-rx-bytes','request_id':rid,'before':before,'after':after}
Path('/opt/issue45-evidence/gateway-correlated-witness.json').write_text(json.dumps(w)+'\n')
print(json.dumps({'request_id':rid,'metric_status':report['metric']['http_status'],'log_status':report['logs']['http_status'],'denied_status':report['denied']['http_status'],'positive_control_rx_delta':before-initial,'denied_rx_delta':after-before,'witness':w}))
PY
stage="$(mktemp -d /opt/issue45-evidence-stage/correlated.XXXXXX)"
chmod 0755 "$stage"
install -m 0644 /opt/issue45-evidence/gateway-correlated-pending.json "$stage/pending.json"
install -m 0644 /opt/issue45-evidence/gateway-correlated-witness.json "$stage/witness.json"
set +e
docker compose --env-file .env -p issue45-gateway -f compose.yaml -f compose.mcp.yaml run --pull never --rm --no-deps -v "$stage:/source/evidence:ro" harness node /source/scripts/demo_mcp_gateway_probe.mjs --reconcile /source/evidence/pending.json --witness /source/evidence/witness.json > /opt/issue45-evidence/gateway-correlated-final.json 2>/var/log/issue45-correlated-reconcile-stderr.log
reconcile_rc=$?
set -e
printf 'reconcile_exit=%s\n' "$reconcile_rc"
cat /opt/issue45-evidence/gateway-correlated-final.json
test "$reconcile_rc" -eq 0
rid="$(python3 -c 'import json; print(json.load(open("/opt/issue45-evidence/gateway-correlated-pending.json"))["denied"]["request_id"])')"
docker exec issue45-gateway-db-1 psql -U sre_agent -d sre_agent -Atc "select operation||':'||stage||':'||outcome||':'||response_status from audit_events where correlation->>'request_id'='${rid}'" | sed 's/^/audit=/'
