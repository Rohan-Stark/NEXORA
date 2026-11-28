# Branching model

Trunk-based development (DM-0005).

## Branches

| Branch | Purpose | Lifetime |
|--------|---------|----------|
| `main` | Always releasable; protected; only updated by squash-merged pull request | Permanent |
| `feat/<topic>` | New capability | Days, not weeks |
| `fix/<topic>` | Bug fix | Short |
| `docs/<topic>` | Documentation only | Short |
| `refactor/<topic>` | Behavior-preserving change | Short |
| `test/<topic>` | Tests only | Short |
| `chore/<topic>` | Tooling, CI, dependencies | Short |

Topic names are lowercase kebab-case, for example `feat/node-registration`.

## Rules

1. Branch from the latest `main`; rebase on `main` before merging if behind.
2. Keep branches small enough to review in one sitting. Large work is split into increments that each
   leave `main` releasable.
3. No direct pushes to `main`; branch protection requires green CI and one approving review once a
   remote with multiple maintainers exists.
4. No force-push to shared branches. Force-push to your own PR branch is allowed.

## Commit messages (Conventional Commits)

```
<type>(<scope>): <summary in imperative mood, max 72 chars>

<body: why, not what>
```

Types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `perf`, `build`, `ci`.
Scopes: `coordinator`, `agent`, `dashboard`, `shared`, `infra`, `docs`, `tests`, `claude`.
Breaking changes: `!` after the scope and a `BREAKING CHANGE:` footer.

## Tags

Release tags `vMAJOR.MINOR.PATCH` on `main` only. See [release model](release-model.md).
