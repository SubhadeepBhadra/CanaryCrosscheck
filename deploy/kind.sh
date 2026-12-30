#!/usr/bin/env bash
# All kubectl commands use a fresh kubeconfig created just for this process.
set -euo pipefail
cd "$(dirname "$0")/.."
case "${1:-serve}" in
  serve|test) ;;
  *) echo "Usage: bash deploy/kind.sh [serve|test]" >&2; exit 2 ;;
esac
for tool in docker kind kubectl python; do command -v "$tool" >/dev/null; done
dir="$(mktemp -d)"
export KUBECONFIG="$dir/config"
cluster="crosscheck-$RANDOM-$$"
forward=""
created=0
cleanup() {
  if [ -n "$forward" ]; then kill "$forward" 2>/dev/null || true; fi
  if [ "$created" = 1 ]; then kind delete cluster --name "$cluster"; fi
  rm -f "$KUBECONFIG" "$dir/forward.log"
  rmdir "$dir" || true
}
trap cleanup EXIT
docker build -t crosscheck:lab .
kind create cluster --name "$cluster" --wait 120s
created=1
kind load docker-image crosscheck:lab --name "$cluster"
test "$(kubectl config current-context)" = "kind-$cluster"
kubectl apply -f deploy/lab.yaml
if [ "${1:-serve}" = test ]; then
  kubectl set env deployment/crosscheck --containers=candidate LAB_RESTART_ONCE=1 LAB_DELAY_TIMEOUT=1
  kubectl set env deployment/crosscheck --containers=stable LAB_DELAY_TIMEOUT=1
fi
if ! kubectl rollout status deployment/crosscheck --timeout=240s; then
  kubectl describe pod -l app=crosscheck
  kubectl logs deploy/crosscheck --all-containers=true --tail=30 || true
  exit 1
fi
kubectl port-forward --address 127.0.0.1 deployment/crosscheck 8000 9090 16686 8101 8102 >"$dir/forward.log" 2>&1 &
forward=$!
for attempt in {1..30}; do
  if grep -q "Forwarding from 127.0.0.1:8102" "$dir/forward.log"; then break; fi
  if ! kill -0 "$forward"; then cat "$dir/forward.log"; exit 1; fi
  sleep 1
done
grep -q "Forwarding from 127.0.0.1:8102" "$dir/forward.log"
echo "Open http://127.0.0.1:8000 for the lab, :9090 for Prometheus and :16686 for Jaeger."
if [ "${1:-serve}" = test ]; then
  # Verify a real process exit and kubelet recovery before sending any orders.
  kubectl get pods -l app=crosscheck -o json | python -c '
import json, sys
pods = json.load(sys.stdin)["items"]
candidate = next(c for p in pods if not p["metadata"].get("deletionTimestamp")
                 for c in p["status"]["containerStatuses"] if c["name"] == "candidate")
assert candidate["restartCount"] == 1 and candidate["ready"], candidate
assert candidate["lastState"]["terminated"]["exitCode"] == 30, candidate
print("Candidate restarted once after controlled exit and passed readiness")
'
  python -m scripts.cluster_smoke
  kubectl exec -i deployment/crosscheck -c investigator -- python - < scripts/fault_lab.py
else
  wait "$forward"
fi
