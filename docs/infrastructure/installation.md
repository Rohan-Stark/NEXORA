# Installation

## Prerequisites

| Tool | Version | Needed for | Check |
|------|---------|------------|-------|
| Git | 2.40+ | Everything | `git --version` |
| Python | 3.12+ | Coordinator, agent, tests, docs | `python --version` |
| Docker with Compose v2 | Docker 25+ | Backing services, task execution | `docker compose version` |
| Node.js | 20 LTS or newer | Dashboard (from its phase) | `node --version` |
| Tailscale | current | Multi-device setups only | `tailscale version` |

Windows: Docker Desktop with the WSL 2 backend. macOS: Docker Desktop or Colima. Linux: Docker Engine
and the Compose plugin.

## Install tools

=== "Windows (winget)"

    ```powershell
    winget install --id Git.Git
    winget install --id Python.Python.3.12
    winget install --id Docker.DockerDesktop
    winget install --id OpenJS.NodeJS.LTS
    winget install --id Tailscale.Tailscale
    ```

=== "macOS (Homebrew)"

    ```bash
    brew install git python@3.12 node
    brew install --cask docker
    brew install --cask tailscale
    ```

=== "Ubuntu / Debian"

    ```bash
    sudo apt update
    sudo apt install -y git python3.12 python3.12-venv nodejs npm
    curl -fsSL https://get.docker.com | sh
    curl -fsSL https://tailscale.com/install.sh | sh
    ```

If `python3.12` is not packaged for your distribution, use `pyenv` or the deadsnakes PPA.

## Clone and configure

```bash
git clone <repository-url> nexora
cd nexora
cp .env.example .env        # Windows: copy .env.example .env
```

Edit `.env` and set strong values for `NEXORA_POSTGRES_PASSWORD` and `NEXORA_REDIS_PASSWORD`.

## Backing services

```bash
docker compose config --quiet     # validates the file and required variables
docker compose up -d
docker compose ps                 # both services should report "healthy"
```

Stop: `docker compose down`. Remove data too: `docker compose down -v`.

## Python tooling and docs

```bash
python -m venv .venv
source .venv/bin/activate         # Windows: .venv\Scripts\Activate.ps1
pip install -r infra/requirements/docs.txt
pip install -r infra/requirements/dev.txt
mkdocs serve                      # http://127.0.0.1:8000
```

## Tailscale (multi-device only)

Sign in on every host with `tailscale up`. Use the host's tailnet name or `100.x` address when pointing
agents at the coordinator. Nexora never stores Tailscale keys.

## Reference repositories (optional)

```powershell
./infra/scripts/clone-references.ps1      # Linux/macOS: ./infra/scripts/clone-references.sh
```

Clones shallow copies into `.reference/` (git-ignored) for architecture study. Several hundred
megabytes in total.

## Verify

```bash
mkdocs build --strict
docker compose ps
```
