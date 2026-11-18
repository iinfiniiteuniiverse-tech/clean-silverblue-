#!/bin/bash

# SPDX-FileCopyrightText: Fedora Atomic Desktops maintainers
# SPDX-License-Identifier: MIT

set -euo pipefail
# set -x

# 'xfce-atomic'
variants=(
    'base-atomic'
    'silverblue'
    'kinoite'
    'kinoite-mobile'
    'sway-atomic'
    'budgie-atomic'
    'cosmic-atomic'
)

repo_url="https://forge.fedoraproject.org/atomic-desktops/bootc-preview.git"
tf_action_url="https://forge.fedoraproject.org/atomic-desktops/ci-testing-farm@main"

branch="$(git rev-parse --abbrev-ref HEAD)"
compose=""
if [[ "${branch}" == "main" ]]; then
    compose="Fedora-Rawhide"
else
    compose="Fedora-${branch#f}"
fi

{
cat <<EOF
# SPDX-FileCopyrightText: Fedora Atomic Desktops maintainers
# SPDX-License-Identifier: MIT

name: "Build & push bootable container images"
env:
  COMPOSE: "${compose}"

on:
  pull_request_target:
    types: [opened, synchronize, reopened]

# Prevent multiple workflow runs from racing to ensure that pushes are made
# sequentialy for the main branch. Also cancel in progress workflow runs for
# pull requests only.
concurrency:
  group: \${{ forgejo.workflow }}-\${{ forgejo.ref }}
  cancel-in-progress: true

# Jobs are currently using a fork of the testing-farm action.
# See: https://forge.fedoraproject.org/ci/testing-farm/issues/13

jobs:
  generate-compose-id:
    runs-on: "testing-farm"
    outputs:
      compose_id: "\${{ steps.generate.outputs.COMPOSE_ID }}"
    steps:
      - name: "Generate COMPOSE_ID"
        id: "generate"
        run: |
          set -euxo pipefail
          if [[ -z "\${COMPOSE_ID}" ]]; then
            COMPOSE_ID="\$(date '+%Y%m%d.0')"
          fi
          echo "COMPOSE_ID=\${COMPOSE_ID}" >> \$FORGEJO_OUTPUT
        env:
          COMPOSE_ID: "\${{ inputs.compose_id }}"
EOF

for variant in "${variants[@]}"; do
cat <<EOF

  build-${variant}:
    runs-on: "testing-farm"
    needs:
      - "generate-compose-id"
    strategy:
      fail-fast: false
      matrix:
        arch: ["x86_64", "aarch64"]
    steps:
      - uses: "${tf_action_url}"
        with:
          api_key: "\${{ secrets.TESTING_FARM_API_TOKEN }}"
          compose: "\${{ env.COMPOSE }}"
          arch: "\${{ matrix.arch }}"
          plan: "compose/${variant}.*"
          env1: "COMPOSE_ID=\${{ needs.generate-compose-id.outputs.compose_id }}"
          secret1: "CI_REGISTRY_USER=\${{ secrets.CI_REGISTRY_USER }}"
          secret2: "CI_REGISTRY_PASSWORD=\${{ secrets.CI_REGISTRY_PASSWORD }}"
          secret3: "COSIGN_PRIVATE_KEY=\${{ secrets.COSIGN_PRIVATE_KEY }}"
EOF
done

for variant in "${variants[@]}"; do
cat <<EOF

  merge-${variant}:
    needs:
      - "build-${variant}"
      - "generate-compose-id"
    runs-on: "testing-farm"
    steps:
      - uses: "${tf_action_url}"
        with:
          api_key: "\${{ secrets.TESTING_FARM_API_TOKEN }}"
          compose: "\${{ env.COMPOSE }}"
          plan: "merge/${variant}.*"
          env1: "COMPOSE_ID=\${{ needs.generate-compose-id.outputs.compose_id }}"
          secret1: "CI_REGISTRY_USER=\${{ secrets.CI_REGISTRY_USER }}"
          secret2: "CI_REGISTRY_PASSWORD=\${{ secrets.CI_REGISTRY_PASSWORD }}"
          secret3: "COSIGN_PRIVATE_KEY=\${{ secrets.COSIGN_PRIVATE_KEY }}"
EOF
done
} > ".forgejo/workflows/pr-build-push.yml"
