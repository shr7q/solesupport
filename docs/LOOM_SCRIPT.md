# Loom script: SoleSupport AI (target 7–7.5 minutes)

Screen + webcam. Live site: https://solesupport-three.vercel.app

## Before you hit record
- [ ] Ask Claude to **reset the demo data** (fresh orders, return windows counted from today).
- [ ] One browser tab only, voice off everywhere else. Headphones on (stops echo).
- [ ] Browser zoom 110–125 % so text reads on video. Inspector closed.
- [ ] Have this script on a second screen.
- [ ] Optional warm-up: start and stop voice once before recording (the first call after a quiet period takes a few extra seconds to connect).

Say the demo codes are shown on screen on purpose: it's a clearly labelled demo identity check.

---

## 0:00–0:40 · Intro (landing page)
**Show:** the landing page.
**Say:** "This is SoleSupport AI, a real-time support agent for SoleStreet, a fictional sneaker store. One agent serves both chat and voice. It checks the customer's account and the actual policy text before it answers, and it can only *quote* a return. Nothing happens until the customer confirms. All customers and orders here are synthetic. The assignment's 'subscription tier' and 'contract status' map to a paid membership tier (Standard, Gold, Elite) and its membership agreement."

## 0:40–1:20 · Policy question with citations
**Do:** pick **Jordan Lee** → click **Not now** (no verification needed for policy). Click the suggestion **"What is the return period for running shoes?"**
**Point at:** the live step chips, the **Verified** badge, the citation chips. Click a citation chip → the policy opens with the cited section highlighted.
**Say:** "Every policy answer is checked against the retrieved text by a second model before it's sent, and the citation opens the exact section."

## 1:20–2:15 · Verify identity and track an order
**Do:** click the logo (home) → pick **Taylor Brooks (Elite)** → type the on-screen code → **Verify**. Ask: **"Where are my orders?"**
**Point at:** the tool steps (orders, shipment tracking), the stored delayed ETA, and the second order where it says the ETA is **unknown** instead of guessing.
**Say:** "Identity is a real server-side gate: orders aren't visible until the code is verified, and the model never sees the code."

## 2:15–3:30 · Gold return, quote, confirm
**Do:** home → **Alex Rivera (Gold)** → verify. Type: **"I want to return order SS-10482."** Answer the condition questions: **"They're unworn, undamaged and in the original box."**
**Point at:** the steps (subscription tier, membership agreement, policy, eligibility), then the **quote card**: $129.00, free return shipping, last day, rules applied "Gold".
**Do:** click **Confirm return** → green receipt.
**Say:** "The model can only prepare this quote. Confirming runs a locked, idempotent database transaction that re-checks every rule; a duplicate confirmation just returns the same receipt."

## 3:30–4:50 · Chat → voice, then interrupt
**Do:** in chat type: **"I'd also like to return SS-10483."** (it asks about condition; answer as before so a quote appears). In the Voice card: **I understand → Start voice**.
**Say (spoken):** "Can I return those shoes?" → it knows "those shoes" = SS-10483 from chat.
**Interrupt:** while it's answering, say: **"Actually, where is my other order?"**
**Point at:** the waveform, live transcripts, the reply stopping, and the transcript marked *(stopped)*.
**Say:** "Voice is the same agent and the same session as chat. When I interrupt, only the words I actually heard are kept."

## 4:50–5:35 · What the interruption did to the pending return
**Point at:** the first return's receipt (SS-10482) is still there and committed; the second quote was not confirmed.
**Say:** "A quote I didn't hear in full can't be confirmed by a later 'yes'; it has to be re-quoted. The expected refund is pending inspection; nothing has been paid."

## 5:35–6:20 · Inspector
**Do:** click **Inspector**.
- **Trace:** the waterfall (planner, tools, verifier) and the grounding verdict.
- **Prompts:** model, tokens, cache reads, cost per call; "hidden reasoning is never recorded".
- **Retrieval:** dense rank, keyword rank, fused score for each policy chunk.
- **Metrics:** time to first text, total time, cost per turn and for the session.
**Say:** "All policy numbers live in one YAML file; the code and the policy documents are both generated from it, so they can't disagree."

## 6:20–7:00 · Failures, live
**Do:** Failures tab → tick **"Main model (planner) is unavailable"** → ask any policy question.
**Point at:** the notices "Retrying… / Switched to backup model (claude-sonnet-5-5)", then the **Prompts** tab: "opus error (simulated outage) → sonnet ok".
**Say:** "The backup is a second Claude model by design; OpenAI is used only for embeddings."
**Do:** untick it, tick **"Membership agreement lookup fails"**, and as Alex ask **"Can I return SS-10484?"**
**Point at:** it explains it can't confirm the membership and doesn't quote or act (fails closed), offers a ticket.

## 7:00–7:30 · Results and wrap-up
**Show:** the GitHub README (results table).
**Say:** "End-to-end workflow eval: 25 of 25 conversations on Opus. Hybrid retrieval: a relevant policy in the top 5 for every test question, zero access leaks. 236 backend and 22 frontend tests in CI. Limitations: single instance, synthetic identity, and the voice worker is sized for one call at a time."
**End on:** the live URL.

---

## If something goes wrong while recording
- Speech misheard → just repeat, or type the same thing in chat (same session).
- Voice doesn't connect within ~20 s → stop, wait 5 s, start again.
- A return says "already returned" → that order was used in an earlier take; use SS-10483 or ask Claude to reset the demo.
- "Too many messages" → wait the seconds it says (limit: 8 messages a minute).
