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
  # Status hues (not themed; tuned for dark surfaces, see Colors > drift).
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
Recorded by /impeccable document (scan mode) from the rendered UI in App/ui, not
from intentions. No person was available to answer the qualitative questions in
the document playbook, so the North Star, color names and philosophy lines are
INFERRED from the code and PRODUCT.md. Each inference is marked "(inferred)".
Values are the resolved cascade as Chromium renders it (later stylesheets win),
captured in the Grafite and Papel themes at 1440x900 with the test mock bridge.
-->

## Overview

**Creative North Star: "The Lamplit Study"** (inferred)

Verna's desktop UI reads like a private study with one good lamp: dim, warm-neutral surfaces, a single soft accent and an old-style serif that appears only at moments of address (the brand, the welcome greeting, page titles, dialog questions). Everything else is the operating system's own sans at small, even sizes. The stylesheet calls itself "a quiet editorial layer", and that is the honest summary: a calm Operate-mode workspace with editorial seasoning, built to stay open all day beside other work rather than to impress on first sight.

Density is moderate and conversation-first. A fixed rail (projects, conversations, tools, settings, runtime state) sits beside one centered reading column whose width Hiro picks (45, 54 or 68rem). The surface that carries the work (conversation, settings, inspector) stays flat on `bg`; structure comes from tonal steps (`bg`, `panel`, `panel-2`) and hairline translucent borders, not from shadows. Personality lives in the copy and in one small flourish: the italic accent line of the welcome greeting. Hover feedback is a flat tint and a hairline ring, so the window stays calm all day.

The system is theme-first. Eight palettes share one set of semantic tokens (`bg`, `panel`, `panel-2`, `panel-float`, `text`, `text-muted`, `accent`, `accent-deep`, `accent-soft`, `border`, `border-strong`, `danger`, `code-bg`); the body font, text scale and column width are also preferences. New UI must be written against the tokens, never against one palette.

**Key Characteristics:**
- Eight swappable palettes on one semantic token set; Grafite (dark) and Papel (light) are the defaults behind "follow the system".
- One accent per theme, used for selection, focus, primary actions and the welcome italic.
- Serif display for moments of address; system sans for all work; mono for code, paths and numbers.
- Tonal layering and hairline borders instead of shadows on working surfaces.
- rem-based sizing so the in-app text scale (90 to 120%) and Windows text scaling apply everywhere they are respected.
- Container queries keep the header and composer usable at large text sizes.

## Colors

Low-chroma neutrals tinted toward each theme's hue, with a single desaturated accent that is pale on dark themes and deep on light ones.

### Primary
- **Lamplight Periwinkle** (`accent`, inferred name): the one accent. The selected conversation's outline (55% `accent` mix), focus outlines, the composer's focus border and 3px `accent-soft` halo, the filled primary actions ("Nova conversa", load model, save runtime, menu submit), active tab underlines, section numbers, links in messages and the italic line of the welcome greeting. In Papel it deepens to **Ink Indigo** (`paper-accent`).
- **Deep Periwinkle** (`accent-deep`): a quiet filled state. The send button, the approval "Confirmar" button, `::selection`, checked select options and workspace form submits. On light themes it becomes a pale tint (`paper-accent-deep`), so it always reads as "accent, lowered".
- **Accent Wash** (`accent-soft`, roughly 6 to 9% alpha): selected-row and selected-tab fills, hover fills on settings jumps and options, inline code background, status callouts (`#modelStatus`, `#runtimeStatus`), the composer focus halo.

### Neutral
- **Graphite Ground** (`bg`): the app background, chat header, composer well, settings page, and the fill of inputs and selects (fields sit *darker* than the cards around them in dark themes, lighter in light themes).
- **Rail Slate** (`panel`): the rail, settings cards, dialogs, menus, popovers, context panel.
- **Raised Slate** (`panel-2`): one step up. User message bubbles, active segmented-nav button, toast cards, hover fill for quiet buttons, menu options.
- **Floating Glass** (`panel-float`, ~94% opaque): the composer only.
- **Bone Text** (`text`) and **Fog Text** (`text-muted`): primary and secondary text. Muted carries captions, previews, hints, idle icon buttons and the rail labels.
- **Hairline** (`border`, ~7% white) and **Hairline Strong** (`border-strong`, ~15% white): all dividers and outlines. Translucent, so they adapt to whatever surface they sit on.
- **Code Well** (`code-bg`): fenced code blocks.
- **Danger** (`danger`): the full-access permission level, recording state, approval errors. Pale pink on dark themes, crimson on light ones.

### The eight palettes
All define the same 13 tokens in `App/ui/appearance.css`; full values for the six not listed in the frontmatter are in `.impeccable/design.json`.

| Theme (UI label) | Scheme | bg | accent |
|---|---|---|---|
| dark · Grafite | dark | `#181b20` | `#acbafa` |
| light · Papel | light | `#faf9f6` | `#4e5ea3` |
| sepia · Areia | light | `#f5efe4` | `#86603c` |
| ocean · Azul profundo | dark | `#101d2a` | `#79cced` |
| forest · Verde musgo | dark | `#14221c` | `#a4d49a` |
| amethyst · Violeta | dark | `#201a2b` | `#d2b1f2` |
| aurora · Céu claro | light | `#f1f7fb` | `#246581` |
| rose · Pétala | light | `#fcf4f5` | `#984466` |

`appearance.js` sets `data-theme` and `data-color-scheme` on `<html>` before first paint. Per-scheme extras key off `data-color-scheme` (light syntax-highlight colors, diff colors) or `data-theme`.

### Named Rules
**The Token-Only Rule.** New UI uses the 13 semantic tokens and nothing else for surface, text, border and accent. A hex literal in a component is a bug in seven of the eight themes.

**The One Accent Rule.** Each theme has exactly one accent. Status hues (success, warning, error, diff) are the only other chromatic colors, and they appear only to report state, never to decorate.

**The Lowered Accent Rule.** Filled controls that are important but not the page's main action use `accent-deep` with `text`; only the single main action per area uses full `accent` with `bg` as its text color.

### Recorded drift (not fixed)
- **Dead and half-dead token layers.** `style.css :root` (an older indigo palette, accent `#627aca`) is always overridden by `appearance.css`. `redesign.css :root` still sets `--text-muted: #aaa8b3`, `--danger`, `--radius-control: 9px`, `--radius-panel: 14px` and `color-scheme: dark`; the colors are overridden, the radius tokens are each used once. `refinement.css` overrides `text-muted` again for Papel (`#5e6370`) and Sepia (`#685a4a`), so the values in `appearance.css` for those two are not what renders. `--control-radius` is defined and never used.
- **About 140 hard-coded colors** sit outside the token set (counted in every stylesheet except `appearance.css`'s theme blocks). The visible ones:
  - The legacy indigo `rgba(98,122,202,.18)` border on `.btn-solid` shows on the send and approve buttons in every theme, including sepia and forest. The `.thinking-select` hover border uses the same indigo.
  - The status hues are fixed and dark-tuned: errors appear as `#f5a6a6`, `#ffb4b4`, `#ffb3ae`, `#ffb4aa` and `#ed9d9d`, warnings as `#dcc28b` and `#d9c79a`, success as `#8fc9ae`. On the four light themes they lose contrast. Only the diff colors switch per scheme.
  - The autonomous-cancel button uses `rgba(220,90,90,…)` and `#e08080`, and the recording state uses `#79343e`, both with `!important`.
  - Backdrops vary: `#0009`, `#0008`, `rgba(0,0,0,.65)`, `rgba(10,10,12,.6)` and `#080c146b` with a 5px blur.
  - `.browser-visual` uses `#252832`, and the focus and located-message outlines use `#9daef3` (see Components).

## Typography

**Display Font:** Georgia (with Palatino Linotype, Book Antiqua, serif), fixed for every theme.
**Body Font:** the preference in Settings > Aparência. Default "Sistema" = Segoe UI (with system-ui, -apple-system, sans-serif). Alternatives: "Literária" = Georgia, Palatino Linotype; "Técnica" = Consolas, Cascadia Code, ui-monospace.
**Label/Mono Font:** `ui-monospace, "JetBrains Mono", "SFMono-Regular", Menlo, monospace` for code, section numbers, menu option numbers, numeric inputs and range ends (with tabular numerals).

**Character:** A bookish serif used only to address Hiro, set against the native Windows sans for everything operational. The serif is tightly tracked (negative letter-spacing from -0.025em to -0.055em) and always weight 400 or 500, never bold.

### Type ramp
Functional sizes come from one ramp, defined as custom properties in `appearance.css` `:root`. Rules use the tokens, not literal values.

| Token | Size | Role |
|---|---|---|
| `--text-xs` | 0.75rem / 12px | Meta and captions, badges, chips, shortcut hints, toast titles, rail labels, eyebrows. The floor: no operational text goes below it. |
| `--text-sm` | 0.8125rem / 13px | Body UI: controls, menus, settings descriptions, inspector text, code, welcome prompt tiles. |
| `--text-md` | 0.875rem / 14px | Emphasized UI: setting labels, header conversation title, page intro, prompt-tile titles. |
| `--text-base` | 0.9375rem / 15px | Conversation text and the composer. |
| `--text-lead` | 1rem / 16px | Large UI in the older panels. |
| `--text-lg` | 1.125rem / 18px | Settings card titles and section titles. |
| `--text-xl` | 1.375rem / 22px | Panel headings in the older layers. |
| `--text-2xl` | 1.625rem / 26px | Large figures in the older layers. |

The serif roles (display, headline, brand, dialog title, Markdown headings) keep their own named sizes below; they are voice, not ramp steps.

### Hierarchy
- **Display** (400, clamp(2.7rem, 5vw, 4.3rem), line-height 1.1, -0.055em): the empty-conversation greeting only; its second line is italic in `accent`. Drops to 3.25rem on short windows (height up to 850px).
- **Headline** (400, clamp(2rem, 3.5vw, 2.65rem), -0.045em): the Configurações page title.
- **Brand** (400, 1.85rem, -0.04em): the "Verna" wordmark in the rail, beside the masked logo.
- **Dialog title** (serif 500, 1.5rem, 1.25rem on small screens, line-height 1.4): the question in interactive-question dialogs. The Aparência type preview shows a 1.6rem serif specimen. Message Markdown headings use the same serif at 500 (h1 1.65rem, h2 1.4rem, h3 1.15rem).
- **Title** (sans 600, `--text-lg`): settings card headings. Chat header conversation title is sans 600 at `--text-md`.
- **Body** (400, `--text-base`, line-height 1.85): conversation text and the composer input (composer line-height 1.65). The column is capped by the chosen conversation width (45, 54 or 68rem).
- **Body UI** (400, `--text-sm`, line-height 1.65): most controls, settings descriptions, rail search, menus, command palette rows, inspector text. Secondary captions step down to `--text-xs`.
- **Meta** (400, `--text-xs`, `text-muted`): conversation previews, header caption, toast titles, attachment chip info, runtime state badge, range ends, command palette footer, the "Ctrl K" shortcut.
- **Label** (600, `--text-xs`, +0.09em): rail section labels ("Projeto", "Estado"). Sentence case, not uppercase. Weight and tracking separate it from meta, not size.
- **Eyebrow**: retired. Kicker labels above headings are not used anywhere (the `.eyebrow` rule is unused). The inspector's uppercase status kicker (`--text-xs`) is a task status, not a decorative label.
- **Mono** (`var(--font-mono)`): code at `--text-sm`; inspector paths, diffs, URLs and file names at `--text-xs`. There is one mono stack; nothing hard-codes its own.

The in-app scale sets `html { font-size: 90% to 120% }` as a percentage, so it multiplies Windows text scaling instead of replacing it. Every font size in every layer is in rem (or em for inline code and math), so the whole interface follows it, including the context inspector, toasts, command palette and workspace cards.

### Named Rules
**The Address Rule.** The serif is for moments when Verna addresses Hiro or names a place (greeting, page title, dialog question, brand, message headings). Controls, data, labels and status are never set in the display face.

**The No-Bold-Serif Rule.** Display type stays at 400 (500 for dialog and Markdown headings). Hierarchy in the serif comes from size and tight tracking, not weight.

**The 12px Floor.** Functional text never renders below `--text-xs` at 100% scale. A smaller narrow-window variant is not a fix for a crowded header; hide the label behind its icon instead.

### Recorded drift (not fixed)
- **A font choice the UI can't reach.** `appearance.js` accepts a fourth body font, "humanist" (Candara, Calibri, Trebuchet MS), but Settings offers no option for it.
- **Literal values survive in overridden rules.** The older layers still carry their original rules under the newer ones; they now use ramp tokens, but some are dead (overridden by `appearance.css` or `refinement.css`) and could be deleted.

## Layout

- **Shell:** a two-column grid, rail plus `minmax(0, 1fr)`. The rail is 16rem (13.75rem at 800px and below). It can be collapsed entirely (`sidebar-collapsed`).
- **Compact mode:** `appearance.js` sets `data-compact="true"` when the window is 37.5rem wide or less (600px at 100%, 900px at 150%). The rail then becomes a fixed slide-over below the header (`min(18rem, 100vw - 3rem)` wide, `12px 0 30px #0006` shadow). A 600px media query repeats this for the default text size.
- **Header:** at least 4.4rem tall, padded `.75rem 1.5rem`, with a hairline bottom border. It is a `chat-header` size container: at 46rem the conversation identity hides, at 35rem the icon buttons lose their labels, and at 27rem the padding tightens. Wrapping is the last resort.
- **Conversation column:** centered with `padding-inline: max(1.5rem, (100% - var(--conversation-width)) / 2)`. Messages are spaced 2rem apart. Assistant messages are unboxed text at full column width; user messages are right-aligned bubbles (max 80%, 92% under 800px). Consecutive same-role messages tighten by 8px.
- **Composer:** pinned below the column, the same width as the column, padded `.8rem 1.5rem 1.25rem`. It is a `composer` size container: under 40rem it becomes a two-row grid (input on top; tools, permission, screen, voice and send below).
- **Context panel (inspector):** a fixed right panel, resizable through `--context-width` (default 420px) with a 6px drag handle. The shell narrows to make room above 1250px. At 1250px and below the panel overlays the content with a `-12px 0 40px #0006` shadow.
- **Settings:** a scroll page padded `clamp(1.25rem, 4vw, 3.5rem)` with a 58rem max content width. It has a sticky "jump" bar and stacked cards. Each setting row is a 2-column grid (`1fr` and `minmax(10rem, 15rem)`) that collapses to one column at 800px.
- **Spacing rhythm:** steps of 0.25rem: 0.25, 0.5, 0.75, 1, 1.25, 1.5 and 2rem. The rail uses 0.75rem gaps, cards pad 1.5rem (1rem on narrow screens), the welcome prompts use a 0.75rem grid gap.
- **Breakpoints in use:** 1250, 1100, 800, 760, 600, 480 and 450px media queries, the 37.5rem compact switch, and container queries at 46, 35 and 27rem (header) and 40rem (composer). `@media (hover: none), (pointer: coarse)` reveals hover-only controls and raises buttons to 40px.

## Elevation & Depth

The system is flat at rest and tonal in structure: depth comes from stepping `bg`, then `panel`, then `panel-2` and from translucent borders. Shadows are kept for things that genuinely float above the work (composer, menus, dialogs, toasts, slide-over panels). There are no colored glows. Even the resting shadows on the composer and settings cards are nearly invisible (alpha 0.02 to 0.03); they exist only to soften the edge on light themes.

### Shadow Vocabulary
- **Resting whisper** (`box-shadow: 0 .5rem 2rem #00000008`): the composer. The settings cards use `0 .25rem 1.5rem #00000005`, the sticky settings jump bar `0 .25rem 1rem #00000008`.
- **Focus halo** (`box-shadow: 0 0 0 3px var(--accent-soft)`): the composer while focused, together with an `accent` border.
- **Hover ring** (`box-shadow: inset 0 0 0 1px var(--border-strong)`): any button or conversation row under a fine pointer. It is inset, so nothing grows past its bounds.
- **Popover** (`0 8px 24px #0006`, `0 .6rem 2rem #0004`, native select picker `0 .5rem 1.5rem #0003`): message menus, the @-mention list and select popups.
- **Dialog** (`0 18px 50px rgba(0,0,0,.35)`; interactive-question dialogs `0 1.5rem 5rem #0005`): modal cards over a dimmed backdrop.
- **Slide-over** (`12px 0 30px #0006`, `-12px 0 40px #0006`): the compact rail and the overlaid context panel.
- **Toast** (`0 5px 20px #0005`): notification cards.

### Named Rules
**The Flat Work Rule.** The surface Hiro reads and types on (conversation, settings content, inspector panes) carries no shadow. A shadow means "this floats above the work and will go away".

## Shapes

Gently rounded rectangles throughout, with radius growing with the size of the surface. The canonical rem steps are 0.35rem for status strips and number inputs, 0.5rem for inputs, selects and settings buttons, 0.65rem for rail controls and conversation rows, 0.75rem for icon buttons, prompt tiles and option rows, and 1rem for cards, dialogs, menus and the user bubble. The composer is softest at 1.15rem. The user bubble's corner on the speaker's side is pinched to 0.25rem (`1rem 1rem .25rem 1rem`), so it reads as speech without a tail.

There are two exceptions to the rounded rectangle: the circular send button, and pill buttons in the approval dialog (`999px`). Toggles are pill tracks with circular thumbs. The logo is never placed as an image: it is a CSS mask (`verna-logo.png`) filled with `accent`, so it recolors with every theme.

Borders are always 1px and translucent (`border` or `border-strong`). The exceptions are the `accent`-mixed outlines on the selected conversation row and selected command result (55% and 45%), the `accent` 30% outline on status callouts (`#modelStatus`, `#runtimeStatus`), the hue-mixed outlines on typed toasts, and 2px active-tab underlines. No box carries a one-sided stripe. Empty states use a dashed `border-strong` outline.

### Recorded drift (not fixed)
About 30 distinct radius values are in use. The newer rem steps above coexist with px literals from older layers (7, 8, 9, 10, 11, 12, 14, 16 and 20px). The only radius tokens (`--radius-control`, `--radius-panel`) are each used once.

## Components

The components are refined and restrained (inferred): tinted rather than outlined where possible, small type, generous hit targets (at least 2.125rem, 2.75rem for composer icon buttons, 40px on touch).

### Buttons
- **Shape:** 0.5rem radius for settings and form buttons, 0.65rem in the rail, 9px for header buttons, circle for send, pill in the approval dialog.
- **Primary (filled accent):** `accent` background, `bg` text, 1px `accent` border. Used once per area: "Nova conversa" in the rail (600 weight, 2.65rem tall, icon plus label, left-aligned), load model, save runtime and dialog submit.
- **Lowered (filled accent-deep):** `accent-deep` background, `text` color. Used for send (2.75rem circle with a 1.35rem arrow icon), approval "Confirmar" (pill, 600 weight) and workspace form submits.
- **Outline:** transparent background, `text` color, 1px `border-strong`, 0.5rem radius, 2.5rem tall. Used for the secondary actions in settings footers.
- **Quiet:** transparent background with no visible border, `text-muted` color. Used for header actions, composer screen and voice buttons, and message actions. On hover they get a `panel-2` fill and `text` color.
- **Hover / Focus:** under a fine pointer, every button gains the hover ring (160ms color, border and shadow transitions; nothing moves or scales). Primary buttons instead shift their `accent` fill one step toward `text` (`--hover-solid-tint`, a flat 12% `text` overlay). Tinted and selected controls deepen their wash with `--hover-tint`, a flat 10% `accent` overlay. Links in messages keep solid `accent` text and thicken their underline. Focus is a 2px `accent` outline offset 3px. Disabled buttons sit at 50% opacity.

### Segmented navigation
The Conversa / Configurações switch in the header: a 1px `border` frame with 0.7rem radius and 0.2rem padding. Its buttons are `text-muted` at rest, and the active one (`aria-pressed`) fills with `panel-2` and switches to `text`. Settings jumps and context tabs follow the same pattern; the selected fill there is `accent-soft` with a `border-strong` outline. Runtime tabs use a 2px `accent` underline instead.

### Inputs / Fields
- **Style:** `bg` fill (darker than the card in dark themes), 1px `border-strong`, 0.5rem radius, padding `.65rem .75rem`, 0.8125rem text, `text-muted` placeholder at 80% opacity.
- **Selects:** themed natively. In WebViews that support `appearance: base-select`, the popup is a `panel` card with 0.65rem radius, options with 0.35rem radius, `accent-soft` on hover, `accent-deep` when checked, and an `accent` checkmark. `select:open` borders in `accent`.
- **Focus:** 2px `accent` outline (offset 2 to 3px). The composer is the exception: its border turns `accent` and it gains a 3px `accent-soft` halo instead of an outline.
- **Checkbox / radio / range:** `accent-color: var(--accent)`. Range tracks are 0.25rem tall with the filled part in `accent` and the rest in `border-strong`, and the thumb is an `accent` dot ringed in `panel`.

### Composer (signature)
A floating `panel-float` capsule (1.15rem radius, 1px `border-strong`, resting whisper shadow) that holds, in order: the tools "+" button (opens a `panel` menu with attach, research depth, thinking level and an autonomous-mode pill toggle), the autosizing textarea (max 180px), a borderless permission-level select (`text-muted`, `danger` for full access, `accent` for read-only), quiet screen and voice icon buttons, and the round send button. While a generation is running, send is hidden and a red pill cancel button appears. Voice states recolor the mic button: recording is `danger`, hands-free listening uses an `accent` border.

### Conversation rail
`panel` background with a hairline right border. From top to bottom: the masked logo with the serif wordmark, a `bg` project box (0.8rem radius), the primary "Nova conversa" button, search, and the conversation list. Each conversation is a 0.65rem row with a sans 500 title and a muted `--text-xs` preview. The active row gets an `accent-soft` fill and a full 1px outline of `accent` mixed 55% with transparent. The bottom of the rail holds the tools panel, settings (outlined `border`, `accent-soft` when pressed) and runtime status (a dot with an idle, thinking or tool state; while thinking, three dots fade in a soft 1.4s opacity wave that is paused whenever Verna is idle).

### Messages
- **Assistant:** no bubble. Plain text on `bg` at body size with line-height 1.85. Markdown headings in the serif, links in `accent` with a 3px underline offset, inline code on `accent-soft`, code blocks on `code-bg` (8px radius, copy button top-right), blockquotes with a 3px `accent` left rule in `text-muted`.
- **User:** a `panel-2` bubble with a 1px `border`, the pinched 1rem radius and padding `.75rem 1rem`.
- **Live progress (autonomous mode):** a dashed `border-strong` box with muted italic 13px text, so it never reads as the final answer.
- **Message actions:** a small `panel` toolbar (8px radius, 28px tall) that fades in below the bubble on hover or focus, and is always visible on touch.
- **Thinking stream:** a collapsible block at 0.8125rem above the answer.

### Cards / Containers
- **Settings card:** `panel` background, 1px `border`, 1rem radius, 1.5rem padding and the resting whisper shadow. The header carries a mono `accent` section number, a 1.1rem/600 title and a muted description. Rows are divided by `border` hairlines.
- **Workspace and activity cards:** `panel` or `bg` background, 1px `border`, 10px radius, 14 to 16px padding (older px layer).
- **Welcome prompt tiles:** three `panel` tiles (0.85rem radius, `border-strong`, at least 8rem tall) with an `accent` glyph, a 500-weight label and a muted hint. On hover the border turns `accent` and the tile gets the `accent-soft` wash. They stack to one column at 800px.

### Dialogs
- **Approval (signature of "Hiro stays in control"):** a native modal `<dialog>` whose `.modal` card is `panel` with a `border-strong` outline, 1rem radius, `0 18px 50px` shadow and a `modalPuff` entrance (280ms, slight blur-in). The tool name is set in mono `accent`, the arguments in a mono `bg` well, and the three actions are pills at the right: Cancelar (ghost), allow-for-this-conversation (ghost) and Confirmar (`accent-deep`, 600). The backdrop is `rgba(10,10,12,.6)`.
- **Interactive question (toolkit menu):** a `panel` dialog up to 34rem wide with 1.5rem padding and a blurred `#080c146b` backdrop. Its header is the serif 1.5rem question beside the close button, followed by numbered option rows (`panel-2`, 0.75rem radius, mono `accent` numbers, `accent` border on hover or focus) and an optional free-text area with an `accent` submit.
- **Command palette (Ctrl+K):** a `panel` dialog up to 640px wide with 16px radius. Results are 7px-radius rows; the selected one gets an `accent-soft` fill and a 1px `accent` outline (45% mix).
- **Workspace panels:** `bg` dialogs up to 820px wide with 16px radius over a `#0009` backdrop.

### Toasts
Stacked top-right, up to 360px wide: `panel-2` cards with a 1px outline (`border-strong` for info; for success, warning and error the fixed hue mixed 70% with `text`, at 55% alpha), a label (Informação, Concluído, Aviso, Erro) led by a small dot in the same hue, 10px radius and the toast shadow. A count shows when the same message repeats.

### Context inspector
A right-hand panel with a 3-up segmented tab bar (`bg` frame, `accent-soft` selected). Panes cover the plan (objective card on `panel-2`, an `accent` progress bar, step list with status glyphs), changed files (mono paths, a diff on `bg` with `diff-added` and `diff-removed`, undo controls) and browser tabs. The execution timeline uses `accent` dots on a `border-strong` spine, and errors turn the dot red.

### Motion
- **Easing:** `--ease-out: cubic-bezier(.22, 1, .36, 1)` (used about 30 times). `--ease-soft` is used once, for the boot fade.
- **Durations:** 120 to 180ms for state transitions (color, border, shadow, the hover ring at 160ms). Arrivals take 150 to 200ms (`verna-arrive`: 7px rise and fade for new messages, menus, chips and toasts; `verna-panel` for dialogs; `verna-context` for the inspector sliding in from 12px). The boot sequence runs 420 to 680ms (logo wipe, scale-in, name rise).
- **Reduced motion:** honored everywhere. Animations and transitions collapse.

### Recorded drift in components (not fixed)
- **Components restyled across many files.** The same selector is re-declared, with later files winning:
  - `.conv-new-btn` across 6 files (`style`, `redesign`, `appearance`, `refinement`, `hover` and the shared button rules in `workspace`).
  - `.composer` / `#composer` across 6 (`style`, `workspace`, `redesign`, `appearance`, `refinement`, `motion`).
  - Rail width set three times (240px, then 260px, then 16rem). Brand size three times (`--text-lg`, then 1.65rem, then 1.85rem). Message gap four times (24px, then 40px, then 2.5rem, then 2rem).

  To change a component, check every file in the load order. Don't trust the first rule you find.
- **Four focus-ring definitions:**
  - `redesign.css`: 2px `#9daef3` (a hard-coded periwinkle), offset 3px.
  - `appearance.css`: recolors that outline to `accent`.
  - `refinement.css`: `:is(button, input, select, textarea, summary, a):focus-visible`, 2px `var(--focus-ring)`, offset 3px.
  - Local rules for `select`, the MCP textarea (offset 2px) and the runtime card (offset 3px).

  The located-message highlight still uses `#9daef3`. `.thinking-select:focus` sets `outline: none` with higher specificity than the global rings, so the thinking-level select shows only a border-color change on focus.
- **Two global reduced-motion kill switches**: `style.css` sets 1ms and `refinement.css` sets 0.01ms.
- **The approval dialog's pill buttons** are the only pill-shaped text buttons in the app. They also carry the legacy indigo border noted under Colors.

## Do's and Don'ts

### Do:
- **Do** write every surface, text, border and accent against the semantic tokens and check the result in at least Grafite, Papel and one tinted theme (Sepia or Forest). That is the minimum check for the Token-Only Rule.
- **Do** size type from the `--text-*` ramp and spacing in rem on the 0.25rem rhythm (0.25, 0.5, 0.75, 1, 1.5 or 2rem), so the 90 to 120% text scale and Windows scaling apply.
- **Do** keep one full-`accent` primary action per area. Use `accent-deep` for the lowered filled action and quiet or outline buttons for the rest.
- **Do** put floating things (menus, dialogs, toasts, slide-overs) on `panel` with a `border-strong` hairline and a shadow from the Elevation vocabulary. Working surfaces stay flat.
- **Do** use the serif only for address (greeting, page and dialog titles, brand, message headings) at weight 400 or 500 with negative tracking.
- **Do** use `var(--font-mono)` for code, paths, tool names, section and option numbers, and numeric values (with `font-variant-numeric: tabular-nums`).
- **Do** give focus a 2px `accent` outline offset 3px (or the composer's border plus halo) and never remove it without a visible replacement.
- **Do** honor `prefers-reduced-motion` and keep state transitions at or under 200ms with `--ease-out`.
- **Do** use container queries, not only viewport media queries, for chrome that has to survive large text and an open context panel.

### Don't:
- **Don't** add hex or rgba literals for UI colors, including the legacy indigo `#627aca` / `rgba(98,122,202,…)` and the stray periwinkle `#9daef3`.
- **Don't** introduce new status colors per component. Until status tokens exist, reuse the fixed hues in the frontmatter and accept that they are dark-tuned.
- **Don't** add new px font sizes or radii. They opt out of the text-scale preference and add to the 30-value radius spread.
- **Don't** create another stylesheet layer that re-declares an existing component. Edit the rule that currently wins.
- **Don't** put a bubble around assistant messages or a shadow under the conversation or settings content.
- **Don't** place the logo as an image. Use the `accent`-filled CSS mask so it follows the theme.
- **Don't** bold the serif, set controls in it, or use uppercase labels (the inspector kicker is the lone exception).
- **Don't** imply a cloud dependency in visuals or copy (PRODUCT.md, "Local is the point").
