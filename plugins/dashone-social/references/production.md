# Reel production

Shared by every reel skill in this plugin. If a skill and this file disagree, this file wins.

## Rules

One idea per reel, one text on screen at a time, and nothing goes out without an explicit yes. Margins and reading times below are DashOne working values.

| Area | Rule |
| --- | --- |
| Format | 1080 x 1920, 30 fps, H.264 MP4. For LinkedIn, export 9:16 or 4:5 |
| Text area | Keep text between x 72 and 950 and between y 260 and 1540. The app covers the rest |
| First frame | The full hook is readable with no animation and no logo |
| Text | One phrase per scene, 10 words or fewer. No subtitles that repeat the title |
| Reading time | Half a second plus one second for every three words, never under 1.5 s |
| Type | Sentence case, weight 700, 90 px or larger for the main phrase. One accent color |
| Images | Real photos and app-style scenes first. AI stock photos only as placeholders |
| Voice | Captions follow the voice word by word only when there is a voice |
| Music | Cuts land on the beat. Use only music you can license, and add the credit it asks for |
| Sound level | About -14 to -15 LUFS, true peak at -1.5 dB or lower |
| Ending | One action. On Instagram, a last frame that matches the first one |
| Hashtags | Five at most on Instagram |

### Approval, in this order

1. Answers to the five questions.
2. Script or wording, as text only.
3. Reel, checked on a phone with and without sound.
4. Full preview: account, channel, video, post text and time.
5. An explicit yes from the account owner. Only then is it published or scheduled.

## Brand

Read the brand from what the user has: a design system, a brand doc or their recent posts. Use its accent color and font. With none, use one accent on a dark background and say it is a default. Never copy another creator's layout, characters or logos.

## Render

`templates/reel.html` draws the scenes and `scripts/render_reel.py` turns a JSON spec into an MP4. [example-story.json](../templates/example-story.json) is a working spec.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/render_reel.py" spec.json --preview sheet.png
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/render_reel.py" spec.json --audio song.wav --out reel.mp4
```

It needs `ffmpeg` and `playwright` with Chromium. It stops when a phrase leaves the text area or has too little reading time: fix the wording or the size, do not use `--force`.

Every scene has `start`, `end`, `kind` and `text`. In `text`, `|` breaks the line and `*asterisks*` mark the accent color. Optional: `size`, `pos` (`top`), `zoom`, `photo`. A top-level `photo` is used in every scene that has none.

| Kind | Use it for | Extra fields |
| --- | --- | --- |
| `photo` | Hook, face, ending | none |
| `card` | A short question or turn | none |
| `list` | Pending ideas, notes, steps | `title`, `items` with `text` and `note` |
| `chat` | A request and its answer | `items` with `text` and `me` |
| `notify` | Things piling up | `items` with `title`, `text` and `time` |
| `strike` | Choosing what not to do, recap | `items` with `text` and `keep` |
| `compare` | Before and after figures | `items` with `label`, `value` and `display`, plus `source` (required) |

For footage of a person talking, or a screen recording, cut and caption the original clip with `ffmpeg`. Use the template only for the title and the cards between clips.

## Music

1. Ask if the user has a song they can license. Popular songs are added inside the Instagram app, by the user.
2. Otherwise offer royalty-free tracks and state the license, the price and the credit they require. Get a yes before downloading.
3. Find the beat, then place scene changes on it. Lower or filter the music under a question and bring it back on the next scene.
4. If you cannot listen to audio, say so. Measure tempo and level, and ask the user to listen on a phone.

## Honest content

- No invented results, quotes, clients or dates. Label examples as examples until the user confirms them.
- Never alter a real person's face or body. Crop and zoom only.
- Remove private data from screens before rendering.
- Platforms may label AI-made images. Tell the user when a reel includes them.

## Check before showing it

- [ ] The hook reads on the first frame, on mute, on a phone.
- [ ] One text at a time, inside the text area, with enough reading time.
- [ ] Every figure has a source. Every example is marked for the user to confirm.
- [ ] Cuts match the music, and the level is about -14 to -15 LUFS.
- [ ] The last scene asks for one action, the one in the objective.
- [ ] Accents, tildes and opening question marks are right in Spanish.
- [ ] Post text is ready for each channel, with the music credit if the license needs it.

## After publishing

Read it back from the platform to confirm it is live. After seven days compare the main metric with the last five reels and keep one lesson for the next brief.
