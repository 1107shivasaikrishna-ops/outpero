"""Regex patterns and intent-matching helpers for English, Telugu, and Hindi."""
from __future__ import annotations

import re

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

HUMAN_RE = re.compile(
    r"\b(?:talk|speak|connect|transfer|hand\s*over|handover|put\s+me\s+through|pass\s+me|get\s+me|want|need)\b"
    r".*\b(?:human|real\s+person|live\s+agent|human\s+agent|representative|manager|staff|operator|someone|receptionist)\b"
    r"|^\s*(?:human|real\s+person|live\s+agent|representative|operator|customer\s+care|transfer\s+me|handover)\s*(?:please|now)?[!.\s]*$"
    r"|(?:మనిషి|ఏజెంట్|మేనేజర్|సిబ్బంది|రిప్రెజెంటేటివ్).*(?:మాట్లాడాలి|కలపండి|కావాలి|ఇవ్వండి)"
    r"|కస్టమర్ కేర్"
    r"|(?:इंसान|एजेंट|मैनेजर|स्टाफ|असली\s*व्यक्ति).*(?:बात\s*करनी|बात\s*करा|कनेक्ट|ट्रांसफर|मिला|चाहिए)"
    r"|कस्टमर\s*केयर",
    re.IGNORECASE,
)

_WORD_CHARS = r"A-Za-z0-9_\u0900-\u0963\u0966-\u097F\u0C00-\u0C7F"
_WB_L = rf"(?<![{_WORD_CHARS}])"
_WB_R = rf"(?![{_WORD_CHARS}])"

YES_RE = re.compile(
    rf"{_WB_L}(?:yes|yeah|yep|yup|sure|confirm|confirmed|book it|go ahead|ok book|avunu|haan|han|ji"
    rf"|అవును|సరే|బుక్ చేయండి|నిర్ధారించు"
    rf"|हाँ|हां|जी|बिल्कुल|कन्फर्म|बुक करो|बुक कर दो){_WB_R}",
    re.IGNORECASE,
)
NO_RE = re.compile(
    rf"{_WB_L}(?:no|nope|cancel|change|wrong|nahi|ledu|vaddu|different time"
    rf"|కాదు|లేదు|వద్దు|మార్చు"
    rf"|नहीं|ना|गलत|बदल){_WB_R}",
    re.IGNORECASE,
)
UNSURE_OR_NEGATION_RE = re.compile(
    rf"{_WB_L}(?:not|no|nope|don't|do not|didn't|did not|won't|will not|can't|cannot|never|"
    rf"unsure|maybe|perhaps|probably|might|think|hold on|wait|but|however|except|unless|if|"
    rf"shayad|kani|aithe|emo|mat|"
    rf"ఏమో|తెలియదు|కానీ|అయితే|"
    rf"शायद|पता नहीं|लेकिन|मगर|अगर|मत){_WB_R}",
    re.IGNORECASE,
)

PRICE_RE = re.compile(
    r"\b(price|cost|fee|fees|charge|charges|rate|how much|kitna|entha)\b|ధర|ఎంత|ఫీజు|कीमत|कितना|फीस",
    re.IGNORECASE,
)
IDENTITY_QUESTION_RE = re.compile(
    r"\b(did i (?:tell|say|give)(?: you)? my name|how (?:do|did) you know my name|who am i|what is my name|what's my name)\b"
    r"|నా పేరు.*చెప్పానా|मेरा नाम.*बताया",
    re.IGNORECASE,
)
HOURS_RE = re.compile(
    r"\b(hours|timing|timings|open|opening|close|closing|schedule|working days|weekend)\b"
    r"|సమయం|ఎప్పుడు తెరిచి|समय|कब खुलता",
    re.IGNORECASE,
)
SERVICES_RE = re.compile(
    r"\b(what services|which services|services do you|what do you offer|help with)\b"
    r"|ఏ సేవలు|कौन सी सेवा",
    re.IGNORECASE,
)
CANCEL_RE = re.compile(
    r"\b(cancel|reschedule|postpone|change appointment|change my booking)\b"
    r"|రద్దు|మార్చాలి|रद्द|बदलना",
    re.IGNORECASE,
)
GREETING_ONLY_RE = re.compile(
    r"^(hi|hello|hey|hii|good morning|good afternoon|good evening|namaste|namaskaram|నమస్కారం|नमस्ते)[!.\s]*$",
    re.IGNORECASE,
)
ACK_RE = re.compile(
    r"^(ok|okay|k|kk|great|cool|awesome|nice|fine|sure|got it|alright|sounds good|perfect|సరే|ठीक है)[!.\s]*$",
    re.IGNORECASE,
)
THANKS_RE = re.compile(
    r"\b(thanks|thank you|thankyou|thx|tysm|appreciate it)\b|ధన్యవాదాలు|థాంక్స్|धन्यवाद|शुक्रिया",
    re.IGNORECASE,
)
GOODBYE_RE = re.compile(
    r"^(?:thank you[, ]+goodbye|thanks[, ]+bye|ok[, ]+bye|bye(?:\s*bye)?|goodbye|good\s*bye|"
    r"end\s+(?:this\s+)?(?:conversation|call)|stop(?:\s+conversation)?|that'?s\s+all|"
    r"i(?:\s+am|'m)\s+done|done|finished|finish|exit|no\s+more\s+help|"
    r"no\s+thanks|no\s+thank\s+you|"
    r"బై|అయిపోయింది|ఇంకేం\s+లేదు|अलविदा|बाय|हो\s+गया)[!.\s]*$",
    re.IGNORECASE,
)
FALSE_TERMINATION_RE = re.compile(
    r"\b(don't want to|do not want to|not yet|can i|how do i|before|after booking|not the call)\b|\?",
    re.IGNORECASE,
)
EMAIL_STATUS_Q_RE = re.compile(
    r"\b(when\s+(?:do|will)\s+i\s+(?:get|receive)\s+(?:my\s+)?(?:e?mail|confirmation)|"
    r"did\s+you\s+send\s+(?:my\s+)?(?:e?mail|confirmation)|"
    r"haven'?t\s+received\s+(?:my\s+)?(?:e?mail|confirmation)|"
    r"(?:e?mail|confirmation)\s+(?:hasn'?t|has\s+not|didn'?t)\s+arrived|"
    r"check\s+my\s+booking\s+e?mail)\b",
    re.IGNORECASE,
)
EMAIL_RESEND_RE = re.compile(
    r"\b(resend|send\s+(?:my\s+)?(?:e?mail|confirmation)\s+again|try\s+sending\s+(?:it\s+)?again|"
    r"retry\s+(?:the\s+)?e?mail)\b",
    re.IGNORECASE,
)
NEW_BOOKING_RE = re.compile(
    r"\b(book another|another appointment|second appointment|another service|new booking|schedule another|one more appointment|book one more)\b",
    re.IGNORECASE,
)
EXISTING_BOOKING_Q_RE = re.compile(
    r"\b(when is my appointment|my booking|appointment details|what did i book|which slot|what time is my)\b",
    re.IGNORECASE,
)
WHY_INFO_Q_RE = re.compile(
    r"\bwhy\b.*\b(email|e-mail|mail|phone|number|name)\b",
    re.IGNORECASE,
)
WEEKDAY_MAP = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}
TIME_QUERY_RE = re.compile(
    r"(?:\b(?:at|around|by|for)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b|\b(\d{1,2}):(\d{2})\s*(am|pm)?\b|\b(\d{1,2})\s*(am|pm)\b)",
    re.IGNORECASE,
)
PART_OF_DAY_RE = re.compile(r"\b(morning|afternoon|evening)\b", re.IGNORECASE)
EARLIER_RE = re.compile(r"\b(earlier|sooner|earliest)\b", re.IGNORECASE)
GREETING_WORDS = {"hi", "hello", "hey", "hii", "namaste", "namaskaram", "ok", "okay", "yes", "no", "test"}
DATE_ISO_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
NAME_RE = re.compile(
    r"(?:my name is|i am|i'm|this is|call me|నా పేరు|मेरा नाम)\s+([A-Za-z\u0900-\u097F\u0C00-\u0C7F]+(?:\s+[A-Za-z\u0900-\u097F\u0C00-\u0C7F]+){0,2})",
    re.IGNORECASE,
)
NAME_STOPWORDS = {
    "and", "need", "want", "looking", "for", "my", "email", "booking", "book",
    "to", "here", "calling", "from", "the", "a", "an", "i",
    "not", "sure", "unsure", "maybe", "perhaps", "sorry", "busy", "fine", "good",
    "done", "finished", "ready", "confirmed", "confirm",
    "నాకు", "నా", "కావాలి", "ఈమెయిల్", "मुझे", "मेरा", "चाहिए", "ईमेल",
}
SLOT_CHOICE_RE = re.compile(r"\b([1-3]|first|second|third|one|two|three)\b", re.IGNORECASE)
WORD_TO_IDX = {"first": 1, "one": 1, "1": 1, "second": 2, "two": 2, "2": 2, "third": 3, "three": 3, "3": 3}


def is_clear_yes(text: str) -> bool:
    """Return True only for an unambiguous, unnegated, unconditional yes."""
    if not text or not text.strip():
        return False
    if NO_RE.search(text) or UNSURE_OR_NEGATION_RE.search(text):
        return False
    return bool(YES_RE.search(text))


def is_clear_no(text: str) -> bool:
    """Return True for a clear negative response without matching inside longer words."""
    if not text or not text.strip():
        return False
    return bool(NO_RE.search(text))


def is_human_handover_request(text: str) -> bool:
    """Return True only when the caller is genuinely requesting a human/staff handover."""
    if not text or not text.strip():
        return False
    return bool(HUMAN_RE.search(text))
