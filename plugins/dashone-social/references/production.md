# Reel production

Shared by every reel skill here. If a skill and this file disagree, this file wins.

## House rules

- **One joke per reel.** Two jokes is zero jokes.
- **Readable on the first frame,** on mute, with one text at a time.
- **Real beats pretty.** Your photo, your hour, your mess. AI stock photos read as filler.
- **Funny about you, serious about data.** Example numbers say so on screen.
- **Text area:** 1080 x 1920, text between x 72 and 950 and y 260 and 1540.
- **Sound:** every change lands on a beat or a pop. Use only music you can license.
- **Last frame asks for one thing:** send, comment or write a keyword.
- **Nothing is published without an explicit yes** to the full preview: account, video, text and time.

### The test before you post

1. Would you send it to one specific person? Name them.
2. Does it still work without your logo?
3. Did someone laugh, or did they say "it looks nice"? If it looks nice, start again.

### Trend slot

Trends last two or three weeks, so they are a costume and not a format. Once a week, check what is moving, pick one and dress one of the five with it. If it does not fit in one line, skip it.

Skip any trend about tragedy, illness, politics or someone's private life.

## Render

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/render_reel.py" spec.json --preview sheet.png
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/render_reel.py" spec.json --audio song.wav --out reel.mp4
```

Needs `ffmpeg` and `playwright` with Chromium. It renders 9:16 only. It prints a CHECK line and stops when something leaves the text area: fix the wording or the size, do not use `--force`.

Start from a file in `templates/examples/`. Times are in seconds, `|` breaks a line, and `previewAt` picks the frames of the preview.

| `format` | What to fill |
| --- | --- |
| `pov` | `photo`, and `beats` with `at`, `end`, `top`, `size` and `text` |
| `chat` | `name`, `avatar`, and `messages` with `at`, `text`, `me` and `typing` (seconds) |
| `hidden` | `title`, `author`, `role`, `text` with the `[hidden]` words in brackets, `reveal`, `answerAt` and `answer` |
| `tier` | `title`, `tiers` with `label` and `color`, and `items` with `at`, `text` and `tier` (row, from 0) |
| `mission` | `title`, two `levels` with `at`, `name`, `steps` and `time`, `win`, and `source` (required) |

All but `pov` also take `cta` with `at` and `text`. A spec with `scenes` and no `format` makes the longer cut with notes, chat, notifications and charts: see `story.json`. That one also checks reading time.

## Music

1. Ask if the user has a song they can license. Popular songs are added inside the Instagram app, by the user.
2. Otherwise offer royalty-free tracks with their license, price and credit. Get a yes before downloading.
3. The joke needs a change in the music: a stop, a drop or a new style at that exact second.
4. If you cannot listen to audio, say so, and ask the user to listen on a phone.

## Honest and safe

- Example data, chats and names are marked as examples until the user confirms them.
- Never alter a real person's face or body. Crop and zoom only.
- Do not copy a real game, app, character or another creator's design.
- Tell the user when a reel includes AI images: the platform may label it.

## After publishing

Confirm it is live on the platform. After seven days compare the number of that format with the last five reels, and keep one lesson.
