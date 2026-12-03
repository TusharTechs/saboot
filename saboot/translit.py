"""Hindi in Devanagari → Hinglish in Latin letters, for showing the caller's words.

Gemini Live's transcriber writes Hindi speech in Devanagari for some callers and in Latin letters for others (the same
call, the same caller ID flow; language hints such as hi-Latn don't change it), while the agent's own words come out in
Latin letters. The conversation panel shows both side by side, so the caller's lines are written the way the agent's
are. Only for display: the ledger, Memory Bank and the yes/no check keep what was transcribed.

Spelling follows everyday Hinglish ("laal", "hoon", "bhejo", "aapka"), English loanwords come back as English
("राउटर" → "router"), and the inherent vowel is dropped where Hindi speakers drop it ("jalti", not "jalati").
"""
from __future__ import annotations

import re

_LOANWORDS = {
    "इंटरनेट": "internet", "राउटर": "router", "मॉडेम": "modem", "वाईफाई": "wifi", "वाई-फाई": "wifi", "टेक्नीशियन": "technician",
    "टेक्निशियन": "technician", "लाइन": "line", "बिल": "bill", "पेमेंट": "payment", "यूपीआई": "UPI", "लाइट": "light",
    "केबल": "cable", "वायर": "wire", "फाइबर": "fibre", "प्लान": "plan", "रिचार्ज": "recharge", "स्पीड": "speed",
    "नेटवर्क": "network", "कनेक्शन": "connection", "सिग्नल": "signal", "कस्टमर": "customer", "आईडी": "ID", "मोबाइल": "mobile",
    "नंबर": "number", "फोन": "phone", "फ़ोन": "phone", "ओटीपी": "OTP", "अकाउंट": "account", "ऑफिस": "office", "कॉल": "call",
    "प्रॉब्लम": "problem", "प्रोब्लम": "problem", "सर्विस": "service", "सॉरी": "sorry", "प्लीज": "please", "प्लीज़": "please",
    "ओके": "OK", "टीवी": "TV", "वीडियो": "video", "ऑनलाइन": "online", "बिल्डिंग": "building", "इंजीनियर": "engineer",
    "टाइम": "time", "एलओएस": "LOS", "पैच": "patch", "कॉर्ड": "cord", "ऑटोपे": "AutoPay", "सिम": "SIM",
    "हां": "haan", "अच्छा": "achha", "ठीक": "theek", "हाँ": "haan", "नहीं": "nahin", "राजेश": "Rajesh", "वेंकट": "Venkata", "अंजलि": "Anjali", "अंजली": "Anjali", "रवि": "Ravi", "प्रिया": "Priya",
}
_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऋ": "ri",
           "ऑ": "o", "ऍ": "e"}
_MATRAS = {"ा": "aa", "ि": "i", "ी": "i", "ु": "u", "ू": "oo", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ृ": "ri", "ॉ": "o", "ॅ": "e"}
_CONSONANTS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
               "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
               "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
               "ष": "sh", "स": "s", "ह": "h", "क़": "k", "ख़": "kh", "ग़": "g", "ज़": "z", "फ़": "f", "ड़": "d", "ढ़": "dh",
               "य़": "y"}
_NUKTA = "़"
_VIRAMA, _ANUSVARA, _CHANDRABINDU, _VISARGA = "्", "ं", "ँ", "ः"
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_WORD = re.compile("[\u0900-\u0963\u0966-\u097f]+")  # not the danda (\u0964), which ends a sentence


def _word(w: str) -> str:
    if w in _LOANWORDS:
        return _LOANWORDS[w]
    # syllables: [consonant or vowel, vowel sound, has_explicit_vowel]
    syl: list[list] = []
    i = 0
    while i < len(w):
        ch = w[i]
        if i + 1 < len(w) and w[i + 1] == _NUKTA:
            ch, i = ch + _NUKTA, i + 1
        if ch in _CONSONANTS:
            syl.append([_CONSONANTS[ch], "a", False])
        elif ch in _VOWELS:
            syl.append(["", _VOWELS[ch], True])
        elif ch in _MATRAS and syl:
            syl[-1][1], syl[-1][2] = _MATRAS[ch], True
        elif ch == _VIRAMA and syl:
            syl[-1][1], syl[-1][2] = "", True
        elif ch in (_ANUSVARA, _CHANDRABINDU) and syl:
            nxt = w[i + 1] if i + 1 < len(w) else ""
            syl[-1][1] += "m" if nxt and nxt in "पफबभम" else "n"
            syl[-1][2] = True
        elif ch == _VISARGA and syl:
            syl[-1][1] += "h"
        i += 1
    n = len(syl)
    out = []
    for k, (c, v, explicit) in enumerate(syl):
        if not explicit and v == "a":
            last = k == n - 1
            # drop the inherent vowel at the end of a word, and in the middle where a vowel comes before it and a
            # consonant with a vowel after it (बोलना → bolna, जलती → jalti), as Hindi is spoken
            # (only after an open syllable: अंजलि is "anjali", not "anjli")
            if (last and n > 1) or (0 < k < n - 1 and out and out[-1][-1:] in tuple("aeiou") and syl[k + 1][0]
                                    and (syl[k + 1][2] or k + 1 < n - 1)):
                v = ""
        if v.startswith("aa") and k == n - 1 and c:
            v = "a" + v[2:]  # word-final ा: gaya, kya, karna
        out.append(c + v)
    return "".join(out)


def romanize(text: str) -> str:
    """Devanagari words → Hinglish; anything else is left as it is."""
    if not _DEVANAGARI.search(text):
        return text
    s = _WORD.sub(lambda m: _word(m.group(0)), text).replace("।", ".").replace("॥", ".")
    return re.sub(r"(^|[.?!]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), s)
