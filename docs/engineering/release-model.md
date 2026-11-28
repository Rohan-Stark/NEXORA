# Release model

Lockstep SemVer for the whole repository (DM-0006). Version is `0.y.z` until the coordinator API and
agent protocol are declared stable; then `1.0.0`.

## Version bumps

| Change | Bump (pre-1.0) | Bump (post-1.0) |
|--------|----------------|-----------------|
| Breaking contract or schema change | minor | major |
| New backward-compatible capability | patch or minor | minor |
| Bug fix | patch | patch |

## Release checklist

1. All work for the milestone is merged; `main` CI is green.
2. Move `Unreleased` entries in `CHANGELOG.md` under `## [X.Y.Z] - YYYY-MM-DD`; add a fresh empty
   `Unreleased` section.
3. Set the version in each component's package metadata (introduced with each component).
4. Run the full test suite including integration and end-to-end on a clean checkout.
5. Verify migrations apply to an empty database and upgrade from the previous release.
6. Tag `vX.Y.Z` on `main`; build and tag container images with the same version.
7. Publish release notes from the changelog section.
8. Update `.claude/memory/` and the roadmap.

## Compatibility

Agent and coordinator of the same minor version are guaranteed compatible. Cross-version support policy
is defined with the service contracts in Phase 1.

## Hotfixes

Fix on `main`, release a new patch version. A release branch is created only when an older minor must be
patched, recorded in DECISIONS.md.
