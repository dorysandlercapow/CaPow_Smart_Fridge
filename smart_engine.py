"""
Smart Taxonomy, Brand Grouping, Fuzzy Matching, Promo Optimizer & Export Engine
for CaPow Smart Fridge v3.0 + Shufersal HaEnergia 77 (Branch 90).
"""

from __future__ import annotations

import datetime
import io
import re
from typing import Any

from shufersal_images_seed import SEED_PRODUCTS

# Domain synonym & brand expansion map tailored to Israeli supermarket XML naming
SYNONYM_EXPANSIONS: dict[str, list[str]] = {
    "חלב רגיל 3%": ["חלב תנובה 3%", "חלב טרי 3%", "חלב 3% קרטון", "חלב טרי הומוגני 3%"],
    "חלב דל שומן 1%": ["חלב תנובה 1%", "חלב טרי 1%", "חלב 1% קרטון", "חלב מפוסטר 1%"],
    "חלב שיבולת שועל": ["משקה שיבולת שועל", "אלפרו שיבולת שועל", "אלטרנטיב שיבולת שועל", "בריסטה שיבולת שועל"],
    "חלב שיבולת שועל אלפרו": ["משקה בריסטה שיבולת שועל אלפרו", "אלפרו שיבולת שועל", "משקה שיבולת שועל אלפרו"],
    "חלב סויה תנובה": ["משקה סויה תנובה", "משקה סויה אלטרנטיב", "אלטרנטיב סויה"],
    "קוטג' 5%": ["קוטג 5% שומן", "קוטג תנובה 5%"],
    "גבינה לבנה 5%": ["גבינה לבנה 5% תנובה", "גבינה לבנה 5% שומן", "סקי 5%"],
    "גבינה צהובה עמק": ["גבינת עמק 28%", "עמק פרוס", "גבינה צהובה עמק 28%"],
    "קולה זירו": ["קוקה קולה זירו", "קוקה-קולה זירו", "מארז קולה זירו", "coca cola zero"],
    "פחית קוקה קולה": ["פחית קוקה קולה", "קוקה קולה פחית 330"],
    "ספרייט זירו": ["ספרייט זירו", "ספרייט ללא סוכר", "sprite zero"],
    "מים מינרלים (שישייה)": ["מי עדן", "נביעות", "עין גדי", "מים מינרליים", "מים מינרלים 1.5"],
    "מים מינרלים": ["מי עדן", "נביעות", "מים מינרליים"],
    "סודה קרה": ["מי סודה שוופס", "מי סודה", "קינלי סודה", "שוופס סודה"],
    "יוגורט פרו": ["יוגורט פרו חלבון לבן", "דנונה פרו", "יוגורט פרו", "יוגורט חלבון פרו"],
    "יוגורט מולר": ["מולר יוגורט ביו", "יוגורט בסגנון יווני מולר", "יוגורט מולר"],
    "נס קפה טסטרס צ'ויס": ["קפה נמס טסטרס צויס", "טסטרס צויס", "קפה נמס טסטרס"],
    "קפה שחור עלית": ["קפה טורקי עלית", "קפה שחור עלית"],
    "קפסולות קפה": ["קפסולות קפה", "קפסולות נספרסו", "קפסולות עלית", "קפסולות שופרסל", "קפסולות גקובס"],
    "פסטרמה חזה הודו": ["פסטרמה הודו", "פסטרמה של פעם", "פסטרמה בדבש"],
    "ממרח פלפלים": ["ממרח פלפלים", "אריסה", "ממרח פלפל קלוי", "מטבוחה אמיתית"],
    "ממרח עלהלחם פלפלים": ["ממרח פלפלים", "אריסה", "מטבוחה"],
    "מלפפונים במלח": ["מלפפונים במלח", "מלפפון חמוץ במלח"],
    "במבה אסם": ["חטיף במבה", "חטיף בוטנים במבה", "במבה אסם"],
    "שוקולד פרה": ["שוקולד פרה חלב", "שוקולד חלב פרה", "שוקולד פרה עלית"],
    "תפוחים": ["תפוח עץ סמיט", "תפוח עץ פינקריספי", "תפוח עץ", "מארז תפוחים"],
    "נייר סופג": ["נייר סופג", "מגבות נייר"],
    "נייר טואלט": ["נייר טואלט דו שכבתי", "נייר טואלט גליל כפול", "נייר טואלט פיור קלין"],
}

# Conflicting words so e.g. "חלב 3%" never matches "שוקולד חלב", "סודה" never matches "סודה לשתייה", etc.
CONFLICT_GUARDS: dict[str, set[str]] = {
    "חלב": {"שוקולד", "עוגיות", "ופל", "וופל", "סבון", "קרם", "גלידה", "חטיף", "סוכריות", "ביסקוויט"},
    "לחם": {"שוקולד", "ממרח", "פירורי", "סכין", "תערובת"},
    "מים": {"מגבונים", "סבון", "מרכך", "קוקוס", "ורדים", "טוניק", "מלוחים"},
    "סודה": {"לשתייה", "לשתיה", "אבקת", "כביסה", "ניקוי"},
    "קפה": {"עוגת", "גלידה", "שוקולד", "וופל", "ופל", "משקה", "יוגורט"},
    "יוגורט": {"תחליב", "רחצה", "סבון", "שמפו", "בייגלה", "מגבונים"},
    "תפוחים": {"פריגת", "מיץ", "נקטר", "סירופ", "תרכיז", "נביעות", "תה", "יוגורט", "נוזל", "כלים", "סבון", "שמפו", "עוגת", "עוגיות", "חומץ", "סיידר", "חטיף"},
    "תפוח": {"פריגת", "מיץ", "נקטר", "סירופ", "תרכיז", "נביעות", "תה", "יוגורט", "נוזל", "כלים", "סבון", "שמפו", "עוגת", "עוגיות", "חומץ", "סיידר", "חטיף"},
    "בננות": {"יוגורט", "מעדן", "חטיף", "פריגת", "מיץ", "משקה", "שייק", "עוגת"},
    "עגבניות": {"רסק", "רוטב", "קטשופ", "מרוסקות", "מקולפות", "לחם", "מרק", "שעועית"},
    "מלפפונים": {"יוגורט", "סבון", "שמפו", "מגבונים"},
}

STOPWORDS = {"של", "עם", "ללא", "רגיל", "טרי", "טריות", "קרה", "יח", "יחידות"}

# Clean consumer brand rules (ordered most-specific sub-brands first so e.g. Danone/Muller/Yoplait
# appear as distinct selectable brands rather than getting lumped under corporate holding names)
BRAND_PATTERNS: list[tuple[str, list[str]]] = [
    ("דנונה", ["דנונה", "danone", "אקטיביה", "אקטימל"]),
    ("מולר", ["מולר", "muller"]),
    ("יופלה", ["יופלה", "yoplait"]),
    ("אלפרו", ["אלפרו", "alpro"]),
    ("אלטרנטיב", ["אלטרנטיב", "alternative"]),
    ("יטבתה", ["יטבתה"]),
    ("מחלבות גד", ["מחלבות גד", "גבינות גד", "גד "]),
    ("עמק", ["גבינת עמק", "עמק "]),
    ("סקי", ["סקי "]),
    ("תנובה", ["תנובה", "tnuva", "פיראוס", "קולאז", "גבע"]),
    ("טרה", ["טרה", "נעם", "נועם", "מוו"]),
    ("שטראוס", ["שטראוס", "מילקי", "דני ", "גמדים", "סימפוניה", "סקי"]),
    ("רמת הגולן", ["רמת הגולן", "מהגולן"]),
    ("קוקה קולה", ["קוקה קולה", "קוקה-קולה", "coca cola", "קולה זירו"]),
    ("ספרייט / פאנטה", ["ספרייט", "sprite", "פאנטה", "fanta"]),
    ("פפסי / 7UP", ["פפסי", "pepsi", "סבן אפ", "7up"]),
    ("פיוז טי / נסטי", ["פיוז טי", "fuze", "נסטי", "nestea"]),
    ("פריגת", ["פריגת"]),
    ("שוופס", ["שוופס", "schweppes"]),
    ("נביעות", ["נביעות"]),
    ("מי עדן", ["מי עדן"]),
    ("עין גדי", ["עין גדי"]),
    ("קינלי / סודה", ["קינלי", "סודהסטרים", "סן פלגרינו"]),
    ("נסקפה / טסטרס", ["נסקפה", "טסטרס", "טסטר", "nescafe", "nespresso", "נספרסו"]),
    ("עלית", ["עלית", "שוקולד פרה", "פסק זמן", "מקופלת", "כיף כף", "נמס עלית", "טורקי עלית"]),
    ("ג'קובס / לור", ["גקובס", "ג'קובס", "jacobs", "לור ", "lor ", "אילי", "illy", "לוואצה", "lavazza"]),
    ("ויסוצקי", ["ויסוצקי", "wissorzky"]),
    ("אנג'ל", ["אנגל", "אנג'ל"]),
    ("ברמן / לחם הארץ", ["ברמן", "לחם הארץ", "ודגנית", "דגנית עין בר", "דוידוביץ"]),
    ("אסם", ["אסם", "במבה", "ביסלי", "אפרופו", "דובונים", "פתית"]),
    ("תפוצ'יפס / דוריטוס", ["תפוציפס", "תפוצ'יפס", "דוריטוס", "ציטוס", "צ'יטוס"]),
    ("אוראו / לוטוס", ["אוראו", "oreo", "לוטוס", "lotus", "מילקה", "milka"]),
    ("בייגלה / כרמית", ["בייגל בייגל", "מאיר בייגל", "כרמית", "מנעמים"]),
    ("זוגלובק", ["זוגלובק"]),
    ("טירת צבי", ["טירת צבי"]),
    ("יחיעם / עוף טוב", ["יחיעם", "עוף טוב"]),
    ("אחלה", ["אחלה"]),
    ("צבר", ["צבר"]),
    ("בארכה / הר ברכה", ["בארכה", "הר ברכה", "קראוון", "אל ארז"]),
    ("הלמנס / היינץ", ["הלמנס", "היינץ", "תלמה", "קנור"]),
    ("שופרסל", ["שופרסל", "shufersal", "green"]),
    ("סנו / פיירי", ["סנו", "פיירי", "fairy", "פלמוליב", "לילי", "מולט", "ניקול"]),
]

# Visual Supermarket Category Shelf Taxonomy (14 rich categories)
SMART_FAMILIES: list[dict[str, Any]] = [
    {
        "id": "yogurt",
        "title": "יוגורטים ומעדנים",
        "subtitle": "דנונה PRO, מולר, יופלה, יווני ומעדנים",
        "emoji": "🥄",
        "accent": "#2563eb",
        "harvest_query": "יוגורט דנונה מולר יופלה",
        "include": [
            "יוגורט", "מעדן חלב", "מעדן שוקולד", "מעדן וניל", "מעדן סויה", "מעדן שיבולת",
            "מעדן חלבון", "מעדן פרו", "מעדן גו", "מילקי", "מעדן דני", "דני שוקולד", "דני וניל",
            "קרלו", "באדי", "אקטימל", "אקטיביה", "דנונה", "מולר", "יופלה", "גמדים", "יולו", "פודינג חלבון",
        ],
        "exclude": [
            "תחליב", "רחצה", "סבון", "שמפו", "מרכך", "ג'ונסון", "גונסון", "מגבונים",
            "בייגלה", "חטיף דגנים", "פריכיות", "קרקר", "שוקולד חלב", "יולו שוקולד", "גלידה", "שלגון",
            "רוטב", "מסטיק", "סוכריות", "תינוקות", "מעדן פרי", "קונפיטורה", "ריבה",
            "יד מרדכי", "סנדלפור", "לחתול", "לחתולים", "לכלב", "לכלבים", "טונה", "דגים", "אווז",
            "משקה חלבון", "משקה סויה", "משקה חלב", "קייק", "עוגה", "עוגת",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("pro", "💪 חלבון / PRO", ["פרו", "pro", "חלבון", "20 גרם", "21 גרם", "25 גרם", "גו ", "go "]),
            ("fruit", "🍓 עם פרי / קראנץ'", ["תות", "אפרסק", "פירות", "קראנצ", "קרנצ", "פצפוצ", "פרופ", "שכבות", "פאי", "בננה", "מנגו", "דובדבן"]),
            ("natural", "🥣 טבעי / יווני / ביו", ["ביו ", "טבעי", "יווני", "עיזים", "עזים", "כשה", "כבשים", "ללא תוספת"]),
            ("dessert", "🍮 מעדנים ושוקולד", ["מעדן", "מילקי", "דני ", "שוקולד", "וניל", "קרלו", "יולו", "באדי"]),
        ],
    },
    {
        "id": "milk",
        "title": "חלב ומשקאות חלב",
        "subtitle": "חלב 3%, 1%, להקצפה, דל לקטוז ושוקו",
        "emoji": "🥛",
        "accent": "#0284c7",
        "harvest_query": "חלב תנובה טרה יטבתה",
        "include": [
            "חלב 3%", "חלב 1%", "חלב 2%", "חלב טרי", "חלב מפוסטר", "חלב הומוגני", "חלב מועשר",
            "חלב להקצפה", "חלב עמיד", "חלב נטול", "חלב דל", "שוקו ", "משקה שוקו", "מילקשייק",
            "משקה חלב", "משקה חלבון", "מוקה", "רוויון", "קפיר",
        ],
        "exclude": [
            "שוקולד", "עוגיות", "ופל", "וופל", "סבון", "שמפו", "תחליב", "גלידה",
            "חטיף", "יוגורט", "מעדן", "גבינה", "קוטג", "חמאה", "שמנת", "אלפרו",
            "סויה", "שיבולת שועל", "שקדים", "אורז", "קוקוס", "מטרנה", "סימילאק",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("3pct", "🥛 חלב 3%", ["3%"]),
            ("lowfat", "💧 דל שומן / 1%-2%", ["1%", "2%", "דל שומן"]),
            ("lactose", "🌿 דל לקטוז / להקצפה", ["לקטוז", "להקצפה", "בריסטה", "מועשר"]),
            ("choco", "🍫 שוקו ומשקאות חלבון", ["שוקו", "מוקה", "חלבון", "בננה", "קפה"]),
        ],
    },
    {
        "id": "alt_milk",
        "title": "תחליפי חלב וצמחי",
        "subtitle": "שיבולת שועל, סויה, שקדים ובריסטה",
        "emoji": "🌱",
        "accent": "#16a34a",
        "harvest_query": "משקה שיבולת שועל סויה אלפרו תנובה",
        "include": [
            "משקה שיבולת שועל", "משקה סויה", "משקה שקדים",
            "משקה אורז", "משקה קוקוס", "בריסטה שיבולת", "בריסטה סויה", "בריסטה שקדים",
            "חלב שיבולת", "סויה תנובה", "סויה אלפרו",
        ],
        "exclude": [
            "עוגיות", "חטיף", "לחם", "קרקר", "דייסה", "קוואקר", "סבון", "שמפו", "קרם", "רוטב סויה", "יוגורט", "מעדן",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("oat", "🌾 שיבולת שועל", ["שיבולת שועל", "oat"]),
            ("soy", "🌱 סויה", ["סויה", "soy"]),
            ("almond", "🌰 שקדים / קוקוס / אחר", ["שקדים", "שקד", "קוקוס", "אורז", "אגוז"]),
            ("barista", "☕ בריסטה להקצפה", ["בריסטה", "barista", "להקצפה"]),
        ],
    },
    {
        "id": "cheese",
        "title": "גבינות, קוטג' וחמאה",
        "subtitle": "קוטג', גבינה לבנה, עמק, בולגרית ולאבנה",
        "emoji": "🧀",
        "accent": "#d97706",
        "harvest_query": "קוטג גבינה לבנה עמק בולגרית",
        "include": [
            "קוטג", "גבינה", "גבינת", "עמק ", "גבינת נעם", "בולגרית", "צפתית",
            "פטה ", "חלומי", "לאבנה", "לבנה 5%", "לבנה 9%", "לבנה עיזים", "לבנה פיראוס", "לבנה גד",
            "שמנת חמוצה", "שמנת מתוקה", "שמנת לבישול", "שמנת להקצפה", "חמאה",
            "סקי ", "סימפוניה", "נפוליאון", "קשקבל", "מוצרלה", "פרמזן", "גאודה",
        ],
        "exclude": [
            "עוגת", "עוגה", "עוגיות", "פס נפוליאון", "בורקס", "פיצה", "חטיף", "ביסלי", "קרקר", "בייגלה",
            "רוטב", "פסטה", "רביולי", "ניוקי", "שוקולד", "חמאת בוטנים", "שעועית",
            "תרסיס", "שמן ", "קנולה", "לגו ", "גינת קוטג",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("soft", "🥣 קוטג' וגבינה לבנה", ["קוטג", "גבינה לבנה", "סקי", "סימפוניה", "גבינת שמנת", "נפוליאון"]),
            ("yellow", "🧀 צהובה וקשות", ["צהובה", "עמק", "נעם", "נועם", "גאודה", "קשקבל", "מוצרלה", "פרמזן", "טל העמק"]),
            ("salty", "🥗 בולגרית, צפתית ולאבנה", ["בולגרית", "צפתית", "פטה", "פיראוס", "לאבנה", "חלומי", "חמד"]),
            ("butter", "🧈 שמנת וחמאה", ["חמאה", "שמנת"]),
        ],
    },
    {
        "id": "soft_drinks",
        "title": "משקאות קלים וזירו",
        "subtitle": "קולה זירו, פחיות, ספרייט, פיוז טי ומיצים",
        "emoji": "🥤",
        "accent": "#e11d48",
        "harvest_query": "קוקה קולה זירו ספרייט פיוז טי",
        "include": [
            "קוקה קולה", "קוקה-קולה", "קולה זירו", "פחית קולה", "פפסי", "ספרייט",
            "פאנטה", "פיוז טי", "fuze", "נסטי", "פריגת", "שוופס", "סבן אפ", "7up",
            "משקה אנרגיה", "אקסל", "xl משקה", "משקה xl", "מונסטר", "פחית בלו", "ג'אמפ", "תפוזינה", "אשכוליות",
        ],
        "exclude": [
            "מים מינרל", "סודה", "סוכריות", "גומי", "גלידה", "שלגון", "תרכיז", "סירופ", "מרוכז", "קפוא",
            "ביצים", "ביצי", "חיתולים",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("zero", "🖤 זירו / ללא סוכר", ["זירו", "zero", "ללא סוכר", "דיאט", "מקס", "דל קלוריות"]),
            ("cans", "🥫 פחיות ובקבוקים אישיים", ["פחית", "330", "500", "אישי"]),
            ("packs", "📦 שישיות ומארזים", ["מארז", "שישי", "6*", "4*", "1.5"]),
            ("tea_juice", "🍑 תה קר ומיצים", ["פיוז", "נסטי", "פריגת", "תפוזים", "לימונדה", "אפרסק"]),
        ],
    },
    {
        "id": "water_soda",
        "title": "מים מינרליים וסודה",
        "subtitle": "נביעות, מי עדן, שישיות וסודה קרה",
        "emoji": "💧",
        "accent": "#0ea5e9",
        "harvest_query": "מים מינרליים נביעות מי עדן סודה",
        "include": [
            "מים מינרל", "מים מינרליים", "נביעות", "מי עדן", "עין גדי", "מים עין גדי",
            "סן פלגרינו", "מים סן פלגרינו", "אקווה נובה", "מים אקווה", "סאן בנדטו",
            "מי סודה", "קינלי סודה", "סודה קינלי", "שוופס סודה", "סודה שוופס",
            "סודה בבקבוק", "סודה פחית", "סודה 1.5", "סודה רביע", "סודה שישי",
        ],
        "exclude": [
            "סבון", "מגבונים", "מי פנים", "מי ורדים", "חלב קוקוס", "מי קוקוס",
            "אבקת סודה", "סודה לשתיה", "סודה לשתייה",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("water", "💧 מים מינרליים", ["מים מינרל", "נביעות", "מי עדן", "עין גדי", "אקווה", "בנדטו"]),
            ("soda", "🫧 סודה מוגזת", ["סודה", "פלגרינו", "מוגזים", "מבעבעים"]),
            ("packs", "📦 שישיות ומארזים", ["שישי", "רביע", "מארז", "6*", "4*"]),
        ],
    },
    {
        "id": "coffee_tea",
        "title": "קפה, קפסולות ותה",
        "subtitle": "טסטרס צ'ויס, שחור עלית, קפסולות וויסוצקי",
        "emoji": "☕",
        "accent": "#78350f",
        "harvest_query": "קפה נמס טסטרס קפסולות תה ויסוצקי",
        "include": [
            "קפה נמס", "טסטרס", "טסטר צויס", "ג'קובס", "גקובס", "קפה שחור", "קפה טורקי",
            "קפסולות", "פולי קפה", "אספרסו", "נסקפה", "תה ירוק", "תה שחור", "ויסוצקי",
            "חליטת", "קמומיל", "סוכר לבן", "סוכר חום", "סוכרזית", "סוכרה",
        ],
        "exclude": [
            "עוגת", "עוגיות", "גלידה", "שוקולד", "יוגורט", "מעדן", "משקה חלבון", "משקה סויה",
            "חלב להקצפה", "מכונת קפה", "מקציף", "קומקום", "כוסות", "טבליות למדיח",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("instant", "☕ קפה נמס ומגורען", ["נמס", "טסטרס", "ג'קובס", "גקובס", "מגורען", "גולד"]),
            ("turkish", "🫘 קפה שחור ופולים", ["שחור", "טורקי", "פולי"]),
            ("capsules", "💊 קפסולות למכונה", ["קפסולות", "אספרסו", "לונגו", "ריסטרטו"]),
            ("tea", "🍵 תה, חליטות וסוכר", ["תה", "ויסוצקי", "חליט", "סוכר"]),
        ],
    },
    {
        "id": "bakery",
        "title": "לחמים, פיתות וקרקרים",
        "subtitle": "לחם מלא, אחיד פרוס, פיתות ופריכיות",
        "emoji": "🍞",
        "accent": "#b45309",
        "harvest_query": "לחם פרוס פיתות לחמניות פריכיות",
        "include": [
            "לחם ", "פיתות", "פיתה", "לחמני", "חלה ", "בגט", "טורטיה", "טורטיות",
            "פריכיות", "קרקר", "פתית", "צנימים",
        ],
        "exclude": [
            "פירורי לחם", "סכין", "ממרח", "עלהלחם", "שוקולד", "גבינה", "חמאה",
            "תערובת", "להכנת", "קמח ",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("sliced", "🍞 לחם פרוס ומלא", ["לחם"]),
            ("pita", "🫓 פיתות, לחמניות וטורטיות", ["פיתות", "פיתה", "לחמני", "טורטי", "חלה"]),
            ("crackers", "🍘 פריכיות וקרקרים", ["פריכיות", "קרקר", "פתית", "צנימ"]),
        ],
    },
    {
        "id": "deli",
        "title": "פסטרמה, נקניקים וביצים",
        "subtitle": "פסטרמה הודו, סלמי, קבנוס וביצים טריות",
        "emoji": "🥩",
        "accent": "#be123c",
        "harvest_query": "פסטרמה סלמי קבנוס ביצים",
        "include": [
            "פסטרמה", "סלמי", "קבנוס", "קורנביף", "כתף בקר", "חזה הודו", "חזה עוף פרוס",
            "ביצים", "ביצי חופש", "ביצים טריות",
        ],
        "exclude": [
            "ביצת שוקולד", "קינדר", "סלט ביצים", "אטריות ביצים", "מיונז", "טבעול", "חטיף",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("pastrami", "🥓 פסטרמה ופרוסות", ["פסטרמה", "חזה הודו", "קורנביף", "כתף"]),
            ("salami", "🌭 סלמי וקבנוס", ["סלמי", "קבנוס"]),
            ("eggs", "🥚 ביצים", ["ביצים", "ביצי"]),
        ],
    },
    {
        "id": "salads_spreads",
        "title": "חומוס, טחינה וממרחים",
        "subtitle": "אחלה, צבר, טחינה גולמית, מיונז וחמוצים",
        "emoji": "🥗",
        "accent": "#15803d",
        "harvest_query": "חומוס טחינה חציל מיונז חמוצים",
        "include": [
            "חומוס", "טחינה", "סלט חציל", "חציל במיונז", "חציל קלוי", "מטבוחה",
            "סלט כרוב", "מיונז", "קטשופ", "חרדל", "אריסה", "פסטו", "ממרח פלפל",
            "זיתים", "מלפפונים במלח", "מלפפון במלח", "מלפפונים בחומץ", "טונה",
        ],
        "exclude": [
            "חטיף חומוס", "קרקר", "פריכיות", "פסטרמה", "חטיף", "ביסלי", "חלווה", "חלבה",
            "גבינה", "סימפוניה", "קוטג", "לחם ",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("hummus", "🥣 חומוס וטחינה", ["חומוס", "טחינה"]),
            ("salads", "🍆 סלטים מצוננים", ["חציל", "מטבוחה", "כרוב", "סלט"]),
            ("sauces", "🫙 מיונז, רטבים וממרחים", ["מיונז", "קטשופ", "חרדל", "אריסה", "פסטו", "ממרח"]),
            ("pickles_tuna", "🥒 חמוצים, זיתים וטונה", ["זיתים", "במלח", "בחומץ", "טונה"]),
        ],
    },
    {
        "id": "produce",
        "title": "ירקות ופירות טריים",
        "subtitle": "מלפפונים, עגבניות, בננות, תפוחים ולימון",
        "emoji": "🥬",
        "accent": "#10b981",
        "harvest_query": "מלפפון עגבניה בננה תפוח פלפל",
        "include": [
            "מלפפון", "עגבני", "בננה", "בננות", "תפוח עץ", "תפוח פינק", "תפוח גרני",
            "תפוח גאלה", "תפוח חרמון", "תפוח זהוב", "תפוחים", "לימון", "גזר ", "גזר ארוז",
            "פלפל אדום", "פלפל צהוב", "פלפל כתום", "אבוקדו", "חסה", "בצל ", "ענבים", "קלמנטינה",
        ],
        "exclude": [
            "במלח", "בחומץ", "חמוץ", "רסק", "רוטב", "קטשופ", "מרוסקות", "מקולפות",
            "יוגורט", "מעדן", "פרו ", "מיץ", "נקטר", "פריגת", "תה ", "שמפו", "סבון",
            "מגבונים", "חטיף", "לחם", "סלט", "קפוא", "יבש", "חומץ",
            "ביסלי", "במבה", "תפוצ", "דוריטוס", "סודה", "נביעות", "מי עדן", "שוופס",
            "משקה", "טעם ", "בטעם", "נוזל", "כלים", "ניחוח", "עוגיות", "שוקולד", "תרכיז", "סירופ",
            "גבינה", "גבינת", "שמנת", "סימפוניה", "קוטג", "חומוס", "טחינה", "ממרח", "פסטה", "פיצה", "בורקס",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("veg", "🥒 ירקות לסלט", ["מלפפון", "עגבני", "פלפל", "גזר", "לימון", "חסה", "אבוקדו", "בצל"]),
            ("fruit", "🍌 פירות טריים", ["בננ", "תפוח", "ענבים", "קלמנטינה"]),
        ],
    },
    {
        "id": "salty_snacks",
        "title": "חטיפים מלוחים ופיצוחים",
        "subtitle": "במבה, ביסלי, תפוצ'יפס, בייגלה ושקדים",
        "emoji": "🥨",
        "accent": "#ea580c",
        "harvest_query": "במבה ביסלי תפוציפס דוריטוס בייגלה",
        "include": [
            "במבה", "ביסלי", "תפוצ'יפס", "תפוציפס", "דוריטוס", "צ'יטוס", "ציטוס",
            "אפרופו", "דובונים", "בייגלה", "פופקורן", "שקדים טבעי", "שקדים קלוי",
            "אגוזי מלך", "קשיו", "פיסטוק", "תערובת אגוזים",
        ],
        "exclude": [
            "תפוציפס קפוא", "צ'יפס קפוא", "משקה שקדים", "חלב שקדים", "ממרח שקדים",
            "תחליב", "סבון", "שמפו", "יוגורט", "מעדן", "גלידה", "פיינט", "שלגון",
            "חטיף חלבון", "חטיף שוקולד", "שוקולד", "חלבה", "חלווה", "עוגיות", "ביסקוויט", "אוראו", "לוטוס",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("classic", "🥜 במבה, ביסלי וחטיפים", ["במבה", "ביסלי", "אפרופו", "דובונים", "ציטוס", "צ'יטוס"]),
            ("chips", "🥔 צ'יפס ודוריטוס", ["תפוצ", "דוריטוס", "פופקורן"]),
            ("pretzels", "🥨 בייגלה", ["בייגלה"]),
            ("nuts", "🌰 שקדים ואגוזים", ["שקדים", "אגוז", "קשיו", "פיסטוק"]),
        ],
    },
    {
        "id": "sweets_bars",
        "title": "שוקולד, עוגיות וחטיפי אנרגיה",
        "subtitle": "שוקולד פרה, עוגיות, וופלים וחטיפי חלבון",
        "emoji": "🍫",
        "accent": "#7c3aed",
        "harvest_query": "שוקולד פרה עוגיות חטיף חלבון",
        "include": [
            "שוקולד", "עוגיות", "עוגת ", "עוגה ", "קייק", "ופלים", "וופל", "ביסקוויט", "פתיבר",
            "לוטוס", "אוראו", "חטיף חלבון", "חטיף אנרגיה", "פסק זמן", "מקופלת", "כיף כף", "טעמי",
        ],
        "exclude": [
            "יוגורט", "מעדן", "שוקו ", "חלב 3%", "חלב 1%", "חלב טרי", "גלידה", "פיינט", "שלגון",
            "ממרח", "דגני בוקר", "קורנפלקס", "משקה", "צ'יפס חלבון", "ציפס חלבון",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("choco", "🍫 שוקולד וחטיפי שוקולד", ["שוקולד", "פסק זמן", "מקופלת", "כיף כף", "טעמי"]),
            ("cookies", "🍪 עוגיות, וופלים ועוגות", ["עוגיות", "עוגת", "עוגה", "קייק", "ופל", "וופל", "ביסקוויט", "פתיבר", "לוטוס", "אוראו"]),
            ("bars", "💪 חטיפי חלבון ואנרגיה", ["חטיף חלבון", "חטיף אנרגיה", "protein"]),
        ],
    },
    {
        "id": "cleaning",
        "title": "נייר, חד\"פ וניקיון",
        "subtitle": "נייר סופג, טואלט, סבון כלים וכוסות",
        "emoji": "🧻",
        "accent": "#0d9488",
        "harvest_query": "נייר סופג נייר טואלט סבון כלים",
        "include": [
            "נייר סופג", "מגבות נייר", "נייר טואלט", "מגבוני", "סבון כלים", "נוזל כלים", "לניקוי כלים",
            "פיירי", "טבליות למדיח", "אקונומיקה", "שקיות אשפה", "כוסות לשתיה", "כוסות חד", "צלחות חד",
        ],
        "exclude": [
            "תחליב רחצה", "שמפו", "דיאודורנט",
        ],
        "subtypes": [
            ("all", "הכל", []),
            ("paper", "🧻 נייר סופג וטואלט", ["נייר סופג", "מגבות נייר", "נייר טואלט", "מגבוני"]),
            ("dish", "🫧 סבון כלים וניקיון", ["סבון כלים", "נוזל כלים", "פיירי", "מדיח", "אקונומיקה", "אשפה"]),
            ("cups", "🥤 כוסות וחד\"פ", ["כוסות", "צלחות", "סכום", "כפיות"]),
        ],
    },
]

FAMILY_BY_ID: dict[str, dict[str, Any]] = {f["id"]: f for f in SMART_FAMILIES}

AISLE_RULES: list[tuple[str, list[str]]] = [
    ("🧊 מקרר חלב, יוגורטים ותחליפים", ["חלב", "קוטג", "גבינ", "יוגורט", "מעדן", "חמאה", "שמנת", "סויה", "שיבולת שועל", "אלפרו", "לאבנה", "מילקי", "דנונה", "מולר", "יופלה"]),
    ("🥩 מעדנייה, סלטים וביצים", ["פסטרמ", "סלמי", "קבנוס", "נקניק", "חומוס", "טחינה", "חציל", "כרוב", "סלט", "ממרח", "במלח", "זיתים", "ביצים"]),
    ("🥬 ירקות ופירות טריים", ["עגבני", "מלפפון", "בננ", "תפוח", "לימון", "גזר", "פלפל", "אבוקדו", "בצל", "חסה"]),
    ("🍞 מאפייה, לחמים וקרקרים", ["לחם", "פיתות", "פיתה", "לחמני", "חלה", "פריכיות", "קרקר", "טורטי"]),
    ("🥤 משקאות קלים, מים וסודה", ["קולה", "ספרייט", "מים", "סודה", "מיץ", "פיוז", "זירו", "פחית", "נביעות", "מי עדן", "שוופס", "פריגת"]),
    ("☕ קפה, קפסולות, תה ומזווה", ["קפה", "נסקפה", "טסטרס", "קפסולות", "תה", "ויסוצקי", "סוכר", "מיונז", "קטשופ", "טונה"]),
    ("🥨 חטיפים, שוקולד ומתוקים", ["במבה", "ביסלי", "תפוצ", "דוריטוס", "שוקולד", "עוגי", "חטיף", "ופל", "וופל", "בייגלה", "אגוז", "שקדים"]),
    ("🧻 נייר, כלים וניקיון", ["נייר", "מגבות", "מגבונ", "סבון", "פיירי", "אקונומיק", "כוסות", "צלחות", "אשפה"]),
]


NON_FOOD_EXCLUSIONS: tuple[str, ...] = (
    "ויסקי",
    "וויסקי",
    "דניאלס",
    "וודקה",
    "ליקר",
    "ערק",
    "טקילה",
    "גין ",
    "בירה ",
    "יין אדום",
    "יין לבן",
    "כביסה",
    "מרכך ",
    "אל סבון",
    "סנו ",
    "פיירי",
    "פלמוליב",
    "אקונומיקה",
    "נוזל כלים",
    "סבון כלים",
    "טואלט",
    "חיתולים",
    "לכלבים",
    "לחתולים",
    "לגו ",
    "צעצוע",
    "משחק",
    "בובה",
    "סוללות",
    "נורה",
)


def normalize_hebrew(text: str) -> str:
    if not text:
        return ""
    t = text.lower()
    for abbr, full in (
        ("גב.לבנה", "גבינה לבנה"),
        ("גב.צהובה", "גבינה צהובה"),
        ("גב.", "גבינה "),
        ("יוג.", "יוגורט "),
        ("מעד.", "מעדן "),
        ("מש.", "משקה "),
        ("ש.שועל", "שיבולת שועל"),
        ("שוק.", "שוקולד "),
    ):
        t = t.replace(abbr, full)
    t = t.replace("״", "").replace('"', "").replace("׳", "").replace("'", "")
    t = t.replace("-", " ").replace("_", " ").replace("/", " ")
    t = t.replace("זيرو", "זירו")
    # Split glued Hebrew/Latin letters and digits in POS XML (e.g. "שוקולד135ג" -> "שוקולד 135 ג")
    t = re.sub(r"([\u0590-\u05ffa-z])(\d)", r"\1 \2", t)
    t = re.sub(r"(\d)([\u0590-\u05ffa-z])", r"\1 \2", t)
    t = re.sub(r"[^\u0590-\u05ffa-z0-9%. ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _kw_matches_padded(raw_kw: str, padded_text: str) -> bool:
    """
    Match keyword respecting Hebrew word boundaries so e.g. 'דני ' matches 'מעדן דני'
    and NEVER matches 'ג'ק דניאלס'!
    """
    kw_norm = normalize_hebrew(raw_kw)
    if not kw_norm:
        return False
    if raw_kw.endswith(" ") or (" " not in kw_norm and len(kw_norm) <= 4):
        return f" {kw_norm} " in padded_text
    return f" {kw_norm}" in padded_text


def tokenize(text: str) -> list[str]:
    norm = normalize_hebrew(text)
    return [tok for tok in norm.split(" ") if tok and tok not in STOPWORDS and len(tok) >= 1]


def extract_clean_brand(item: dict[str, Any]) -> str:
    """
    Normalize manufacturer/brand into a crisp consumer brand name (e.g. 'דנונה', 'מולר', 'תנובה')
    so brand filter pills inside categories are crystal-clear and intuitive.
    """
    full_norm = f" {normalize_hebrew(item.get('name', ''))} {normalize_hebrew(item.get('manufacturer', ''))} "
    for clean_label, patterns in BRAND_PATTERNS:
        for pat in patterns:
            if _kw_matches_padded(pat, full_norm):
                return clean_label

    raw_mfg = str(item.get("manufacturer") or "").strip()
    if raw_mfg and raw_mfg not in ("לא ידוע", "כללי", "NULL", "null"):
        cleaned = re.sub(r'\b(?:בע"מ|בעמ|בע״מ|שיווק|תעשיות|מזון|מרכז שיתופי|ישראל|בע״מ\.)\b', "", raw_mfg)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" -|,.")
        if cleaned and not re.match(r"^\d+\s*(?:יח|יחידות|גרם|גר|מל|ליטר|קג)\b", cleaned):
            return cleaned[:22]
    return "מותגים נוספים"


def classify_aisle(item_name: str) -> str:
    norm = normalize_hebrew(item_name)
    for aisle_label, keywords in AISLE_RULES:
        if any(kw in norm for kw in keywords):
            return aisle_label
    return "🛒 מוצרים נוספים"


def map_office_item_to_family_id(item_name: str, category_title: str = "") -> str:
    """Map any quick-pick staple (e.g. 'יוגורט פרו', 'קוטג׳ 5%') to its visual family shelf ID."""
    combined = normalize_hebrew(f"{item_name} {category_title}")
    if any(w in combined for w in ("יוגורט", "מעדן", "מולר", "דנונה", "יופלה", "מילקי")):
        return "yogurt"
    if any(w in combined for w in ("שיבולת שועל", "סויה", "אלפרו", "שקדים")):
        return "alt_milk"
    if any(w in combined for w in ("קוטג", "גבינ", "עמק", "חמאה", "שמנת", "בולגרית", "לאבנה")):
        return "cheese"
    if "חלב" in combined or "שוקו" in combined:
        return "milk"
    if any(w in combined for w in ("מים", "סודה", "נביעות", "מי עדן")):
        return "water_soda"
    if any(w in combined for w in ("קפה", "טסטרס", "קפסולות", "תה", "ויסוצקי")):
        return "coffee_tea"
    if any(w in combined for w in ("קולה", "ספרייט", "זירו", "פחית", "משקאות", "פיוז", "פריגת")):
        return "soft_drinks"
    if any(w in combined for w in ("לחם", "פיתות", "פיתה", "מאפייה", "פריכיות", "קרקר")):
        return "bakery"
    if any(w in combined for w in ("פסטרמ", "סלמי", "קבנוס", "בשרי", "ביצים")):
        return "deli"
    if any(w in combined for w in ("עגבני", "מלפפונים טרי", "בננ", "תפוח", "ירקות")) and "במלח" not in combined:
        if any(w in combined for w in ("עגבני", "מלפפונים", "בננ", "תפוח", "כרוב סגול")):
            return "produce"
    if any(w in combined for w in ("חומוס", "טחינה", "חציל", "מיונז", "ממרח", "במלח", "סלטים")):
        return "salads_spreads"
    if any(w in combined for w in ("שוקולד", "עוגי", "חטיף חלבון", "מתוקים")):
        return "sweets_bars"
    if any(w in combined for w in ("במבה", "ביסלי", "תפוצ", "נשנושים")):
        return "salty_snacks"
    if any(w in combined for w in ("נייר", "טואלט", "סבון", "ניקיון")):
        return "cleaning"
    return "yogurt"


def build_search_index(catalog_data: dict[str, Any] | None) -> list[dict[str, Any]]:
    """
    Pre-tokenize Shufersal branch items for sub-millisecond matching & brand filtering.
    Falls back gracefully to pre-seeded Shufersal products if live branch JSON isn't synced yet.
    """
    source_items = (catalog_data or {}).get("items")
    is_fallback = False
    if not source_items:
        source_items = [
            {
                "code": sp["code"],
                "name": sp["name"],
                "manufacturer": sp.get("manufacturer", ""),
                "description": "",
                "price": sp.get("price", 0.0),
                "unit_qty": "",
                "quantity": sp.get("weight", ""),
                "promos": [],
                "image_url": sp.get("image_url", ""),
                "is_seed_preview": True,
            }
            for sp in SEED_PRODUCTS
        ]
        is_fallback = True

    indexed: list[dict[str, Any]] = []
    for raw_item in source_items:
        brand = extract_clean_brand(raw_item)
        enriched_item = {**raw_item, "clean_brand": brand, "_seed_fallback": is_fallback}
        full_text = f"{raw_item.get('name', '')} {raw_item.get('manufacturer', '')} {brand} {raw_item.get('description', '')}"
        raw_item_text = f"{raw_item.get('name', '')} {raw_item.get('manufacturer', '')} {raw_item.get('description', '')}"
        norm = f" {normalize_hebrew(full_text)} "
        item_mfg_norm = f" {normalize_hebrew(raw_item_text)} "
        name_norm = f" {normalize_hebrew(raw_item.get('name', ''))} "
        tokens = set(tokenize(full_text))
        indexed.append(
            {
                "item": enriched_item,
                "norm": norm,
                "item_mfg_norm": item_mfg_norm,
                "name_norm": name_norm,
                "tokens": tokens,
                "brand": brand,
            }
        )
    return indexed


def _entry_belongs_to_family(entry: dict[str, Any], fam: dict[str, Any]) -> bool:
    check_excl_norm = entry.get("item_mfg_norm", entry["norm"])
    name_norm = entry["name_norm"]
    if fam["id"] != "cleaning":
        if any(_kw_matches_padded(nf, check_excl_norm) for nf in NON_FOOD_EXCLUSIONS):
            return False
    if any(_kw_matches_padded(ex, check_excl_norm) for ex in fam["exclude"]):
        return False
    if any(_kw_matches_padded(inc, name_norm) for inc in fam["include"]):
        price_val = float(entry["item"].get("price") or 0.0)
        if price_val <= 0.0 and not entry["item"].get("is_seed_preview"):
            return False
        return True
    return False


def browse_family_inventory(
    family_id: str,
    indexed_catalog: list[dict[str, Any]],
    brand_filter: str = "all",
    subtype_id: str = "all",
    search_within: str = "",
    only_promos: bool = False,
    sort_by: str = "recommended",
) -> dict[str, Any]:
    """
    Filter Branch 90's inventory for a visual supermarket family (e.g. 'yogurt'),
    returning available brands with item counts, subtype counts, and sorted product cards.
    """
    fam = FAMILY_BY_ID.get(family_id, SMART_FAMILIES[0])

    # Step 1: Collect all items in Branch 90 belonging to this family
    family_entries = [entry for entry in indexed_catalog if _entry_belongs_to_family(entry, fam)]

    # Compute brand counts across the whole family (before brand filter so pills stay stable!)
    brand_counts: dict[str, int] = {}
    for entry in family_entries:
        b = entry["brand"]
        brand_counts[b] = brand_counts.get(b, 0) + 1

    sorted_brands = sorted(
        brand_counts.items(),
        key=lambda kv: (kv[0] == "מותגים נוספים", -kv[1], kv[0]),
    )

    # Step 2: Apply subtype, promo, brand, and free-text filters
    subtype_raw_kws: list[str] = []
    for st_id, _st_lbl, kws in fam.get("subtypes", []):
        if st_id == subtype_id and kws:
            subtype_raw_kws = list(kws)
            break

    q_tokens = tokenize(search_within) if search_within.strip() else []

    filtered_items: list[dict[str, Any]] = []
    for entry in family_entries:
        item = entry["item"]
        if brand_filter and brand_filter != "all" and entry["brand"] != brand_filter:
            continue
        if only_promos and not item.get("promos"):
            continue
        if subtype_raw_kws and not any(_kw_matches_padded(sk, entry["norm"]) or normalize_hebrew(sk) in entry["norm"] for sk in subtype_raw_kws):
            continue
        if q_tokens:
            if not all(_token_matches_target(qt, entry["tokens"], entry["norm"]) > 0 for qt in q_tokens):
                continue
        filtered_items.append(item)

    # Step 3: Sort
    if sort_by == "price_asc":
        filtered_items.sort(key=lambda x: (x.get("price") or 9999.0, x.get("name", "")))
    elif sort_by == "price_desc":
        filtered_items.sort(key=lambda x: (-(x.get("price") or 0.0), x.get("name", "")))
    elif sort_by == "promos_first":
        filtered_items.sort(key=lambda x: (not bool(x.get("promos")), x.get("price") or 9999.0))
    else:
        filtered_items.sort(
            key=lambda x: (
                x.get("clean_brand") == "מותגים נוספים",
                not bool(x.get("promos")),
                x.get("price") or 9999.0,
            )
        )

    return {
        "family": fam,
        "total_in_family": len(family_entries),
        "brands": sorted_brands,
        "items": filtered_items,
    }


def count_all_families(indexed_catalog: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Compute item count and active promo count per visual family for shelf cards."""
    stats: dict[str, dict[str, int]] = {}
    for fam in SMART_FAMILIES:
        total = 0
        promos = 0
        brands_seen: set[str] = set()
        for entry in indexed_catalog:
            if _entry_belongs_to_family(entry, fam):
                total += 1
                brands_seen.add(entry["brand"])
                if entry["item"].get("promos"):
                    promos += 1
        stats[fam["id"]] = {
            "total": total,
            "promos": promos,
            "brands": len(brands_seen - {"מותגים נוספים"}) or len(brands_seen),
        }
    return stats


def _token_matches_target(q_tok: str, target_tokens: set[str], target_norm: str) -> float:
    if q_tok in target_tokens:
        return 1.0
    stems = [q_tok]
    if len(q_tok) >= 5 and q_tok.endswith("ים"):
        stems.append(q_tok[:-2])
    elif len(q_tok) >= 5 and q_tok.endswith("ות"):
        stems.append(q_tok[:-2])
        stems.append(q_tok[:-2] + "ה")

    for st_tok in stems:
        if len(st_tok) >= 3:
            for t_tok in target_tokens:
                if t_tok == st_tok or (len(t_tok) >= 3 and (t_tok.startswith(st_tok) or st_tok.startswith(t_tok))):
                    return 0.85
            if st_tok in target_norm:
                return 0.7
    return 0.0


def match_product_in_branch(
    query_name: str,
    indexed_catalog: list[dict[str, Any]],
    shufersal_code: str = "",
) -> dict[str, Any]:
    """
    Match an office shopping item or catalog product against Shufersal HaEnergia 77's
    live catalog. Returns `in_stock`, `best_match`, `alternatives`, and `confidence`.
    """
    if not indexed_catalog:
        return {
            "synced": False,
            "in_stock": None,
            "confidence": 0.0,
            "best_match": None,
            "alternatives": [],
        }

    if shufersal_code:
        for entry in indexed_catalog:
            if entry["item"].get("code") == shufersal_code:
                return {
                    "synced": True,
                    "in_stock": True,
                    "confidence": 1.0,
                    "best_match": entry["item"],
                    "alternatives": [],
                }

    clean_query = re.sub(r"\(.*?\)", "", query_name).strip()
    if not clean_query or "מוצר אחר" in clean_query or clean_query == "אחר":
        paren_match = re.search(r"\((.+?)\)", query_name)
        if paren_match:
            clean_query = paren_match.group(1).strip()
        else:
            return {
                "synced": True,
                "in_stock": None,
                "confidence": 0.0,
                "best_match": None,
                "alternatives": [],
            }

    norm_q = normalize_hebrew(clean_query)
    candidate_phrases = [clean_query]
    for key, syns in SYNONYM_EXPANSIONS.items():
        if normalize_hebrew(key) == norm_q or normalize_hebrew(key) in norm_q:
            candidate_phrases.extend(syns)

    q_tokens_primary = tokenize(clean_query)
    if not q_tokens_primary:
        return {
            "synced": True,
            "in_stock": False,
            "confidence": 0.0,
            "best_match": None,
            "alternatives": [],
        }

    head_noun = q_tokens_primary[0]
    conflict_words = set(CONFLICT_GUARDS.get(head_noun, set()))
    for qt in q_tokens_primary[1:]:
        conflict_words |= CONFLICT_GUARDS.get(qt, set())
    conflict_words -= set(q_tokens_primary)

    explicit_brands = {
        b for b in ("אלפרו", "תנובה", "עלית", "אסם", "טסטרס", "שטראוס", "מולר", "דנונה", "צבר", "אחלה", "עמק")
        if b in q_tokens_primary
    }

    scored: list[tuple[float, dict[str, Any]]] = []
    phrase_token_sets = [tokenize(p) for p in candidate_phrases if tokenize(p)]

    for entry in indexed_catalog:
        t_tokens = entry["tokens"]
        t_norm = entry["norm"]
        name_norm = entry["name_norm"].strip()
        item = entry["item"]

        if conflict_words and any(cw in t_tokens for cw in conflict_words):
            continue
        if ("במלח" in q_tokens_primary or "חמוץ" in q_tokens_primary) and not (
            {"במלח", "בחומץ", "חמוץ", "חמוצים"} & t_tokens
        ):
            continue
        if ("פלפלים" in q_tokens_primary or "פלפל" in q_tokens_primary) and "ממרח" in q_tokens_primary and not (
            {"פלפל", "פלפלים", "אריסה", "מטבוחה", "שיפקה"} & t_tokens
        ):
            continue
        if "טואלט" in q_tokens_primary and "לח" not in q_tokens_primary and (
            {"לח", "לחים", "מגבוני", "מגבונים"} & t_tokens
        ):
            continue

        best_phrase_score = 0.0
        for p_tokens in phrase_token_sets:
            if not p_tokens:
                continue
            matched_weight = 0.0
            total_weight = 0.0
            for idx, tok in enumerate(p_tokens):
                w = 1.6 if idx == 0 else (1.3 if "%" in tok or tok.isdigit() else 1.0)
                total_weight += w
                matched_weight += w * _token_matches_target(tok, t_tokens, t_norm)

            ratio = matched_weight / total_weight if total_weight > 0 else 0.0
            if name_norm.startswith(p_tokens[0]):
                ratio += 0.12
            p_joined = " ".join(p_tokens)
            if p_joined in t_norm:
                ratio += 0.18
            if explicit_brands and all(eb in t_norm for eb in explicit_brands):
                ratio += 0.18
            if ratio > best_phrase_score:
                best_phrase_score = ratio

        if best_phrase_score >= 0.45:
            promo_bonus = 0.02 if item.get("promos") else 0.0
            wants_pack = any(pk in norm_q for pk in ("מארז", "שישי", "רביעי", "שמיני", "זוג", "2 ליטר"))
            is_bulk_pack = any(
                bk in t_norm for bk in ("מארז", "שמיני", "רביעי", "זוג ", "2 ליטר", "2 ל ", "850 גר", "750 גר", "יום הולדת")
            )
            pack_adj = -0.09 if (is_bulk_pack and not wants_pack) else 0.0
            scored.append((best_phrase_score + promo_bonus + pack_adj, item))

    scored.sort(key=lambda x: (-round(x[0], 3), x[1].get("price", 9999)))

    if not scored:
        return {
            "synced": True,
            "in_stock": False,
            "confidence": 0.0,
            "best_match": None,
            "alternatives": [],
        }

    top_score, top_item = scored[0]
    in_stock = top_score >= 0.68

    alts: list[dict[str, Any]] = []
    seen_codes = {top_item.get("code")} if in_stock else set()
    for sc, cand in scored[:12]:
        if cand.get("code") in seen_codes:
            continue
        if sc >= 0.45:
            alts.append(cand)
            seen_codes.add(cand.get("code"))
        if len(alts) >= 3:
            break

    return {
        "synced": True,
        "in_stock": in_stock,
        "confidence": round(min(top_score, 1.0), 2),
        "best_match": top_item if in_stock else None,
        "alternatives": alts,
    }


def search_branch_products(
    query: str,
    indexed_catalog: list[dict[str, Any]],
    only_promos: bool = False,
    brand_filter: str = "all",
    limit: int = 36,
) -> list[dict[str, Any]]:
    """Free-text visual search across all ~3,072 products in Shufersal HaEnergia 77."""
    if not indexed_catalog:
        return []

    q_tokens = tokenize(query)
    if not q_tokens:
        if only_promos:
            promo_items = [
                e["item"]
                for e in indexed_catalog
                if e["item"].get("promos") and (brand_filter == "all" or e["brand"] == brand_filter)
            ]
            return promo_items[:limit]
        return []

    head_noun = q_tokens[0]
    conflict_words = CONFLICT_GUARDS.get(head_noun, set()) - set(q_tokens)

    matches: list[tuple[float, dict[str, Any]]] = []
    q_joined = " ".join(q_tokens)

    for entry in indexed_catalog:
        item = entry["item"]
        if only_promos and not item.get("promos"):
            continue
        if brand_filter and brand_filter != "all" and entry["brand"] != brand_filter:
            continue

        t_tokens = entry["tokens"]
        t_norm = entry["norm"]
        if conflict_words and any(cw in t_tokens for cw in conflict_words):
            continue

        score = 0.0
        matched_all = True
        for tok in q_tokens:
            m = _token_matches_target(tok, t_tokens, t_norm)
            if m == 0.0:
                matched_all = False
            score += m

        if not matched_all and len(q_tokens) > 1 and score < (len(q_tokens) * 0.65):
            continue
        if score == 0.0:
            continue

        if q_joined in t_norm:
            score += 0.5
        if entry["name_norm"].strip().startswith(q_tokens[0]):
            score += 0.25

        matches.append((score, item))

    matches.sort(key=lambda x: (-x[0], x[1].get("price", 9999)))
    return [m[1] for m in matches[:limit]]


def analyze_cart_deals(enriched_cart: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Detect active multi-buy promotions in Branch 90 where adding 1-2 more units
    unlocks a multi-pack discount (e.g. '2 ב-10 ₪', '3 ב-12 ₪', 'השני ב-50%').
    """
    tips: list[dict[str, Any]] = []
    multi_re = re.compile(r"(\d+)\s*(?:יח['׳]?|ביח)?\s*ב[\s-]*₪?\s*(\d+(?:\.\d+)?)")
    second_half_re = re.compile(r"השני\s*ב[\s-]*(\d+)%")

    for idx, row in enumerate(enriched_cart):
        promo = str(row.get("promo_text") or "").strip()
        if not promo:
            continue
        qty = int(row.get("qty", 1) or 1)
        m = multi_re.search(promo)
        if m:
            req_qty = int(m.group(1))
            deal_price = float(m.group(2))
            if 1 < req_qty <= 5 and (qty % req_qty) != 0:
                need_more = req_qty - (qty % req_qty)
                if need_more <= 2:
                    tips.append(
                        {
                            "cart_idx": idx,
                            "item_name": row.get("matched_name") or row.get("base_name") or row.get("item", ""),
                            "shufersal_code": row.get("matched_code") or row.get("shufersal_code", ""),
                            "need_more": need_more,
                            "promo_text": promo,
                            "deal_price": deal_price,
                            "message": f"מופיע בעגלה ×{qty}, ובסניף יש מבצע **{promo}** — הוסיפו עוד **{need_more}** למימוש המבצע!",
                        }
                    )
                continue

        m2 = second_half_re.search(promo)
        if m2 and qty % 2 == 1:
            tips.append(
                {
                    "cart_idx": idx,
                    "item_name": row.get("matched_name") or row.get("base_name") or row.get("item", ""),
                    "shufersal_code": row.get("matched_code") or row.get("shufersal_code", ""),
                    "need_more": 1,
                    "promo_text": promo,
                    "deal_price": None,
                    "message": f"מופיע בעגלה ×{qty}, ובסניף יש **{promo}** — הוסיפו עוד יחידה אחת להנחה!",
                }
            )
    return tips


def compute_smart_insights(
    db_data: dict[str, Any],
) -> dict[str, Any]:
    """
    Generate smart restock suggestions and top office favorites based on
    purchase history and request frequency.
    """
    history: list[dict[str, Any]] = db_data.get("purchase_history", [])
    req_stats: dict[str, int] = db_data.get("request_stats", {})
    current_cart_names = {
        normalize_hebrew(i.get("base_name") or i.get("item", ""))
        for i in db_data.get("shopping_list", [])
        if isinstance(i, dict)
    }

    freq: dict[str, dict[str, Any]] = {}
    for name, count in req_stats.items():
        norm = normalize_hebrew(name)
        if not norm:
            continue
        freq[norm] = {"name": name, "count": int(count), "last_bought": ""}

    for rec in history:
        b_name = rec.get("base_name") or rec.get("item", "")
        norm = normalize_hebrew(b_name)
        if not norm:
            continue
        entry = freq.setdefault(norm, {"name": b_name, "count": 0, "last_bought": ""})
        entry["count"] = max(entry["count"], 1) + 1
        entry["last_bought"] = rec.get("bought_at", entry["last_bought"])
        if rec.get("emoji"):
            entry["emoji"] = rec["emoji"]

    top_favorites = sorted(freq.values(), key=lambda x: x["count"], reverse=True)[:8]

    suggestions = [
        f
        for f in sorted(freq.values(), key=lambda x: x["count"], reverse=True)
        if normalize_hebrew(f["name"]) not in current_cart_names and f["count"] >= 2
    ][:6]

    return {
        "top_favorites": top_favorites,
        "restock_suggestions": suggestions,
        "total_completed_purchases": len(history),
    }


def format_whatsapp_summary(
    enriched_cart: list[dict[str, Any]],
    total_estimated: float,
    store_name: str,
    lang: str = "he",
) -> str:
    from i18n import tr, translate_aisle_ru, translate_product_name_ru

    is_ru = lang == "ru"
    ts_now = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")
    if is_ru:
        lines = [
            "⚡ *Список покупок — Умный холодильник CaPow*",
            f"📍 Филиал: {tr('ru', 'store_name_disp')}",
            f"🗓️ Создано: {ts_now}",
            "",
        ]
    else:
        lines = [
            "⚡ *רשימת קניות — המקרר החכם של CaPow*",
            f"📍 סניף יעד: {store_name}",
            f"🗓️ הופק ב: {ts_now}",
            "",
        ]

    by_aisle: dict[str, list[dict[str, Any]]] = {}
    for row in enriched_cart:
        by_aisle.setdefault(row["aisle"], []).append(row)

    for aisle, items in by_aisle.items():
        aisle_disp = translate_aisle_ru(aisle) if is_ru else aisle
        lines.append(f"*{aisle_disp}:*")
        for r in items:
            urgent_prefix = "🚨 " if r.get("urgent") else "• "
            qty_txt = f" ×{r['qty']}" if r.get("qty", 1) > 1 else ""
            price_txt = f" (~₪{r['line_total']:.2f})" if r.get("unit_price") else ""
            reqs = r.get("requesters") or []
            if is_ru:
                item_disp = translate_product_name_ru(r.get("item", ""))
                ru_reqs = [translate_product_name_ru(str(x)) for x in reqs]
                req_txt = f" [просили: {', '.join(ru_reqs)}]" if ru_reqs else ""
                stock_warn = " ⚠️ [нет в каталоге филиала]" if r.get("in_stock") is False else ""
            else:
                item_disp = r.get("item", "")
                req_txt = f" [ביקשו: {', '.join(reqs)}]" if reqs else ""
                stock_warn = " ⚠️ [לא נמצא בקטלוג הסניף]" if r.get("in_stock") is False else ""
            lines.append(f"{urgent_prefix}{item_disp}{qty_txt}{price_txt}{req_txt}{stock_warn}")
        lines.append("")

    if total_estimated > 0:
        if is_ru:
            lines.append(f"💰 *Ориентировочная сумма в филиале: ₪{total_estimated:.2f}*")
        else:
            lines.append(f"💰 *סה\"כ אומדן משוער בסניף: ₪{total_estimated:.2f}*")
    return "\n".join(lines)


def build_cart_excel_bytes(
    enriched_cart: list[dict[str, Any]],
    store_name: str,
    lang: str = "he",
) -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from i18n import translate_aisle_ru, translate_product_name_ru, translate_promo_ru

    _ = store_name
    is_ru = lang == "ru"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Список покупок CaPow" if is_ru else "רשימת קניות CaPow"
    ws.sheet_view.rightToLeft = not is_ru

    headers = (
        [
            "Отдел супермаркета",
            "Товар для офиса",
            "Кол-во",
            "Срочность",
            "Кто просил",
            "Наличие в Shufersal 90",
            "Товар в филиале",
            "Штрихкод",
            "Цена за ед. (₪)",
            "Сумма (₪)",
            "Акция в филиале",
        ]
        if is_ru
        else [
            "מחלקה בסופר",
            "מוצר מבוקש במשרד",
            "כמות",
            "דחוף",
            "מבקשים בצוות",
            "קיים בשופרסל האנרגיה 77",
            "מוצר תואם בסניף",
            "ברקוד",
            "מחיר יחידה (₪)",
            "סה\"כ משוער (₪)",
            "מבצע פעיל בסניף",
        ]
    )
    ws.append(headers)

    header_fill = PatternFill(start_color="0052D4", end_color="0052D4", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", name="Arial", size=11)
    align_dir = "left" if is_ru else "right"
    for idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal=align_dir, vertical="center")

    for row in enriched_cart:
        if is_ru:
            stock_str = (
                "Да"
                if row.get("in_stock") is True
                else ("Нет в филиале" if row.get("in_stock") is False else "Не синхр.")
            )
            ru_reqs = [translate_product_name_ru(str(x)) for x in (row.get("requesters") or [])]
            ws.append(
                [
                    translate_aisle_ru(row.get("aisle", "")),
                    translate_product_name_ru(row.get("item", "")),
                    row.get("qty", 1),
                    "Срочно 🚨" if row.get("urgent") else "Обычно",
                    ", ".join(ru_reqs),
                    stock_str,
                    translate_product_name_ru(row.get("matched_name", "")),
                    row.get("matched_code", ""),
                    row.get("unit_price") or "",
                    round(row["line_total"], 2) if row.get("line_total") else "",
                    translate_promo_ru(row.get("promo_text", "")),
                ]
            )
        else:
            stock_str = (
                "כן"
                if row.get("in_stock") is True
                else ("לא נמצא בסניף" if row.get("in_stock") is False else "טרם סונכרן")
            )
            ws.append(
                [
                    row.get("aisle", ""),
                    row.get("item", ""),
                    row.get("qty", 1),
                    "כן 🚨" if row.get("urgent") else "רגיל",
                    ", ".join(row.get("requesters") or []),
                    stock_str,
                    row.get("matched_name", ""),
                    row.get("matched_code", ""),
                    row.get("unit_price") or "",
                    round(row["line_total"], 2) if row.get("line_total") else "",
                    row.get("promo_text", ""),
                ]
            )

    ws.freeze_panes = "A2"
    widths = [26, 32, 9, 12, 18, 22, 36, 16, 15, 15, 32]
    for idx, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
