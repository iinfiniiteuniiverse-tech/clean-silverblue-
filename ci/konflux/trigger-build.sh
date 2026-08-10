#!/usr/bin/env bash
# SECURITY WARNING: This script runs with access to KONFLUX_TOKEN.
# Any modifications must be carefully reviewed.
set -euxo pipefail

: "${KONFLUX_API_SERVER:?}" "${KONFLUX_TOKEN:?}" "${KONFLUX_NAMESPACE:?}"
: "${PIPELINERUN_FILE:?}"

oc login --token="${KONFLUX_TOKEN}" --server="${KONFLUX_API_SERVER}" >/dev/null

cat "${PIPELINERUN_FILE}"

run_name=$(oc create -f "${PIPELINERUN_FILE}" -o jsonpath='{.metadata.name}')

# Derive PipelineRun URL from API server
# api.kflux-fedora-01... → konflux-ui.apps.kflux-fedora-01...
console_base=$(echo "${KONFLUX_API_SERVER}" | sed -E 's|https://api\.([^:]+)(:[0-9]+)?|https://konflux-ui.apps.\1|')
application=$(yq '.metadata.labels["appstudio.openshift.io/application"]' "${PIPELINERUN_FILE}")
run_url="${console_base}/ns/${KONFLUX_NAMESPACE}/applications/${application}/pipelineruns/${run_name}"

echo
echo -e "PipelineRun URL: ${run_url}\n\n"
tkn pipelinerun logs "${run_name}" -n "${KONFLUX_NAMESPACE}" -f 2>&1 || true

# Wait for PipelineRun completion by polling its status.
# This serves as a fallback in case the tkn logs stream disconnects
# (e.g., network issues, build outliving the watch).
echo "Waiting for PipelineRun to complete..."
while true; do
  status=$(oc get "pipelinerun/${run_name}" -n "${KONFLUX_NAMESPACE}" \
    -o jsonpath='{.status.conditions[?(@.type=="Succeeded")].status}' 2>/dev/null)

  case "${status}" in
    True)
      echo "PipelineRun succeeded"
      exit 0
      ;;
    False)
      echo "PipelineRun failed:"
      oc get "pipelinerun/${run_name}" -n "${KONFLUX_NAMESPACE}" \
        -o jsonpath='{.status.conditions[?(@.type=="Succeeded")].message}'
      exit 1
      ;;
    *)
      sleep 10
      ;;
  esac
done
