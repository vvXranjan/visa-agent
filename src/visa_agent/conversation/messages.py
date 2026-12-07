"""Every fixed message the bot sends, in English and Hindi.

Keep messages short: they are read on a phone. Engine flag text is English
for now; translating flags is a later task.
"""
from __future__ import annotations

TEXT: dict[str, dict[str, str]] = {
    "greet": {
        "en": "Hi! I'm your visa assistant. I'll ask a few short questions and tell you exactly which visa you need, what it costs and when to apply.\n\nType HINDI anytime for Hindi.",
        "hi": "नमस्ते! मैं आपका वीज़ा सहायक हूँ। कुछ छोटे सवाल पूछूँगा, फिर बताऊँगा कि कौन सा वीज़ा चाहिए, कितना खर्च होगा और कब आवेदन करना है।\n\nअंग्रेज़ी के लिए ENGLISH लिखें।",
    },
    "lang_now": {
        "en": "OK, English from now on. Your trip and documents are unchanged.",
        "hi": "ठीक है, अब से हिंदी में। आपकी यात्रा और दस्तावेज़ वैसे ही हैं।",
    },
    "ask_stops": {
        "en": "Where are you going, and how many nights in each country?\nExample: France 3, Switzerland 5, Dubai 2",
        "hi": "आप कहाँ जा रहे हैं और हर देश में कितनी रातें रुकेंगे?\nजैसे: France 3, Switzerland 5, Dubai 2",
    },
    "ask_dates": {
        "en": "When do you leave India and when do you come back?\nExample: 10 May 2027 to 24 May 2027",
        "hi": "आप भारत से किस तारीख को निकलेंगे और कब लौटेंगे?\nजैसे: 10 May 2027 to 24 May 2027",
    },
    "ask_purpose": {
        "en": "What is the main purpose of the trip?\n1. Tourism\n2. Business\n3. Visiting family or friends\n4. Conference",
        "hi": "यात्रा का मुख्य मकसद क्या है?\n1. घूमना\n2. बिज़नेस\n3. परिवार या दोस्तों से मिलना\n4. कॉन्फ़्रेंस",
    },
    "ask_employment": {
        "en": "What do you do?\n1. Salaried job\n2. Self-employed\n3. Business owner\n4. Student\n5. Retired\n6. Homemaker\n7. Not working right now",
        "hi": "आप क्या करते हैं?\n1. नौकरी (सैलरी)\n2. स्वरोज़गार\n3. बिज़नेस मालिक\n4. छात्र\n5. रिटायर्ड\n6. गृहिणी / गृहस्थ\n7. अभी काम नहीं कर रहे",
    },
    "ask_age": {
        "en": "How old is the traveller?",
        "hi": "यात्री की उम्र क्या है?",
    },
    "ask_passport": {
        "en": "What are your passport issue date and expiry date? Both are on the photo page.\nExample: 10/03/2019 and 09/03/2029",
        "hi": "पासपोर्ट जारी होने की तारीख और खत्म होने की तारीख बताइए। दोनों फ़ोटो वाले पेज पर हैं।\nजैसे: 10/03/2019 और 09/03/2029",
    },
    "ask_held": {
        "en": "Do you have a valid visa or residence permit from the US, UK, Schengen, Canada, Australia, Japan, Singapore, Korea or New Zealand?\nExample: US till 2029. Or reply NO.",
        "hi": "क्या आपके पास US, UK, Schengen, Canada, Australia, Japan, Singapore, Korea या New Zealand का वैध वीज़ा या रेज़िडेंस परमिट है?\nजैसे: US till 2029. नहीं है तो NO लिखें।",
    },
    "ask_schengen_count": {
        "en": "How many Schengen visas have you used in the last 3 years? Reply 0 if none.",
        "hi": "पिछले 3 साल में आपने कितने Schengen वीज़ा इस्तेमाल किए हैं? कोई नहीं तो 0 लिखें।",
    },
    "ask_refusal": {
        "en": "Has any country ever refused you a visa? YES or NO",
        "hi": "क्या किसी देश ने कभी आपको वीज़ा देने से मना किया है? YES या NO",
    },
    "not_understood": {
        "en": "Sorry, I didn't get that.",
        "hi": "माफ़ कीजिए, मैं समझ नहीं पाया।",
    },
    "need_nights": {
        "en": "How many nights in {places}?\nExample: {example}",
        "hi": "{places} में कितनी रातें रुकेंगे?\nजैसे: {example}",
    },
    "unknown_place": {
        "en": "Sorry, I don't know \"{place}\" yet. Please write the country name.",
        "hi": "माफ़ कीजिए, \"{place}\" मुझे अभी नहीं पता। कृपया देश का नाम लिखें।",
    },
    "which_countries": {
        "en": "Which countries in Europe, and how many nights in each?\nExample: France 3, Italy 4",
        "hi": "यूरोप में कौन से देश, और हर देश में कितनी रातें?\nजैसे: France 3, Italy 4",
    },
    "age_mismatch": {
        "en": "You said the traveller is {age} and {job}. Please check the age and type it again.",
        "hi": "आपने बताया कि यात्री की उम्र {age} है और वे {job} हैं। कृपया उम्र जाँचकर दोबारा लिखें।",
    },
    "good_to_know": {"en": "Good to know", "hi": "जानकारी"},
    "free": {"en": "free", "hi": "मुफ़्त"},
    "consent": {
        "en": "Before you send documents:\n- We keep your files encrypted and use them only for your visa.\n- Only our visa experts see them.\n- We delete them 30 days after your case closes. Type DELETE MY DATA any time to remove everything sooner.\n\nReply AGREE to continue.",
        "hi": "दस्तावेज़ भेजने से पहले:\n- आपकी फ़ाइलें एन्क्रिप्ट करके रखी जाती हैं और सिर्फ़ आपके वीज़ा के लिए इस्तेमाल होती हैं।\n- इन्हें सिर्फ़ हमारे वीज़ा एक्सपर्ट देखते हैं।\n- केस बंद होने के 30 दिन बाद हम इन्हें हटा देते हैं। पहले हटाने के लिए कभी भी DELETE MY DATA लिखें।\n\nआगे बढ़ने के लिए AGREE लिखें।",
    },
    "confirm_delete": {
        "en": "This deletes your trip, your answers and every document you sent. It can't be undone. Reply DELETE to confirm.",
        "hi": "इससे आपकी यात्रा, जवाब और भेजे गए सारे दस्तावेज़ हट जाएँगे। यह वापस नहीं होगा। पक्का करने के लिए DELETE लिखें।",
    },
    "deleted": {
        "en": "Done. All your data and documents are deleted. Say hi any time to start again.",
        "hi": "हो गया। आपका सारा डेटा और दस्तावेज़ हटा दिए गए। दोबारा शुरू करने के लिए कभी भी hi लिखें।",
    },
    "delete_cancelled": {
        "en": "OK, nothing was deleted.",
        "hi": "ठीक है, कुछ नहीं हटाया गया।",
    },
    "no_visa_needed": {"en": "No visa needed", "hi": "वीज़ा की ज़रूरत नहीं"},
    "bad_dates": {
        "en": "Sorry, I need two dates: when you leave and when you return.",
        "hi": "माफ़ कीजिए, मुझे दो तारीखें चाहिए: जाने की और लौटने की।",
    },
    "checking": {
        "en": "Thanks. Checking the rules for your trip...",
        "hi": "धन्यवाद। आपकी यात्रा के नियम देख रहा हूँ...",
    },
    "verdict_go": {
        "en": "*Good news.* You can make this trip on time.",
        "hi": "*अच्छी खबर!* आप यह यात्रा समय पर कर सकते हैं।",
    },
    "verdict_at_risk": {
        "en": "*You can apply, but some points need care.* Please read below.",
        "hi": "*आप आवेदन कर सकते हैं, लेकिन कुछ बातों का ध्यान रखना होगा।* नीचे पढ़ें।",
    },
    "verdict_no_go": {
        "en": "*This trip can't work as planned.* Here is why.",
        "hi": "*यह यात्रा इस प्लान से नहीं हो पाएगी।* कारण नीचे हैं।",
    },
    "verdict_needs_expert": {
        "en": "*A visa expert will review your case.* We'll message you soon.",
        "hi": "*आपका केस हमारे वीज़ा एक्सपर्ट देखेंगे।* हम जल्द मैसेज करेंगे।",
    },
    "apply_to": {"en": "Apply to", "hi": "आवेदन करें"},
    "longest_stay": {"en": "longest stay", "hi": "सबसे लंबा रुकना"},
    "fee": {"en": "Fee", "hi": "फ़ीस"},
    "to_confirm": {"en": "to confirm", "hi": "पुष्टि बाकी"},
    "submit_around": {"en": "Submit around", "hi": "आवेदन लगभग"},
    "decision_by": {"en": "Decision by", "hi": "फ़ैसला लगभग"},
    "latest": {"en": "latest", "hi": "ज़्यादा से ज़्यादा"},
    "docs_needed": {"en": "documents needed", "hi": "दस्तावेज़ चाहिए"},
    "watch_out": {"en": "Watch out", "hi": "ध्यान दें"},
    "draft_rules": {
        "en": "Note: our visa expert is still checking these rules. Final fees and dates will be confirmed.",
        "hi": "ध्यान दें: हमारे वीज़ा एक्सपर्ट अभी इन नियमों की जाँच कर रहे हैं। फ़ीस और तारीखें बाद में पक्की होंगी।",
    },
    "next": {
        "en": "Reply START to begin your documents, or NEW to plan another trip.",
        "hi": "दस्तावेज़ शुरू करने के लिए START लिखें, नई यात्रा के लिए NEW लिखें।",
    },
    "collection_soon": {
        "en": "Great. Document collection is coming next. Our team will message you to start.",
        "hi": "बढ़िया। अगला कदम दस्तावेज़ इकट्ठा करना है। हमारी टीम आपको मैसेज करेगी।",
    },
    "unsupported": {
        "en": "We don't cover {places} yet. A visa expert will help you with it.",
        "hi": "{places} के नियम अभी हमारे पास नहीं हैं। हमारे वीज़ा एक्सपर्ट मदद करेंगे।",
    },
    "work_visa": {
        "en": "We help with tourist, business and family visits only. We can't help with jobs abroad or work visas.",
        "hi": "हम सिर्फ़ घूमने, बिज़नेस और परिवार से मिलने के वीज़ा में मदद करते हैं। विदेश में नौकरी या वर्क वीज़ा में नहीं।",
    },
}


def t(key: str, lang: str, **kw: str) -> str:
    entry = TEXT[key]
    s = entry.get(lang) or entry["en"]
    return s.format(**kw) if kw else s


# Hindi versions of engine warnings, by flag code. {params} come from Flag.params.
FLAG_HI: dict[str, str] = {
    "no_rules": "{dest} के नियम अभी हमारे पास नहीं हैं। हमारे वीज़ा एक्सपर्ट इसे देखेंगे।",
    "no_option": "{dest} के लिए इस तरह की यात्रा के नियम अभी हमारे पास नहीं हैं। एक्सपर्ट सही वीज़ा बताएँगे।",
    "schengen_90": "Schengen में {nights} रातें 90 दिन की सीमा से ज़्यादा हैं।",
    "passport_validity": "{dest}: पासपोर्ट कम से कम {needed} तक वैध होना चाहिए। यह {expires} को खत्म हो रहा है। पहले पासपोर्ट रिन्यू कराएँ।",
    "passport_too_old": "{dest}: पासपोर्ट पिछले {years} साल के अंदर बना होना चाहिए।",
    "blank_pages": "{dest}: पासपोर्ट में कम से कम {need} खाली पेज चाहिए।",
    "too_early": "{dest}: आप {date} से पहले आवेदन नहीं कर सकते। तब तक हम दस्तावेज़ तैयार कर लेंगे।",
    "too_late": "{dest}: आवेदन की आखिरी तारीख {date} निकल चुकी है। तारीखें बदलें या दूसरा देश चुनें।",
    "slot_risk": "{dest}: अपॉइंटमेंट मिलने में लगभग {wait} दिन लगते हैं, आखिरी तारीख ({date}) छूट सकती है।",
    "decision_after_departure": "{dest}: फ़ैसला लगभग {date} तक आएगा, जो आपकी यात्रा के बाद है। बाद की तारीखें चुनें।",
    "tight_timeline": "{dest}: भीड़ के समय फ़ैसला {date} तक आ सकता है। सिर्फ़ रिफ़ंड वाली टिकट बुक करें।",
    "no_slot_before_departure": "{dest}: अभी अपॉइंटमेंट मिलने में लगभग {wait} दिन लगते हैं, इसलिए {date} की यात्रा से पहले मिलना मुश्किल है। बाद की तारीखें चुनें।",
    "past_refusal": "पहले वीज़ा मना हुआ है, इसलिए एक्सपर्ट फ़ाइल देखेंगे और साफ़ लिखेंगे कि अब क्या बदला है।",
    "weak_ties": "नौकरी नहीं है, इसलिए स्पॉन्सर और भारत से मज़बूत जुड़ाव दिखाना होगा। एक्सपर्ट फ़ाइल देखेंगे।",
    "high_refusal_rate": "{country} ने पिछले साल भारत से आए {rate}% आवेदन मना किए। फ़ाइल बहुत मज़बूत होनी चाहिए।",
    "first_schengen": "पहला Schengen वीज़ा: सिर्फ़ यात्रा की तारीखों के लिए वीज़ा मिलने की उम्मीद रखें।",
    "cascade_eligible": "आपने पिछले 3 साल में {n} Schengen वीज़ा इस्तेमाल किए हैं, इसलिए 2 साल का मल्टीपल-एंट्री वीज़ा मिल सकता है।",
}


def flag_text(flag, lang: str) -> str:
    """Flag message in the customer's language; English when no translation exists."""
    if lang == "hi" and flag.code in FLAG_HI:
        try:
            return FLAG_HI[flag.code].format(**flag.params)
        except KeyError:
            pass
    return flag.message
