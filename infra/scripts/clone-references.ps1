$ErrorActionPreference = 'Stop'

# Pattern study only; never copy code from these repositories into Nexora.
$repos = @{
    'kubernetes'              = 'https://github.com/kubernetes/kubernetes.git'
    'nomad'                   = 'https://github.com/hashicorp/nomad.git'
    'ray'                     = 'https://github.com/ray-project/ray.git'
    'temporal'                = 'https://github.com/temporalio/temporal.git'
    'airflow'                 = 'https://github.com/apache/airflow.git'
    'coolify'                 = 'https://github.com/coollabsio/coolify.git'
    'opentelemetry-collector' = 'https://github.com/open-telemetry/opentelemetry-collector.git'
}

$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
$target = Join-Path $root '.reference'
New-Item -ItemType Directory -Force -Path $target | Out-Null

foreach ($name in $repos.Keys) {
    $dest = Join-Path $target $name
    if (Test-Path $dest) {
        Write-Host "skip $name (exists)"
        continue
    }
    Write-Host "clone $name"
    git clone --depth 1 $repos[$name] $dest
    if ($LASTEXITCODE -ne 0) { throw "git clone failed for $name" }
}
