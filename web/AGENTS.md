# Frontend Agent Guide

For architecture details, file ownership, and styling tokens/conventions, load the `frontend-architecture` and `design-system` skills.

## Core rules

- **Progressive enhancement**: Keep main content readable and basic navigation working without JS; treat JS as enhancement unless the task requires a no-JS flow.
- **Layering**: Django templates own pages/content; `core/navigation/` owns page swaps; `features/**/*.behavior.ts` owns small DOM enhancements; `{islands,features}/**/Name.island.tsx` owns isolated stateful UI.
- **Imports & assets**: Use `@/` for cross-module TS imports (`web/typescript/` root) and relative imports within a module. Load built assets via `{% vite_asset %}`; never reference `web/static/dist/` directly.
- **Base shell**: Preserve the early theme script, navigation protocol meta tags, and `hx-boost`/`hx-ext` wiring unless the task explicitly changes them.

## Navigation, behaviors & islands

- **No parallel routing**: Extend `core/navigation/` instead of adding custom click/popstate routers. Hook into `app:*` lifecycle events (not HTMX internals), and keep route denylist rules centralized in `core/navigation/policy/route-policy.ts`.
- **Behaviors**: Keep `core/behaviors/` framework-free with no static registry. `mount()` must be idempotent across `app:after-swap`, bind listeners with `context.signal`, respect `data-app-preserve`, and never mutate `[data-solid-island]` subtrees.
- **Islands**: Keep shared domain modules framework-free and bridge into Solid via thin hooks (never mount Solid inside a behavior). Template islands using `{% solid_island %}` require a colocated `Name.ssr.ts`. Keep Markdown directive allowlists/props within `native/markdown/src/solid_island/` and preserve the sanitizer boundary.

## Styling boundaries

- Use Tailwind for page composition and simple templates; use `@layer components` BEM stylesheets for standalone components/islands. Avoid `!important` for ownership conflicts.
- `markdown.css` owns prose only—guard descendant selectors against `[data-solid-island] *` (enforced by `styles/markdown.test.ts`), and keep music/`ModelViewer` placeholder styles in the initial Markdown bundle.

## Verification

Run focused checks for the affected layer (reuse existing build outputs when inputs have not changed):

| Scope / Files                                                | Command                                                                                   |
| ------------------------------------------------------------ | ----------------------------------------------------------------------------------------- |
| TS logic & DOM (`web/typescript/**/*.test.ts(x)`)            | `pnpm test:unit` & `pnpm typecheck`                                                       |
| Real browser APIs (`web/typescript/**/*.browser.test.ts(x)`) | `pnpm test:browser`                                                                       |
| Django views, templates, Markdown (`web/tests/test_*.py`)    | `uv run manage.py test <label>`                                                           |
| Native Markdown directives / sanitizer (`native/markdown/`)  | Rust tests in `native/markdown` + Python integration tests                                |
| Navigation (`web/e2e/{base,htmx,native}/*.spec.ts`)          | `pnpm test:e2e:htmx` / `pnpm test:e2e:native` (both `test:e2e:base:*` for shared changes) |
| Template SSR & hydration (`web/e2e/ssr/*.ssr.spec.ts`)       | `pnpm test:ssr` (includes SSR build + Django + browser checks)                            |
| Build config, manifests, static integration                  | `pnpm build:all` (or `pnpm build` / `pnpm build:ssr` if narrower)                         |
