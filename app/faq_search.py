"""Keyword search over FAQs that would rather return nothing than a wrong answer.

A filter decides what may be returned: an entry must share a word with the query
in its question and cover at least two thirds of the query's meaningful words.
BM25 then ranks what passed, with question words counted three times.
"""
import math
import re
from collections import Counter

STOPWORDS = set("""
a an the is are was were be been do does did i im my me we our you your can could how what when where why
who which whom to of in on for at by with and or it its this that there as from about get got have has
will would should please tell know want need us his her their they them am much many any some if so
just also than then into out up does it's i'm also again
next last this week weekend today tomorrow tonight yesterday monday tuesday wednesday thursday friday
saturday sunday morning evening""".split())  # noqa: SIM905  (easier to edit than a list)

PHRASES = {
    "money back": "refund",
    "move my": "reschedule my",
    "change the time": "reschedule",
    "change time": "reschedule",
    "time off": "pause",
}

SYNONYMS = {
    "move": "reschedule", "shift": "reschedule", "postpone": "reschedule", "rearrange": "reschedule",
    "rescheduling": "reschedule", "reschedul": "reschedule",
    "holiday": "break", "vacation": "break", "christmas": "break",
    "class": "session", "meeting": "session", "call": "contact",
    "pay": "payment", "paying": "payment", "paid": "payment",
    "brother": "sibling", "sister": "sibling",
    "reach": "contact", "message": "contact", "talk": "contact",
    "certification": "certificate",
    "install": "download",
    "paused": "pause", "pausing": "pause",
    "duration": "long", "length": "long",
    "safe": "protected", "privacy": "protected", "private": "protected",
    "programme": "program",
}

K1, B = 1.2, 0.75  # the usual BM25 settings
QUESTION_WEIGHT = 3


def stem(word: str) -> str:
    """A tiny stemmer: sessions -> session, misses/missed -> miss, classes -> class."""
    if len(word) <= 4:
        return word
    for ending in ("sses", "shes", "ches", "xes"):
        if word.endswith(ending):
            return word[:-2]
    if word.endswith("ed") and not word.endswith("eed"):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def words(text: str) -> list[str]:
    text = text.lower()
    for phrase, replacement in PHRASES.items():
        text = text.replace(phrase, replacement)
    out = []
    for word in re.findall(r"[a-z0-9]+", text):
        if word in STOPWORDS:
            continue
        word = SYNONYMS.get(word, word)
        out.append(SYNONYMS.get(stem(word), stem(word)))
    return out


def search(query: str, faqs: list[dict], limit: int = 3) -> list[dict]:
    q = set(words(query))
    if not q or not faqs:
        return []
    docs = [(faq, set(words(faq["question"])),
             Counter(words(faq["question"]) * QUESTION_WEIGHT + words(faq["answer"]))) for faq in faqs]
    average = sum(sum(tf.values()) for _, _, tf in docs) / len(docs)
    idf = {}
    for term in q:
        n = sum(1 for _, _, tf in docs if term in tf)
        idf[term] = math.log(1 + (len(docs) - n + 0.5) / (n + 0.5))

    scored = []
    for faq, question, tf in docs:
        if not q & question or len(q & set(tf)) / len(q) < 2 / 3:
            continue
        norm = K1 * (1 - B + B * sum(tf.values()) / average)
        score = sum(idf[t] * tf[t] * (K1 + 1) / (tf[t] + norm) for t in q if t in tf)
        scored.append((score, faq["updated_at"], faq))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [faq for _, _, faq in scored[:limit]]
