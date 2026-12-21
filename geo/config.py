"""Everything a brand team might want to change lives here: brands, questions, searches."""
import os

from dotenv import load_dotenv

load_dotenv()


def env(name, default=""):
    # Empty strings count as "not set": CI passes missing secrets as "".
    return os.environ.get(name) or default


# --- Brands -----------------------------------------------------------------
# `pattern` is matched case-sensitively, because "plum" is a colour, "wow" is an
# exclamation and "minimalist" is an adjective. See visibility.find_brands.
OWN_BRAND = "Pilgrim"
BRANDS = {
    "Pilgrim": {
        "pattern": r"\b(?:Pilgrim|PILGRIM)(?:'s|’s)?\b",
        "domains": ["discoverpilgrim.com"],
    },
    "Minimalist": {
        "pattern": r"\b(?:Be ?)?(?:Minimalist|MINIMALIST)\b"
                   r"(?!\s+(?:routine|approach|skincare|haircare|regimen|lifestyle|style|design|care)\b)",
        "domains": ["beminimalist.co"],
    },
    "Mamaearth": {
        "pattern": r"\b(?:[Mm]ama\s?[Ee]arth|MAMAEARTH)\b|मामाअर्थ",
        "domains": ["mamaearth.in"],
    },
    "The Derma Co": {
        "pattern": r"\b(?:[Tt]he )?(?:Derma ?Co|DERMA CO|Dermaco)\b",
        "domains": ["thedermaco.com"],
    },
    "Plum": {
        "pattern": r"\b(?:Plum|PLUM)\b(?!\s+(?:seed|kernel|extract|colou?r|fruit|juice|blossom)s?\b)",
        "domains": ["plumgoodness.com"],
    },
    "WOW Skin Science": {
        "pattern": r"\bWOW\b(?!\s*!)|\bWow (?:Skin|Life) Science\b|\bBuywow\b",
        "domains": ["buywow.in", "buywow.com", "wowskinscienceindia.com"],
    },
}

# --- Share of voice ---------------------------------------------------------
# Fixed on purpose: changing a question breaks the trend, so bump the version when
# you do. Runs are only ever compared within the same version. No question names a
# brand, otherwise we would be measuring our own prompt.
QUESTION_SET = "v1"
BUYER_QUESTIONS = {
    "q01": "best shampoo for hair fall in India",
    "q02": "best hair growth serum in India",
    "q03": "which Indian brand is best for hair fall control",
    "q04": "best redensyl serum in India",
    "q05": "best rosemary oil for hair growth in India",
    "q06": "is rosemary oil actually good for hair growth, and which one should I buy in India?",
    "q07": "best hair oil for hair fall in India",
    "q08": "best sulphate free shampoo for hair fall in India",
    "q09": "best hair serum for thinning hair for women in India",
    "q10": "best hair fall products for men in India under 1000 rupees",
    "q11": "affordable hair growth serum under 600 rupees in India",
    "q12": "redensyl vs minoxidil: which should I try first, and which products are good in India?",
    "q13": "best anti hair fall shampoo and conditioner combo in India",
    "q14": "best rosemary water spray for hair in India",
    "q15": "what should I use for postpartum hair fall in India?",
    "q16": "best products for hair fall caused by hard water in India",
    "q17": "best hair care routine for hair fall with products available in India",
    "q18": "best shampoo for dandruff and hair fall together in India",
    "q19": "best vegan or natural hair care brands in India for hair fall",
    "q20": "which hair growth serums do dermatologists in India recommend without minoxidil?",
}
# AI answers vary, so ask each question more than once. Two keeps a run at 40 answers per
# assistant, so two full runs fit in Groq's free limit of about 100 requests a day.
SAMPLES = int(env("SOV_SAMPLES", "2"))
# A web-search answer uses 5,000 to 15,000 tokens and Groq allows 200,000 a day, so the search
# assistant asks each question once, on the smaller model.
SAMPLES_BY_ENGINE = {"gpt-oss-search": 1}
MIN_COVERAGE = 0.9  # below this share of planned answers, a run is not compared with others

GEMINI_MEASURE_MODEL = env("GEMINI_MEASURE_MODEL", "gemini-3.5-flash-lite")
GROQ_MEASURE_MODEL = env("GROQ_MEASURE_MODEL", "openai/gpt-oss-20b")
PERPLEXITY_MODEL = env("PERPLEXITY_MODEL", "sonar")

# --- Grouping and drafting --------------------------------------------------
# The second model is the fallback; free limits are counted per model.
WORK_MODELS = env("WORK_MODELS", "gemini-flash-lite-latest,gemini-3.1-flash-lite").split(",")
# Drafting needs better writing and only a handful of calls, so it tries stronger models first.
DRAFT_MODELS = env("DRAFT_MODELS", "gemini-flash-latest,gemini-3.5-flash,gemini-flash-lite-latest").split(",")
BATCH_SIZE = 30  # signals per grouping call
MAX_SIGNALS_PER_RUN = int(env("MAX_SIGNALS_PER_RUN", "1800"))
HALF_LIFE_DAYS = 90  # a post this old counts half as much as one from today
DRAFTS_PER_RUN = 3

# --- Where to listen --------------------------------------------------------
YOUTUBE_SEARCHES = [
    "hair fall control India", "hair fall solution hindi", "hair growth serum review India",
    "redensyl serum review", "rosemary oil hair growth India", "anti hair fall shampoo review India",
    "postpartum hair fall India", "minoxidil India experience",
]
YOUTUBE_VIDEOS_PER_SEARCH = 8
YOUTUBE_RETENTION_DAYS = 30  # YouTube API policy: do not keep API content longer unrefreshed
REDDIT_SUBS = ["IndianSkincareAddicts", "HaircareScience", "IndianBeautyDeals", "IndianHaircare"]
REDDIT_SEARCHES = ["hair fall", "hair loss", "hair growth"]
STACKEXCHANGE_SITES = ["health", "skeptics"]
STACKEXCHANGE_SEARCHES = ["hair fall", "hair loss", "hair growth", "minoxidil"]

PILGRIM_PRODUCTS_URL = "https://discoverpilgrim.com/collections/hair-care/products.json?limit=250"
