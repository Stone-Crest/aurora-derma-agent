"""Synthetic multilingual retrieval checks. Running with --live incurs API charges."""

import argparse
from collections import Counter

from .clinic import CLINIC

# Each expected string is taken from the structured document rather than a model answer.
TOPICS = [
    ("address", "clinic address", "क्लिनिक का पता", "clinic ka address", "vijay nagar"),
    ("fees", "first visit fee", "पहली बार की फीस", "pehli consultation ki fees", "700"),
    ("fees", "online fee", "ऑनलाइन फीस", "video consult ka rate", "500"),
    ("fees", "early follow-up price", "30 दिन के अंदर की फीस", "30 din ka follow-up", "400"),
    ("fees", "late follow-up cost", "30 दिन के बाद फीस", "30 din baad ka charge", "600"),
    ("doctor", "Dr Verma's schedule", "डॉ वर्मा का समय", "Verma ji ki timing", "ananya verma"),
    ("doctor", "Dr Mehra's hours", "डॉ मेहरा का समय", "Mehra ji ki timing", "rohit mehra"),
    ("policy", "walk-ins", "बिना बुकिंग के आना", "bina booking visit", "walk"),
    ("policy", "accepted payments", "भुगतान के तरीके", "payment modes", "upi"),
    ("rules", "minimum booking notice", "कितने घंटे पहले बुक करें", "kitne ghante pehle booking", "hours' notice"),
]


def cases():
    topics = list(TOPICS)
    for item in CLINIC["treatments"][:10]:
        name = item["name"]
        topics.append(
            ("treatment", name + " price", name + " की कीमत", name + " ka rate", str(item["price_inr"]))
        )
    for category, en, hi, mix, expected in topics:
        for lang, subject, forms in [
            ("en", en, ["{}?", "What is the {}?", "Can you explain {}?", "I need information about {}."]),
            ("hi", hi, ["{}?", "{} बताइए।", "मुझे {} की जानकारी चाहिए।"]),
            ("mix", mix, ["{}?", "{} batao please", "mujhe {} samajhna hai"]),
        ]:
            for template in forms:
                yield lang, category, template.format(subject), expected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--live", action="store_true", help="Embed synthetic questions using your paid API key"
    )
    if not parser.parse_args().live:
        print(len(list(cases())), "synthetic questions. Add --live for paid retrieval evaluation.")
        return
    from .knowledge import INDEX

    INDEX.build()
    hits, total = Counter(), Counter()
    for lang, category, q, expected in cases():
        result = INDEX.search(q)
        total[lang] += 1
        if any(expected in doc["text"].lower() for doc in result):
            hits[lang] += 1
        else:
            print("Miss", category, q)
    for lang in total:
        print(lang, hits[lang], "of", total[lang], "contain the expected keyword in retrieved passages.")


if __name__ == "__main__":
    main()
