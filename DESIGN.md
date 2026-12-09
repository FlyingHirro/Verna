---
name: Verna
description: Hiro's local AI assistant for Windows. A quiet, editorial workspace for long sessions, quick asks and watching agents work.
colors:
  # Grafite (data-theme="dark"): what "Acompanhar sistema" resolves to on a dark OS.
  bg: "#181b20"
  panel: "#1e2229"
  panel-2: "#282e38"
  panel-float: "#20252eef"
  text: "#e9e7e2"
  text-muted: "#aaaeb9"
  accent: "#acbafa"
  accent-deep: "#343d60"
  accent-soft: "#acbafa15"
  border: "#ffffff12"
  border-strong: "#ffffff25"
  danger: "#ffb4b4"
  code-bg: "#12161d"
  # Papel (data-theme="light"): what "Acompanhar sistema" resolves to on a light OS.
  paper-bg: "#faf9f6"
  paper-panel: "#f1f0ed"
  paper-panel-2: "#e7e7e5"
  paper-panel-float: "#ffffffed"
  paper-text: "#292d37"
  paper-text-muted: "#5e6370"
  paper-accent: "#4e5ea3"
  paper-accent-deep: "#e4e7f5"
  paper-accent-soft: "#4e5ea310"
  paper-border: "#292d3715"
  paper-border-strong: "#292d3730"
  paper-danger: "#ad3549"
  paper-code-bg: "#efefec"
  # Status hues. Themed through `--danger` (per theme) and `--warning` / `--success`
  # (these hues mixed 50/50 with `text`); the literals below remain only in toasts.
  status-success: "#8fc9ae"
  status-warning: "#dcc28b"
  status-error: "#ed9d9d"
  diff-added: "#a8dec0"
  diff-removed: "#f3b8b8"
typography:
  display:
    fontFamily: "Georgia, \"Palatino Linotype\", \"Book Antiqua\", serif"
    fontSize: "clamp(2.7rem, 5vw, 4.3rem)"
    fontWeight: 400
    lineHeight: 1.1
    letterSpacing: "-0.055em"
  headline:
    fontFamily: "Georgia, \"Palatino Linotype\", \"Book Antiqua\", serif"
    fontSize: "clamp(2rem, 3.5vw, 2.65rem)"
    fontWeight: 400
    letterSpacing: "-0.045em"
  brand:
    fontFamily: "Georgia, \"Palatino Linotype\", \"Book Antiqua\", serif"
    fontSize: "1.85rem"
    fontWeight: 400
    letterSpacing: "-0.04em"
  dialog-title:
    fontFamily: "Georgia, \"Palatino Linotype\", \"Book Antiqua\", serif"
    fontSize: "1.5rem"
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: "-0.025em"
  display-compact:
    fontFamily: "Georgia, \"Palatino Linotype\", \"Book Antiqua\", serif"
    fontSize: "3.25rem"
    fontWeight: 400
  dialog-title-compact:
    fontFamily: "Georgia, \"Palatino Linotype\", \"Book Antiqua\", serif"
    fontSize: "1.25rem"
    fontWeight: 500
  markdown-h1:
    fontFamily: "Georgia, \"Palatino Linotype\", \"Book Antiqua\", serif"
    fontSize: "1.65rem"
    fontWeight: 500
  markdown-h2:
    fontFamily: "Georgia, \"Palatino Linotype\", \"Book Antiqua\", serif"
    fontSize: "1.4rem"
    fontWeight: 500
  markdown-h3:
    fontFamily: "Georgia, \"Palatino Linotype\", \"Book Antiqua\", serif"
    fontSize: "1.15rem"
    fontWeight: 500
  specimen:
    fontFamily: "Georgia, \"Palatino Linotype\", \"Book Antiqua\", serif"
    fontSize: "1.6rem"
    fontWeight: 400
  title:
    fontFamily: "\"Segoe UI\", system-ui, -apple-system, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 600
  body:
    fontFamily: "\"Segoe UI\", system-ui, -apple-system, sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.85
  body-ui-strong:
    fontFamily: "\"Segoe UI\", system-ui, -apple-system, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
  body-ui:
    fontFamily: "\"Segoe UI\", system-ui, -apple-system, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.65
  meta:
    fontFamily: "\"Segoe UI\", system-ui, -apple-system, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 400
  label:
    fontFamily: "\"Segoe UI\", system-ui, -apple-system, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 600
    letterSpacing: "0.09em"
  eyebrow:
    fontFamily: "\"Segoe UI\", system-ui, -apple-system, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 600
    letterSpacing: "0.14em"
  mono:
    fontFamily: "ui-monospace, \"JetBrains Mono\", \"SFMono-Regular\", Menlo, monospace"
    fontSize: "0.8125rem"
    fontWeight: 400
rounded:
  xs: "0.35rem"
  sm: "0.5rem"
  md: "0.65rem"
  lg: "0.75rem"
  xl: "1rem"
  composer: "1.15rem"
  pill: "999px"
  circle: "50%"
spacing:
  xs: "0.25rem"
  sm: "0.5rem"
  md: "0.75rem"
  lg: "1rem"
  xl: "1.5rem"
  2xl: "2rem"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.bg}"
    rounded: "{rounded.sm}"
    padding: "0.6rem 0.75rem"
    height: "2.5rem"
  button-primary-rail:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.bg}"
    rounded: "{rounded.md}"
    padding: "0.7rem 0.85rem"
    height: "2.65rem"
  button-outline:
    backgroundColor: "transparent"
    textColor: "{colors.text}"
    rounded: "{rounded.sm}"
    padding: "0.6rem 0.75rem"
    height: "2.5rem"
  button-quiet:
    backgroundColor: "transparent"
    textColor: "{colors.text-muted}"
    rounded: "9px"
    padding: "0.45rem 0.6rem"
  button-quiet-hover:
    backgroundColor: "{colors.panel-2}"
    textColor: "{colors.text}"
  button-send:
    backgroundColor: "{colors.accent-deep}"
    textColor: "{colors.text}"
    rounded: "{rounded.circle}"
    size: "2.75rem"
  button-approve:
    backgroundColor: "{colors.accent-deep}"
    textColor: "{colors.text}"
    rounded: "{rounded.pill}"
    padding: "8px 14px"
  button-approval-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.text}"
    rounded: "{rounded.pill}"
    padding: "8px 14px"
  input-field:
    backgroundColor: "{colors.bg}"
    textColor: "{colors.text}"
    rounded: "{rounded.sm}"
    padding: "0.65rem 0.75rem"
  composer:
    backgroundColor: "{colors.panel-float}"
    textColor: "{colors.text}"
    rounded: "{rounded.composer}"
    padding: "0.55rem 0.65rem 0.55rem 1rem"
  conversation-item:
    backgroundColor: "transparent"
    textColor: "{colors.text}"
    rounded: "{rounded.md}"
    padding: "0.8rem 0.75rem"
  conversation-item-active:
    backgroundColor: "{colors.accent-soft}"
    textColor: "{colors.text}"
  segmented-nav-active:
    backgroundColor: "{colors.panel-2}"
    textColor: "{colors.text}"
    rounded: "0.45rem"
  user-bubble:
    backgroundColor: "{colors.panel-2}"
    textColor: "{colors.text}"
    rounded: "1rem 1rem 0.25rem 1rem"
    padding: "0.75rem 1rem"
  settings-card:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    rounded: "{rounded.xl}"
    padding: "1.5rem"
  dialog:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    rounded: "{rounded.xl}"
    padding: "1.5rem"
  menu-option:
    backgroundColor: "{colors.panel-2}"
    textColor: "{colors.text}"
    rounded: "{rounded.lg}"
    padding: "0.8rem 1rem"
---

# Design System: Verna

<!--
Rewritten with the December 2026 revamp, when the 16 layered stylesheets were
replaced by one file, App/ui/verna.css. Values below are what that file
declares; screenshots were checked in Grafite, Papel, Areia, Verde musgo,
Ártico and Pétala at 1440x900 with the test mock bridge. Names marked
"(inferred)" come from the earlier scan and PRODUCT.md, not from a person.
-->

## Overview

**Creative North Star: "The Lamplit Study"** (inferred)

Verna's desktop UI reads like a private study with one good lamp: dim, warm-neutral surfaces, a single soft accent and an old-style serif that appears only at moments of address (the brand, the welcome greeting, page and dialog titles). Everything else is the operating system's sans at small, even sizes. It is a calm Operate-mode workspace built to stay open all day beside other work.

Density is moderate and conversation-first. A rail (conversations grouped by date, pinned tools, model and context status) sits beside one centered reading column whose width Hiro picks (45, 54 or 68rem). What Verna is doing is shown where Hiro is looking: each turn's tool calls appear inline in the conversation as a compact step list, and the rail footer always names the model and draws the context window as a meter. The surface that carries the work stays flat on `bg`; structure comes from tonal steps (`bg`, `panel`, `panel-2`) and hairline translucent borders.

The system is theme-first. Nine palettes share one set of semantic tokens (`bg`, `panel`, `panel-2`, `panel-float`, `text`, `text-muted`, `accent`, `accent-deep`, `accent-soft`, `border`, `border-strong`, `danger`, `code-bg`); the body font, text scale and column width are also preferences. New UI is written against the tokens, never against one palette.

**Key Characteristics:**
- One stylesheet, `App/ui/verna.css`, in numbered sections; each component is declared once.
- Nine swappable palettes on one semantic token set; Grafite (dark) and Papel (light) are the defaults behind "follow the system".
- One accent per theme, used for selection, focus, primary actions and the welcome italic.
- Serif display for address; system sans for all work; mono for code, paths, tool names and numbers.
- Tonal layering and hairline borders instead of shadows on working surfaces.
- rem everywhere, so the in-app text scale (90 to 120%) and Windows text scaling reach every component.
- Container queries keep the header and composer usable at large text sizes and beside an open inspector.

## Source layout

`verna.css` is read top to bottom: 1 tokens and palettes, 2 base (reset, scrollbars, focus, icons), 3 controls, 4 boot, 5 shell and rail, 6 header, 7 conversation, 8 live activity, 9 composer, 10 inspector, 11 dialogs, 12 toasts, 13 settings, 14 motion, responsive layouts and accessibility. To change a component, edit its section; a later override is a bug. Only `vendor/highlight.css` and `vendor/katex/katex.min.css` load beside it.

JavaScript owns behavior and ids; the stylesheet owns appearance. `shell.js` (loaded last) adds the inline tool steps, the rail model name, the context meter and the header identity by observing existing hooks (`vernaExperience`, `#contextUsage`, `#convList`); it holds no model logic.

## Colors

Low-chroma neutrals tinted toward each theme's hue, with a single desaturated accent that is pale on dark themes and deep on light ones.

### Primary
- **Lamplight Periwinkle** (`accent`, inferred name): the one accent. Focus outlines, the composer's focus border and 3px `accent-soft` halo, the filled primary actions ("Nova conversa", load model, save runtime, menu submit, send), active tab underlines, the running-step spinner, links in messages and the italic line of the welcome greeting. In Papel it deepens to **Ink Indigo**.
- **Deep Periwinkle** (`accent-deep`): a quiet filled state. `::selection`, checked switches, the rail badge and lowered form submits. On light themes it is a pale tint, so it always reads as "accent, lowered".
- **Accent Wash** (`accent-soft`): inline code, the composer focus halo, skill chips, the welcome emblem.

### Derived states
Computed in `:root` from each palette, so no theme needs its own copies:
- `--selected` (13% `accent`) and `--selected-line` (45% `accent`): the selected conversation, inspector file, command result, settings section and research mode.
- `--hover` (6% `text`): row hover. `--hover-tint` (10% `accent`) deepens tinted controls; `--hover-solid-tint` (12% `text`) lifts filled ones.
- `--warning` and `--success`: fixed hues mixed 55% with `text`, so they keep contrast on light and dark palettes. With `--danger` they are the only status colors.
- `--diff-added` / `--diff-removed`: pale on dark schemes, deep on light ones.

### Neutral
- **Graphite Ground** (`bg`): the app background, header, composer well, settings page and field fills.
- **Rail Slate** (`panel`): the rail, settings cards, dialogs, menus, popovers, inspector.
- **Raised Slate** (`panel-2`): user bubbles, the active segmented button, toasts, option rows.
- **Floating Glass** (`panel-float`, ~95% opaque): the composer only.
- **Bone Text** (`text`) and **Fog Text** (`text-muted`).
- **Hairline** (`border`) and **Hairline Strong** (`border-strong`): every divider and outline.
- **Code Well** (`code-bg`): code blocks, diffs, tool arguments, the MCP editor.
- **Danger** (`danger`): full-access permission, recording, the stop button, failed steps.

### The nine palettes
All define the same 13 tokens in section 1 of `verna.css`; `.impeccable/design.json` keeps the earlier scan's values.

| Theme (UI label) | Scheme | bg | accent |
|---|---|---|---|
| dark · Grafite | dark | `#181b20` | `#acbafa` |
| light · Papel | light | `#faf9f6` | `#4e5ea3` |
| sepia · Areia | light | `#f5efe4` | `#86603c` |
| ocean · Azul profundo | dark | `#101d2a` | `#79cced` |
| forest · Verde musgo | dark | `#14221c` | `#a4d49a` |
| amethyst · Violeta | dark | `#201a2b` | `#d2b1f2` |
| nord · Ártico | dark | `#2e3440` | `#88c0d0` |
| aurora · Céu claro | light | `#f1f7fb` | `#246581` |
| rose · Pétala | light | `#fcf4f5` | `#984466` |

`appearance.js` sets `data-theme`, `data-color-scheme`, `data-compact`, `--conversation-width` and `--ui-font-size` on `<html>` before first paint. Per-scheme extras (light syntax colors, diff colors, shadows) key off `data-color-scheme`.

### Named Rules
**The Token-Only Rule.** UI colors come from the 13 palette tokens and the derived states. A hex literal in a component is a bug in eight of the nine themes. The only literals left are inside the palettes, the derived-state seeds and the light syntax-highlight colors.

**The One Accent Rule.** Each theme has exactly one accent. Status hues appear only to report state.

**The Lowered Accent Rule.** One full-`accent` action per area; other filled controls use `accent-deep` or `--selected`.

## Typography

**Display Font:** Georgia (Palatino Linotype, Book Antiqua, serif), fixed for every theme.
**Body Font:** the preference in Settings > Aparência. Default "Sistema" = Segoe UI. Alternatives: "Literária" (Georgia), "Técnica" (Consolas).
**Mono Font:** `"Cascadia Code", ui-monospace, "JetBrains Mono", …` for code, paths, tool names, option numbers and numeric inputs (tabular numerals).

### Type ramp
| Token | Size | Role |
|---|---|---|
| `--text-xs` | 0.75rem / 12px | Meta, captions, chips, badges, step names and arguments, conversation date groups. The floor. |
| `--text-sm` | 0.8125rem / 13px | Body UI: controls, menus, rail rows, settings descriptions, inspector text, code. |
| `--text-md` | 0.875rem / 14px | Header conversation title, page intro, prompt-tile titles. |
| `--text-base` | 0.9375rem / 15px | Conversation text and the composer. |
| `--text-lg` | 1.125rem / 18px | Settings card titles. |
| `--text-xl` | 1.375rem / 22px | Workspace and activity dialog titles (serif). |
| `--text-2xl` | 1.625rem / 26px | The boot wordmark. |

### Hierarchy
- **Display** (serif 400, clamp(2.5rem, 4.6vw, 3.9rem), -0.05em): the empty-conversation greeting; its second line is italic `accent`.
- **Headline** (serif 400, clamp(2rem, 3.5vw, 2.6rem)): the Configurações title.
- **Brand** (serif 400, 1.75rem): the rail wordmark beside the 2.5rem masked logo.
- **Dialog title** (serif 500, 1.45rem): interactive questions; workspace dialogs use `--text-xl`. Message Markdown headings use the serif at 500.
- **Body** (`--text-base`, line-height 1.75): assistant text. User bubbles use 1.65.
- **Meta** (`--text-xs`, `text-muted`): previews, captions, step durations, the context label.

### Named Rules
**The Address Rule.** The serif is for moments when Verna addresses Hiro or names a place. Controls, data, labels and status never use it.

**The No-Bold-Serif Rule.** Display type stays at 400 (500 for dialog and Markdown headings).

**The 12px Floor.** Functional text never renders below `--text-xs` at 100% scale. A crowded header hides labels behind icons; it never shrinks text.

## Layout

- **Shell:** a grid of `--rail-width` (17rem; 15rem at 800px and below) and `minmax(0, 1fr)`. The rail can collapse entirely (`sidebar-collapsed`).
- **Compact mode:** when `data-compact="true"` (window 37.5rem wide or less), the rail becomes a fixed slide-over below the header, `min(18rem, 100vw - 3rem)` wide, with `--shadow-slide`.
- **Rail:** brand, "Nova conversa", search, project filter, then the conversation list grouped under Hoje, Ontem, Últimos 7 dias and Mais antigas (no groups while searching). Below it the pinned tools (icon, label, unread badge on Caixa de entrada; a new install pins Tarefas, Caixa de entrada and Aprendizado), the Ferramentas popover, and the footer: status dot, state, model name, the context label and a 3px meter that turns `--warning` at 70% and `--danger` at 90%.
- **Header:** 3.5rem, `bg`, hairline bottom border. It names the open conversation (title and preview). It is a `chat-header` size container: at 46rem the caption hides, at 35rem icon buttons lose their labels, at 27rem the identity hides, at 25rem the page tabs tighten.
- **Conversation column:** `padding-inline: max(1.5rem, (100% - var(--conversation-width)) / 2)`, 1.25rem between messages, extra space before a user turn, tighter between consecutive same-role messages.
- **Composer:** the column's width, inside a `composer` size container. Wide: the input across the top; tools, permission, screen, voice and send below. Under 34rem: tools, input and send on one row; permission, screen and voice below. Controls are 2.75rem (44px).
- **Inspector:** a fixed right panel, `--context-width` (default 420px) with a 6px resize handle and underline tabs. Above 1250px the shell narrows to make room; at 1250px and below it overlays with `--shadow-slide`.
- **Settings:** a two-column page: a sticky section index (11rem) beside the cards (max 66rem in all). Below 900px the index becomes a sticky horizontal strip. Setting rows are `1fr minmax(10rem, 15rem)` and stack at 800px.
- **Spacing rhythm:** 0.25rem steps.

## Elevation & Depth

Flat at rest, tonal in structure. Shadows only mark what floats above the work.

### Shadow Vocabulary
- `--shadow-pop`: menus, popovers, the @-mention list, toasts, the jump-to-latest pill.
- `--shadow-dialog`: modal dialogs, over `--backdrop` (one backdrop for every dialog).
- `--shadow-slide`: the compact rail and the overlaid inspector.
- **Focus halo** (`0 0 0 3px var(--accent-soft)`): the focused composer and command query.
- The composer carries a near-invisible resting shadow to soften its edge on light themes.

### Named Rules
**The Flat Work Rule.** The conversation, settings content and inspector panes carry no shadow.

## Shapes

Radii come from five tokens that grow with the surface: `--r-xs` (0.375rem: chips, inline code, small buttons), `--r-sm` (0.5rem: inputs, rows, buttons), `--r-md` (0.625rem: rail controls, code blocks, menus' rows), `--r-lg` (0.875rem: cards inside dialogs, prompt tiles, the step list, toasts), `--r-xl` (1.125rem: settings cards, dialogs, the composer, user bubbles) and `--r-pill`. The user bubble pinches its speaker-side corner to `--r-xs`. The send button is a circle; the permission select and stop button are pills. The logo is a CSS mask filled with `accent`.

Borders are 1px and translucent. Selection uses `--selected` with `--selected-line`, or a 2px inset `accent` edge in lists (settings index, command results). Active tabs use a 2px `accent` underline. Empty states use a dashed `border-strong` outline.

## Components

### Buttons
- **Primary:** `accent` fill, `bg` text. One per area ("Nova conversa", save runtime, load model, menu submit) plus send.
- **Lowered:** `accent-deep` or `--selected` fill with `text`.
- **Outline:** transparent, `border-strong`, `--r-sm`.
- **Quiet:** transparent, no visible border, `text-muted`; header actions, composer icons, message actions, inspector header actions.
- **Hover / Focus:** under a fine pointer, a flat `--hover` fill (filled buttons lift with `--hover-solid-tint`); nothing moves or scales. Focus is a 2px `--focus-ring` outline. Disabled is 50% opacity.

### Live activity (signature)
`.turn-activity`: a `details` card in the conversation, `--r-lg`, hairline border, `panel` at 60%. While the turn runs it is open and titled "Trabalhando" (or "Aguardando sua autorização"), with a count of steps. Each `.activity-step` is a row: a status glyph (spinner while running, `?` in `--warning` while waiting for approval, `✓` in `--success`, `✕` in `--danger`, `–` when interrupted), the tool name in mono, a one-line argument summary (path, command, query or URL) and the duration. Clicking a step opens its full record in the inspector. When the turn ends the spinner stops, the card folds to one line ("Usou ferramentas · 3 etapas · 9.6 s") and stays open only if a step failed. A new card starts when a reply or progress note came after the previous one, so the conversation reads in order.

### Composer
A `panel-float` capsule (`--r-xl`, `border-strong`). The "+" opens attachments, research depth, thinking level and the autonomous switch. The permission select is a pill: `danger` for yolo, `accent` for read-only, `--warning` for trusted project. While generating, send is replaced by a `danger` stop pill. Attachment and skill chips sit above it.

### Messages
- **Assistant:** unboxed text; serif Markdown headings, `accent` links, inline code on `accent-soft`, code blocks on `code-bg` with a header strip and copy button.
- **User:** `panel-2` bubble, max 80%.
- **Progress (autonomous):** dashed box, muted italic.
- **Actions:** a small `panel` toolbar under the message on hover or focus, always visible on touch.
- **Continue:** when the latest turn stopped (cancelled, interrupted, incomplete, error), its last answer ends with a muted note and an outline "Continuar" button (chevrons icon), always visible; it sends "Continuar" through the composer and leaves when a turn starts.
- **Thinking:** a collapsible muted block with a left rule.

### Rail
See Layout. Conversation rows are `--r-md`; the active row uses `--selected` and `--selected-line`. The Ferramentas popover is an opaque `panel` card with icons and a star to pin each tool.

### Dialogs
Every dialog shares `--backdrop`, `panel`, `border-strong`, `--r-xl` and `--shadow-dialog`. The approval card names the tool in mono `accent` with arguments in a `code-bg` well. Interactive questions use a serif title and numbered option rows. The command palette marks the selected result with `--selected` and an inset `accent` edge.

### Toasts
Top-right under the header, `panel-2` cards with a dot and border in the status hue.

### Inspector
Underline tabs on one row (Arquivo, Plano, Alterações, Navegador, Atividade, Inferência). The activity timeline uses `accent` dots on a hairline spine; error and cancelled dots use `--danger` and `--warning`.

### Motion
- `--ease-out` for arrivals and state changes; 120 to 200ms. `verna-arrive` (6px rise and fade, no blur) for new messages, menus, chips, toasts and activity cards; `verna-panel` for dialogs; `verna-slide` for the inspector.
- Nothing animates at rest: the thinking dots and step spinners run only while a turn runs.
- Boot: a 260ms mark, dismissed 300ms after load.
- Reduced motion collapses all motion; forced colors get system outlines.

## Do's and Don'ts

### Do:
- **Do** edit the component's own section of `verna.css`, and check Grafite, Papel and one tinted theme (Areia or Verde musgo).
- **Do** size type from the `--text-*` ramp, radii from `--r-*` and spacing in rem.
- **Do** show agent work in the conversation (the step list) and keep the inspector for full detail.
- **Do** keep one full-`accent` primary action per area.
- **Do** put floating things on `panel` with `border-strong` and a shadow token. Working surfaces stay flat.
- **Do** use container queries for chrome that must survive large text and an open inspector.
- **Do** keep touch targets in the composer at 2.75rem.

### Don't:
- **Don't** add a second stylesheet or re-declare a component in a later section.
- **Don't** add hex or rgba literals for UI colors, or new status colors per component.
- **Don't** add px font sizes or radii.
- **Don't** leave an animation running while Verna is idle.
- **Don't** put a bubble around assistant messages or a shadow under the conversation or settings.
- **Don't** place the logo as an image, bold the serif, or set controls in it.
- **Don't** imply a cloud dependency in visuals or copy (PRODUCT.md, "Local is the point").
