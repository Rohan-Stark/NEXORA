# Skill: dashboard

**Owner:** Frontend Lead. **Reviewer:** Backend Lead (data contracts).

## Responsibilities

UI composition, information architecture.

## Rules

1. The dashboard is an operations tool. No landing page, no hero section, no marketing content.
2. Every view renders data from the real coordinator. No mock data, no fixtures in app code, no
   fabricated placeholder numbers. Empty and error states are real states with real messages.
3. Information architecture is decided and documented in `docs/architecture/` before components are built:
   views, navigation, entities per view, refresh model.
4. Server state via TanStack Query only; query keys follow one documented convention.
5. UI built from shadcn/ui primitives and Tailwind; charts with Recharts. No additional UI library
   without a decision record.
6. TypeScript `strict`, no `any`. Types for API data are derived from `shared/` contracts, not
   hand-copied.
7. Accessibility: keyboard navigable, labelled controls, sufficient contrast, no color-only status.
8. Density over decoration: tables, status, resource bars and logs are the core components.

## Done when

`tsc --noEmit` and lint are clean, every view works against a running stack, and loading, empty, error
and stale-data states are all exercised.
