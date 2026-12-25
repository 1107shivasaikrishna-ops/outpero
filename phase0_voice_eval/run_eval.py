"""
Phase 0: 8 kHz Telugu / Hindi / English voice clip test (Sarvam).

1. Synthesize each script with Bulbul at 8000 Hz (phone bandwidth).
2. Transcribe with Saaras v4 REST (accuracy) and realtime WebSocket (partials).
3. Score character error rate plus booking fields: name, email, time, yes.

This is a TTS→STT round-trip, not a live caller. Drop real 8 kHz WAVs into
clips/human/ named like te_name.wav to override a clip.

Pass bar is in scripts.json. Requires SARVAM_API_KEY.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import sys
import time
import unicodedata
import wave
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
CLIPS_DIR = ROOT / "clips"
SYNTH_DIR = CLIPS_DIR / "synth"
HUMAN_DIR = CLIPS_DIR / "human"
REPORT_PATH = ROOT / "last_report.json"

EMAIL_RE = re.compile(r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}", re.I)


def load_env() -> str:
    load_dotenv(REPO / ".env")
    load_dotenv(ROOT / ".env")
    key = os.getenv("SARVAM_API_KEY", "").strip()
    if not key:
        print(
            "SARVAM_API_KEY is missing.\n"
            "1. Sign up at https://dashboard.sarvam.ai (₹100 free credits).\n"
            "2. Copy .env.example to .env in the project root.\n"
            "3. Paste the key, then: python run_eval.py",
            file=sys.stderr,
        )
        sys.exit(2)
    return key


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = text.replace("\u200c", "").replace("\u200d", "")
    text = re.sub(r"[^\w@.+]+", " ", text, flags=re.UNICODE)
    return " ".join(text.lower().split())


def char_error_rate(ref: str, hyp: str) -> float:
    a, b = normalize(ref), normalize(hyp)
    if not a:
        return 0.0 if not b else 1.0
    n, m = len(a), len(b)
    prev = list(range(m + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            ins, delete, sub = cur[j - 1] + 1, prev[j] + 1, prev[j - 1] + (ca != cb)
            cur.append(min(ins, delete, sub))
        prev = cur
    return prev[-1] / n


def wav_pcm_and_rate(path: Path) -> tuple[bytes, int]:
    with wave.open(str(path), "rb") as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            raise RuntimeError(f"{path.name}: need mono 16-bit WAV")
        return wf.readframes(wf.getnframes()), wf.getframerate()


def score_fields(transcript: str, expect: dict) -> dict:
    norm = normalize(transcript)
    checks: dict[str, bool] = {}
    if email := expect.get("email"):
        found = {m.group(0).lower() for m in EMAIL_RE.finditer(transcript)}
        checks["email"] = email.lower() in found or email.lower() in norm.replace(" ", "")
    if tokens := expect.get("name_tokens"):
        checks["name"] = all(normalize(t) in norm for t in tokens)
    if hints := expect.get("time_hints"):
        checks["time"] = any(normalize(h) in norm for h in hints)
    if hints := expect.get("service_hints"):
        checks["service"] = any(normalize(h) in norm for h in hints)
    if hints := expect.get("yes_hints"):
        checks["yes"] = any(normalize(h) in norm for h in hints)
    ok = all(checks.values()) if checks else True
    return {"ok": ok, "checks": checks}


def synthesize(client, clip: dict, speakers: dict, out_path: Path) -> None:
    lang = clip["language"]
    voice = speakers[lang]
    resp = client.text_to_speech.convert(
        text=clip["text"],
        language_code=lang,
        model=voice["model"],
        speaker=voice["speaker"],
        speech_sample_rate=8000,
        output_audio_codec="wav",
        enable_preprocessing=True,
        pace=1.0,
    )
    audio_b64 = resp.audios[0] if getattr(resp, "audios", None) else None
    if not audio_b64:
        raise RuntimeError(f"TTS returned no audio for {clip['id']}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(base64.b64decode(audio_b64))


def rest_transcribe(client, wav_path: Path, language: str, keyterms: list[str]) -> str:
    with wav_path.open("rb") as audio:
        kwargs = {
            "file": audio,
            "model": "saaras:v4",
            "mode": "transcribe",
            "language_code": language,
        }
        if keyterms:
            kwargs["keyterms"] = keyterms[:50]
        resp = client.speech_to_text.transcribe(**kwargs)
    return (resp.transcript or "").strip()


async def stream_transcribe(api_key: str, wav_path: Path, language: str) -> dict:
    from sarvamai import AsyncSarvamAI, RealtimeAudioInput, RealtimeEnd

    pcm, rate = wav_pcm_and_rate(wav_path)
    if rate != 8000:
        raise RuntimeError(f"{wav_path.name} is {rate} Hz; Phase 0 requires 8000 Hz")

    chunk = int(8000 * 2 * 0.1)  # 100 ms
    partials: list[str] = []
    finals: list[str] = []
    errors: list[str] = []
    t0 = time.perf_counter()
    ttfp_ms: float | None = None

    client = AsyncSarvamAI(api_subscription_key=api_key)
    async with client.speech_to_text_realtime_streaming.connect(
        language_code=language,
        model="saaras:v4",
        stream_type="fast",
        mode="transcribe",
        encoding="linear16",
        sample_rate=8000,
        endpointing="vad",
        silence_duration_ms=400,
    ) as ws:

        async def send() -> None:
            for i in range(0, len(pcm), chunk):
                piece = pcm[i : i + chunk]
                await ws.send_realtime_audio_input(
                    RealtimeAudioInput(audio=base64.b64encode(piece).decode("ascii"))
                )
                await asyncio.sleep(0.1)
            await ws.send_realtime_end(RealtimeEnd())

        async def recv() -> None:
            nonlocal ttfp_ms
            async for message in ws:
                event = getattr(message, "event", None)
                text = (getattr(message, "text", None) or "").strip()
                if event == "transcript.partial" and text:
                    if ttfp_ms is None:
                        ttfp_ms = (time.perf_counter() - t0) * 1000
                    partials.append(text)
                elif event == "transcript.final" and text:
                    finals.append(text)
                elif event == "error":
                    errors.append(getattr(message, "message", str(message)))
                    if getattr(message, "is_fatal", False):
                        return
                elif event == "session.end":
                    return

        try:
            await asyncio.wait_for(asyncio.gather(send(), recv()), timeout=45)
        except TimeoutError:
            errors.append("stream timed out after 45s")

    return {
        "partials": partials,
        "finals": finals,
        "transcript": " ".join(finals).strip() or (partials[-1] if partials else ""),
        "ttfp_ms": round(ttfp_ms, 1) if ttfp_ms is not None else None,
        "errors": errors,
    }


def keyterms_for(clip: dict) -> list[str]:
    expect = clip.get("expect") or {}
    terms: list[str] = []
    if email := expect.get("email"):
        terms.append(email)
    terms.extend(expect.get("name_tokens") or [])
    terms.extend(expect.get("service_hints") or [])
    return [t for t in terms if t]


def print_table(rows: list[dict]) -> None:
    headers = ["id", "lang", "CER", "fields", "ttfp_ms", "partial", "pass"]
    print("\t".join(headers))
    for r in rows:
        print(
            "\t".join(
                [
                    r["id"],
                    r["language"],
                    f"{r['cer']:.3f}",
                    "ok" if r["fields"]["ok"] else "FAIL",
                    str(r["ttfp_ms"] if r["ttfp_ms"] is not None else "-"),
                    "yes" if r["had_partial"] else "no",
                    "PASS" if r["passed"] else "FAIL",
                ]
            )
        )


def clip_passed(row: dict, bar: dict) -> bool:
    lang = row["language"]
    max_cer = {
        "te-IN": bar["max_cer_te"],
        "hi-IN": bar["max_cer_hi"],
        "en-IN": bar["max_cer_en"],
    }[lang]
    if row["cer"] > max_cer:
        return False
    if not row["fields"]["ok"]:
        return False
    if bar.get("need_partial_before_final") and not row["had_partial"]:
        return False
    if row["ttfp_ms"] is not None and row["ttfp_ms"] > bar["max_ttfp_ms"]:
        return False
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 0 Sarvam 8 kHz clip test")
    parser.add_argument("--skip-stream", action="store_true", help="REST STT only")
    parser.add_argument("--only", help="Run a single clip id")
    args = parser.parse_args()

    api_key = load_env()
    spec = json.loads((ROOT / "scripts.json").read_text(encoding="utf-8"))
    clips = spec["clips"]
    if args.only:
        clips = [c for c in clips if c["id"] == args.only]
        if not clips:
            print(f"Unknown clip id: {args.only}", file=sys.stderr)
            sys.exit(2)

    from sarvamai import SarvamAI

    client = SarvamAI(api_subscription_key=api_key)
    SYNTH_DIR.mkdir(parents=True, exist_ok=True)
    HUMAN_DIR.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    for clip in clips:
        wav_human = HUMAN_DIR / f"{clip['id']}.wav"
        wav_path = wav_human if wav_human.exists() else SYNTH_DIR / f"{clip['id']}.wav"
        source = "human" if wav_human.exists() else "synth"
        if source == "synth":
            print(f"[tts] {clip['id']} ({clip['language']})")
            try:
                synthesize(client, clip, spec["speakers"], wav_path)
            except Exception as exc:
                print(f"  TTS failed: {exc}", file=sys.stderr)
                rows.append(
                    {
                        "id": clip["id"],
                        "language": clip["language"],
                        "error": str(exc),
                        "cer": 1.0,
                        "fields": {"ok": False, "checks": {}},
                        "ttfp_ms": None,
                        "had_partial": False,
                        "passed": False,
                        "source": source,
                    }
                )
                continue

        print(f"[stt-rest] {clip['id']}")
        try:
            rest_text = rest_transcribe(client, wav_path, clip["language"], keyterms_for(clip))
        except Exception as exc:
            rest_text = ""
            rest_err = str(exc)
            print(f"  REST STT failed: {exc}", file=sys.stderr)
        else:
            rest_err = None

        stream: dict = {"transcript": "", "partials": [], "ttfp_ms": None, "errors": []}
        if not args.skip_stream:
            print(f"[stt-stream] {clip['id']}")
            try:
                stream = asyncio.run(stream_transcribe(api_key, wav_path, clip["language"]))
            except Exception as exc:
                stream["errors"] = [str(exc)]
                print(f"  stream STT failed: {exc}", file=sys.stderr)

        hyp = rest_text or stream.get("transcript") or ""
        cer = char_error_rate(clip["text"], hyp)
        fields = score_fields(hyp, clip.get("expect") or {})
        row = {
            "id": clip["id"],
            "language": clip["language"],
            "source": source,
            "reference": clip["text"],
            "rest_transcript": rest_text,
            "stream_transcript": stream.get("transcript"),
            "cer": round(cer, 4),
            "fields": fields,
            "ttfp_ms": stream.get("ttfp_ms"),
            "had_partial": bool(stream.get("partials")),
            "stream_errors": stream.get("errors") or ([rest_err] if rest_err else []),
        }
        row["passed"] = clip_passed(row, spec["pass_bar"])
        rows.append(row)
        print(f"  hyp: {hyp[:160]}")

    field_ok = [r for r in rows if r["fields"]["ok"]]
    slot_ratio = len(field_ok) / len(rows) if rows else 0.0
    per_lang_pass = {}
    for lang in ("te-IN", "hi-IN", "en-IN"):
        subset = [r for r in rows if r["language"] == lang]
        per_lang_pass[lang] = all(r["passed"] for r in subset) if subset else False

    overall = (
        slot_ratio >= spec["pass_bar"]["slot_fields_min_ok"]
        and per_lang_pass.get("te-IN", False)
        and per_lang_pass.get("hi-IN", False)
        and per_lang_pass.get("en-IN", False)
    )

    report = {
        "overall_pass": overall,
        "slot_field_ok_ratio": round(slot_ratio, 3),
        "per_language_pass": per_lang_pass,
        "clips": rows,
        "note": (
            "Synth clips are TTS round-trips. Put real caller WAVs in clips/human/ "
            "to test accents. Native-speaker MOS is still a human listen of clips/synth."
        ),
    }
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print()
    print_table(rows)
    print(f"\nslot fields ok: {slot_ratio:.0%}  overall: {'PASS' if overall else 'FAIL'}")
    print(f"wrote {REPORT_PATH}")
    sys.exit(0 if overall else 1)


if __name__ == "__main__":
    main()
