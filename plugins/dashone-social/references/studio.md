# Studio

How to build, score and render. Needs `ffmpeg`, `playwright` with Chromium, `numpy` and `scipy`. The fonts come with the plugin. It renders 1080 x 1920 at 30 fps.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/variety.py" reel-history.json
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/render_reel.py" spec.json --preview sheet.png
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/render_reel.py" spec.json --audio song.wav --history reel-history.json --out reel.mp4
```

`CHECK` lines stop the render: something is cut off, or the reel repeats a recent one. `NOTE` lines are advice about reading time, emojis or similar words, and you decide.

## Films that are ready

| `film` | What it takes | Moments you place, in beats |
| --- | --- | --- |
| `call` | `photo`, `title`, `hook`, `lines` (two pairs of speaker and text), `waiting`, `end`, `ask` | `lineAt`, `cutAt`, `replyAt`, `endAt`, `askAt` |
| `lock` | `day`, `app`, `notes` with `at`, `time`, `text` and an optional `who`, `end`, `ask` | each note, `endAt`, `askAt` |
| `search` | `hook`, `words` as text, row, column, row step, column step and beat, `final`, `ask` | each word, `flyAt`, `askAt` |
| `pick` | `title`, `choices` (left, right, both), `items` with `text`, `label`, `side` (-1, 1 or 0), `sum`, `ask` | `at` and `decide` for each item, `sumAt`, `askAt` |
| `race` | `title`, `a` and `b` with `year`, `steps` and `last`, `end`, `ask` | each step, `openAt`, `endAt`, `askAt` |

Every spec also takes `bpm`, `duration` in seconds, `note` (the small line at the bottom), `previewAt`, `brand` (`canvas`, `ink`, `blue`, `navy`, `mist`) and `grain` for soft gradients. Put a line between asterisks to set it in light italic.

A spec with `scenes` and no `film` makes a longer cut with photo, notes, chat, notifications and lists: see [story.json](../templates/examples/story.json).

## A film of your own

This is where the variety comes from. Write a small file beside the spec and point to it with `"scene": "receipt.js"` and `"film": "receipt"`:

```
F.receipt = () => {
  document.body.style.background = N.canvas;
  const title = head(R.hook, 104, 300, N.ink), ask = head([R.ask], 58, 1200, N.blue);
  const total = el('a', R.total, document.body, 'left:96px;top:760px;font:600 180px M;color:' + N.ink);
  total.dataset.t = 1;                       // lets the review see this text
  note('#68696d');
  return t => { title(t, -1); fade(total, t, 4 * BEAT); ask(t, 12 * BEAT) };
};
```

| Helper | What it gives you |
| --- | --- |
| `head(lines, size, top, color)` | A headline whose lines rise into place. Call it with `(t, in, out)` |
| `fade(element, t, in, out)` | Rise and fade for anything |
| `el(class, html, parent, style)` | An element. Class `a` is absolute, `f` fills the frame |
| `out`, `io`, `inn`, `mix`, `col` | Easing, blending numbers and blending colors |
| `BEAT`, `N`, `R` | One beat in seconds, the palette and your spec |

Each frame is drawn from `t` alone, so avoid timers, CSS animation and random values without a seed. [studio.html](../templates/studio.html) holds the five films to read and borrow from.

## Music

Start from a song on [incompetech](https://incompetech.com/music/royalty-free/music.html) unless the user names another source.

1. Read the catalog at `https://incompetech.com/music/royalty-free/pieces.json`. Each piece has `title`, `feel`, `bpm`, `length`, `instruments`, `url`, `license` and `credit`. Choose by feel and pace, and skip songs used in recent reels.
2. Download the `url`. Set `bpm` in the spec to the song's real tempo, measured from the file, and start the cut on a strong beat, so pictures change with the music.
3. Follow the story: filter or lower the song where the reel goes quiet and open it where it turns. Fade the end.
4. Put the `credit` text in the post, plus "Edited" if you changed the song. Without the credit the license does not cover the reel.

If no song fits or the site cannot be reached, compose one with `scripts/score.py`, a small synth with electric piano, bass, pads, plucks and drums. [scores.py](../templates/examples/scores.py) has five pieces that follow their films beat by beat. A new reel gets a new song either way.

If you cannot listen to audio, say so and ask the user to play it on a phone.

## The history file

It keeps small fingerprints of recent reels, no video. Keep it where the next session can find it, such as the user's project or repository, and save it back after a render. Without it nobody remembers what was used.
