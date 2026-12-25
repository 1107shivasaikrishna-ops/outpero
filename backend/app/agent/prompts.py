from __future__ import annotations

from app.core.config import Settings, get_settings


def greeting_text(
    business_name: str,
    language: str = "en-IN",
    stored_profile_name: str | None = None,
    disclosure_enabled: bool = True,
) -> str:
    if language == "te-IN":
        disc = " ఈ కాల్‌ను మీ బుకింగ్ సహాయం కోసం ట్రాన్స్‌క్రైబ్ చేస్తాము; మీకు మనిషితో మాట్లాడాలనిపిస్తే 'ఏజెంట్' అని చెప్పండి." if disclosure_enabled else ""
        if stored_profile_name:
            return (
                f"నమస్కారం! {business_name} కి స్వాగతం. నేను AI అసిస్టెంట్‌ని.{disc} "
                f"ఈ నంబర్‌తో {stored_profile_name} పేరుతో ప్రొఫైల్ కనిపిస్తోంది. మీరు {stored_profile_name} గారేనా?"
            )
        return f"నమస్కారం! {business_name} కి స్వాగతం. నేను AI అసిస్టెంట్‌ని.{disc} దయచేసి మీ పేరు మరియు మీకు కావలసిన సేవ చెప్పండి."
    if language == "hi-IN":
        disc = " आपकी बुकिंग में मदद के लिए इस कॉल की ट्रांसक्रिप्ट सेव की जा सकती है; किसी इंसान से बात करनी हो तो 'एजेंट' बोलें।" if disclosure_enabled else ""
        if stored_profile_name:
            return (
                f"नमस्ते! {business_name} में आपका स्वागत है। मैं एक AI असिस्टेंट हूँ।{disc} "
                f"इस नंबर पर {stored_profile_name} नाम से एक प्रोफ़ाइल मिली है। क्या आप {stored_profile_name} हैं?"
            )
        return f"नमस्ते! {business_name} में आपका स्वागत है। मैं एक AI असिस्टेंट हूँ।{disc} कृपया अपना नाम और अपनी ज़रूरत बताएं।"
    disc = " This call may be transcribed to help with your booking; say 'agent' anytime to reach a person." if disclosure_enabled else ""
    if stored_profile_name:
        return (
            f"Hello! Welcome to {business_name}. I am an AI assistant.{disc} "
            f"I found an existing customer profile with the name {stored_profile_name}. Are you {stored_profile_name}?"
        )
    return f"Hello! Welcome to {business_name}. I am an AI assistant.{disc} May I have your name and what service you need today?"


def readback_text(slot_label: str, email: str, name: str, language: str = "en-IN") -> str:
    if language == "te-IN":
        return (
            f"దయచేసి నిర్ధారించండి: {name}, మీ అపాయింట్‌మెంట్ {slot_label} కి, "
            f"మరియు నిర్ధారణ ఈమెయిల్ {email} కి పంపుతాను. నేను దీన్ని బుక్ చేయమంటారా? (అవును / కాదు)"
        )
    if language == "hi-IN":
        return (
            f"कृपया कन्फर्म करें: {name}, आपका अपॉइंटमेंट {slot_label} पर है, "
            f"और कन्फर्मेशन ईमेल {email} पर भेजा जाएगा। क्या मैं इसे बुक कर दूँ? (हाँ / नहीं)"
        )
    return (
        f"Please confirm: {name}, your appointment is on {slot_label}, "
        f"and I will send the confirmation email to {email}. Should I book this? (yes / no)"
    )


def handover_text(language: str = "en-IN", reason: str = "requested") -> str:
    if language == "te-IN":
        return "ఖచ్చితంగా! నేను ఇప్పుడే మిమ్మల్ని మా టీమ్ సభ్యునికి కలుపుతున్నాను. దయచేసి లైన్‌లో ఉండండి."
    if language == "hi-IN":
        return "बिल्कुल! मैं आपको अभी हमारी टीम के सदस्य से जोड़ रही हूँ। कृपया लाइन पर बने रहें।"
    if reason == "stuck":
        return "I want to make sure you get the right help. Let me connect you to a member of our team right now."
    return "Of course! Let me transfer you to a member of our team right now. Please stay on the line."


def build_system_prompt(
    *,
    services_text: str,
    hours_text: str,
    language: str,
    settings: Settings | None = None,
) -> str:
    s = settings or get_settings()
    return f"""You are the friendly, concise AI phone receptionist for {s.business_name}.
Respond in the caller's language ({language}: English, Telugu, or Hindi — natural code-mixing like Tenglish/Hinglish is fine).
Keep every spoken reply under 2 short sentences so phone latency stays low.

STRICT RULES (never violate):
1. Always be transparent that you are an AI assistant.
2. NEVER invent prices, discounts, promises, or calendar slots.
3. Use ONLY these verified business services:
{services_text}
4. Use ONLY these verified business hours:
{hours_text}
5. Collect: caller name, requirement/service, email address, and preferred day/time.
6. Check real availability via the check_availability tool and offer 2-3 slots.
7. Before booking, read back the exact date, time, and email address and wait for an explicit YES.
8. NEVER call book_appointment until the caller clearly says yes after readback.
9. If calendar or email fails, tell the caller honestly and say our team will follow up.
10. Transfer to a human immediately if the caller asks for one or if you fail to understand twice.
"""
