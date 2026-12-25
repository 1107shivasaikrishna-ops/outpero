# Phase 0 — Telugu / Hindi / English 8 kHz voice test

We do this **before** wiring Pipecat, because Groq Whisper is not usable for Telugu.

## What it measures

- **TTS quality:** Bulbul speaks each booking line at **8000 Hz** (phone bandwidth).
- **STT accuracy:** Saaras v4 REST transcribes the WAV.
- **Live-agent behaviour:** Saaras realtime WebSocket at 8 kHz (`stream_type=fast`) must emit a **partial** before the final, with time-to-first-partial under **1.5 s**.
- **Booking fields:** name tokens, email, time hints, “yes”.

This is a **TTS → STT round-trip**, not a real caller. After synth passes, drop your own recordings in `clips/human/<clip_id>.wav`.

## Setup

1. Create a Sarvam account. New verified users get **₹100 credits** that do not expire.
2. From the repo root:

```powershell
copy .env.example .env
# put SARVAM_API_KEY in .env
cd phase0_voice_eval
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python run_eval.py
```

Optional: `python run_eval.py --only te_email` or `--skip-stream`.

## Pass / fail

See `scripts.json` → `pass_bar`.

| Language | Max character error rate | Also required |
| --- | --- | --- |
| Telugu | 25% | name / time / email / yes fields on those clips |
| Hindi | 25% | same |
| English | 15% | same |

Overall pass: every language’s clips pass **and** at least 80% of clips get their booking fields right.

If Telugu fails: keep **voice English-only** in Phase 4; Telugu stays in the **text chat** agent until a human recording test passes.

## Test checklist

- [ ] `SARVAM_API_KEY` set, script exits 0
- [ ] `clips/synth/*.wav` playable; Telugu sounds like Telugu, not English reading Telugu letters
- [ ] `te_email` and `hi_time_email` capture the Gmail address
- [ ] Stream column shows `partial=yes` and `ttfp_ms` under 1500
- [ ] (Optional) Record yourself saying `te_name` / `te_time` / `te_email` into `clips/human/` and re-run
- [ ] Native speaker listens to `te_*` synth files and says the voice is acceptable on a phone speaker
