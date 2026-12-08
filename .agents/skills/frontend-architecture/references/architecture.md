# Frontend Architecture Reference

## System model

Server-first Django templates with progressive enhancement: a protocol-driven navigation layer picks HTMX or the Native Navigation API, behaviors enhance DOM fragments on demand, Solid powers isolated interactive islands, and Vite builds client and SSR assets.

Frontend invariants live in [web/AGENTS.md](../../../../web/AGENTS.md). `web/static/dist/` and `web/static/ssr/` are generated build outputs and must never be referenced from source files.

## Ownership map

| Location | Responsibility |
| --- | --- |
| `web/urls.py`, `web/views/` | Page routes, server data, template responses |
| `web/templates/web/{layout,pages,partials}/` | Base shell (`base.html`), page bodies, reusable fragments |
| `web/island_assets.py`, `web/templatetags/solid_islands.py` | HTML scanning (`data-solid-island`, `data-behavior`, `img.image-placeholder`), registry templates, `modulepreload` hints |
| `web/context_processors.py` | Navigation build ID, mode, and version |
| `web/typescript/core/behaviors/` | Framework-free behavior runtime and dynamic loader |
| `web/typescript/core/islands/` | Island lazy entry (`lazy.ts`), mount/hydrate runtime (`bootstrap.tsx`), dynamic loader (`loader.ts`) |
| `web/typescript/core/navigation/` | Navigation facade, contracts, route policy, runtime, and adapters |
| `web/typescript/core/http/` | Shared HTTP helpers (CSRF cookie lookup) |
| `web/typescript/features/` | Domain `*.behavior.ts`, framework-free domain modules + thin Solid hooks, domain `*.island.tsx` |
| `web/typescript/islands/` | Standalone and Markdown directive `*.island.tsx` (with optional colocated `*.ssr.ts`) |
| `web/typescript/ssr.tsx` | SSR manifest and hydration-script entry |
| `web/typescript/admin/`, `web/typescript/styles/` | Django admin UI and Vite CSS entries |
| `api/markdown/{markdown_it,islands}.py` | Native Markdown bridge and built music placeholder loader |
| `native/markdown/src/{solid_island/,sanitizer.rs}` | Directive allowlist/rewriting, music placeholder injection, HTML sanitization |
| `vite.config.mts` | Dev server, `islandLoaders()`/`behaviorLoaders()` plugins, client and SSR builds |

## Rendering and navigation lifecycle

Django renders readable HTML from `base.html`, then `web/typescript/index.tsx` calls `setupBehaviors()`, `setupNavigation()`, and `setupLazyIsland()`. HTMX and Solid are only imported dynamically when required.

All adapters emit the same lifecycle events (and `app:navigation-error` with a phase on failure):

```text
app:navigation-start -> app:before-swap -> body swap -> app:after-swap -> app:navigation-end
```

- **Swap lifecycle**: `before-swap` tears down islands and behaviors outside `data-app-preserve` subtrees (`preservedRoots`) and starts the leave transition; `after-swap` mounts newly swapped targets while keeping preserved subtrees intact, then starts the enter transition.
- **Adapter modes**: `page-navigation-mode` is `auto` (Navigation API with HTMX fallback), `native`, or `htmx`. When no adapter applies, normal full-page navigation works.
- **Eligibility & validation**: `core/navigation/policy/route-policy.ts` centrally excludes non-swappable routes (reserved prefixes, feed, Markdown, non-HTML). Both adapters validate page protocol headers/meta; the native adapter also checks origin, status, content type/disposition, `body.site-body`, single `<title>`, and dynamic-head markers (`app-dynamic-head-start`/`end`, extended via `extra_head`/`seo_head`). Any failure falls back to full navigation.

## Behaviors

- **Discovery & loading**: Behaviors live in `web/typescript/features/**/*.behavior.ts` (default-exporting a `BehaviorFactory`) and are declared in HTML with space-separated `data-behavior="<name>"` (plus implicit `image-placeholder` when `img.image-placeholder` is present). Vite's `behaviorLoaders()` serves `/@behaviors/<name>.js` in dev and emits `behavior-<name>` chunks in prod; `{% island_registry %}` injects `modulepreload` hints and `<template id="app-behavior-registry" data-modules="...">`.
- **Runtime rules**: `core/behaviors/runtime.ts` loads factories lazily and tracks instances per target element and name. `mount(root, context)` must be idempotent, scope queries to `root`, bind listeners with `context.signal`, and clean up global state/DOM/timers in `destroy()`. Nodes inside `[data-solid-island]` are ignored.
- **Shared domain state**: Keep shared modules (e.g. `features/auth/session.ts`) framework-free and expose them to Solid islands via thin hooks (e.g. `features/auth/use-session.ts`).

## Solid islands and SSR

- **Discovery & mounting**: Islands default-export from `web/typescript/{islands,features}/**/Name.island.tsx` (`islands/` for standalone/Markdown widgets, `features/` for domain islands like `Comment`). Vite's `islandLoaders()` emits `/@islands/<Name>.js` / `island-<Name>` chunks, and `{% island_registry %}` emits `modulepreload` hints and `<template id="app-island-registry" data-modules="...">`. `core/islands/lazy.ts` loads `core/islands/bootstrap.tsx` only when `[data-solid-island]` exists. Containers use `data-solid-island`, JSON `data-props`, and optional `data-solid-ssr` (hydrates, falling back to CSR on error).
- **Template SSR & static placeholders**: `{% solid_island "Name" ... %}` requires a colocated `Name.ssr.ts` discovered by `ssr.tsx` (`import.meta.glob` over `islands/` and `features/`). Hydrated template islands include `Counter` and `WIP`. `MusicTrack.ssr.ts` sets `static: true` to emit `NoHydration` markup into `staticIslands`; Python passes it to the native Markdown renderer post-sanitization, and the client replaces (not hydrates) it. Keep music and `ModelViewer` placeholder styles in `markdown.css` to prevent layout shift.
- **Markdown directives**: `native/markdown/src/solid_island/component.rs` (`Component::from_directive`) maps a fixed allowlist (`counter`, `python-wasm`/`python-repl`, `python-playground`, `chart`/`charts`, `music`, `model`) to client-rendered islands and allowed props. Required markup stays within `sanitizer.rs`, and media/metadata URLs must satisfy CSP `media-src`/`connect-src`.

## Styles, assets, and builds

- **Styles**: `web/typescript/styles/` defines `globals.css` (Tailwind, layout, navbar, footer), `font.css`, and `markdown.css`, loaded via `{% vite_asset %}`. `core/theme.ts` loads early to prevent theme flash. `globals.css` binds `dark:` to `.dark` via `@custom-variant` to match `<html class="dark">`. Body copy uses `--font-sans` (LXGW WenKai Screen); small UI text uses `system-ui, sans-serif` for legibility.
- **Entries & builds**: Client entries are `index`, `loadTheme`, `globalCss`, `fontCss`, `markdownCss`, and `admin`; SSR uses `ssr`. `pnpm build:all` builds client + SSR (`solid-islands.json`, `solid-hydrate-script.js`) and runs `collectstatic`. Because music placeholder HTML is embedded in stored articles, regenerating SSR output requires regenerating stored articles.
