---
name: design-system
description: Design guidance for the public frontend and Django Admin. Load when styling pages, templates, Solid islands, or admin views. Covers semantic tokens, typography, motion, accessibility, and native Django Admin layouts.
---

# Design System

The public frontend uses a **dark-first, achromatic (no global brand theme color)** design language. UI chrome stays neutral and quiet so illustrations, cover art, code syntax highlighting, and prose remain the visual focus. Hierarchy is built through luminance, subtle translucent borders, glassmorphism, typography, and restrained motion.

## Token Source of Truth

All shared design values live in [web/typescript/styles/token.css](../../../web/typescript/styles/token.css) (imported by `globals.css` under Tailwind v4 `@theme` and `@layer theme`). Prefer these semantic tokens over hardcoded hex/rgba values.

### Surfaces & Neutral Scale

| Role | Token | Value | Usage |
| --- | --- | --- | --- |
| Canvas | `--color-canvas` (`bg-canvas`) | `#1c1b22` | Page background, divider masks |
| Surface | `--color-surface` (`bg-surface`) | `#1a1c25` | Primary reading/content containers (article, comment box) |
| Recessed | `--color-surface-subtle` (`bg-surface-subtle`) | `#151b23` | Code blocks, terminal blocks, spoilers |
| Elevated | `--color-surface-elevated` (`bg-surface-elevated`) | `#29272e` | Floating widgets (music track/dock) |
| Tooltip | `--color-tooltip` (`bg-tooltip`) | `#24292f` | Domain and annotation tooltips |
| Glass | `--color-glass` / `--color-glass-strong` | `rgb(28 27 34 / 0.64)` / `0.95` | Sticky navbar, mobile drawer |
| Overlay | `--color-overlay` | `rgb(0 0 0 / 0.3)` | Zoom modal backdrop |

### Text & Borders

| Role | Token | Value | Usage |
| --- | --- | --- | --- |
| Strong text | `--color-fg-strong` | `#e6edf3` | Headings, emphasized labels |
| Body text | `--color-fg` | `#d1d5db` | Default prose and UI copy |
| Muted text | `--color-fg-muted` | `#8b949e` | Dates, metadata, captions, Markdown syntax symbols |
| Subtle border | `--color-border-subtle` | `rgb(255 255 255 / 0.15)` | Dividers, light separators |
| Default border | `--color-border` | `rgb(156 163 175 / 0.35)` | Cards, inputs, panels |
| Strong border | `--color-border-strong` | `rgb(156 163 175 / 0.5)` | Navbar shell, primary frames |

### Functional Color Rules

Do **not** introduce a decorative global brand color across borders, icons, or card backgrounds. Reserve chromatic colors strictly for semantic meaning:

- **Links & active indicators**: `--color-accent` (`#4493f8`)
- **Primary form / submit action**: `--color-blue-500` background with white text, hovering to `--color-blue-400` (used on login and comment submission)
- **Status**: `--color-success` (`#3fb950`), `--color-danger` (`#f87171`)
- **Control accents**: `--color-accent-soft` (`#a5b4fc`) for media sliders; syntax highlighting stays in GitHub Dark Primer hues
- **Neutral hover/active states**: brighten surface slightly (`rgb(255 255 255 / 0.06)`–`0.12`) or step up border contrast rather than tinting with brand colors

## Typography (Three-Track System)

| Track | Token | Font | Scope |
| --- | --- | --- | --- |
| Reading / Display | `--font-sans` (`font-sans`) | `LXGW WenKai Screen` | Article prose, long-form text input, page titles, hero headings (`>= 16px`) |
| Compact UI | `--font-ui` (`font-ui`) | `system-ui, sans-serif` | Controls, tooltips, player metadata, spoiler summaries, form labels (`<= 14px`) because WenKai blurs at small sizes |
| Technical | `--font-mono` (`font-mono`) | `Maple Mono` | Code, terminals, coordinates, timestamps, Markdown Art decorators (`#`, `[]`, `` ` ``) |

Keep `text-autospace: normal` on the document root for CJK/Latin spacing.

## Layout, Geometry & Icons

- **Container widths**:
  - Narrow auth/utility forms: `max-w-lg`
  - Text-only pages (About, Privacy): `max-w-3xl`
  - Primary content (Home, Blog list, Article): `max-w-5xl`
  - Navbar shell / Outer shell: `--layout-nav-width` (`72rem`) / `--layout-max-width` (`80rem`)
- **Radii** (prefer semantic tokens; do not override Tailwind built-in `rounded-*` defaults):
  - `--radius-control` (`0.25rem`): inputs, compact buttons
  - `--radius-card` (`0.5rem`): cards, covers, code blocks, tooltips
  - `--radius-panel` (`0.75rem`): article frame, music cards/dock
  - `--radius-nav` (`1.5rem`): desktop navbar bottom corners
  - `9999px` (`rounded-full`): avatars, circular icon buttons
  - **Concentric corners**: when a control or its hover background sits flush inside a large outer radius (e.g. desktop navbar bottom-left `--radius-nav`), match only that adjacent corner with `calc(outer_radius - inset)` instead of forcing pill radii onto unrelated siblings.
- **Glass blur**: `--blur-glass-sm` (`4px`), `--blur-glass-md` (`8px`), `--blur-glass-lg` (`12px`)
- **Icons**: Store SVGs in `web/icons/<name>.svg` and render them in Django templates via `{% load icons %}{% icon "name" size=16 class="..." %}` (`web/templatetags/icons.py`). Standard UI icons use Lucide outline SVGs (`fill="none"`, `stroke="currentColor"`, `stroke-width="2"`, `stroke-linecap="round"`, `stroke-linejoin="round"`), sized at `16px` (inline metadata), `20px` (buttons), or `24px` (navigation/controls).

## Core UI Primitives

- **Buttons**:
  - `primary`: form submit / primary CTA (`bg-blue-500 text-white hover:bg-blue-400`)
  - `outline`: secondary action (`border border-border bg-transparent hover:border-border-strong`)
  - `ghost`: lightweight nav/toolbar action (`bg-transparent hover:bg-white/6`)
- **Containers**: bordered cards (`border-border`), glass panels (`bg-glass backdrop-blur-glass-md`), recessed technical blocks (`bg-surface-subtle border-border-subtle`).
- **Z-index ladder**: `--z-sticky` (`50`, navbar & music dock), `--z-drawer` (`60`, mobile popover menu), `--z-overlay` (`1000`, zoom backdrop & tooltips), `--z-modal` (`1001`, zoomed image).
- **Show state through UI, not prose**: communicate state and affordance with compact visual cues (icons, rings, active markers) rather than explanatory text labels everywhere; keep full descriptions in `aria-label` / `title` (e.g. an upward arrow inside the reading-progress ring signals "back to top", so visible text only shows the `tabular-nums` percentage).
- **Navbar & global chrome**:
  - Give every interactive navbar item (brand, back-to-top, links, avatar, menu buttons) the same lightweight hover/focus background (`rgb(255 255 255 / 0.06)` over `--duration-normal`).
  - When adding hover padding to edge-aligned items, offset with a matching negative inline margin so visual alignment stays fixed, and keep icons optically centered without ad-hoc vertical nudges inside padded hit targets.
  - Keep behaviors on shared global chrome consistent across all scrollable pages rather than restricting them to one page type; adapt the underlying metric per page (e.g. `<article>` bounds on posts, document scroll on other long pages, inactive on short pages).
- **Wide borderless lists**: inside `max-w-5xl` containers, balance transparent rows with full-width `1px` `--color-border-subtle` rules, stronger vertical dividers (`3px` `--color-border`) for structural splits, and a low-contrast right-edge anchor (e.g. top-right `tabular-nums` index) so short rows do not feel left-heavy. Keep timestamps secondary to prose (below/out-of-flow rather than crowning short replies) and make tall side-rail identity columns `position: sticky; top: calc(var(--layout-nav-height) + 1rem)`.

When designing or editing the comment section, read the [comment composer reference](references/comment-composer.md) and [comment list reference](references/comment-list.md).

## Motion, Accessibility & Expressive Whitelist

- **Durations**: `--duration-fast` (`150ms`) for color/hover/tooltips, `--duration-normal` (`200ms`) for nav/buttons, `--duration-slow` (`300ms`) for zoom/overlays.
- **Restrained hover & progress motion**: when an element already shows a clear hover background, avoid stacking secondary icon shifts or color changes on hover. Render circular progress indicators clockwise from 12 o'clock with `tabular-nums` for live numbers (with SVG `pathLength="100"`, use `px` units inside `calc()` for `stroke-dashoffset` so Firefox parses it reliably).
- **Focus visibility**: Give every interactive element a clear `:focus-visible` indicator. A composite control may show editor focus on its outer frame when the focused field is clear. Give independently focusable controls their own indicator.
- **Reduced motion**: wrap non-essential transforms, spins, and entrance animations in `@media (prefers-reduced-motion: no-preference)` or Tailwind `motion-safe:`.
- **Progressive enhancement**: prefer native HTML primitives (`<details>`, `popover`, `<a>`) so pages remain readable and navigable without JS.
- **Expressive whitelist**: keep personal character intact—seasonal home partials (`web/templates/web/partials/festival/`), Markdown Art syntax decorators (`.is-decorated`), spoiler masks (`.heimu`), and ACGN easter eggs may deviate from strict minimalism when intentional.

## Styling Ownership

- **Tailwind vs component CSS**: Use Tailwind for page composition, inter-component spacing, and simple templates or Solid components; use component CSS for an independent component's internal layout, appearance, responsive rules, and states, regardless of Django versus Solid.
- **BEM & single ownership**: Name new component classes with BEM (`block`, `block__element`, `block--variant`) and preserve existing names until restructuring. Each property has one primary owner: pages position components and must not reach into their internals; expose variants through modifiers or props instead of utility overrides.
- **Component reuse over `@apply`**: Reuse templates or Solid components before extracting repeated utility strings into classes, and do not wrap all Tailwind in `@apply`.
- **Colocation**: Keep new component CSS beside its Django partial, Solid island, or feature. Group related seasonal styles by festival beside the templates. Reserve `web/typescript/styles/` for shared foundations and stylesheet entries. Import global partial styles from `globals.css` using `layer(components)`.
- **CSS layers**: Component stylesheets import `styles/layers.css` (relative to the file) and put rules in `@layer components`, or use `@import ... layer(components)` when global-only. Order is `theme, base, components, utilities`, with `base` reserved for element defaults. Lazy imports use the same layers; keep vendor styles separate.
- **Markdown prose isolation**: Markdown owns prose typography, not island internals. Guard descendant selectors against `[data-solid-island] *` via `:not(:where([data-solid-island] *))` before pseudo-elements while preserving specificity (`styles/markdown.test.ts` enforces this); island wrappers may only take document-flow spacing, and islands set their own UI typography. Keep music and `ModelViewer` styles in the initial Markdown bundle so placeholders reserve space before JavaScript loads.
- **State hooks & runtime values**: Use `aria-*` or `data-state` for interaction state, scope legacy `is-*` selectors to their component, and keep behavior hooks in `data-*` attributes. Use inline styles or custom properties for runtime values, CSS variables or `@theme` for shared design values, and avoid `!important` for ownership conflicts.

## Django Admin

Use Django Admin's own theme, form controls, spacing, and responsive styles. The public site's tokens, typography, and Tailwind utilities apply to public pages and islands.

- Use `ModelAdmin` and its built-in forms and widgets for model screens. For a custom admin page, extend `admin/base_site.html`, keep `{{ block.super }}` when extending its asset blocks, and translate standard labels such as Home and Save.
- For a custom Django form, load `admin/css/forms.css` in `extrastyle`. Pass a `django.contrib.admin.helpers.Fieldset` from the view and include `admin/includes/fieldset.html`. Django's stylesheet relies on the wrapper structure inside each form row for label, input, error, and help-text alignment. Use `submit-row` and `class="default"` for the primary Save control.
- Keep app-specific admin templates under `<app>/templates/admin/<app>/`. Register standalone admin views through the project's admin site's `admin_view()` and pass `admin.site.each_context(request)` for the shared admin chrome. Keep CSRF in POST forms and render non-field errors above the fieldset.
- For layout changes, check the rendered page at desktop and narrow widths, including a field with help text and a failed submission. Follow the [Captcha template](../../../api/templates/admin/api/captcha.html) and its [view](../../../api/admin_captcha.py) for the project pattern.
