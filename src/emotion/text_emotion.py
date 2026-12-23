# src/emotion/text_emotion.py
"""
Text-based Multilingual Agricultural Emotion Analyzer
------------------------------------------------------
Analyzes conversational transcripts in Indian regional languages
(Hindi, Kannada, Malayalam, Tamil, Telugu, Marathi, and English)
for agricultural distress, worry, frustration, happiness, and neutrality.
"""

import re
import logging
from typing import Dict, Tuple, Optional
from src.emotion.emotion_config import EmotionCategory

logger = logging.getLogger("agrisathi.emotion.text")

# Comprehensive multilingual agricultural lexicon
LEXICON: Dict[EmotionCategory, Dict[str, list]] = {
    EmotionCategory.DISTRESSED: {
        "en": ["ruined", "lost everything", "cannot survive", "commit suicide", "kill myself", "bank auction", "debt trap", "hopeless", "drowning in loan", "starving"],
        "hi": ["बर्बाद", "सब खत्म", "फांसी", "आत्महत्या", "कर्ज में डूबा", "नीलामी", "भूखे मर रहे", "जीने की इच्छा नहीं", "तबाह"],
        "kn": ["ಹಾಳಾಗಿದೆ", "ಸರ್ವನಾಶ", "ಆತ್ಮಹತ್ಯೆ", "ಸಾಲದ ಸುಳಿ", "ಬದುಕಲು ಸಾಧ್ಯವಿಲ್ಲ", "ನಾಶವಾಯಿತು", "ದಿವಾಳಿ"],
        "ml": ["തകർന്നു", "എല്ലാം പോയി", "ആത്മഹത്യ", "കടത്തിൽ മുങ്ങി", "ജീവിക്കാൻ വഴിയില്ല", "നാശമായി"],
        "ta": ["நாசமாகிவிட்டது", "எல்லாம் போச்சு", "தற்கொலை", "கடன் சுமை", "வாழ வழியில்லை", "அழிந்துவிட்டது"],
        "te": ["నాశనమైంది", "సర్వనాశనం", "ఆత్మహత్య", "అప్పుల్లో మునిగిపోయా", "బతకలేను", "సర్వం కోల్పోయా"],
        "mr": ["उद्ध्वस्त", "सगळं संपलं", "आत्महत्या", "कर्जात बुडालो", "जगायला मार्ग नाही", "नाहीसं झालं"],
        "roman": ["barbaad", "sab khatam", "aatmahatya", "karza", "ruined", "lost everything", "haalaagide", "nashamayi", "nashanam"]
    },
    EmotionCategory.SAD: {
        "en": ["sad", "crying", "lost crop", "destroyed", "heavy loss", "poor yield", "died", "spoiled", "disaster"],
        "hi": ["दुख", "रो रहा", "फसल नष्ट", "बड़ा नुकसान", "खराब हो गई", "सड़ गई", "मारे गए", "मायूस", "गम"],
        "kn": ["ದುಃಖ", "ಅಳು", "ಬೆಳೆ ನಷ್ಟ", "ಕಳೆದುಕೊಂಡೆ", "ಹಾಳಾಯಿತು", "ಕೊಳೆತುಹೋಯಿತು"],
        "ml": ["സങ്കടം", "വിള നശിച്ചു", "വലിയ നഷ്ടം", "ചീഞ്ഞുപോയി", "കണ്ണീർ"],
        "ta": ["வருத்தம்", "பயிர் நாசம்", "பெரிய நஷ்டம்", "அழுகிவிட்டது", "கண்ணீர்"],
        "te": ["బాధ", "పంట నష్టం", "తీవ్ర నష్టం", "కుళ్ళిపోయింది", "కన్నీళ్లు"],
        "mr": ["दुःख", "रडतोय", "पिक वाया गेले", "मोठे नुकसान", "कुजले", "हताश"],
        "roman": ["nuksan", "kharaab", "nashta", "nashto", "dukhi", "sankadam", "kashtam"]
    },
    EmotionCategory.WORRIED: {
        "en": ["worried", "anxious", "scared", "fear", "pest attack", "yellow leaves", "drying", "no rain", "drought", "infestation", "disease spreading", "what will happen", "save my crop"],
        "hi": ["चिंता", "डर", "कीड़ा लग गया", "पत्ते पीले", "सूख रहा", "बारिश नहीं", "सूखा", "बीमारी फैल रही", "क्या होगा", "बचा लो", "परेशान"],
        "kn": ["ಚಿಂತೆ", "ಭಯ", "ಕೀಟ ಬಾಧೆ", "ಎಲೆ ಹಳದಿ", "ಒಣಗುತ್ತಿದೆ", "ಮಳೆಯಿಲ್ಲ", "ಬರಗಾಲ", "ರೋಗ ಹರಡುತ್ತಿದೆ", "ಕಾಪಾಡಿ"],
        "ml": ["ആശങ്ക", "ഭയം", "കീടബാധ", "ഇല മഞ്ഞളിക്കുന്നു", "ഉണങ്ങിപ്പോകുന്നു", "മഴയില്ല", "വരൾച്ച", "രോഗം പടരുന്നു"],
        "ta": ["பயம்", "கவலை", "பூச்சி தாக்குதல்", "இலை மஞ்சள்", "காய்ந்து போகிறது", "மழையில்லை", "வறட்சி", "காப்பாற்றுங்கள்"],
        "te": ["ఆందోళన", "భయం", "పురుగు పట్టింది", "ఆకులు పసుపు", "ఎండిపోతోంది", "వర్షం లేదు", "కరువు", "కాపాడండి"],
        "mr": ["काळजी", "भीती", "किडींचा प्रादुर्भाव", "पाने पिवळी", "वाळत चालले", "पाऊस नाही", "दुष्काळ", "वाचवा"],
        "roman": ["chinta", "pareshan", "darr", "kida", "keeda", "sukha", "sukhe", "rog", "aashanka", "bayamu", "chintha"]
    },
    EmotionCategory.FRUSTRATED: {
        "en": ["frustrated", "fed up", "cheated", "low rate", "traders looting", "loot", "subsidy pending", "waiting for months", "no reply", "waste of time", "broker cut", "useless"],
        "hi": ["तंग आ गया", "धोखा", "कम दाम", "लूट रहे", "सब्सिडी अटकी", "महीनों से इंतजार", "कोई जवाब नहीं", "बेकार", "दलाल"],
        "kn": ["ಬೇಸತ್ತಿದ್ದೇನೆ", "ವಂಚನೆ", "ಕಡಿಮೆ ದರ", "ದೋಚುತ್ತಿದ್ದಾರೆ", "ಸಬ್ಸಿಡಿ ಬಂದಿಲ್ಲ", "ಉತ್ತರವಿಲ್ಲ", "ವ್ಯರ್ಥ", "ದಲ್ಲಾಳಿ"],
        "ml": ["മടുത്തു", "ചതി", "കുറഞ്ഞ വില", "കൊള്ളയടിക്കുന്നു", "സബ്‌സിഡി കിട്ടിയില്ല", "പ്രയോജനമില്ല", "ഇടനിലക്കാർ"],
        "ta": ["வெறுத்துவிட்டது", "ஏமாற்று", "குறைந்த விலை", "சுரண்டுகிறார்கள்", "மானியம் வரவில்லை", "வீண்", "தரகர்"],
        "te": ["విసిగిపోయా", "మోసం", "తక్కువ ధర", "దోచుకుంటున్నారు", "సబ్సిడీ రాలేదు", "వ్యర్థం", "దళారులు"],
        "mr": ["कंटाळलो", "फसवणूक", "कमी भाव", "लूटतायत", "अनुदान मिळाले नाही", "निरुपयोगी", "दलाल"],
        "roman": ["loot", "dhokha", "lut rahe", "tang", "bekar", "kam daam", "rate illa", "dallali", "broker", "fed up"]
    },
    EmotionCategory.ANGRY: {
        "en": ["angry", "furious", "cheat", "scam", "fraud", "corrupt", "disgusting", "lies", "stop fooling", "shut up"],
        "hi": ["गुस्सा", "क्रोध", "चोर", "घोटाला", "फर्जी", "बकवास", "झूठ", "मूर्ख मत बनाओ"],
        "kn": ["ಕೋಪ", "ಸಿಟ್ಟು", "ಮೋಸಗಾರ", "ಸುಳ್ಳು", "ಹಗರಣ", "ಮೂರ್ಖ"],
        "ml": ["ദേഷ്യം", "കള്ളന്മാർ", "തട്ടിപ്പ്", "നുണ", "വൃത്തികേട്"],
        "ta": ["கோபம்", "திருடன்", "ஊழல்", "பொய்", "ஏமாற்றுக்காரன்"],
        "te": ["కోపం", "దొంగ", "మోసగాడు", "అబద్ధం", "స్కామ్"],
        "mr": ["राग", "संताप", "चोर", "घोटाळा", "खोटारडा"],
        "roman": ["gussa", "krodh", "chor", "scam", "fraud", "bakwas", "jhooth", "kopam"]
    },
    EmotionCategory.CONFUSED: {
        "en": ["confused", "don't understand", "not sure", "what to do", "clarify", "different advice", "perplexed", "doubt", "puzzled"],
        "hi": ["समझ नहीं आ रहा", "भ्रम", "क्या करूं", "स्पष्ट करो", "संदेह", "अलग अलग बता रहे हैं"],
        "kn": ["ಗೊಂದಲ", "ತಿಳಿಯುತ್ತಿಲ್ಲ", "ಏನು ಮಾಡಬೇಕು", "ಅನುಮಾನ", "ಸ್ಪಷ್ಟವಾಗಿಲ್ಲ"],
        "ml": ["ആശയക്കുഴപ്പം", "മനസ്സിലാകുന്നില്ല", "എന്തുചെയ്യണം", "സംശയം"],
        "ta": ["குழப்பம்", "புரியவில்லை", "என்ன செய்வது", "சந்தேகம்"],
        "te": ["గందరగోళం", "అర్థం కావడం లేదు", "ఏం చేయాలి", "సందేహం"],
        "mr": ["गोंधळ", "समजत नाही", "काय करावे", "शंका"],
        "roman": ["samajh nahi", "kya karu", "doubt", "gondhala", "kuzhappam", "confused", "not sure"]
    },
    EmotionCategory.HAPPY: {
        "en": ["happy", "good harvest", "great yield", "profit", "bumper crop", "thank you so much", "solved", "recovered", "wonderful", "satisfied", "pleased"],
        "hi": ["खुश", "अच्छी फसल", "बंपर पैदावार", "मुनाफा", "बहुत बहुत धन्यवाद", "ठीक हो गया", "शानदार", "संतुष्ट"],
        "kn": ["ಸಂತೋಷ", "ಉತ್ತಮ ಬೆಳೆ", "ಹೆಚ್ಚು ಇಳುವರಿ", "ಲಾಭ", "ತುಂಬಾ ಧನ್ಯವಾದ", "ಗುಣವಾಯಿತು", "ಖುಷಿ"],
        "ml": ["സന്തോഷം", "നല്ല വിളവ്", "ലാഭം", "വളരെ നന്ദി", "മാറിപ്പോയി", "മികച്ച വിളവെടുപ്പ്"],
        "ta": ["மகிழ்ச்சி", "நல்ல விளைச்சல்", "லாபம்", "மிக்க நன்றி", "குணமாகிவிட்டது", "அருமை"],
        "te": ["సంతోషం", "మంచి దిగుబడి", "లాభం", "చాలా ధన్యవాదాలు", "నయమైంది", "బాగుంది"],
        "mr": ["आनंद", "चांगले पीक", "भरघोस उत्पादन", "नफा", "खूप धन्यवाद", "बरे झाले"],
        "roman": ["khush", "khushi", "accha hua", "munafa", "dhanyavaad", "dhanyawad", "shukriya", "santhosha", "laabha", "profit"]
    },
    EmotionCategory.EXCITED: {
        "en": ["excited", "fantastic", "record price", "jackpot", "amazing", "huge profit", "unbelievable"],
        "hi": ["उत्साहित", "कमाल हो गया", "रिकॉर्ड भाव", "जबरदस्त", "मजा आ गया", "बल्ले बल्ले"],
        "kn": ["ಉತ್ಸಾಹ", "ಅದ್ಭುತ", "ದಾಖಲೆ ಬೆಲೆ", "ಭರ್ಜರಿ ಲಾಭ"],
        "ml": ["ആവേശം", "അത്ഭുതം", "റെക്കോർഡ് വില", "വൻ ലാഭം"],
        "ta": ["உற்சாகம்", "அற்புதம்", "சாதனை விலை", "அபார லாபம்"],
        "te": ["ఉత్సాహం", "అద్భుతం", "రికార్డు ధర", "భారీ లాభం"],
        "mr": ["उत्साही", "अप्रतिम", "विक्रमी भाव", "धमाका"],
        "roman": ["zabardast", "kamaal", "record", "balle balle", "bhaari laabh", "adbhut"]
    }
}


class TextEmotionAnalyzer:
    """Analyzes text for emotional markers and intensity."""

    def __init__(self):
        # Precompile regex matches for fast matching
        self._compiled_patterns: Dict[EmotionCategory, list] = {}
        for category, lang_dict in LEXICON.items():
            patterns = []
            for lang, phrases in lang_dict.items():
                for p in phrases:
                    escaped = re.escape(p)
                    # For latin characters use word boundaries, for unicode scripts match substring
                    if re.match(r'^[a-zA-Z\s]+$', p):
                        patterns.append(re.compile(rf"\b{escaped}\b", re.IGNORECASE))
                    else:
                        patterns.append(re.compile(rf"{escaped}", re.IGNORECASE))
            self._compiled_patterns[category] = patterns

    def analyze(self, text: str, language: str = "english") -> Tuple[EmotionCategory, float, Dict[str, any]]:
        """
        Analyzes the given text and returns (detected_category, confidence, features).
        Defaults to NEUTRAL with 1.0 confidence if no strong emotional cues exist.
        """
        if not text or not text.strip():
            return EmotionCategory.NEUTRAL, 1.0, {"reason": "empty_text"}

        text_lower = text.lower().strip()
        scores: Dict[EmotionCategory, float] = {cat: 0.0 for cat in EmotionCategory}

        # Weight categories: Distressed gets higher sensitivity for farmer safety
        category_multipliers = {
            EmotionCategory.DISTRESSED: 1.5,
            EmotionCategory.WORRIED: 1.2,
            EmotionCategory.FRUSTRATED: 1.1,
            EmotionCategory.ANGRY: 1.2,
            EmotionCategory.SAD: 1.1,
            EmotionCategory.EXCITED: 1.0,
            EmotionCategory.HAPPY: 1.0,
            EmotionCategory.CONFUSED: 1.0,
            EmotionCategory.NEUTRAL: 0.2,
        }

        matched_phrases = []

        for category, patterns in self._compiled_patterns.items():
            for regex in patterns:
                matches = regex.findall(text_lower)
                if matches:
                    count = len(matches)
                    scores[category] += count * category_multipliers.get(category, 1.0)
                    matched_phrases.append(f"{category.value}:{regex.pattern}")

        # Check for exclamation marks (excitement or anger) or question marks (confusion)
        exclamation_count = text.count("!")
        question_count = text.count("?")

        if exclamation_count >= 2:
            scores[EmotionCategory.ANGRY] += 0.3
            scores[EmotionCategory.EXCITED] += 0.3
        if question_count >= 2:
            scores[EmotionCategory.CONFUSED] += 0.4

        # Determine dominant category
        best_category = EmotionCategory.NEUTRAL
        best_score = 0.0

        for category, score in scores.items():
            if category == EmotionCategory.NEUTRAL:
                continue
            if score > best_score:
                best_score = score
                best_category = category

        # Compute normalized confidence
        if best_score == 0.0:
            return EmotionCategory.NEUTRAL, 0.90, {
                "matched_phrases": [],
                "scores": {k.value: round(v, 2) for k, v in scores.items() if v > 0}
            }

        # Normalize score to confidence in [0.5, 0.98]
        confidence = min(0.98, 0.50 + (best_score * 0.18))

        return best_category, confidence, {
            "matched_phrases": matched_phrases[:5],
            "raw_score": round(best_score, 2),
            "scores": {k.value: round(v, 2) for k, v in scores.items() if v > 0}
        }
