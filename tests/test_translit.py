"""The caller's words are shown in Latin letters, like the agent's (the transcriber wrote some callers in Devanagari)."""
from saboot.translit import romanize


def test_demo_callers_read_as_hinglish():
    assert romanize("हां, मैं अंजलि बोल रही हूं। इंटरनेट अचानक बंद हो गया। राउटर पर लाल बत्ती जल रही है। टेक्नीशियन भेजो।") == \
        "Haan, main Anjali bol rahi hoon. Internet achaanak band ho gaya. Router par laal batti jal rahi hai. Technician bhejo."
    assert romanize("अच्छा। ठीक है। शुक्रिया।") == "Achha. Theek hai. Shukriya."
    assert romanize("तो मुझे कुछ करना पड़ेगा क्या?") == "To mujhe kuchh karna padega kya?"


def test_spoken_vowel_rules():
    assert romanize("जलती") == "Jalti"  # the inherent vowel drops between syllables, as spoken
    assert romanize("समझ") == "Samajh"
    assert romanize("संपर्क") == "Sampark"  # anusvara before p/b/m is "m"
    assert romanize("था") == "Tha"


def test_latin_text_is_left_alone():
    assert romanize("Haan ji, Rajesh bol raha hoon.") == "Haan ji, Rajesh bol raha hoon."
    assert romanize("मैंने पे किया था, अभी UPI से किया।") == "Mainne pe kiya tha, abhi UPI se kiya."
