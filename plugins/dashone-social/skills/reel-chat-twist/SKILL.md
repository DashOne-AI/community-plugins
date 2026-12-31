---
name: reel-chat-twist
description: "Makes a \"Chat with a plot twist\" reel for Instagram and LinkedIn: asks five questions for target, objective and intention, writes options as text, renders the video and drafts the post. Use for fake chat reels, text story, plot twist, \"reel de chat\", \"conversación de WhatsApp con giro\". Works in Spanish or English."
---

# Chat with a plot twist

A chat that starts like a breakup and ends in your topic. People stay because someone is typing.

Job: keep people until the last second. Length: 15 to 20 s. Number to watch: average watch time. Best channel: Both.

Read [production.md](../../references/production.md) first: tone, format, music, approval and how to render.

## 1. Ask

Fill what the request already answers. Ask the rest in one message, in the user's language, each with its example.

| Decision | Question | Example answer |
| --- | --- | --- |
| Target | Who is on each side of the chat, and what is going on between them? | Two business partners, one is jealous |
| Target | What serious talk will it look like at first? | A breakup |
| Objective | What is the twist, in one word? | Claude |
| Objective | Who do they send it to when it ends? | Their business partner |
| Intention | What truth is hiding under the joke? | We answer the AI faster than our own team |

## 2. Collect

- Who is talking and how they really write
- The truth behind the joke
- The word or name that flips it

Something missing is a question, or a placeholder marked as example. Never invent a fact.

## 3. Write options, text only

Give the options listed below and wait for a pick before producing. Read each one aloud: if it needs explaining, cut it.

- Three chats with different twists, text only
- The reel, with typing pauses and message sounds
- A longer cut with calendar, notes and notifications, if the story needs it

## 4. Render

Copy [chat.json](../../templates/examples/chat.json), change the text and times, then run the renderer in production.md. The example, in Spanish:

| When | On screen |
| --- | --- |
| 0 to 4.7 s | Necesito hablar contigo / ay no, qué pasó / Ya no puedo seguir así |
| 4.7 to 9 s | Siento que hay alguien más / ¿¿quién?? |
| 9 to 13 s | Claude / Le contestas más rápido que a mí |
| 13 to 17 s | espérame, le pregunto qué responderte |

## 5. Write the post

Lowercase and short on Instagram. First person with one question on LinkedIn. Match how the user writes. Examples:

- Instagram: terapia de socios, sesión 1 💔 mándaselo al tuyo
- LinkedIn: Mi socio me reclamó que le contesto más rápido a la AI que a él. Lo peor: tiene razón. ¿A quién dejaste en visto esta semana por estar con un prompt?

## 6. Hand off

Run the test in production.md, then deliver the video, both texts and a list of what is still an example. Publish or schedule only after an explicit yes to a full preview.

**Do not:** Never show a real private chat. Write it, and say so if someone asks. No real phone numbers, names or photos.
