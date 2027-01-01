"""Roman Hinglish captions. Preserve the original words and their timing."""
import json
import re
import unicodedata

# Common spellings take priority over model suggestions.
KNOWN = dict(pair.split(':') for pair in """
आप:aap आपका:aapka आपके:aapke आपकी:aapki आपको:aapko अपना:apna अपने:apne
मैं:main मैंने:maine मेरा:mera हम:hum हमें:humein वो:woh वह:woh ये:yeh यह:yeh
और:aur है:hai हैं:hain हो:ho होगा:hoga होगी:hogi होना:hona था:tha थे:the
में:mein भी:bhi नहीं:nahi ना:na तो:toh को:ko से:se की:ki के:ke का:ka पर:par
कर:kar करना:karna करते:karte करता:karta कैसे:kaise क्या:kya क्यों:kyun
कब:kab अगर:agar कि:ki जब:jab तक:tak एक:ek कोई:koi बहुत:bahut लिए:liye
रहा:raha रही:rahi रहे:rahe बोल:bol सही:sahi समय:samay पैसा:paisa
पैसे:paise काम:kaam जयपुर:Jaipur आज:aaj अभी:abhi ज़मीन:zameen जमीन:zameen
बिजनेस:business बिज़नेस:business ग्रो:grow मार्केट:market ट्रेड:trade
वीडियो:video इंग्लिश:English कैप्शन:caption सेल्स:sales प्लॉट:plot रियल:real एस्टेट:estate रोड:road
फाइनेंस:finance एडिट:edit एडिटिंग:editing ऑटोमेशन:automation सिस्टम:system पॉडकास्ट:podcast
रियलिटी:reality टेक्नोलॉजी:technology क्रिएटर:creator कंटेंट:content वायरल:viral
इंस्टाग्राम:Instagram यूट्यूब:YouTube प्रॉफिट:profit प्रोजेक्ट:project कस्टमर:customer
""".split())

# Offline fallback for unknown words when the spelling service is unavailable.
VOWELS = dict(zip("अआइईउऊऋएऐओऔ", "a aa i ee u oo ri e ai o au".split()))
SIGNS = dict(zip("ािीुूृेैोौ", "aa i ee u oo ri e ai o au".split()))
CONS = dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह",
                "k kh g gh ng ch chh j jh ny t th d dh n t th d dh n p ph b bh m y r l v sh sh s h".split()))
OTHER = {"ं":"n","ँ":"n","ः":"h","़":"","्":"","।":".","॥":"."}
OTHER.update({str(chr(0x966+i)):str(i) for i in range(10)})
WORD = re.compile(r"[\u0900-\u0963\u0970-\u097f]+")


def phonetic(word):
    out = []
    for i, char in enumerate(word):
        if char in CONS:
            out.append(CONS[char])
            if i+1 < len(word) and word[i+1] not in SIGNS and word[i+1] != "्":
                out.append("a")
        else:
            out.append(VOWELS.get(char, SIGNS.get(char, OTHER.get(char, char))))
    return "".join(out)


def romanize(tokens, suggest=None):
    # Remove invisible direction marks and broken decoder placeholders, not spoken words.
    tokens = [unicodedata.normalize("NFC", str(t)).replace("\ufffd", "").replace("\u200b", "")
              .replace("\u200c","").replace("\u200d","").replace("\ufeff","") for t in tokens]
    # Only Devanagari spans may change. Latin words cannot be translated or reordered.
    missing = list(dict.fromkeys(w for t in tokens for w in WORD.findall(t) if w not in KNOWN))
    spellings = dict(KNOWN)
    if missing and suggest:
        prompt = (
            "Write each Hindi token phonetically in natural Roman Hinglish. Never translate, "
            "paraphrase, or add words. Example: खरीदना -> khareedna, not buy. "
            "Restore English loanwords to their spoken English spelling. "
            "Return only a JSON object mapping each input token to its Roman spelling.\n"
            + json.dumps(missing, ensure_ascii=False)
        )
        try:
            data = json.loads(suggest(prompt).strip().removeprefix('```json').strip('`').strip())
            if isinstance(data, dict):
                for w in missing:
                    value = data.get(w)
                    if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z'-]{0,60}", value):
                        spellings[w] = value
        except Exception as exc:
            print("Using local Roman spellings", type(exc).__name__)

    def replace(match):
        word = match.group()
        return spellings.get(word) or phonetic(word)

    return [WORD.sub(replace, token).translate(str.maketrans(OTHER)) for token in tokens]

