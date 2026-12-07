"""Adapter SCENA per Sport Live & Calendario (VAZN FctvEngine + logos_clean + Detector ITALIA + Extra VAZN)."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import types
import unicodedata
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from backend.config import DATA_DIR, PROJECT_ROOT, RESOURCES_DIR, VENDOR_VAZN_DIR, ensure_vendor_paths
from backend.headless_stubs import _DummyAttr, install_headless_stubs

MODULE_DIR = (PROJECT_ROOT / "modules_src" / "sport") if (PROJECT_ROOT / "modules_src" / "sport").is_dir() else Path(__file__).resolve().parent
MODULE_VAZN_DIR = MODULE_DIR / "vendor" / "vazn"

_VAZN_UNUSED_UI_MODULES = (
    "backend_server",
    "ui_timeline",
    "ui_stats",
    "ui_team_hub",
    "ui_overlay",
    "ui_theme_tokens",
    "ui_home_view",
    "ui_shell_components",
    "firestick_cast",
)


def _install_vazn_ui_stubs() -> None:
    """Stub dei moduli UI desktop VAZN importati a top-level da vazn_gui.py ma non usati da FctvEngine."""
    for mod_name in _VAZN_UNUSED_UI_MODULES:
        if mod_name not in sys.modules:
            stub = types.ModuleType(mod_name)
            stub.__getattr__ = lambda _attr: _DummyAttr()  # type: ignore[attr-defined]
            sys.modules[mod_name] = stub
    ctk_mod = sys.modules.get("customtkinter")
    if ctk_mod is not None:
        sf = getattr(ctk_mod, "CTkScrollableFrame", None)
        if sf is not None:
            try:
                setattr(sf, "_vazn_smooth_patched", True)
            except Exception:
                pass


class SportAdapterError(RuntimeError):
    pass


class SportOfflineError(RuntimeError):
    pass


def _norm_text(text: Any) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _has_phrase(hay: str, phrase: str) -> bool:
    if not hay or not phrase:
        return False
    return re.search(rf"(?:^| ){re.escape(phrase)}(?:$| )", hay) is not None


# Mapping sport_type FCTV33 -> cartella sport reale di VAZN logos_clean (identico a vazn_gui.py)
_SPORT_TYPE_TO_LOGO_SLUG: Dict[int, str] = {
    1: "soccer",
    2: "basketball",
    3: "tennis",
    4: "baseball",
    6: "cricket",
    7: "motorsport",
    8: "rugby",
    9: "american-football",
    11: "hockey",
    13: "volleyball",
    14: "mma",
    15: "cycling",
    16: "handball",
    17: "golf",
}

_INDIVIDUAL_SPORT_KEYWORDS = (
    "tennis", "box", "mma", "ufc", "golf", "dart", "snooker",
    "f1", "moto", "motor", "cicl", "cycl", "ping", "table", "combatt",
)

_TEAM_LOGO_ALIASES: Dict[str, Tuple[str, ...]] = {
    "psg": ("paris saint germain", "paris sg"),
    "paris sg": ("paris saint germain", "psg"),
    "paris saint germain": ("psg", "paris sg"),
    "roma": ("as roma",),
    "as roma": ("roma",),
    "inter": ("inter milan", "internazionale", "fc internazionale"),
    "internazionale": ("inter", "inter milan"),
    "milan": ("ac milan",),
    "ac milan": ("milan",),
    "juve": ("juventus",),
    "juventus": ("juve",),
    "napoli": ("ssc napoli",),
    "lazio": ("ss lazio",),
    "barca": ("barcelona", "fc barcelona"),
    "barcelona": ("barca", "fc barcelona"),
    "barcellona": ("barcelona", "fc barcelona"),
    "real": ("real madrid",),
    "real madrid": ("real madrid cf",),
    "man utd": ("manchester united", "man united"),
    "man united": ("manchester united", "man utd"),
    "man city": ("manchester city",),
    "spurs": ("tottenham hotspur", "tottenham"),
    "bayern": ("bayern munich", "bayern monaco", "fc bayern munich"),
    "bayern monaco": ("bayern munich", "bayern"),
    "atletico": ("atletico madrid",),
    "marsiglia": ("olympique marseille", "marseille"),
    "lione": ("olympique lyonnais", "lyon"),
    "lipsia": ("rb leipzig",),
    "stella rossa": ("crvena zvezda",),
    "siviglia": ("sevilla",),
    "stoccarda": ("vfb stuttgart",),
    "francoforte": ("eintracht frankfurt",),
    "friburgo": ("sc freiburg",),
    "salisburgo": ("red bull salzburg",),
    "basilea": ("fc basel",),
    "copenaghen": ("fc copenhagen",),
    "dinamo kiev": ("dynamo kyiv",),
    "dinamo zagabria": ("dinamo zagreb",),
    "sparta praga": ("sparta prague",),
    "slavia praga": ("slavia prague",),
    "sporting lisbona": ("sporting cp",),
    "bruges": ("club brugge",),
    "lakers": ("los angeles lakers", "la lakers"),
    "celtics": ("boston celtics",),
    "warriors": ("golden state warriors",),
    "bulls": ("chicago bulls",),
    "knicks": ("new york knicks",),
    "heat": ("miami heat",),
    "nets": ("brooklyn nets",),
    "clippers": ("la clippers", "los angeles clippers"),
    "sixers": ("philadelphia 76ers",),
    "mavs": ("dallas mavericks",),
    "nuggets": ("denver nuggets",),
    "bucks": ("milwaukee bucks",),
    "suns": ("phoenix suns",),
    "thunder": ("oklahoma city thunder",),
}

_COUNTRY_ISO2_FALLBACK: Dict[str, str] = {
    "italy": "it", "italia": "it", "italian": "it", "ita": "it",
    "england": "gb-eng", "inghilterra": "gb-eng", "english": "gb-eng", "eng": "gb-eng",
    "scotland": "gb-sct", "scozia": "gb-sct", "scottish": "gb-sct", "sco": "gb-sct",
    "wales": "gb-wls", "galles": "gb-wls", "welsh": "gb-wls",
    "northern ireland": "gb-nir", "irlanda del nord": "gb-nir",
    "uk": "gb", "united kingdom": "gb", "great britain": "gb", "regno unito": "gb", "gbr": "gb",
    "spain": "es", "spagna": "es", "spanish": "es", "espana": "es", "esp": "es",
    "france": "fr", "francia": "fr", "french": "fr", "fra": "fr",
    "germany": "de", "germania": "de", "german": "de", "deutschland": "de", "ger": "de", "deu": "de",
    "portugal": "pt", "portogallo": "pt", "portuguese": "pt", "por": "pt",
    "netherlands": "nl", "olanda": "nl", "paesi bassi": "nl", "holland": "nl", "dutch": "nl", "ned": "nl",
    "belgium": "be", "belgio": "be", "belgian": "be", "bel": "be",
    "switzerland": "ch", "svizzera": "ch", "swiss": "ch", "sui": "ch",
    "austria": "at", "austrian": "at", "aut": "at",
    "brazil": "br", "brasile": "br", "brasil": "br", "brazilian": "br", "bra": "br",
    "argentina": "ar", "argentine": "ar", "arg": "ar",
    "usa": "us", "united states": "us", "stati uniti": "us", "american": "us",
    "canada": "ca", "canadian": "ca", "can": "ca",
    "mexico": "mx", "messico": "mx", "mexican": "mx", "mex": "mx",
    "uruguay": "uy", "colombia": "co", "chile": "cl", "cile": "cl", "peru": "pe", "ecuador": "ec", "paraguay": "py", "venezuela": "ve", "bolivia": "bo",
    "croatia": "hr", "croazia": "hr", "croatian": "hr", "cro": "hr",
    "serbia": "rs", "serbian": "rs", "srb": "rs",
    "poland": "pl", "polonia": "pl", "polish": "pl", "pol": "pl",
    "sweden": "se", "svezia": "se", "swedish": "se", "swe": "se",
    "norway": "no", "norvegia": "no", "norwegian": "no", "nor": "no",
    "denmark": "dk", "danimarca": "dk", "danish": "dk", "den": "dk",
    "finland": "fi", "finlandia": "fi", "finnish": "fi", "fin": "fi",
    "ireland": "ie", "irlanda": "ie", "republic of ireland": "ie", "irish": "ie", "irl": "ie",
    "greece": "gr", "grecia": "gr", "greek": "gr", "gre": "gr",
    "turkey": "tr", "turchia": "tr", "turkiye": "tr", "turkish": "tr", "tur": "tr",
    "ukraine": "ua", "ucraina": "ua", "ukrainian": "ua", "ukr": "ua",
    "russia": "ru", "russian": "ru", "rus": "ru",
    "czech republic": "cz", "czechia": "cz", "repubblica ceca": "cz", "cechia": "cz", "cze": "cz",
    "slovakia": "sk", "slovacchia": "sk", "svk": "sk",
    "slovenia": "si", "slo": "si",
    "hungary": "hu", "ungheria": "hu", "hun": "hu",
    "romania": "ro", "rou": "ro",
    "bulgaria": "bg", "bul": "bg",
    "bosnia": "ba", "bosnia and herzegovina": "ba", "bosnia erzegovina": "ba", "bih": "ba",
    "albania": "al", "albanian": "al", "alb": "al",
    "montenegro": "me", "north macedonia": "mk", "macedonia del nord": "mk", "kosovo": "xk",
    "iceland": "is", "islanda": "is", "cyprus": "cy", "cipro": "cy", "malta": "mt", "luxembourg": "lu", "lussemburgo": "lu",
    "israel": "il", "israele": "il", "georgia": "ge", "armenia": "am", "azerbaijan": "az", "kazakhstan": "kz",
    "japan": "jp", "giappone": "jp", "japanese": "jp", "jpn": "jp",
    "south korea": "kr", "corea del sud": "kr", "korea republic": "kr", "kor": "kr",
    "china": "cn", "cina": "cn", "chinese": "cn", "chn": "cn",
    "australia": "au", "australian": "au", "aus": "au",
    "new zealand": "nz", "nuova zelanda": "nz", "nzl": "nz",
    "india": "in", "ind": "in",
    "saudi arabia": "sa", "arabia saudita": "sa", "ksa": "sa", "qatar": "qa", "uae": "ae", "united arab emirates": "ae", "iran": "ir", "iraq": "iq",
    "morocco": "ma", "marocco": "ma", "mar": "ma",
    "egypt": "eg", "egitto": "eg", "egy": "eg",
    "algeria": "dz", "tunisia": "tn", "nigeria": "ng", "senegal": "sn", "ghana": "gh",
    "cameroon": "cm", "camerun": "cm", "ivory coast": "ci", "costa d avorio": "ci", "cote d ivoire": "ci",
    "south africa": "za", "sudafrica": "za", "rsa": "za",
    "europe": "eu", "europa": "eu", "uefa": "eu",
}

_PAREN_CODE_RX = re.compile(r"[\(\[]\s*([A-Za-z]{2,3})\s*[\)\]]")

_ITALY_COUNTRIES = frozenset(("italy", "italia", "italien", "italie", "ita"))

_ITALY_LEAGUE_PHRASES = (
    "coppa italia",
    "supercoppa italiana",
    "supercoppa italia",
    "serie a italia",
    "serie a enilive",
    "serie a tim",
    "serie bkt",
    "serie b italia",
    "serie c",
    "campionato primavera",
    "primavera 1",
    "primavera 2",
    "serie a femminile",
    "lega basket",
    "lba",
    "serie a2 basket",
    "superlega",
    "serie a1 femminile",
    "serie a1 volley",
    "serie a2 volley",
    "giro d italia",
    "milano sanremo",
    "tirreno adriatico",
    "strade bianche",
    "il lombardia",
    "internazionali bnl",
    "italian open",
    "atp roma",
    "wta roma",
    "atp finals turin",
    "atp finals torino",
    "gp d italia",
    "italian gp",
    "italian grand prix",
    "monza",
    "imola",
    "emilia romagna gp",
    "mugello",
    "misano",
    "san marino gp",
    "campionato italiano",
    "coppa italia serie c",
    "serie d",
)

# Squadre e scuderie italiane (nomi esatti normalizzati)
_ITALIAN_EXACT_NAMES: Set[str] = {
    "italy", "italia", "azzurri", "azzurre",
    "inter", "milan", "roma", "lazio", "napoli", "juventus", "juve", "atalanta",
    "fiorentina", "bologna", "torino", "udinese", "genoa", "cagliari", "empoli",
    "verona", "parma", "como", "lecce", "monza", "venezia", "sassuolo", "pisa",
    "spezia", "cremonese", "palermo", "bari", "brescia", "sampdoria", "salernitana",
    "frosinone", "modena", "cesena", "catanzaro", "cosenza", "reggiana", "mantova",
    "carrarese", "sudtirol", "cittadella", "vicenza", "padova", "triestina", "catania",
    "avellino", "benevento", "foggia", "pescara", "perugia", "ternana", "ascoli",
    "spal", "livorno", "novara", "trapani", "taranto", "potenza", "crotone", "messina",
    "rimini", "arezzo", "lucchese", "pontedera", "pineto", "entella", "torres", "lecco",
    "trento", "feralpisalo", "lumezzane", "renate", "pergolettese", "arzignano",
    "pianese", "gubbio", "carpi", "campobasso", "monopoli", "picerno", "giugliano",
    "sorrento", "casertana", "cavese", "altamura", "latina", "turris", "treviso",
    "piacenza", "civitanova", "conegliano", "scandicci", "chieri", "bergamo", "firenze",
    "pinerolo", "cuneo", "varese", "scafati", "pistoia", "cremona", "tortona", "sassari",
    "brindisi", "pesaro", "schio", "cantù", "cantu", "udine", "trieste", "zebre",
    "ferrari", "ducati", "aprilia", "lamborghini", "maserati", "prema", "trident",
}

# Frasi club, nazionali e scuderie italiane
_ITALIAN_TEAM_PHRASES: Tuple[str, ...] = (
    "inter milan", "fc internazionale", "internazionale milano", "ac milan", "as roma",
    "ss lazio", "ssc napoli", "juventus fc", "atalanta bc", "acf fiorentina", "bologna fc",
    "torino fc", "udinese calcio", "genoa cfc", "cagliari calcio", "empoli fc",
    "hellas verona", "parma calcio", "como 1907", "us lecce", "ac monza", "venezia fc",
    "us sassuolo", "pisa sc", "spezia calcio", "us cremonese", "palermo fc", "ssc bari",
    "brescia calcio", "uc sampdoria", "us salernitana", "frosinone calcio", "modena fc",
    "cesena fc", "us catanzaro", "cosenza calcio", "ac reggiana", "mantova 1911",
    "carrarese calcio", "fc sudtirol", "as cittadella", "juve stabia", "lr vicenza",
    "calcio padova", "us triestina", "catania fc", "us avellino", "benevento calcio",
    "calcio foggia", "delfino pescara", "ac perugia", "ternana calcio", "ascoli calcio",
    "virtus entella", "audace cerignola", "vis pesaro", "sestri levante", "giana erminio",
    "pro patria", "pro vercelli", "union clodiense", "alcione milano", "atalanta u23",
    "milan futuro", "juventus next gen", "italy u21", "italy u20", "italy u19", "italy u17",
    "italia u21", "italia u20", "italia u19", "italy women", "italia femminile",
    # Basket LBA / Eurolega
    "olimpia milano", "ea7 emporio armani", "armani milano", "virtus bologna",
    "virtus segafredo", "reyer venezia", "umana reyer", "dinamo sassari", "banco di sardegna",
    "pallacanestro brescia", "germani brescia", "aquila trento", "dolomiti energia",
    "derthona", "bertram tortona", "pallacanestro reggiana", "unahotels reggio",
    "pallacanestro varese", "openjobmetis varese", "trapani shark", "givova scafati",
    "napoli basket", "vanoli cremona", "nutribullet treviso", "fortitudo bologna",
    "famila schio", "virtus roma", "pallacanestro trieste", "pistoia basket",
    # Volley SuperLega / Serie A1
    "sir susa", "sir safety perugia", "itas trentino", "trentino volley", "lube civitanova",
    "cucine lube", "gas sales piacenza", "modena volley", "verona volley", "allianz milano",
    "vero volley", "mint vero volley", "padova volley", "cisterna volley", "prisma taranto",
    "imoco conegliano", "prosecco doc imoco", "savino del bene", "igor gorgonzola novara",
    "busto arsizio", "vallefoglia", "roma volley",
    # Rugby / Pallanuoto / Hockey
    "benetton treviso", "benetton rugby", "zebre parma", "petrarca padova", "femi cz rovigo",
    "pro recco", "an brescia", "rari nantes savona", "hc bolzano", "hc pustertal", "asiago hockey",
    # Motorsport
    "scuderia ferrari", "ferrari af corse", "ducati lenovo", "gresini racing", "vr46 racing",
    "pertamina enduro vr46", "aprilia racing", "trackhouse aprilia", "pramac", "racing bulls",
)

# Atleti italiani (Tennis ATP/WTA, MotoGP/SBK, F1/F2/F3, Ciclismo, Sci, Nuoto, Atletica, NBA, MMA, Golf)
_ITALIAN_ATHLETE_PHRASES: Tuple[str, ...] = (
    # Tennis ATP
    "sinner", "jannik sinner", "musetti", "lorenzo musetti", "berrettini", "matteo berrettini",
    "cobolli", "flavio cobolli", "arnaldi", "matteo arnaldi", "sonego", "lorenzo sonego",
    "darderi", "luciano darderi", "luca nardi", "nardi", "mattia bellucci", "fognini",
    "fabio fognini", "passaro", "francesco passaro", "matteo gigante", "zeppieri",
    "giulio zeppieri", "vavassori", "andrea vavassori", "bolelli", "simone bolelli",
    "cecchinato", "marco cecchinato", "travaglia", "stefano travaglia", "maestrelli",
    "francesco maestrelli", "pellegrino", "andrea pellegrino", "federico cina",
    "stefano napolitano", "dalla valle", "brancaccio", "bonadio", "agamenone",
    "mager", "gianluca mager", "federico gaio", "arnaboldi", "vasami",
    # Tennis WTA
    "paolini", "jasmine paolini", "errani", "sara errani", "bronzetti", "lucia bronzetti",
    "cocciaretto", "elisabetta cocciaretto", "martina trevisan", "trevisan",
    "lucrezia stefanini", "stefanini", "camila giorgi", "giorgia pedone",
    "nuria brancaccio", "tyra grant", "lisa pigato", "angelica moratelli", "zantedeschi",
    # MotoGP / Moto2 / Moto3 / WSBK
    "bagnaia", "francesco bagnaia", "bastianini", "enea bastianini", "bezzecchi",
    "marco bezzecchi", "di giannantonio", "fabio di giannantonio", "morbidelli",
    "franco morbidelli", "luca marini", "celestino vietti", "vietti", "arbolino",
    "tony arbolino", "dennis foggia", "stefano nepa", "matteo bertele", "luca lunetta",
    "nicola carraro", "nicolo bulega", "bulega", "andrea locatelli", "andrea iannone",
    "danilo petrucci", "axel bassani", "michael ruben rinaldi", "yari montella",
    "stefano manzi", "nicholas spinelli", "alberto surra", "guido pini", "zannoni",
    # F1 / F2 / F3 / WEC
    "kimi antonelli", "andrea kimi antonelli", "antonelli", "leonardo fornaroli", "fornaroli",
    "gabriele mini", "antonio giovinazzi", "giovinazzi", "antonio fuoco", "alessandro pier guidi",
    "mirko bortolotti", "alessio rovera", "raffaele marciello", "brando badoer",
    # Ciclismo / Sci / Nuoto / Atletica / NBA / MMA / Golf
    "filippo ganna", "giulio ciccone", "antonio tiberi", "jonathan milan", "matteo trentin",
    "alberto bettiol", "andrea bagioli", "giulio pellizzari", "filippo zana",
    "elisa longo borghini", "elisa balsamo", "chiara consanni", "federica brignone",
    "sofia goggia", "marta bassino", "dominik paris", "mattia casse", "alex vinatzer",
    "thomas ceccon", "nicolo martinenghi", "gregorio paltrinieri", "simona quadarella",
    "benedetta pilato", "gianmarco tamberi", "marcell jacobs", "mattia furlani",
    "nadia battocletti", "leonardo fabbri", "filippo tortu", "zaynab dosso",
    "simone fontecchio", "danilo gallinari", "marvin vettori", "alessio di chirico",
    "matteo manassero", "francesco molinari", "edoardo molinari", "guido migliozzi",
    "andrea pavan", "francesco laporta",
)

_ITA_TAG_RX = re.compile(r"[\(\[\{]\s*ita\s*[\)\]\}]|\bitalia\b", re.I)


class SportAdapter:
    """Espone eventi sportivi live/in programma, loghi locali VAZN logos_clean, categoria ITALIA e dettagli match."""

    SWR_FRESH_SEC = 45
    SWR_FULL_REVALIDATE_SEC = 180
    SWR_MAX_STALE_SEC = 21600  # 6 ore

    def __init__(self, cache_dir: Optional[Path] = None) -> None:
        self._lock = threading.Lock()
        self._swr_lock = threading.RLock()
        self._cache_dir = Path(cache_dir) if cache_dir is not None else DATA_DIR
        self._swr_disk_path = self._cache_dir / "sport_matches_swr.json"
        self._logo_cache_disk_path = self._cache_dir / "sport_logo_lookup_cache.json"
        self._engine: Any = None
        self._logos: Any = None
        self._logos_root: Optional[Path] = None
        self._logos_zip: Optional[zipfile.ZipFile] = None
        self._logos_zip_names: Set[str] = set()
        self._logos_zip_lock = threading.Lock()
        self._logos_loaded = False
        self._catalog_italian_names: Set[str] = set()
        self._ranker_fn: Any = None
        self._score_fn: Any = None
        self._vazn_is_italian_fn: Any = None
        self._cached_matches: Dict[int, Dict[str, Any]] = {}
        self._logo_rel_cache: Dict[Tuple[str, ...], str] = {}
        self._logo_cache_dirty = False
        self._logo_cache_loaded = False
        self._swr_snapshot: Optional[Dict[str, Any]] = None
        self._swr_loaded_from_disk = False
        self._bg_refresh_running = False
        self._sport_team_maps: Dict[str, Dict[str, str]] = {}
        self._athlete_nationalities: Dict[str, str] = {}
        self._load_logo_cache_from_disk()
        self._load_swr_from_disk()

    def _load_logo_cache_from_disk(self) -> None:
        with self._swr_lock:
            if self._logo_cache_loaded:
                return
            self._logo_cache_loaded = True
            if not self._logo_cache_disk_path.is_file():
                return
            try:
                raw = json.loads(self._logo_cache_disk_path.read_text(encoding="utf-8"))
                entries = raw.get("entries") if isinstance(raw, dict) else None
                if isinstance(entries, dict):
                    for k_str, val in entries.items():
                        if isinstance(k_str, str) and isinstance(val, str):
                            self._logo_rel_cache[tuple(k_str.split("\x1f"))] = val
            except Exception:
                pass

    def _flush_logo_cache_to_disk(self) -> None:
        with self._swr_lock:
            if not self._logo_cache_dirty:
                return
            self._logo_cache_dirty = False
            snapshot_entries = {"\x1f".join(k): v for k, v in self._logo_rel_cache.items()}
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._logo_cache_disk_path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps({"version": 1, "updated_at": int(time.time()), "entries": snapshot_entries}, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp, self._logo_cache_disk_path)
        except Exception:
            pass

    def _load_swr_from_disk(self) -> None:
        with self._swr_lock:
            if self._swr_loaded_from_disk:
                return
            self._swr_loaded_from_disk = True
            if not self._swr_disk_path.is_file():
                return
            try:
                raw = json.loads(self._swr_disk_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("matches"), list):
                    self._swr_snapshot = raw
            except Exception:
                self._swr_snapshot = None

    def _save_swr_to_disk(self, snapshot: Dict[str, Any]) -> None:
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._swr_disk_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self._swr_disk_path)
        except Exception:
            pass

    @staticmethod
    def _harden_engine_http(eng: Any) -> None:
        for attr in ("session", "http", "_session"):
            sess = getattr(eng, attr, None)
            if sess is not None and hasattr(sess, "mount"):
                try:
                    retry_cfg = Retry(
                        total=3,
                        connect=3,
                        read=2,
                        backoff_factor=0.15,
                        status_forcelist=(502, 503, 504),
                        allowed_methods=frozenset(["GET", "HEAD", "POST"]),
                        raise_on_status=False,
                    )
                    adapter = HTTPAdapter(pool_connections=20, pool_maxsize=40, max_retries=retry_cfg)
                    sess.mount("http://", adapter)
                    sess.mount("https://", adapter)
                except Exception:
                    pass

    def _ensure_engine(self) -> Any:
        with self._lock:
            if self._engine is None:
                install_headless_stubs()
                _install_vazn_ui_stubs()
                if MODULE_VAZN_DIR.is_dir() and str(MODULE_VAZN_DIR) not in sys.path:
                    sys.path.insert(0, str(MODULE_VAZN_DIR))
                ensure_vendor_paths()
                import vazn_gui  # type: ignore

                self._engine = vazn_gui.FctvEngine()
                self._harden_engine_http(self._engine)
                try:
                    import match_ranking  # type: ignore
                    self._ranker_fn = getattr(match_ranking, "rank_top_matches", None)
                    self._score_fn = getattr(match_ranking, "compute_match_importance_score", None)
                    self._vazn_is_italian_fn = getattr(match_ranking, "is_italian_match", None)
                except Exception:
                    self._ranker_fn = None
                    self._score_fn = None
                    self._vazn_is_italian_fn = None
            return self._engine

    def _find_logos_zip(self) -> Optional[Path]:
        candidates = [
            MODULE_DIR / "logos_clean.zip",
            RESOURCES_DIR / "logos_clean.zip",
            PROJECT_ROOT / "build_assets" / "logos_clean.zip",
        ]
        for p in candidates:
            if p.is_file():
                return p
        return None

    def _find_logos_root(self) -> Optional[Path]:
        candidates = [
            MODULE_DIR / "logos_clean",
            RESOURCES_DIR / "logos_clean",
            VENDOR_VAZN_DIR / "logos_clean",
            PROJECT_ROOT / "logos_clean",
            PROJECT_ROOT / "build_assets" / "logos_clean",
            PROJECT_ROOT.parent / "VAZN" / "logos_clean",
        ]
        for p in candidates:
            if p.is_dir() and (p / "index.json").is_file():
                return p
        return None

    def _index_italian_catalog(self, cat: Any) -> None:
        if not isinstance(cat, dict):
            return
        for item in (cat.get("teams") or []):
            if not isinstance(item, dict):
                continue
            ctry = _norm_text(item.get("country") or "")
            if ctry in _ITALY_COUNTRIES:
                for nm in [item.get("name")] + list(item.get("aliases") or []):
                    n = _norm_text(nm)
                    if len(n) >= 4:
                        self._catalog_italian_names.add(n)
        for item in (cat.get("athletes") or []):
            if not isinstance(item, dict):
                continue
            ctry = _norm_text(item.get("country") or item.get("nationality") or "")
            if ctry in _ITALY_COUNTRIES:
                for nm in [item.get("name")] + list(item.get("aliases") or []):
                    n = _norm_text(nm)
                    if len(n) >= 4:
                        self._catalog_italian_names.add(n)

    def _ensure_logos(self) -> Tuple[Any, Optional[Path]]:
        with self._lock:
            if self._logos_loaded:
                return self._logos, self._logos_root
            self._logos_loaded = True
            if str(MODULE_DIR) not in sys.path:
                sys.path.insert(0, str(MODULE_DIR))

            # 1) Preferisci logos_clean.zip (ZIP_STORED singolo, aperto una sola volta con lock thread-safe)
            zpath = self._find_logos_zip()
            if zpath is not None:
                try:
                    zf = zipfile.ZipFile(zpath, "r")
                    names = {n.replace("\\", "/").lstrip("/") for n in zf.namelist()}
                    if "index.json" in names:
                        ix = json.loads(zf.read("index.json").decode("utf-8"))
                        import logo_lookup  # type: ignore

                        self._logos_zip = zf
                        self._logos_zip_names = names
                        self._logos_root = zpath
                        self._logos = logo_lookup.Logos("", index_data=ix)
                        ath_ix = (getattr(self._logos, "ix", None) or {}).get("athletes") or {}
                        for k, v in ath_ix.items():
                            if isinstance(k, str) and k.endswith("|nationality") and v:
                                self._athlete_nationalities[k[:-len("|nationality")]] = str(v)
                        if "catalog.json" in names:
                            try:
                                self._index_italian_catalog(json.loads(zf.read("catalog.json").decode("utf-8")))
                            except Exception:
                                pass
                        return self._logos, self._logos_root
                    zf.close()
                except Exception:
                    self._logos_zip = None
                    self._logos_zip_names = set()

            # 2) Fallback cartella logos_clean su disco
            root = self._find_logos_root()
            self._logos_root = root
            if root is None:
                return None, None
            try:
                sp = str(root)
                if sp not in sys.path:
                    sys.path.insert(0, sp)
                import logo_lookup  # type: ignore

                self._logos = logo_lookup.Logos(str(root))
                ath_ix = (getattr(self._logos, "ix", None) or {}).get("athletes") or {}
                for k, v in ath_ix.items():
                    if isinstance(k, str) and k.endswith("|nationality") and v:
                        self._athlete_nationalities[k[:-len("|nationality")]] = str(v)
            except Exception:
                self._logos = None

            cat_path = root / "catalog.json"
            if cat_path.is_file():
                try:
                    self._index_italian_catalog(json.loads(cat_path.read_text(encoding="utf-8")))
                except Exception:
                    pass
            return self._logos, self._logos_root

    def get_logos_root(self) -> Optional[Path]:
        _, root = self._ensure_logos()
        return root

    def read_logo_bytes(self, rel: str) -> Optional[Tuple[bytes, str]]:
        """Legge un PNG da logos_clean.zip (thread-safe) o da cartella logos_clean, con fallback None se mancante."""
        clean_rel = str(rel or "").replace("\\", "/").lstrip("/")
        if not clean_rel or ".." in clean_rel:
            return None
        self._ensure_logos()
        ext = Path(clean_rel).suffix.lower()
        ct = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
        if self._logos_zip is not None:
            if clean_rel not in self._logos_zip_names:
                return None
            with self._logos_zip_lock:
                try:
                    return self._logos_zip.read(clean_rel), ct
                except Exception:
                    return None
        root = self._logos_root
        if root is None or not root.is_dir():
            return None
        target = (root / clean_rel).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError:
            return None
        if not target.is_file():
            return None
        try:
            return target.read_bytes(), ct
        except Exception:
            return None

    def close(self) -> None:
        with self._logos_zip_lock:
            if self._logos_zip is not None:
                try:
                    self._logos_zip.close()
                except Exception:
                    pass
                self._logos_zip = None

    @staticmethod
    def _sport_to_pack_slug(sport_type: int = 1, sport_name: str = "") -> str:
        sn = _norm_text(sport_name)
        if sn:
            if any(k in sn for k in ("calcio", "soccer", "football")) and "usa" not in sn and "american" not in sn:
                return "soccer"
            if "basket" in sn or "nba" in sn:
                return "basketball"
            if "usa" in sn or "nfl" in sn or "american" in sn:
                return "american-football"
            if "hockey" in sn or "nhl" in sn:
                return "hockey"
            if "baseball" in sn or "mlb" in sn:
                return "baseball"
            if "rugby" in sn:
                return "rugby"
            if "tennis" in sn:
                return "tennis"
            if "cricket" in sn:
                return "cricket"
            if "motor" in sn or "f1" in sn or "moto" in sn:
                return "motorsport"
            if "volley" in sn or "pallavol" in sn:
                return "volleyball"
            if "pallaman" in sn or "handball" in sn:
                return "handball"
            if "golf" in sn:
                return "golf"
            if "cicl" in sn or "cycl" in sn:
                return "cycling"
            if any(k in sn for k in ("mma", "ufc", "box", "combatt")):
                return "mma"
        return _SPORT_TYPE_TO_LOGO_SLUG.get(int(sport_type or 1), "")

    @staticmethod
    def _team_name_candidates(names: List[str]) -> List[str]:
        out: List[str] = []
        seen: Set[str] = set()

        def _add(v: str) -> None:
            s = str(v or "").strip()
            if not s:
                return
            k = _norm_text(s)
            if k and k not in seen:
                seen.add(k)
                out.append(s)

        for raw in names:
            q = str(raw or "").strip()
            if not q:
                continue
            _add(q)
            cleaned = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", q).strip()
            if cleaned:
                _add(cleaned)
            nk = _norm_text(cleaned or q)
            if nk:
                _add(nk)
                stripped = re.sub(
                    r"\b(u\d{2}|women|femminile|fc|cf|ac|as|ss|ssc|sc|afc|cd|ud|sk|fk|bk|ca|cs|rc|cfc|srl|b)\b",
                    " ",
                    nk,
                )
                stripped = re.sub(r"\s+", " ", stripped).strip()
                if stripped:
                    _add(stripped)
        for base in list(out):
            bn = _norm_text(base)
            for al in _TEAM_LOGO_ALIASES.get(bn, ()):
                _add(al)
        return out

    def _get_sport_team_map(self, logos: Any, sport_slug: str) -> Dict[str, str]:
        if not sport_slug or not hasattr(logos, "ix"):
            return {}
        cached = self._sport_team_maps.get(sport_slug)
        if cached is not None:
            return cached
        prefix = f"{sport_slug}:"
        teams_ix = (getattr(logos, "ix", None) or {}).get("teams") or {}
        smap = {k[len(prefix):]: rel for k, rel in teams_ix.items() if isinstance(k, str) and k.startswith(prefix)}
        self._sport_team_maps[sport_slug] = smap
        return smap

    def _to_rel_posix(self, found: Any, root: Path) -> str:
        if not found:
            return ""
        if self._logos_zip is not None:
            rel = str(found).replace("\\", "/").lstrip("/")
            return rel if rel in self._logos_zip_names else ""
        try:
            p = Path(str(found))
            if not p.is_absolute():
                p = root / p
            if not p.is_file():
                return ""
            return p.resolve().relative_to(root.resolve()).as_posix()
        except Exception:
            return ""

    def resolve_flag_url(self, country_names: List[str], fallback_names: Optional[List[str]] = None) -> str:
        """Risolve la bandiera nazionale da VAZN logos_clean/flags (locale istantaneo) con fallback FlagCDN."""
        raw_list = [str(x or "").strip() for x in (country_names or []) if str(x or "").strip()]
        # Estrae eventuali codici paese tipo "(ITA)" o "[ESP]" dai nomi squadra/atleta
        for nm in (fallback_names or []):
            s = str(nm or "").strip()
            if not s:
                continue
            m = _PAREN_CODE_RX.search(s)
            if m:
                raw_list.append(m.group(1))
            nk_a = _norm_text(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", s))
            if nk_a and nk_a in self._athlete_nationalities:
                raw_list.append(self._athlete_nationalities[nk_a])

        if not raw_list:
            return ""

        ck = ("flag_url", *tuple(x.lower() for x in raw_list[:6]))
        cached = self._logo_rel_cache.get(ck)
        if cached is not None:
            return cached

        logos, root = self._ensure_logos()
        res_url = ""

        # 1) Pack locale VAZN logos_clean/flags (exact O(1) poi fuzzy)
        if logos is not None and root is not None:
            for cand in raw_list:
                nk = _norm_text(cand)
                iso_try = _COUNTRY_ISO2_FALLBACK.get(nk, "")
                for q in (cand, iso_try):
                    if not q:
                        continue
                    try:
                        found = logos.flag(q, fuzzy=False)
                    except TypeError:
                        found = logos.flag(q)
                    except Exception:
                        found = None
                    rel = self._to_rel_posix(found, root)
                    if rel:
                        res_url = f"clean:{rel}"
                        break
                if res_url:
                    break
            if not res_url:
                for cand in raw_list[:2]:
                    try:
                        found = logos.flag(cand, fuzzy=True)
                    except Exception:
                        found = None
                    rel = self._to_rel_posix(found, root)
                    if rel:
                        res_url = f"clean:{rel}"
                        break

        # 2) Fallback FlagCDN tramite codice ISO-2 (esattamente come VAZN _request_flag_photo)
        if not res_url:
            iso2 = ""
            for cand in raw_list:
                nk = _norm_text(cand)
                if not nk:
                    continue
                if nk in _COUNTRY_ISO2_FALLBACK:
                    iso2 = _COUNTRY_ISO2_FALLBACK[nk]
                    break
                if len(nk) == 2 and nk.isalpha():
                    iso2 = nk
                    break
                words = nk.split()
                if len(words) >= 2 and f"{words[0]} {words[1]}" in _COUNTRY_ISO2_FALLBACK:
                    iso2 = _COUNTRY_ISO2_FALLBACK[f"{words[0]} {words[1]}"]
                    break
                if words and words[0] in _COUNTRY_ISO2_FALLBACK:
                    iso2 = _COUNTRY_ISO2_FALLBACK[words[0]]
                    break
            if iso2:
                res_url = f"https://flagcdn.com/w40/{iso2}.png"

        if len(self._logo_rel_cache) < 12000:
            self._logo_rel_cache[ck] = res_url
            self._logo_cache_dirty = True
        return res_url

    def resolve_clean_logo_rel(
        self,
        name: str,
        sport_type: int = 1,
        is_flag: bool = False,
        extra_names: Optional[List[str]] = None,
        sport_name: str = "",
    ) -> str:
        """Risolve il percorso relativo PNG dentro VAZN logos_clean replicando esattamente _local_pack_lookup di VAZN."""
        all_raw = [str(name or "").strip()] + [str(x or "").strip() for x in (extra_names or []) if str(x or "").strip()]
        all_raw = [x for x in all_raw if x]
        if not all_raw:
            return ""
        logos, root = self._ensure_logos()
        if logos is None or root is None:
            return ""

        sport_slug = self._sport_to_pack_slug(sport_type, sport_name)
        s_low = f"{sport_slug} {sport_name}".lower()
        is_individual = any(k in s_low for k in _INDIVIDUAL_SPORT_KEYWORDS)
        ck = ("flag" if is_flag else sport_slug or "any", *tuple(x.lower() for x in all_raw[:4]))
        cached = self._logo_rel_cache.get(ck)
        if cached is not None:
            return cached

        rel = ""
        try:
            if is_flag:
                for q in all_raw:
                    found = logos.flag(q, fuzzy=False)
                    rel = self._to_rel_posix(found, root)
                    if rel:
                        break
                if not rel:
                    rel = self._to_rel_posix(logos.flag(all_raw[0], fuzzy=True), root)
            else:
                cands = self._team_name_candidates(all_raw)
                # 1) Match veloce sport-scoped su teams (identico a VAZN _get_sport_team_map)
                if not is_individual and sport_slug:
                    smap = self._get_sport_team_map(logos, sport_slug)
                    if smap:
                        for c in cands:
                            cn = _norm_text(c)
                            hit_rel = smap.get(cn)
                            if hit_rel:
                                rel = self._to_rel_posix(hit_rel, root)
                                if rel:
                                    break
                            if len(cn) >= 4 and " " not in cn:
                                suffix_hits = [r for k, r in smap.items() if k.endswith(" " + cn)]
                                if len(suffix_hits) == 1:
                                    rel = self._to_rel_posix(suffix_hits[0], root)
                                    if rel:
                                        break

                # 2) Exact O(1) lookup su athletes/teams (e fallback incrociato)
                if not rel:
                    for c in cands:
                        if is_individual:
                            rel = self._to_rel_posix(logos.athlete(c, sport=sport_slug or None, fuzzy=False), root)
                            if not rel:
                                rel = self._to_rel_posix(logos.athlete(c, fuzzy=False), root)
                            if not rel:
                                rel = self._to_rel_posix(logos.team(c, sport=sport_slug or None, fuzzy=False), root)
                        else:
                            if sport_slug:
                                rel = self._to_rel_posix(logos.team(c, sport=sport_slug, fuzzy=False), root)
                            if not rel:
                                rel = self._to_rel_posix(logos.team(c, fuzzy=False), root)
                            if not rel:
                                rel = self._to_rel_posix(logos.athlete(c, fuzzy=False), root)
                        if rel:
                            break

                # 3) Se è una nazionale (es. Italia, Spagna, Francia U21), usa la bandiera da logos_clean/flags
                if not rel:
                    for c in cands[:3]:
                        rel = self._to_rel_posix(logos.flag(c, fuzzy=False), root)
                        if rel:
                            break

                # 4) Fuzzy match controllato sui primi 2 candidati
                if not rel:
                    for c in cands[:2]:
                        if is_individual:
                            rel = self._to_rel_posix(logos.athlete(c, fuzzy=True), root)
                        else:
                            rel = self._to_rel_posix(logos.team(c, sport=sport_slug or None, fuzzy=True), root)
                        if rel:
                            break
        except Exception:
            rel = ""

        if len(self._logo_rel_cache) < 12000:
            self._logo_rel_cache[ck] = rel
            self._logo_cache_dirty = True
        return rel

    def get_site_origin(self) -> str:
        try:
            eng = self._ensure_engine()
            origins = getattr(eng, "site_origins", None) or []
            if origins:
                return str(origins[0]).rstrip("/")
        except Exception:
            pass
        return "https://fctv33.live"

    def normalize_logo_url(self, raw_logo: Any) -> str:
        val = str(raw_logo or "").strip()
        if not val:
            return ""
        if val.startswith("clean:"):
            return val
        if val.startswith("//"):
            return "https:" + val
        if val.startswith("/"):
            return f"{self.get_site_origin()}{val}"
        if not val.startswith(("http://", "https://")) and "." in val.split("/")[0]:
            return f"https://{val}"
        return val

    def is_italian_match(self, raw: Dict[str, Any]) -> bool:
        """Usa il detector autorevole di VAZN (match_ranking.is_italian_match) + Serie A/B/C/D, atleti e squadre italiane senza falsi positivi esteri."""
        self._ensure_logos()
        if callable(self._vazn_is_italian_fn):
            try:
                if self._vazn_is_italian_fn(raw):
                    return True
            except Exception:
                pass

        home = raw.get("home") or {}
        away = raw.get("away") or {}
        home_raw = str(home.get("name") or "")
        away_raw = str(away.get("name") or "")
        title_raw = str(raw.get("event_title") or "")

        # 1) Tag (ITA) / [ITA] esplicito su atleti o titoli (Tennis, Motorsport, Ciclismo, ecc.)
        for txt in (home_raw, away_raw, title_raw):
            if txt and _ITA_TAG_RX.search(txt):
                return True

        # 2) Country della competizione (controlla country_name + country_all_names)
        country_parts = [_norm_text(raw.get("country_name") or "")] + [
            _norm_text(c) for c in (raw.get("country_all_names") or []) if c
        ]
        country_parts = [c for c in country_parts if c]
        is_italy_country = any(c in _ITALY_COUNTRIES for c in country_parts)
        is_intl_country = any(
            c in ("europe", "europa", "uefa", "world", "mondo", "international", "internazionale", "fifa")
            for c in country_parts
        )
        is_explicit_foreign_league = bool(country_parts) and not is_italy_country and not is_intl_country

        league_parts = [_norm_text(raw.get("league_name") or "")] + [
            _norm_text(lg) for lg in (raw.get("league_all_names") or []) if lg
        ]
        league_blob = " | ".join(p for p in league_parts if p)

        if is_italy_country:
            # Qualsiasi competizione domestica italiana (Serie A, B, C, D, Coppa Italia, Primavera, LBA, SuperLega, ecc.)
            if league_blob and any(
                _has_phrase(league_blob, ph)
                for ph in (
                    "serie a", "serie b", "serie c", "serie d", "coppa italia", "supercoppa",
                    "primavera", "eccellenza", "promozione", "lega pro", "lega basket", "lba",
                    "serie a1", "serie a2", "superlega", "campionato italiano",
                )
            ):
                return True
            # Escludi solo tornei globali ospitati in Italia (es. ATP Finals senza italiani), ma includi i campionati locali
            if not re.search(r"\b(?:atp|wta|itf|challenger|uefa|fifa|formula 1|f1|motogp|world cup)\b", league_blob):
                return True

        if not is_explicit_foreign_league and league_blob:
            for ph in _ITALY_LEAGUE_PHRASES:
                if ph in ("serie c", "serie d"):
                    # Per Serie C / Serie D senza country, richiedi riferimento italiano esplicito ("girone", "italia", "lega pro")
                    if _has_phrase(league_blob, ph) and (
                        "girone" in league_blob or "italia" in league_blob or "italy" in league_blob or "lega pro" in league_blob
                    ):
                        return True
                elif _has_phrase(league_blob, ph):
                    return True

        # 3) Controlla squadre / atleti (home, away) rispettando eventuale country estero esplicito della squadra
        def _side_is_explicit_foreign(side: Any) -> bool:
            if not isinstance(side, dict):
                return False
            sc = [_norm_text(side.get("country") or "")] + [
                _norm_text(x) for x in (side.get("country_all_names") or []) if x
            ]
            sc = [x for x in sc if x]
            if not sc:
                return False
            if any(x in _ITALY_COUNTRIES for x in sc):
                return False
            if any(x in ("europe", "europa", "world", "mondo", "international", "internazionale") for x in sc):
                return False
            return True

        for side in (home, away):
            if not isinstance(side, dict):
                continue
            if _side_is_explicit_foreign(side):
                continue
            side_names = [str(side.get("name") or "")] + [str(x) for x in (side.get("all_names") or []) if x]
            for raw_nm in side_names:
                n = _norm_text(raw_nm)
                if not n:
                    continue
                # Se la lega è esplicitamente estera (es. campionato albanese/brasiliano), non usare match su nomi corti generici
                if not is_explicit_foreign_league:
                    if n in _ITALIAN_EXACT_NAMES or n in self._catalog_italian_names:
                        return True
                    for ph in _ITALIAN_TEAM_PHRASES:
                        if _has_phrase(n, ph):
                            return True
                for ph in _ITALIAN_ATHLETE_PHRASES:
                    if _has_phrase(n, ph):
                        return True

        return False

    def _serialize_match(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        home = raw.get("home") or {}
        away = raw.get("away") or {}
        sport_type = int(raw.get("sport_type") or 1)
        sport_name = str(raw.get("sport_name") or "Sport")
        home_name = str(home.get("name") or "")
        away_name = str(away.get("name") or "")
        league_name = str(raw.get("league_name") or "")
        country_name = str(raw.get("country_name") or "")
        event_title = str(raw.get("event_title") or "")
        if not event_title:
            event_title = f"{home_name} - {away_name}".strip(" -") or f"Evento #{raw.get('match_id')}"

        home_all_names = [str(x) for x in (home.get("all_names") or []) if x]
        away_all_names = [str(x) for x in (away.get("all_names") or []) if x]
        country_all_names = [country_name] + [str(x) for x in (raw.get("country_all_names") or []) if x]
        home_countries = [str(home.get("country") or "")] + [str(x) for x in (home.get("country_all_names") or []) if x]
        away_countries = [str(away.get("country") or "")] + [str(x) for x in (away.get("country_all_names") or []) if x]

        # Bandiere nazionali VAZN (competizione + squadre/atleti)
        country_flag = self.resolve_flag_url(country_all_names) or self.normalize_logo_url(raw.get("country_logo"))
        home_flag = self.resolve_flag_url(home_countries, fallback_names=[home_name, *home_all_names])
        away_flag = self.resolve_flag_url(away_countries, fallback_names=[away_name, *away_all_names])

        # Loghi squadre/atleti da VAZN logos_clean (con fallback logo feed / bandiera per sport individuali)
        home_rel = self.resolve_clean_logo_rel(home_name, sport_type=sport_type, extra_names=home_all_names, sport_name=sport_name)
        away_rel = self.resolve_clean_logo_rel(away_name, sport_type=sport_type, extra_names=away_all_names, sport_name=sport_name)
        league_rel = self.resolve_clean_logo_rel(league_name, sport_type=sport_type, sport_name=sport_name)

        s_low = sport_name.lower()
        is_individual = any(k in s_low for k in _INDIVIDUAL_SPORT_KEYWORDS)
        home_logo = f"clean:{home_rel}" if home_rel else (self.normalize_logo_url(home.get("logo")) or (home_flag if is_individual else ""))
        away_logo = f"clean:{away_rel}" if away_rel else (self.normalize_logo_url(away.get("logo")) or (away_flag if is_individual else ""))
        league_logo = f"clean:{league_rel}" if league_rel else (self.normalize_logo_url(raw.get("league_logo")) or country_flag)

        # Evita duplicare la stessa identica bandiera sia come crest che come flag secondaria
        if home_flag and home_logo == home_flag:
            home_flag = ""
        if away_flag and away_logo == away_flag:
            away_flag = ""

        streams = raw.get("streams") or []
        return {
            "source": "sport",
            "match_id": int(raw.get("match_id") or 0),
            "sport_type": sport_type,
            "sport_name": sport_name,
            "league_name": league_name,
            "league_logo": league_logo,
            "country_name": country_name,
            "country_flag": country_flag,
            "event_title": event_title,
            "home_name": home_name,
            "home_logo": home_logo,
            "home_flag": home_flag,
            "home_score": raw.get("home_score"),
            "away_name": away_name,
            "away_logo": away_logo,
            "away_flag": away_flag,
            "away_score": raw.get("away_score"),
            "is_live": bool(raw.get("is_live")),
            "is_finished": bool(raw.get("is_finished")),
            "minute_str": str(raw.get("minute_str") or ""),
            "time_str": str(raw.get("time_str") or "--:--"),
            "date_str": str(raw.get("date_str") or ""),
            "match_date_ms": int(raw.get("match_date_ms") or 0),
            "has_stream": bool(raw.get("has_stream") or streams),
            "streams_count": len(streams),
            "hot": bool(raw.get("hot")),
            "is_italian": self.is_italian_match(raw),
        }

    def health(self) -> Dict[str, Any]:
        try:
            self._ensure_engine()
            _, logos_root = self._ensure_logos()
            suffix = " + logos_clean" if logos_root else ""
            return {"ok": True, "engine": f"VAZN FctvEngine{suffix}"}
        except Exception as exc:
            return {"ok": False, "engine": "VAZN FctvEngine", "error": str(exc)}

    def _build_full_snapshot(self, force: bool = False) -> Dict[str, Any]:
        try:
            eng = self._ensure_engine()
            counts, raw_matches = eng.fetch_all_catalog_matches(lang_id=8, include_schedule=True, force=force)
        except Exception as exc:
            raise SportAdapterError(f"Impossibile caricare gli eventi sportivi: {exc}") from exc

        with self._lock:
            for m in raw_matches:
                mid = int(m.get("match_id") or 0)
                if mid:
                    self._cached_matches[mid] = m

        ordered_raw = list(raw_matches)
        if callable(self._ranker_fn):
            try:
                ranked = self._ranker_fn(ordered_raw)
                if isinstance(ranked, list) and len(ranked) == len(ordered_raw):
                    ordered_raw = ranked
            except Exception:
                pass

        sports_seen: Dict[int, str] = {}
        serialized_all: List[Dict[str, Any]] = []
        for idx, m in enumerate(ordered_raw):
            st = int(m.get("sport_type") or 1)
            sn = str(m.get("sport_name") or "Sport")
            if st not in sports_seen:
                sports_seen[st] = sn
            is_ita = self.is_italian_match(m)
            ser = self._serialize_match(m)
            ser["is_italian"] = is_ita
            ser["_rank_idx"] = idx
            blob = str(m.get("search_blob") or "").lower()
            title_blob = (
                f"{(m.get('home') or {}).get('name', '')} "
                f"{(m.get('away') or {}).get('name', '')} "
                f"{m.get('league_name', '')} {m.get('event_title', '')}"
            ).lower()
            ser["_search_blob"] = f"{blob} {title_blob}".strip()
            serialized_all.append(ser)

        serialized_all.sort(
            key=lambda x: (
                0 if x["is_live"] else (1 if not x["is_finished"] else 2),
                x.get("_rank_idx", 999999),
                x["match_date_ms"] or 0,
            )
        )
        for rank_pos, x in enumerate(serialized_all):
            x["_canonical_order"] = rank_pos
            x.pop("_rank_idx", None)

        now_ts = int(time.time())
        sports = [{"sport_type": k, "name": v} for k, v in sorted(sports_seen.items())]
        snapshot = {
            "version": 1,
            "updated_at": now_ts,
            "live_updated_at": now_ts,
            "counts": counts or {},
            "sports": sports,
            "matches": serialized_all[:2500],
        }
        with self._swr_lock:
            self._swr_snapshot = snapshot
        self._save_swr_to_disk(snapshot)
        self._flush_logo_cache_to_disk()
        return snapshot

    def refresh_live_priority(self) -> Optional[Dict[str, Any]]:
        """Aggiorna con priorità punteggi, minuti e stato dei match LIVE (~0.9s) fondendoli nello snapshot SWR."""
        with self._swr_lock:
            snap = self._swr_snapshot
        if not isinstance(snap, dict) or not isinstance(snap.get("matches"), list):
            return None
        try:
            eng = self._ensure_engine()
            live_raw = eng.fetch_live_matches(sport_type=0, lang_id=8) or []
        except Exception:
            return snap
        if not isinstance(live_raw, list):
            return snap

        live_by_id: Dict[int, Dict[str, Any]] = {}
        with self._lock:
            for m in live_raw:
                if isinstance(m, dict):
                    mid = int(m.get("match_id") or 0)
                    if mid:
                        live_by_id[mid] = m
                        self._cached_matches[mid] = m

        with self._swr_lock:
            cur_snap = self._swr_snapshot
            if not isinstance(cur_snap, dict):
                return None
            existing_list = [dict(x) for x in (cur_snap.get("matches") or [])]
            seen_ids: Set[int] = set()
            for item in existing_list:
                mid = int(item.get("match_id") or 0)
                seen_ids.add(mid)
                raw_live = live_by_id.get(mid)
                if raw_live is not None:
                    streams = raw_live.get("streams") or []
                    item["is_live"] = True
                    item["is_finished"] = bool(raw_live.get("is_finished", False))
                    if raw_live.get("home_score") is not None:
                        item["home_score"] = raw_live.get("home_score")
                    if raw_live.get("away_score") is not None:
                        item["away_score"] = raw_live.get("away_score")
                    if raw_live.get("minute_str") is not None:
                        item["minute_str"] = str(raw_live.get("minute_str") or "")
                    if streams:
                        item["streams_count"] = len(streams)
                        item["has_stream"] = True
                elif item.get("is_live") and live_by_id:
                    # Se un match era live ma non compare più nell'endpoint live, segna non-live
                    item["is_live"] = False

            next_order = len(existing_list)
            for mid, raw_live in live_by_id.items():
                if mid not in seen_ids:
                    is_ita = self.is_italian_match(raw_live)
                    ser = self._serialize_match(raw_live)
                    ser["is_italian"] = is_ita
                    ser["_canonical_order"] = next_order
                    next_order += 1
                    ser["_search_blob"] = (
                        f"{str(raw_live.get('search_blob') or '')} "
                        f"{ser.get('home_name', '')} {ser.get('away_name', '')} "
                        f"{ser.get('league_name', '')} {ser.get('event_title', '')}"
                    ).lower().strip()
                    existing_list.append(ser)

            existing_list.sort(
                key=lambda x: (
                    0 if x.get("is_live") else (1 if not x.get("is_finished") else 2),
                    int(x.get("_canonical_order", 999999)),
                    int(x.get("match_date_ms") or 0),
                )
            )
            now_ts = int(time.time())
            new_snap = {
                **cur_snap,
                "live_updated_at": now_ts,
                "matches": existing_list[:2500],
            }
            self._swr_snapshot = new_snap

        self._save_swr_to_disk(new_snap)
        self._flush_logo_cache_to_disk()
        return new_snap

    def _trigger_background_refresh(self, need_full: bool = False) -> None:
        with self._swr_lock:
            if self._bg_refresh_running:
                return
            self._bg_refresh_running = True

        def _worker() -> None:
            try:
                # 1) Priorità assoluta ai punteggi e stati dei match LIVE (~0.9s)
                self.refresh_live_priority()
                # 2) Poi rivalidazione catalogo completo se scaduto
                if need_full:
                    self._build_full_snapshot(force=True)
            except Exception:
                pass
            finally:
                with self._swr_lock:
                    self._bg_refresh_running = False

        threading.Thread(target=_worker, daemon=True, name="scena-sport-swr-refresh").start()

    def prewarm(self) -> None:
        """Pre-riscalda in background indice loghi e cache SWR Sport all'avvio dell'app."""
        try:
            self._ensure_logos()
            now_ts = int(time.time())
            with self._swr_lock:
                snap = self._swr_snapshot
            if not isinstance(snap, dict) or (now_ts - int(snap.get("updated_at") or 0)) > self.SWR_FULL_REVALIDATE_SEC:
                self._build_full_snapshot(force=False)
            else:
                self.refresh_live_priority()
        except Exception:
            pass

    def get_cache_stats(self) -> Dict[str, Any]:
        logos_bytes = self._logo_cache_disk_path.stat().st_size if self._logo_cache_disk_path.is_file() else 0
        data_bytes = self._swr_disk_path.stat().st_size if self._swr_disk_path.is_file() else 0
        with self._swr_lock:
            logos_entries = len(self._logo_rel_cache)
            snap = self._swr_snapshot
            data_matches = len(snap.get("matches") or []) if isinstance(snap, dict) else 0
            updated_at = int((snap or {}).get("updated_at") or 0) if isinstance(snap, dict) else 0
            live_updated_at = int((snap or {}).get("live_updated_at") or updated_at) if isinstance(snap, dict) else 0
        return {
            "logos_lookup_bytes": logos_bytes,
            "logos_lookup_entries": logos_entries,
            "data_bytes": data_bytes,
            "data_matches": data_matches,
            "updated_at": updated_at,
            "live_updated_at": live_updated_at,
        }

    def clear_cache(self, target: str = "all") -> Dict[str, Any]:
        tgt = str(target or "all").strip().lower()
        if tgt in ("all", "logos"):
            with self._swr_lock:
                self._logo_rel_cache.clear()
                self._logo_cache_dirty = False
            try:
                if self._logo_cache_disk_path.is_file():
                    self._logo_cache_disk_path.unlink()
            except Exception:
                pass
        if tgt in ("all", "data"):
            with self._swr_lock:
                self._swr_snapshot = None
            with self._lock:
                self._cached_matches.clear()
            try:
                if self._swr_disk_path.is_file():
                    self._swr_disk_path.unlink()
            except Exception:
                pass
        return self.get_cache_stats()

    @staticmethod
    def _filter_snapshot(
        snapshot: Dict[str, Any],
        sport_type: Optional[int] = None,
        query: str = "",
        live_only: bool = False,
        italy_only: bool = False,
        from_cache: bool = False,
        is_stale: bool = False,
        refreshing: bool = False,
    ) -> Dict[str, Any]:
        q = str(query or "").strip().lower()
        filtered: List[Dict[str, Any]] = []
        italian_total = 0
        all_scope_total = 0

        for m in (snapshot.get("matches") or []):
            if live_only and not m.get("is_live"):
                continue
            st = int(m.get("sport_type") or 1)
            if sport_type is not None and sport_type > 0 and st != sport_type:
                continue
            if q:
                s_blob = str(m.get("_search_blob") or "").lower()
                if not s_blob:
                    s_blob = f"{m.get('home_name', '')} {m.get('away_name', '')} {m.get('league_name', '')} {m.get('event_title', '')}".lower()
                if q not in s_blob:
                    continue

            is_ita = bool(m.get("is_italian"))
            all_scope_total += 1
            if is_ita:
                italian_total += 1
            if italy_only and not is_ita:
                continue

            clean_m = {k: v for k, v in m.items() if not k.startswith("_")}
            filtered.append(clean_m)

        updated_at = int(snapshot.get("updated_at") or 0)
        live_updated_at = int(snapshot.get("live_updated_at") or updated_at)
        return {
            "ok": True,
            "counts": snapshot.get("counts") or {},
            "italian_count": italian_total,
            "all_count": all_scope_total,
            "sports": snapshot.get("sports") or [],
            "matches": filtered,
            "total": len(filtered),
            "updated_at": updated_at,
            "live_updated_at": live_updated_at,
            "from_cache": bool(from_cache),
            "is_stale": bool(is_stale),
            "refreshing": bool(refreshing),
        }

    def get_matches(
        self,
        sport_type: Optional[int] = None,
        query: str = "",
        live_only: bool = False,
        italy_only: bool = False,
        force: bool = False,
        live_refresh: bool = False,
    ) -> Dict[str, Any]:
        now_ts = int(time.time())
        with self._swr_lock:
            snap = self._swr_snapshot
            bg_running = self._bg_refresh_running

        if force:
            fresh_snap = self._build_full_snapshot(force=True)
            return self._filter_snapshot(
                fresh_snap,
                sport_type=sport_type,
                query=query,
                live_only=live_only,
                italy_only=italy_only,
                from_cache=False,
                is_stale=False,
                refreshing=False,
            )

        if live_refresh and isinstance(snap, dict):
            updated_snap = self.refresh_live_priority() or snap
            need_full = (now_ts - int(updated_snap.get("updated_at") or 0)) > self.SWR_FULL_REVALIDATE_SEC
            if need_full:
                self._trigger_background_refresh(need_full=True)
            return self._filter_snapshot(
                updated_snap,
                sport_type=sport_type,
                query=query,
                live_only=live_only,
                italy_only=italy_only,
                from_cache=True,
                is_stale=False,
                refreshing=self._bg_refresh_running,
            )

        if isinstance(snap, dict):
            age_full = max(0, now_ts - int(snap.get("updated_at") or 0))
            age_live = max(0, now_ts - int(snap.get("live_updated_at") or snap.get("updated_at") or 0))
            if age_full <= self.SWR_MAX_STALE_SEC:
                is_stale = age_live > self.SWR_FRESH_SEC
                if is_stale:
                    self._trigger_background_refresh(need_full=(age_full > self.SWR_FULL_REVALIDATE_SEC))
                return self._filter_snapshot(
                    snap,
                    sport_type=sport_type,
                    query=query,
                    live_only=live_only,
                    italy_only=italy_only,
                    from_cache=True,
                    is_stale=is_stale,
                    refreshing=bool(self._bg_refresh_running or is_stale),
                )

        # Nessuna cache SWR valida su disco/RAM: primo caricamento sincrono (salvato subito su disco per le aperture successive)
        try:
            fresh_snap = self._build_full_snapshot(force=False)
            return self._filter_snapshot(
                fresh_snap,
                sport_type=sport_type,
                query=query,
                live_only=live_only,
                italy_only=italy_only,
                from_cache=False,
                is_stale=False,
                refreshing=False,
            )
        except Exception:
            if isinstance(snap, dict):
                return self._filter_snapshot(
                    snap,
                    sport_type=sport_type,
                    query=query,
                    live_only=live_only,
                    italy_only=italy_only,
                    from_cache=True,
                    is_stale=True,
                    refreshing=False,
                )
            raise

    def get_match_details(self, match_id: int, sport_type: int = 1) -> Dict[str, Any]:
        """Extra VAZN: recupera dettagli evento, statistiche, cronaca live e formazioni."""
        eng = self._ensure_engine()
        mid = int(match_id)
        st_id = int(sport_type or 1)
        match_obj = None
        streams: List[Dict[str, Any]] = []
        try:
            match_obj, streams = eng.fetch_match_detail(mid, sport_type=st_id, lang_id=8)
        except Exception:
            with self._lock:
                match_obj = self._cached_matches.get(mid)

        events: List[Dict[str, Any]] = []
        stats: List[Dict[str, Any]] = []
        lineups: Dict[str, Any] = {}

        # Prova i metodi VAZN di statistiche/eventi/formazioni su FctvEngine o ProviderRegistry
        for attr_name, target in (
            ("fetch_match_events", "events"),
            ("fetch_match_incidents", "events"),
            ("fetch_match_stats", "stats"),
            ("fetch_match_statistics", "stats"),
            ("fetch_match_lineups", "lineups"),
        ):
            fn = getattr(eng, attr_name, None)
            if callable(fn):
                try:
                    res = fn(mid, sport_type=st_id)
                    if target == "events" and isinstance(res, list) and not events:
                        events = res[:60]
                    elif target == "stats" and isinstance(res, list) and not stats:
                        stats = res[:30]
                    elif target == "lineups" and isinstance(res, dict) and not lineups:
                        lineups = res
                except Exception:
                    pass

        # Fallback su sports_data.registry di VAZN se eventi/statistiche ancora vuoti
        if not events and not stats and isinstance(match_obj, dict):
            try:
                from sports_data.registry import ProviderRegistry  # type: ignore

                reg = ProviderRegistry({})
                snap = reg.fetch_match_snapshot(match_obj, force=False)
                if isinstance(snap, dict):
                    events = list(snap.get("events") or [])[:60]
                    stats = list(snap.get("stats") or [])[:30]
                    lineups = dict(snap.get("lineups") or {})
            except Exception:
                pass

        return {
            "ok": True,
            "match": self._serialize_match(match_obj) if isinstance(match_obj, dict) else None,
            "streams_count": len(streams or []),
            "events": events,
            "stats": stats,
            "lineups": lineups,
        }

    def extract_match_stream(
        self,
        match_id: int,
        sport_type: int = 1,
        stream_index: int = 0,
    ) -> Dict[str, Any]:
        eng = self._ensure_engine()
        try:
            match_obj, streams = eng.fetch_match_detail(int(match_id), sport_type=int(sport_type or 1), lang_id=8)
        except Exception:
            # Sessione HTTP VAZN potenzialmente scaduta dopo uso prolungato: ricrea engine e riprova 1 volta
            try:
                with self._lock:
                    self._engine = None
                eng = self._ensure_engine()
                match_obj, streams = eng.fetch_match_detail(int(match_id), sport_type=int(sport_type or 1), lang_id=8)
            except Exception as exc:
                raise SportAdapterError(f"Errore caricamento dettaglio evento #{match_id}: {exc}") from exc

        if not streams:
            with self._lock:
                cached = self._cached_matches.get(int(match_id))
            if cached and cached.get("streams"):
                streams = list(cached["streams"])
                match_obj = match_obj or cached

        if not streams:
            raise SportOfflineError("Nessun flusso live attualmente disponibile per questo evento.")

        idx = max(0, min(int(stream_index), len(streams) - 1))
        # Se l'utente apre il feed predefinito (0) e questo è offline/fallisce, prova automaticamente i feed successivi come VAZN
        candidate_indices = [idx]
        if int(stream_index) == 0 and len(streams) > 1:
            candidate_indices.extend(i for i in range(1, min(len(streams), 4)) if i != idx)

        proxy_url = direct_url = stream_kind = ""
        headers: Dict[str, Any] = {}
        last_exc: Optional[Exception] = None
        chosen_idx = idx
        for cand_i in candidate_indices:
            chosen = streams[cand_i]
            try:
                p_url, d_url, _cands, hdrs, _page_url, s_kind = eng.fetch_stream_playback_urls(
                    int(match_id),
                    int(sport_type or (match_obj or {}).get("sport_type") or 1),
                    chosen,
                )
                if p_url or d_url:
                    proxy_url, direct_url, headers, stream_kind = p_url, d_url, hdrs or {}, s_kind
                    chosen_idx = cand_i
                    break
            except Exception as exc:
                last_exc = exc
                continue
        else:
            raise SportOfflineError(f"Flusso evento attualmente offline o non riproducibile: {last_exc}")

        idx = chosen_idx

        serialized_match = self._serialize_match(match_obj) if match_obj else {
            "match_id": int(match_id),
            "sport_type": int(sport_type or 1),
            "event_title": f"Evento #{match_id}",
            "league_name": "",
            "is_live": True,
        }
        return {
            "ok": True,
            "source": "sport",
            "match": serialized_match,
            "stream_type": "hls" if str(stream_kind or "hls").lower() != "mp4" else "mp4",
            "upstream_url": str(proxy_url or direct_url),
            "referer": str((headers or {}).get("Referer") or ""),
            "origin": str((headers or {}).get("Origin") or ""),
            "stream_index": idx,
            "available_streams": [
                {
                    "index": i,
                    "label": str(s.get("name") or s.get("label") or f"Feed {i + 1}"),
                    "stream_id": s.get("stream_id"),
                }
                for i, s in enumerate(streams)
            ],
        }
