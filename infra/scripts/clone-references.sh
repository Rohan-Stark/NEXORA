#!/usr/bin/env bash
set -euo pipefail

# Pattern study only; never copy code from these repositories into Nexora.
declare -A repos=(
  [kubernetes]=https://github.com/kubernetes/kubernetes.git
  [nomad]=https://github.com/hashicorp/nomad.git
  [ray]=https://github.com/ray-project/ray.git
  [temporal]=https://github.com/temporalio/temporal.git
  [airflow]=https://github.com/apache/airflow.git
  [coolify]=https://github.com/coollabsio/coolify.git
  [opentelemetry-collector]=https://github.com/open-telemetry/opentelemetry-collector.git
)

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
target="$root/.reference"
mkdir -p "$target"

for name in "${!repos[@]}"; do
  if [ -d "$target/$name" ]; then
    echo "skip $name (exists)"
    continue
  fi
  echo "clone $name"
  git clone --depth 1 "${repos[$name]}" "$target/$name"
done
