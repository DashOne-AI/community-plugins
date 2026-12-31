---
name: reel-pov
description: "Makes a \"POV with a straight face\" reel for Instagram and LinkedIn: asks five questions for target, objective and intention, writes options as text, renders the video and drafts the post. Use for memes, POV, relatable or funny reels, \"reel chistoso\", \"hazme un POV\". Works in Spanish or English."
---

# POV with a straight face

One shot, one line, one turn. You look calm while the text says something painfully true. If it needs explaining, it is not a POV.

Job: get found and sent around. Length: 8 to 12 s. Number to watch: sends per reach. Best channel: Instagram, then LinkedIn.

Read [production.md](../../references/production.md) first: tone, format, music, approval and how to render.

## 1. Ask

Fill what the request already answers. Ask the rest in one message, in the user's language, each with its example.

| Decision | Question | Example answer |
| --- | --- | --- |
| Target | Who will tag a friend and write "this is you"? | Founders who open the laptop "for five minutes" |
| Target | What do they do every week and never admit? | Lose a whole evening to one small prompt |
| Objective | Who exactly gets this in their DMs? | The cofounder who "is almost done" |
| Intention | Which second does the joke land, and what do they feel? | Second 6: caught, and laughing |
| Intention | What is the most deadpan way to say it? | "That was 6 hours ago" |

## 2. Collect

- The true thing you do and never admit
- One real photo or a 5-second clip where you look calm
- One detail that makes it yours: an hour, a place, an object

Something missing is a question, or a placeholder marked as example. Never invent a fact.

## 3. Write options, text only

Give the options listed below and wait for a pick before producing. Read each one aloud: if it needs explaining, cut it.

- Ten one-liners, text only. You pick one
- The reel, with music that changes when the joke lands
- Two post texts, one per channel

## 4. Render

Copy [pov.json](../../templates/examples/pov.json), change the text and times, then run the renderer in production.md. The example, in Spanish:

| When | On screen |
| --- | --- |
| 0 to 5.6 s | POV: dijiste "le pregunto algo rápido a la AI" |
| 5.6 to 9 s | Eso fue hace 6 horas 🫠 |
| 9 to 12 s | Mándaselo a quien "ya casi termina" |

## 5. Write the post

Lowercase and short on Instagram. First person with one question on LinkedIn. Match how the user writes. Examples:

- Instagram: solo iba a preguntar una cosa 🫠 etiqueta a quien lleva "cinco minutitos" desde las 4
- LinkedIn: Le pregunté algo rápido a la AI. Seis horas después tengo cuatro prototipos y cero respuestas a la pregunta original. ¿Cuál fue tu "cinco minutitos" más largo?

## 6. Hand off

Run the test in production.md, then deliver the video, both texts and a list of what is still an example. Publish or schedule only after an explicit yes to a full preview.

**Do not:** Laugh at yourself or at the situation. Never at a client, an employee or anyone people can recognize.
