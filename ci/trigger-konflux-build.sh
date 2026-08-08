#!/usr/bin/env bash
set -euxo pipefail

: "${KONFLUX_API_SERVER:?}" "${KONFLUX_TOKEN:?}" "${KONFLUX_NAMESPACE:?}"
: "${KONFLUX_APPLICATION:?}" "${KONFLUX_COMPONENT:?}"
: "${KONFLUX_SERVICE_ACCOUNT:?}" "${GIT_URL:?}"
: "${TARGET_BRANCH:?}" "${FORGEJO_SHA:?}"
: "${OUTPUT_IMAGE:?}" "${VARIANT:?}"
: "${FORGEJO_PR_NUMBER:=}"  # Optional, empty if not a PR

oc login --token="${KONFLUX_TOKEN}" --server="${KONFLUX_API_SERVER}" >/dev/null

# Render template
rendered=$(envsubst < pipelinerun-template.yaml)

# Not a PR: remove PR-specific fields and edit some others
if [[ -z "${FORGEJO_PR_NUMBER}" ]]; then
  rendered=$(echo "${rendered}" | yq '
    del(.metadata.annotations["build.appstudio.redhat.com/pull_request_number"]) |
    del(.spec.params[] | select(.name == "image-expires-after")) |
    (.spec.params[] | select(.name == "output-image") | .value) |= sub(":on-pr-", ":") |
    .metadata.annotations["build.appstudio.redhat.com/cancel-in-progress"] = "false" |
    .metadata.generateName |= sub("-on-pr-", "-on-push-")
  ')
fi

echo "${rendered}"

# Create the PipelineRun and get its name
run_name=$(echo "${rendered}" | oc create -f - -o jsonpath='{.metadata.name}')

# Follow logs with timeout (in case PipelineRun fails before pods are created)
timeout 60 tkn pipelinerun logs "${run_name}" -n "${KONFLUX_NAMESPACE}" -f 2>&1 || true

# tkn reconnects across TaskRun pods as they appear; if the stream drops
# (network blip, build outliving the watch) fall through to oc wait below
# rather than treating a closed log stream as failure.
echo "Waiting for PipelineRun to complete..."
while true; do
  status=$(oc get "pipelinerun/${run_name}" -n "${KONFLUX_NAMESPACE}" \
    -o jsonpath='{.status.conditions[?(@.type=="Succeeded")].status}' 2>/dev/null)

  case "${status}" in
    True)
      echo "PipelineRun succeeded"
      tkn pipelinerun logs "${run_name}" -n "${KONFLUX_NAMESPACE}" 2>&1
      exit 0
      ;;
    False)
      echo "PipelineRun failed:"
      oc get "pipelinerun/${run_name}" -n "${KONFLUX_NAMESPACE}" \
        -o jsonpath='{.status.conditions[?(@.type=="Succeeded")].message}'
      tkn pipelinerun logs "${run_name}" -n "${KONFLUX_NAMESPACE}" 2>&1
      exit 1
      ;;
    *)
      # Still running or unknown, wait and retry
      sleep 10
      ;;
  esac
done
