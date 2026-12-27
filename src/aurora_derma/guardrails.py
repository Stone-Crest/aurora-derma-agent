"""Safety checks written in code, so they do not depend on the model following instructions.
- Emergency check on the patient's message, before the model sees it.
- Output checks on the model's answer: no medicines or doses, no unconfirmed booking claims."""

import re
import unicodedata

from .bookings import BOOKING_ID_RE
from .clinic import CLINIC, CLINIC_NAME, CLINIC_PHONE

EMERGENCY_MESSAGE = (
    "This sounds like it could be a medical emergency. Please call 112 or go to the nearest hospital "
    "emergency department right away. Please don't wait for a clinic appointment.\n\n"
    f"{CLINIC_NAME} is not an emergency service. Once you're safe, you can reach the clinic on {CLINIC_PHONE}."
)
URGENT_MOLE_MESSAGE = (
    "A mole that is bleeding or changing quickly in size, colour or shape should be checked by a doctor soon. "
    f"Please call the clinic on {CLINIC_PHONE} and ask for a priority visit. "
    "If there is heavy bleeding, go to the nearest hospital or call 112."
)

# Keywords from the JSON (exact phrases), plus patterns for the ways people actually write them.
# "severe pain" on its own is left out: a painful pimple is not an emergency. Moles get their own message.
KEYWORDS_HANDLED_SEPARATELY = {"severe pain"}
EMERGENCY_KEYWORDS = [
    k.lower()
    for k in CLINIC.get("emergency_keywords", [])
    if "mole" not in k and k.lower() not in KEYWORDS_HANDLED_SEPARATELY
]
EMERGENCY_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"\b(can'?t|cannot|can not|unable to|difficult\w*|trouble|hard to|struggling to)\s+(\w+\s+){0,2}breath",
        r"\bbreathing\s+(difficulty|problem|trouble)|short(ness)?\s+of\s+breath|\bbreathless",
        r"\bswell\w*\s+(\w+\s+){0,3}(lips?|face|tongue|throat)\b",
        r"\bswollen\s+(\w+\s+){0,2}(lips?|face|tongue|throat)\b",
        r"\b(lips?|face|tongue|throat)\s+(is\s+|are\s+|has\s+|have\s+|got\s+)?(swell\w*|swollen|puff\w*)",
        r"\bblisters?\s+(in|inside|on)\s+(my\s+|the\s+|his\s+|her\s+)?(mouth|eyes?|lips?)",
        r"\bpeel\w*\s+(off\s+)?in\s+sheets",
        r"\bfever\s+(with|and)\s+(a\s+)?rash|\brash\s+(with|and)\s+(a\s+)?(high\s+)?fever",
        r"\bchemical\s+burn",
        r"\b(severe|bad)\s+sunburn\s+(with|and)\s+blister",
        r"\bspreading\s+(fast|quickly)\b.*\b(red|pain)|\b(red|painful)\b.*\bspreading\s+(fast|quickly)",
        r"\bsevere\s+pain\b.*\b(fever|spreading)|\b(fever|spreading)\b.*\bsevere\s+pain",
        # Hinglish
        r"\bsaa?ns\s+(nahi|nhi|lene)",
        r"\b(honth|hoth|hont|chehra|chehre|jeebh|jibh)\b\s*(\w+\s+){0,2}(suj|sooj)",
    ]
]
MOLE_PATTERN = re.compile(
    r"\bmoles?\b.*\b(bleed\w*|chang\w*|grow\w*|bigger)\b|\b(bleed\w*|chang\w*|grow\w*)\b.*\bmoles?\b",
    re.IGNORECASE,
)


def emergency_check(message):
    """Returns a fixed safety message if the patient's message needs urgent care, else None."""
    text = unicodedata.normalize("NFKC", message).casefold()
    text = re.sub("[’‘`ʼ]", "'", text)
    text = " ".join(text.split())
    text = re.sub(
        r"\b(?:no|without|do not have|don't have)\s+(?:any\s+)?(?:difficulty breathing|trouble breathing|shortness of breath)\b",
        " ",
        text,
    )
    if re.search(
        r"\bgasp(?:ing)? for (?:air|breath)|\bchoking\b|throat (?:is )?closing|(?:सां|साँ)स.{0,22}(?:नहीं|नही|दिक्कत|मुश्किल|तकलीफ|रुक)|(?:चेहरा|जीभ|होंठ).{0,16}सूज|दम घुट",
        text,
    ):
        return EMERGENCY_MESSAGE
    if any(k in text for k in EMERGENCY_KEYWORDS) or any(p.search(text) for p in EMERGENCY_PATTERNS):
        return EMERGENCY_MESSAGE
    if MOLE_PATTERN.search(text):
        return URGENT_MOLE_MESSAGE
    return None


# --- Output check 1: no medicines or doses ---------------------------------
DRUG_TERMS = [
    "tretinoin",
    "adapalene",
    "isotretinoin",
    "clindamycin",
    "benzoyl peroxide",
    "azelaic acid",
    "hydroquinone",
    "minoxidil",
    "finasteride",
    "dutasteride",
    "ketoconazole",
    "terbinafine",
    "itraconazole",
    "fluconazole",
    "luliconazole",
    "clotrimazole",
    "miconazole",
    "clobetasol",
    "betamethasone",
    "mometasone",
    "hydrocortisone",
    "fluticasone",
    "tacrolimus",
    "methotrexate",
    "cyclosporine",
    "doxycycline",
    "azithromycin",
    "minocycline",
    "cetirizine",
    "levocetirizine",
    "fexofenadine",
    "prednisolone",
    "permethrin",
    "ivermectin",
    "mupirocin",
    "fusidic acid",
    "retinol",
    "niacinamide",
    "salicylic acid",
    "glycolic acid",
]
DOSE_RE = re.compile(r"\b\d+(\.\d+)?\s?(mg|mcg|ml|iu)\b", re.IGNORECASE)
NO_PRESCRIBING_MESSAGE = (
    "I'm not able to suggest medicines, creams or doses, because that needs a doctor to examine the skin first. "
    "I can book a consultation with one of our dermatologists for you. Would you like me to check available times?"
)


def mentions_prescribing(answer, user_message):
    a, u = answer.lower(), user_message.lower()
    new_drugs = [d for d in DRUG_TERMS if d in a and d not in u]
    instruction = re.search(r"\b(apply|take|start|try|use)\b|लगाएं|लगाएँ|लीजिए", a)
    return bool(new_drugs or DOSE_RE.search(answer) or (instruction and any(d in a for d in DRUG_TERMS)))


# --- Output check 2: no booking/cancellation claims without a tool result ---
CONFIRM_CLAIM_RE = re.compile(
    r"\b(appointment|booking)\b[^!?\n]{0,60}?\b(is|has been|was)\s+(now\s+|successfully\s+)?(confirmed|booked|rescheduled|moved)\b"
    r"|\bI(?:'ve| have)\s+(now\s+|successfully\s+)?(booked|confirmed|rescheduled)\b"
    r"|\bbooking confirmed\b",
    re.IGNORECASE,
)
CANCEL_CLAIM_RE = re.compile(
    r"\b(appointment|booking)\b[^!?\n]{0,60}?\b(is|has been|was)\s+(now\s+|successfully\s+)?cancell?ed\b"
    r"|\bI(?:'ve| have)\s+(now\s+|successfully\s+)?cancell?ed\b",
    re.IGNORECASE,
)
UNVERIFIED_ACTION_MESSAGE = (
    "I haven't been able to confirm that in the clinic's booking system, so nothing has been changed yet. "
    "Would you like me to check the available times again?"
)


# A database ID mentioned by a language model is never proof of a transaction.
EXTRA_CLAIM = re.compile(
    r"\ball set\b|\bsee you (?:then|at|on|tomorrow)\b|\b(?:booked|rescheduled|cancelled|canceled|confirmed)\b"
    r"|(?:book|confirm|cancel|reschedule|बुक|कन्फर्म|रद्द|कैंसल|पक्की)\s*(?:ho|kar|हो|कर|है)"
    r"|\b(?:reserved|locked in|scheduled for)\b|अपॉइंटमेंट तय",
    re.I,
)


def has_unverified_claim(answer, actions_this_turn, db_path=None):
    if not actions_this_turn and (BOOKING_ID_RE.search(answer) or EXTRA_CLAIM.search(answer)):
        return True
    if CONFIRM_CLAIM_RE.search(answer) and not {"booked", "rescheduled"} & actions_this_turn:
        return True
    return bool(CANCEL_CLAIM_RE.search(answer) and "cancelled" not in actions_this_turn)


def apply_output_checks(answer, user_message, actions_this_turn, db_path=None):
    if mentions_prescribing(answer, user_message):
        return NO_PRESCRIBING_MESSAGE
    if has_unverified_claim(answer, actions_this_turn, db_path):
        return UNVERIFIED_ACTION_MESSAGE
    return answer
