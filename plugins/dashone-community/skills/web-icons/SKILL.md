---
name: web-icons
description: Picks, vendors and implements icons for web projects - brand and app logos (theSVG), emojis (Fluent Emoji), UI icons (Phosphor), a CSS glass effect and custom AI vector icons (Recraft) - with every file committed to the repo, licenses tracked and logos never modified. Use when the user asks to add a logo (Salesforce, Gmail, WhatsApp, Slack...), an integrations row or logo wall, emojis, UI icons, glass icons, or a custom icon set, or when a page needs an icon and none is specified. Works with requests in Spanish or English.
---

# Web icons

The standard way to add icons and logos to a web application. Two layers:

1. **Brand and app logos** (Salesforce, Gmail, WhatsApp, Slack, HubSpot...) come from **theSVG**, used exactly as they come.
2. **Everything else** (emojis, UI icons, glass look, custom icons) comes from Fluent Emoji, Phosphor, CSS and Recraft.

Every icon ends up as a file committed inside the project. Nothing is loaded from a third party at runtime.

Reply in the language the request was made in. Write code and code comments in English.

## When to use

- "Add the Salesforce / Gmail / WhatsApp logo", "integrations row", "logo wall", "partner logos".
- "I need icons / emojis / glass icons for this page".
- "Generate a custom icon set for our product".
- Any time a page or component needs an icon and none is specified.

Do not use for photography or full illustrations (that is an image task).

## Pick the source

| Need | Source | Package (devDependency, pinned) | License | Cost |
|---|---|---|---|---|
| Brand / app logo, full color | theSVG | `@iconify-json/thesvg-color` | MIT (files); logos stay their owners' trademarks | Free |
| Brand logo, one color | theSVG | `@iconify-json/thesvg` | same | Free |
| Emoji, flat (default) | Fluent Emoji Flat | `@iconify-json/fluent-emoji-flat` | MIT | Free |
| Emoji with gradient volume | Fluent Emoji | `@iconify-json/fluent-emoji` | MIT | Free |
| UI icons (nav, buttons, features) | Phosphor | `@iconify-json/ph` (`-duotone` for the glass look) | MIT | Free |
| Glass / frosted effect | CSS `backdrop-filter` | none | n/a | Free |
| Custom icons that exist nowhere | Recraft API, `*_vector` models | none | Recraft terms of the user's plan | Paid credits |

Do NOT use Simple Icons for brand logos: it removed Salesforce and Slack (trademark takedowns).

Format: SVG everywhere on the site. Use PNG only where SVG is not supported: email (Gmail and Outlook do not render SVG), home-screen icons (apple-touch-icon) and link preview images (Open Graph). Export those PNGs from the committed SVG and commit them too.

## Rule 1: no external dependency at runtime

- **Vendor every icon into the repo.** Copy each SVG into `src/assets/icons/<group>/<slug>.svg` (groups: `brands`, `emoji`, `ui`, `custom`) and commit it.
- **No CDN in production**: no `api.iconify.design`, jsDelivr, unpkg or any remote URL in shipped code. The Iconify API is allowed only while exploring (search, preview), never in the app.
- **No runtime icon loader** that fetches on demand (for example `@iconify/react` without bundled data fetches from the Iconify API). Import the local SVG files instead.
- Install icon packages as **devDependencies pinned to an exact version** (for example `@iconify-json/thesvg-color@1.2.39`), used only by the vendoring script. Never `@latest`.
- If a source disappears or removes an icon, the app keeps working because the file is already in the repo.

## Rule 2: licenses and trademarks

- Keep each set's license in the repo: `src/assets/icons/LICENSES/<set>.txt`. theSVG, Fluent Emoji and Phosphor are MIT, which allows commercial use as long as the notice is kept.
- Keep a manifest `src/assets/icons/ICONS.md` with one row per icon: file, source set, slug, package version, license, date added.
- **MIT covers the files, not the brands.** Brand logos are trademarks of their owners: use them only to show an integration or compatibility, never as the project's own mark, never in a way that suggests endorsement, and never modified.
- Recraft output: check the user's Recraft plan terms for commercial use before shipping, and record "Recraft, <plan>" as the license in the manifest.

## Rule 3: brand logos exactly as they come

1. **Never modify a logo**: no patching, recoloring, stretching, cropping, added shapes, background circles or fills. If a logo looks wrong, try another variant of the same brand in theSVG (`-light`, `-dark`, a newer year). If none is right, use the official brand kit from the company's brand or press page, record it in the manifest and tell the user. Never hand-edit it.
2. **Use the newest variant.** theSVG keeps old and new designs side by side, and the redesign carries the year: `gmail-2026` and `google-calendar-2026` are the current Google logos, while `gmail` and `google-calendar` are the old ones. Search before choosing: `https://api.iconify.design/search?query=<brand>&prefix=thesvg-color`.
3. **Check the icon exists** in the pinned package version before vendoring (the script fails if it does not).
4. For a one-color logo, use the `thesvg` (mono) set, not a CSS fill override (multi-color logos break).
5. Look at every logo at 32 px and 128 px on light and dark backgrounds before shipping, and report anything that looks off instead of fixing it by hand.

## Implementation

### Vendor the icons

```bash
npm i -D --save-exact @iconify-json/thesvg-color@1.2.39 @iconify-json/fluent-emoji-flat @iconify-json/ph @iconify/utils
```

List the icons in `icons.config.json` at the project root:

```json
{
  "brands": ["thesvg-color:salesforce", "thesvg-color:gmail-2026", "thesvg-color:whatsapp"],
  "emoji":  ["fluent-emoji-flat:rocket"],
  "ui":     ["ph:rocket-launch-duotone"]
}
```

Copy `references/vendor-icons.mjs` into the project as `scripts/vendor-icons.mjs` and run `node scripts/vendor-icons.mjs`. It writes the SVGs, the `LICENSES/` folder and `ICONS.md`, and fails on any missing icon. Commit `src/assets/icons/**` and `icons.config.json`.

### Use the files

React, Next or Vite (follow the project's existing SVG import style):

```jsx
import salesforceUrl from "@/assets/icons/brands/salesforce.svg";

export function AppIcon({ src, label, size = 32 }) {
  return <img src={src} alt={label} width={size} height={size} className="app-icon" />;
}
// <AppIcon src={salesforceUrl} label="Salesforce" />
```

Plain HTML:

```html
<img src="/assets/icons/brands/gmail-2026.svg" alt="Gmail" width="32" height="32">
```

Always set `width` and `height` (no layout shift) and an `alt` with the brand name (empty `alt` only for decorative emojis).

### Sizes and responsive

SVG needs no @2x or @3x files. Size with CSS:

```css
.app-icon { width: clamp(24px, 4vw, 48px); height: auto; aspect-ratio: 1; flex: none; }
.integrations { display: flex; flex-wrap: wrap; gap: clamp(10px, 2vw, 22px); }
```

### Glass effect

Use the recipe in `references/glass.css`. Glass only works over color or an image (on a flat background it looks like a grey button). Use it on few elements and never animate the blur. The glass goes around the logo; the logo itself stays untouched.

### Custom icons with Recraft (paid)

Only when no free set has the icon. Read the steps and the API call in `references/recraft.md`. Rules:

- Requires the user's `RECRAFT_API_TOKEN` as an environment variable. Never invent it and never ask the user to paste it in chat.
- Confirm with the user before every generation, since it spends credits.
- Run it at design time, never in the app. Save the chosen result to `src/assets/icons/custom/` and add it to `ICONS.md`.

## Workflow

1. Classify each requested icon: brand logo, emoji, UI icon or custom.
2. For brand logos, search theSVG and pick the newest variant.
3. Add the ids to `icons.config.json`, run the vendoring script and confirm every icon was found.
4. Wire the local files into the component using the project's stack.
5. Render a check (screenshot at 32 px and 128 px, on light and dark backgrounds) and look at it. Report anything off; never patch a logo.
6. Confirm no remote icon URL remains in shipped code: `grep -rE "api.iconify.design|jsdelivr|unpkg" src`.
7. Tell the user which icons, sets and versions were added, and any logo taken from an official brand kit.
