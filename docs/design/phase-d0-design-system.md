# OneChat — Phase D0: Design System Spec

Status: **Revision 2: your three brand conditions applied; final call after you review the style guide** · Companion to the static style guide at `design/styleguide/index.html` (open it in a browser; it has light/dark and EN/বাংলা toggles) · Brand files in `design/brand/`.

## Revision 2: your three conditions

| Condition | What changed | Evidence |
|---|---|---|
| Brand pink clearly distinct from error red | Brand moved from hue 334° to 325° (more magenta) and darker: rani 600 `#C01F66` → `#A8156A`, dark-mode rani 400 `#E65597` → `#DD58A5`. Danger moved toward red-orange: `#C4320A` → `#C2410C` (light), `#FF7A59` → `#FF8A4C` (dark). Warning `#856404` / `#EBC34F`. | CIEDE2000 difference brand vs danger: **33.1** light (was 26.3), **37.8** dark (was 26.7); under simulated deuteranopia 29.8 / 35.7, protanopia 41.9 / 44.4, tritanopia 9.5 / 8.8 (was 6.4 / 5.2). Live side-by-side simulation (SVG colour-matrix filters) in the style guide's Colour section. |
| All text/button pairs pass AA, darker pink where needed | Primary button is now white on `#A8156A` = **7.05:1 (AAA)**. | Automated audit of **every rendered text element** in the style guide (552 per run, ratio computed from the actual computed foreground and background colours, large-text rule applied): **0 failures** in light/EN, light/BN, dark/EN, dark/BN. Token table on the page recomputes ratios live. |
| Distinctive bubble silhouette, not a generic chat icon | New mark: the ring's tail curls back under itself like the Bangla numeral ১ (one) and ends in a ball; the triangle tail is gone. | "Silhouette test" panel: the mark filled solid black next to a generic chat icon and the ১ glyph it derives from. A trademark search is still needed before public launch. |

Known limit: danger and warning remain close for protanopes (red-orange and amber at similar lightness cannot be fully separated by hue). The rule is that they always carry different icons and words (cross vs triangle), which the components enforce.

## 1. Brand concept

OneChat answers visitors **only** from what a business has taught it. The brand makes that promise visible: every answer carries its source, numbers are set exactly, Bangla gets the same typographic care as English, and the interface stays calm so the tenant's content is the loudest thing on screen.

**Personality: Grounded · Lucid · Warm**

| Adjective | Means in practice | Never |
|---|---|---|
| Grounded | Sources shown under answers; versions, timings and costs are visible, not hidden; "estimated" is labelled as estimated | Decorative AI sparkle, vague claims, hidden state |
| Lucid | One brand colour, quiet tinted neutrals, hierarchy from size, weight and space before borders or shadows | Gradient washes, rainbow charts, card-everything layouts |
| Warm | Rani pink, a colour at home in Bangladesh (festival saris, rickshaw art) yet serious anywhere; friendly plain copy in both languages | Cute mascots, exclamation-mark copy, apologising errors |

### Logo

- **Mark**: a speech bubble whose tail curls back under itself like the Bangla numeral ১ (one), ending in a round point; the dot in the centre is the one known source every answer comes from. Ring : stroke = 2 : 1. Bilingual in its origin, and a silhouette no generic chat icon shares.
- **Wordmark**: custom monoline lowercase `onechat` drawn on one 4-unit stroke, x-height 20 units; the bubble replaces the first letter. Drawn as geometry (not typed in a font), so it renders identically everywhere with no font dependency.
- **Files** (`design/brand/`): `onechat-wordmark.svg`, `onechat-wordmark-on-dark.svg`, `onechat-wordmark-mono.svg` (currentColor), `onechat-mark.svg`, `onechat-mark-mono.svg`, `onechat-app-icon.svg` (white mark on rani 600, 8/32 corner radius).
- **Clear space** = the bubble's outer diameter on all sides. **Minimum** 16 px for the icon, 20 px height for the wordmark.
- **App icon**: the mark is scaled to 78 % and optically centred in the tile (the curled tail makes the geometric centre look low).
- **Colour use**: bubble rani 600 on light, rani 400 on dark, white on rani; letters ink. One-colour version everywhere else. No outlines, effects, rotation, stretching.
- Inside tenants' widgets the tenant's logo leads; OneChat appears only as a small "Powered by OneChat" line (hideable on paid plans).

## 2. Colour

Brand: **Rani** (hue ≈ 325°). Primary actions use rani 600 in light mode (7.05:1 with white text, AAA) and rani 400 in dark mode with near-black text (5.56:1). Deliberately not blue, not a purple gradient, not cream-and-terracotta, and kept well away from the error colour (see Revision 2).

| Ramp | 50 | 100 | 200 | 300 | 400 | 500 | 600 | 700 | 800 | 900 | 950 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| rani | FCF0F7 | F9E0EF | F2BEDD | E88CC2 | DD58A5 | C42E87 | **A8156A** | 8C1258 | 72134A | 5C133F | 370724 |

Neutrals ("ink", tinted toward plum): `0 FFFFFF · 25 FBFAFB · 50 F6F4F6 · 100 EDEAEE · 200 DEDAE0 · 300 C4BFC7 · 400 8A8490 · 500 6F6974 · 600 57525D · 700 433F49 · 800 2C2931 · 850 221F27 · 900 18161C · 950 100E13`.

### Semantic tokens (components use only these)

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` / `--bg-sunken` | n-0 / n-50 | #16141A / #100E13 | Page, wells |
| `--surface` / `--surface-2` | n-0 / n-25 | #1E1B23 / #24212A | Cards, panels |
| `--ink` / `--ink-2` / `--ink-3` | n-900 / n-600 / n-500 | #EDEAEE / #BDB7C1 / #A7A1AB | Text levels |
| `--line-subtle` / `--line` / `--line-strong` | n-100 / n-200 / n-400 | #2A2730 / #34303A / #6F6974 | Dividers, card borders, input borders (≥ 3:1) |
| `--brand` / `-hover` / `-press` / `--on-brand` | rani 600/700/800, white | rani 400/300/200, #1A0710 | Primary actions, links |
| `--brand-soft` / `--brand-soft-ink` | rani 50 / rani 700 | #3A1428 / rani 200 | Selected rows, user bubbles, chips |
| `--focus` | rani 500 | rani 400 | 2 px focus ring, 2 px offset |
| `--success` / `--warning` / `--danger` / `--info` (+ `-soft`) | #16723F / #856404 / #C2410C / #1D63C9 | #4CC38A / #EBC34F / #FF8A4C / #7AA8F5 | Status text on its soft background; danger never shares a screen role with the brand |

Contrast: every pairing in the token table of the style guide is computed live from the tokens. Current result: **all pass AA in both themes** (ink and brand-soft-ink pass AAA); input borders pass the 3:1 non-text minimum. Data-viz categorical order: rani (`#A8156A` / `#DD58A5`), blue #2F6FDB, teal #0E8C7F, amber #C98A00, violet #7A5AF0, grey (dark-theme variants defined); series always carry direct labels.

Theme mechanics: `data-theme` on `<html>` set by an inline head script **before first paint** from `localStorage('oc-theme')` → `light | dark | system`; system follows `prefers-color-scheme` live. No flash of the wrong theme.

## 3. Typography

| Role | Family | Notes |
|---|---|---|
| Latin UI and reading | **Instrument Sans** 400/500/600 | Neo-grotesque with character; less default than Inter/Geist |
| Bangla | **Anek Bangla** 400/500/600 | Modern, open counters, designed for screens; pairs in weight and texture with Instrument Sans |
| Code, prompts, keys | **JetBrains Mono** 400/500 | Only in editors, keys, ids |

Six-step scale (size/line height, px). Bangla (`:lang(bn)`) automatically gets +1 px size and ≈ +18 % line height via the same variables, so conjuncts and vowel signs never collide and mixed lines align.

| Step | Name | EN | BN | Weight |
|---|---|---|---|---|
| 6 | Display | 40/44 | 41/52 | 600, −0.02em |
| 5 | Title | 28/34 | 29/40 | 600, −0.02em |
| 4 | Section | 20/28 | 21/32 | 600 |
| 3 | Body | 16/24 | 17/28 | 400 |
| 2 | UI / dense | 14/20 | 15/24 | 400–500 |
| 1 | Caption | 12/16 | 13/20 | 500 |

- Tabular figures (`font-variant-numeric: tabular-nums`) on every metric, table and timing. **To verify in Phase 5:** Instrument Sans's tabular-figure support at all weights; if a weight lacks it, metrics switch to a tabular fallback numeral set.
- Fonts self-hosted in production, `font-display: swap`, Bangla subset (Bengali block + punctuation + Latin digits), preloaded for the widget's two weights only.
- Sentence case everywhere; no all-caps labels, no tracked eyebrows.

## 4. Space, radius, elevation, layers

- **Spacing** (4 px base): 4, 8, 12, 16, 20, 24, 32, 40, 48, 64, 80.
- **Radius**: xs 4 (badges), sm 6 (inputs), md 10 (buttons, menus), lg 14 (cards), xl 20 (widget panel), full (pills, avatars). Radius follows hierarchy; it is never one value for everything.
- **Elevation**: e0 border only (cards, tables) · e1 hairline lift (inputs, raised buttons) · e2 menus, popovers, toasts · e3 dialogs, the widget panel. Borders separate; shadows only for things that float.
- **z-index**: sticky 10, header 20, dropdown 40, overlay 50, modal/drawer/palette 60, toast 70, tooltip 80, widget host 2147483000.
- **Breakpoints**: 0 phone (tables become cards or scroll with a sticky first column), 768 tablet, 1280 laptop, 1536 desktop (split views).
- **Page template**: sidebar 240 (64 px rail below 1280, sheet below 768), 56 px header with title, actions and Ctrl/Cmd K, content max 1240 px, 32 px gutters (16 on phones), 48 px between sections.

## 5. Motion

| Token | Value | Use |
|---|---|---|
| `--d-instant` | 80 ms | Press scale (0.98) |
| `--d-fast` | 150 ms | Hover, focus, toggles |
| `--d-base` | 200 ms | Menus, popovers (scale from 0.96 + fade, from trigger) |
| `--d-slow` | 280 ms | Drawers, panels |
| `--d-layout` | 360 ms | Layout shifts, shared-element moves |
| `--ease-out` | cubic-bezier(.2,.8,.2,1) | Default |
| `--ease-in-out` | cubic-bezier(.65,0,.35,1) | Things that move across the screen |
| `--ease-spring` | cubic-bezier(.34,1.36,.64,1) (Framer: stiffness 380, damping 32) | Widget open, switch thumb; once per action |

Principles: motion answers a person's action; nothing loops for attention (except a live status dot while work is genuinely running); list stagger 30 ms, max 8 items; counters animate once on first view; streaming text appears as it arrives with a 1 Hz caret that stops at the end; skeletons shimmer every 1.6 s. `prefers-reduced-motion` turns every transition into an instant state change.

## 6. Iconography

Lucide only. 24-unit grid, 1.75 stroke, round caps and joins, `currentColor`. Sizes: 16 dense tables, 20 controls, 24 empty states and widget launcher. Icons accompany text; icon-only buttons always have an accessible name and a tooltip. No emoji as UI icons. (The style guide draws its specimens on the same grid so the page works offline; production imports `lucide-react`, and the widget inlines only the ~10 icons it uses.)

## 7. Components

The style guide shows working specimens of: buttons (4 variants, 3 sizes, hover/focus/pressed/disabled/loading/done), text fields with inline validation, switch, segmented control, document status badges with live dot, upload rows with progress rings, cache-layer chips, latency waterfall, stat cards with sparklines and count-up, toast with undo, skeleton, illustrated empty state, command palette, prompt editor with variable chips and counters, dense table with pinned first column, and the full widget (header, greeting, user and bot bubbles, searching status, streaming caret, source chips, copy and feedback, suggested questions, composer, powered-by line, launcher) in English and Bangla.

The full inventory (with what is specified on the page versus in Phase 5) is the "Component inventory" section of the style guide. Every component ships in Phase 5 with Storybook stories for all states × light/dark × EN/BN, and Playwright visual-regression snapshots.

### Widget-specific rules

- Shadow DOM; styles from a compiled token sheet (no Tailwind runtime); all classes prefixed `oc-`; global `window.OneChat`.
- Tenant theming sets `--brand` (+ derived hover/press/soft via `color-mix`), avatar, logo, name, welcome message, position. If a tenant colour fails 4.5:1 against white, the widget automatically switches to dark text on the brand colour and shows the tenant a warning in the branding studio.
- Phone: full-screen sheet with safe-area insets; 16 px input to prevent iOS zoom; focus trap; Esc closes; launcher is the only element painted before first interaction (async script, no layout shift on the host page).

## 8. Approved stack and the widget budget

Console: React + TypeScript + Vite + Tailwind (preset generated from the tokens) + Radix primitives (owned shadcn-style components) + Framer Motion + TanStack Query/Table + React Hook Form + Zod + visx for charts (finer control of the waterfall and sparklines than Recharts) + CodeMirror 6 for the prompt editor (lighter than Monaco) + Storybook.

Approved on 2026-12-09: **Preact** for the widget, **Astro** for the marketing site (the widget is reused there as an island; console, widget and marketing all import one `@onechat/tokens` package), **visx**, **CodeMirror 6**.

### 8.1 Widget size budget (40 KB gzipped, enforced in CI)

Markdown choice: **an in-house renderer that turns a small markdown subset straight into Preact elements** (paragraphs, bold, italic, inline code, code blocks, ordered and bulleted lists, links, simple tables, the `[S1]` citation markers). It never builds an HTML string and never uses `innerHTML`, so there is no HTML for an attacker to inject; the only "sanitising" left is a URL allow-list for links (`https:`, `http:`, `mailto:`; everything else rendered as text) plus `rel="noopener noreferrer nofollow"`. This replaces a parser + sanitizer pair: string-based renderers need a full HTML sanitizer, and that pair alone would take a large share of the budget.

| Part | Budget (gzipped) |
|---|---|
| Preact + hooks | ≈ 5 KB |
| Markdown → Preact renderer + link allow-list | ≈ 2.5 KB |
| SSE client (fetch stream parser, reconnect, abort) | ≈ 1.5 KB |
| Widget UI (launcher, panel, messages, sources, composer, feedback) | ≈ 10 KB |
| Styles (token subset + components, injected into the shadow root) | ≈ 6 KB |
| bn/en UI strings + language detection for the placeholder | ≈ 2 KB |
| Icons (about 10 inline SVG paths) | ≈ 1 KB |
| **Planned total** | **≈ 28 KB**, leaving ≈ 12 KB headroom |

These are budgets, not measurements. Phase 5 adds `size-limit` to CI (fails above 40 KB) and reports the real per-part breakdown from the bundle analyser. The async loader snippet stays under 1 KB, and fonts load only after the panel first opens.

### 8.2 Bangla input in the prompt editor (CodeMirror 6)

Phase 5 tests, run in Playwright on Chromium and Firefox, plus a manual check on Windows and Android:

1. **IME composition**: drive `compositionstart` / `compositionupdate` / `compositionend` with Bangla candidates (via CDP `Input.imeSetComposition` in Chromium); assert the document holds the committed text only, the undo history holds one entry per commit, and no partial composition is saved by autosave.
2. **Avro-style phonetic typing** (`ami` → আমি) through the same composition path.
3. **Grapheme handling**: cursor movement, Backspace and selection across conjuncts and vowel signs (`ক্ষ`, `স্ত্র`, `কি`, `কৌ`) never split a cluster or leave a dangling hasanta; ZWJ/ZWNJ survive copy and paste.
4. **Variable chips** (`{bot_name}`) stay atomic when typed next to Bangla text; deleting a chip removes it whole.
5. **Character/token counter** counts grapheme clusters for characters, and the platform tokenizer for tokens, in both scripts.
6. **Line height and font**: Bangla lines in the editor use the Bangla line-height token, so stacked vowel signs are not clipped.

## 9. Visual QA done for this draft (Revision 1)

Rendered the style guide with Playwright (headless Chrome) at 375, 768, 1280 and 1536 px, light and dark, English and Bangla samples. Fixed before delivery:

1. Both language versions of the widget were visible at once (a component `display` rule beat the language-hide rule).
2. Status line, sources and actions showed mid-stream (`display:flex` overrode the `hidden` attribute).
3. Phone header wrapped to three rows; now two (logo + toggles, then scrollable section links).
4. Clear-space logo plate cropped the wordmark at 375 px.
5. Waterfall timing values wrapped on phones.
6. `--success` on its soft background measured 4.48:1 (fail); darkened to #16723F.
7. Widget column was right-aligned in the single-column tablet layout, leaving a void on the left.

Final automated checks: no horizontal overflow at any width, no script errors, every token pair passes AA in both themes.

Revision 2 QA: re-rendered at 375, 768, 1280 and 1536 px in both themes. Fixed: app icon and widget avatar now optically centre the new mark; the notes column under the colour-vision panel needed spacing. The contrast audit (above) found 0 failures; no horizontal overflow at any width; no script errors.

Known limitation of this check: the sandbox has no network access, so screenshots used fallback fonts (Inter for Latin, a system serif for Bangla). The published page loads Instrument Sans, Anek Bangla and JetBrains Mono from Google Fonts; the Bangla/English side-by-side balance should be judged there. Lighthouse and axe-core runs start in Phase 5 with the real component library.
