# Phase 12 handoff: voice

Status: not started. Two parts: backend (can be built in this workspace once a provider is
chosen) and client (your machine, after Phase 11).

## What exists on the server
- `source: "text" | "voice"` on `POST /agent/conversations/{id}/messages`.
- Policy: a run started by voice cannot run sensitive tools (`voice_cannot_run_sensitive`: "Please use the text interface"), and an approval decision with `confirmation:"voice"` can only reject. Both are tested (`apps/agent/tests`, `test_approvals`).
- Nothing else: **no speech-to-text or text-to-speech endpoint exists.**

## Decisions needed from you
1. Provider for speech-to-text and text-to-speech. Needs a pricing and data-retention review (ADR-009). Say which one(s) you want considered; I will check current terms before building. On-device TTS stays the fallback.
2. Keys must never be on the phone. Recommended: the backend proxies audio (`POST /voice/transcribe`, streamed `POST /voice/speak`) with throttle scopes, a daily cost cap shared with the agent cap, and no audio stored. I can build this with a fake provider and tests here; the real provider adapter would stay unverified until you run it.

## Client requirements (FR-VOI-001 to 003)
- Push-to-talk only (hold or tap to start, tap to stop); no wake word and no continuous listening.
- Speech is transcribed, shown to the user for a moment, then sent with `source:"voice"`.
- Spoken replies stream; any tap or new press interrupts at once. Text-only mode is a setting and the default fallback when the network or provider fails.
- Voice never approves: the approval screen requires a tap; "yes, send it" spoken aloud must not call the decision endpoint with `tap`.
- Failure recovery: network loss mid-utterance keeps the recorded audio for one retry, then shows the text box; mid-reply loss shows the full reply as text.
- Microphone permission requested on first use only; recordings are not stored on the device after upload.

## Tests
Server: transcribe and speak with a fake provider, throttles, cost cap, no audio persisted, owner scoping. Client: interrupt latency, offline mid-utterance, approval cannot be given by voice, permission denial.
