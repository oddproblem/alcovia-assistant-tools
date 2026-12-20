"""Keyword search over FAQs that would rather return nothing than a wrong answer.

An entry is returned only if it shares a word with the FAQ question and covers
at least two thirds of the meaningful words in the query.
"""
import re

STOPWORDS = set("""
a an the is are was were be been do does did i im my me we our you your can could how what when where why
who which whom to of in on for at by with and or it its this that there as from about get got have has
will would should please tell know want need us his her their they them am much many any some if so
just also than then into out up does it's i'm also again
next last this week weekend today tomorrow tonight yesterday monday tuesday wednesday thursday friday
saturday sunday morning evening""".split())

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


def tokens(text: str) -> set[str]:
    text = text.lower()
    for phrase, replacement in PHRASES.items():
        text = text.replace(phrase, replacement)
    out = set()
    for word in re.findall(r"[a-z0-9]+", text):
        if word in STOPWORDS:
            continue
        word = SYNONYMS.get(word, word)
        word = SYNONYMS.get(stem(word), stem(word))
        out.add(word)
    return out


def search(query: str, faqs: list[dict], limit: int = 3) -> list[dict]:
    q = tokens(query)
    if not q:
        return []
    scored = []
    for faq in faqs:
        in_question = q & tokens(faq["question"])
        in_any = q & (tokens(faq["question"]) | tokens(faq["answer"]))
        if not in_question or len(in_any) / len(q) < 2 / 3:
            continue
        score = 3 * len(in_question) + len(in_any)
        scored.append((score, faq["updated_at"], faq))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return [f for _, _, f in scored[:limit]]
