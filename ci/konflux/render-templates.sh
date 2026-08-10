#!/usr/bin/env bash
# Render PipelineRun templates for all variants
set -euxo pipefail

: "${KONFLUX_NAMESPACE:?}" "${GIT_URL:?}" "${TARGET_BRANCH:?}"
: "${FORGEJO_SHA:?}"
: "${FORGEJO_PR_NUMBER:=}"  # Optional, empty if not a PR

mkdir -p rendered-templates

# Get variants from justfile
variants=$(just list-variants)

for variant in ${variants}; do
  export VARIANT="${variant}"
  export KONFLUX_APPLICATION="fedora-${variant}-jcapitao-test"
  export KONFLUX_COMPONENT="fedora-${variant}-jcapitao-test"
  export OUTPUT_IMAGE="quay.io/konflux-fedora/atomic-tenant/fedora-${variant}-jcapitao-test"

  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  rendered=$(envsubst < "${SCRIPT_DIR}/pipelinerun-template.yaml")

  # For push builds (not PRs), adjust the template to remove PR-specific
  # settings and change naming conventions from -on-pr- to -on-push-
  if [[ -z "${FORGEJO_PR_NUMBER}" ]]; then
    rendered=$(echo "${rendered}" | yq '
      del(.metadata.annotations["build.appstudio.redhat.com/pull_request_number"]) |
      del(.spec.params[] | select(.name == "image-expires-after")) |
      (.spec.params[] | select(.name == "output-image") | .value) |= sub(":on-pr-", ":") |
      .metadata.annotations["build.appstudio.redhat.com/cancel-in-progress"] = "false" |
      .metadata.generateName |= sub("-on-pr-", "-on-push-")
    ')
  fi

  echo "${rendered}" > "rendered-templates/${variant}.yaml"
done
