# Custom icons with Recraft

Use only when no free set (theSVG, Fluent Emoji, Phosphor) has the icon. Recraft is a paid service that spends credits on every generation, so confirm with the user before each call.

## Before the first call

- Check the current model ids and styles in Recraft's docs: https://www.recraft.ai/docs/api-reference/endpoints.md and https://www.recraft.ai/docs/api-reference/styles.md. Models whose name ends in `_vector` return vector output; the others return PNG or WebP.
- The token must be in the `RECRAFT_API_TOKEN` environment variable. Never invent it and never ask the user to paste it in chat.
- Check the user's Recraft plan terms for commercial use.

## Steps

1. For a coherent set, create a custom style from 3 to 5 reference icons first, and reuse it on every call.
2. Generate a small batch (n = 2 to 4) with a vector model.
3. Show the results to the user and let them pick.
4. Download the chosen file, optimize it with SVGO (`npx svgo icon.svg`), and save it to `src/assets/icons/custom/<slug>.svg`.
5. Add a row to `src/assets/icons/ICONS.md` with license "Recraft, <plan>".

## API call (Node, design time only)

```js
const res = await fetch("https://external.api.recraft.ai/v1/images/generations", {
  method: "POST",
  headers: {
    Authorization: `Bearer ${process.env.RECRAFT_API_TOKEN}`,
    "Content-Type": "application/json",
  },
  body: JSON.stringify({
    prompt: "<icon description, style, colors>",
    model: "recraftv4_1_vector", // any *_vector model returns vector; verify current ids in the docs
    n: 4,
  }),
});
const { data } = await res.json();
console.log(data.map((d) => d.url)); // download, run SVGO, commit
```

Never call Recraft from the running application.
