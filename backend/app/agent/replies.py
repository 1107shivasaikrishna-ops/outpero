"""Localized deterministic reply helpers for the AI receptionist."""
from __future__ import annotations

from app.db.models import Service


def ask_missing_field(language: str, field_name: str) -> str:
    if language == "te-IN":
        return {
            "name": "దయచేసి మీ పూర్తి పేరు చెప్పగలరా?",
            "requirement": "మీకు ఏ సేవ లేదా అపాయింట్‌మెంట్ కావాలి?",
            "email": "నిర్ధారణ కోసం మీ ఈమెయిల్ చిరునామా చెప్పగలరా?",
        }[field_name]
    if language == "hi-IN":
        return {
            "name": "कृपया अपना पूरा नाम बताएं?",
            "requirement": "आपको कौन-सी सेवा या अपॉइंटमेंट चाहिए?",
            "email": "कन्फर्मेशन भेजने के लिए कृपया अपना ईमेल पता बताएं।",
        }[field_name]
    return {
        "name": "May I have your full name, please?",
        "requirement": "What service or requirement can I help you book today?",
        "email": "What email address should I send the confirmation to?",
    }[field_name]


def localized_retry_after_no(language: str) -> str:
    if language == "te-IN":
        return "సరే, నేను బుక్ చేయలేదు. మీకు వేరే స్లాట్ లేదా వేరే ఈమెయిల్ కావాలంటే చెప్పండి."
    if language == "hi-IN":
        return "ठीक है, मैंने बुक नहीं किया। आप कोई दूसरा स्लॉट या ईमेल बताना चाहें तो बताएं।"
    return "Okay, I did not book it. Would you like to pick a different slot or update your email?"


def calendar_unavailable_reply(language: str) -> str:
    if language == "te-IN":
        return "ప్రస్తుతం లైవ్ క్యాలెండర్ అందుబాటులో లేదు. నేను మీ వివరాలు నమోదు చేశాను, మా టీమ్ త్వరలో కాల్ చేసి నిర్ధారిస్తుంది."
    if language == "hi-IN":
        return "अभी लाइव कैलेंडर उपलब्ध नहीं है। मैंने आपकी जानकारी सेव कर ली है, हमारी टीम जल्द ही कॉल करके कन्फर्म करेगी।"
    return "I can't check our live calendar right now. I've logged your details and our team will call you shortly to confirm a slot."


def no_slots_reply(language: str) -> str:
    if language == "te-IN":
        return "ఆ తేదీలో ఖాళీ స్లాట్లు లేవు. దయచేసి వేరే రోజు చెప్పగలరా?"
    if language == "hi-IN":
        return "उस तारीख को कोई स्लॉट खाली नहीं है। कृपया कोई और दिन बताएं?"
    return "No slots are available for that date. Could you try another day?"


def cancel_or_reschedule_reply(language: str) -> str:
    if language == "te-IN":
        return "అపాయింట్‌మెంట్ రద్దు లేదా మార్పు కోసం నేను మిమ్మల్ని మా టీమ్‌కు కలుపుతాను లేదా కొత్త స్లాట్ బుక్ చేయగలను. ఏజెంట్‌తో మాట్లాడాలా?"
    if language == "hi-IN":
        return "अपॉइंटमेंट रद्द या बदलने के लिए मैं आपको हमारी टीम से जोड़ सकती हूँ या नया स्लॉट बुक कर सकती हूँ। क्या आप एजेंट से बात करना चाहेंगे?"
    return "To cancel or reschedule an existing appointment, I can connect you to our team or help you book a new slot. Would you like me to transfer you to an agent?"


def grounded_price_reply(services: list[Service], language: str) -> str:
    priced = [s for s in services if s.price_inr is not None]
    if priced:
        items = ", ".join(f"{s.name}: ₹{float(s.price_inr):.0f}" for s in priced[:4])
        if language == "te-IN":
            return f"మా సేవల ధరలు: {items}. మీరు అపాయింట్‌మెంట్ బుక్ చేయాలనుకుంటున్నారా?"
        if language == "hi-IN":
            return f"हमारी सेवाओं की कीमत: {items}। क्या आप अपॉइंटमेंट बुक करना चाहेंगे?"
        return f"Our listed prices are: {items}. Would you like to book a slot?"
    if language == "te-IN":
        return "ఖచ్చితమైన ధరను మా టీమ్ మీ అవసరాన్ని బట్టి నిర్ధారిస్తుంది — నేను ధర ఊహించి చెప్పను. నేను మీకు కన్సల్టేషన్ స్లాట్ బుక్ చేయమంటారా?"
    if language == "hi-IN":
        return "सटीक कीमत हमारी टीम आपकी ज़रूरत देखकर कन्फर्म करेगी — मैं अंदाज़ा नहीं लगा सकती। क्या मैं आपके लिए एक स्लॉट बुक कर दूँ?"
    return "Our team will confirm the exact pricing based on your requirement — I can't quote unverified prices. Would you like to book a consultation slot?"
