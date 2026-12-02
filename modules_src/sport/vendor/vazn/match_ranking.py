"""Authoritative Multi-Sport Match Importance & Popularity Ranking Engine for VAZN Top Matches.

Ranks matches by competition prestige, marquee club/player appeal, live status,
and implicit audience/broadcast demand (viewers, FCTV33 hot flag, stream count,
major broadcaster presence) WITHOUT exposing viewer counts in the UI.
"""

from __future__ import annotations

import math
import re
import time
import unicodedata
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _blob(values: Iterable[Any]) -> str:
    parts = [_norm(v) for v in values if v]
    return " | ".join(p for p in parts if p)


def _has_phrase(hay: str, phrase: str) -> bool:
    if not hay or not phrase:
        return False
    return re.search(rf"(?:^|[^a-z0-9]){re.escape(phrase)}(?:$|[^a-z0-9])", hay) is not None


def _any_phrase(hay: str, phrases: Iterable[str]) -> bool:
    return any(_has_phrase(hay, p) for p in phrases)


# Exclusion markers for youth / reserve / amateur / women lower-priority tiers
_YOUTH_RX = re.compile(
    r"(?:^|\b)(?:u\s?1[5-9]|u\s?2[0-3]|under\s?1[5-9]|under\s?2[0-3]|sub\s?1[5-9]|sub\s?2[0-3]|"
    r"primavera|youth|junior|juniors|junioren|juvenil|espoirs|reserve|reserves|development|"
    r"amateur|amateurs|oberliga|regionalliga|eccellenza|promozione|serie d|national league|"
    r"premier league 2|pl2|next pro|ii|b team|futuro)(?:\b|$)"
)
_WOMEN_RX = re.compile(
    r"(?:^|\b)(?:women|woman|womens|femminile|femenina|femenino|feminine|feminin|frauen|"
    r"damen|damer|vrouwen|ladies|girls|wsl|nwsl|wnba|wta)(?:\b|$)"
)
_FOOTBALL_WOMEN_RX = re.compile(
    r"(?:^|\b)(?:women|woman|womens|femminile|femenina|femenino|feminine|feminin|frauen|"
    r"damen|damer|vrouwen|ladies|girls|wsl|nwsl)(?:\b|$)"
)

_NON_UEFA_CONFED_RX = re.compile(
    r"(?:^|\b)(?:caf|afc|concacaf|ofc|africa|african|asia|asian|oceania|arab|gulf|asean|caribbean)(?:\b|$)"
)

# Country helpers (multilingual EN / IT / ES / DE / FR)
_COUNTRY_ENG = ("england", "inghilterra", "uk", "united kingdom", "gran bretagna", "great britain")
_COUNTRY_ITA = ("italy", "italia", "italien", "italie")
_COUNTRY_ESP = ("spain", "spagna", "espana", "spanien", "espagne")
_COUNTRY_GER = ("germany", "germania", "deutschland", "allemagne", "alemania")
_COUNTRY_FRA = ("france", "francia", "frankreich")
_COUNTRY_POR = ("portugal", "portogallo")
_COUNTRY_NED = ("netherlands", "olanda", "paesi bassi", "holland", "niederlande", "pays bas")
_COUNTRY_BRA = ("brazil", "brasile", "brasil", "brasilien", "bresil")
_COUNTRY_ARG = ("argentina", "argentine", "argentinien")
_COUNTRY_TUR = ("turkey", "turchia", "turkiye", "turkei", "turquie")
_COUNTRY_SCO = ("scotland", "scozia", "schottland", "ecosse")
_COUNTRY_BEL = ("belgium", "belgio", "belgien", "belgique")
_COUNTRY_KSA = ("saudi arabia", "arabia saudita", "saudi")
_COUNTRY_USA = ("usa", "united states", "stati uniti")
_COUNTRY_MEX = ("mexico", "messico", "mexiko", "mexique")
_COUNTRY_AUT = ("austria", "osterreich", "autriche")
_COUNTRY_SUI = ("switzerland", "svizzera", "schweiz", "suisse")
_COUNTRY_GRE = ("greece", "grecia", "griechenland", "grece")
_COUNTRY_EUR_INTL = ("europe", "europa", "uefa", "world", "mondo", "internazionale", "international", "fifa")

# =====================================================================
# ELITE FOOTBALL CLUBS & NATIONAL TEAMS (precise phrase matching)
# =====================================================================
_CLUB_TIER_S = (
    "real madrid", "barcelona", "fc barcelona", "barcellona",
    "manchester city", "man city", "liverpool", "arsenal", "chelsea",
    "manchester united", "man utd", "man united",
    "bayern munich", "bayern munchen", "bayern monaco", "fc bayern",
    "paris saint germain", "paris sg", "psg",
    "inter milan", "fc internazionale", "internazionale milano", "inter milano",
    "ac milan", "juventus", "napoli", "ssc napoli", "as roma",
    "atletico madrid", "atletico de madrid",
    "borussia dortmund", "bvb",
)

# Exact-name only tokens that could collide as substrings (e.g. "inter" vs "inter turku", "milan" vs "inter milan", "roma" vs "romania")
_CLUB_TIER_S_EXACT = {"inter", "milan", "roma", "juve", "barca", "bayern", "chelsea", "arsenal", "liverpool", "napoli"}

_CLUB_TIER_A = (
    "tottenham", "tottenham hotspur", "spurs", "newcastle", "newcastle united", "aston villa", "west ham",
    "bayer leverkusen", "rb leipzig", "lipsia", "eintracht frankfurt", "stuttgart", "vfb stuttgart",
    "lazio", "ss lazio", "atalanta", "fiorentina", "bologna", "torino",
    "olympique marseille", "marseille", "marsiglia", "olympique lyon", "lyon", "lione", "monaco", "as monaco", "lille",
    "benfica", "sl benfica", "fc porto", "porto", "sporting cp", "sporting lisbon", "sporting lisbona",
    "ajax", "psv", "psv eindhoven", "feyenoord",
    "sevilla", "siviglia", "real betis", "betis", "villarreal", "athletic bilbao", "athletic club", "real sociedad", "valencia",
    "galatasaray", "fenerbahce", "besiktas", "celtic", "rangers",
    "boca juniors", "river plate", "flamengo", "palmeiras", "corinthians", "santos", "sao paulo",
    "al nassr", "al hilal", "al ittihad", "inter miami",
)

_NATIONAL_TIER_S = (
    "italy", "italia", "spain", "spagna", "france", "francia", "england", "inghilterra",
    "germany", "germania", "argentina", "brazil", "brasile", "portugal", "portogallo",
    "netherlands", "olanda", "paesi bassi", "belgium", "belgio", "croatia", "croazia",
    "uruguay", "colombia",
)

_TENNIS_STARS = (
    "sinner", "alcaraz", "djokovic", "zverev", "medvedev", "fritz", "ruud", "rublev",
    "de minaur", "tsitsipas", "musetti", "berrettini", "draper", "rune", "shelton", "paul",
    "sabalenka", "swiatek", "gauff", "paolini", "rybakina", "pegula", "keys", "zheng", "andreeva",
)

_TOP_BROADCASTERS_RX = re.compile(
    r"\b(?:dazn|sky|tnt|bt\s*sport|prime\s*video|amazon|bein|espn|canal\+|movistar|eurosport|paramount|peacock|fox|nbc|cbs|abc|viaplay)\b",
    re.I,
)


def _team_tier_score(team_dict: Optional[Dict[str, Any]], is_national_comp: bool = False) -> int:
    if not isinstance(team_dict, dict):
        return 0
    raw_names = [team_dict.get("name", "")] + list(team_dict.get("all_names") or [])
    norm_names = [_norm(n) for n in raw_names if n]
    if not norm_names:
        return 0
    # Never boost youth/women reserve squads as first-team giants
    joined = " | ".join(norm_names)
    if _YOUTH_RX.search(joined) or _FOOTBALL_WOMEN_RX.search(joined):
        return 0

    if is_national_comp:
        for nm in norm_names:
            if nm in _NATIONAL_TIER_S:
                return 140
        return 0

    for nm in norm_names:
        if nm in _CLUB_TIER_S_EXACT:
            return 150
    if _any_phrase(joined, _CLUB_TIER_S):
        return 150
    if _any_phrase(joined, _CLUB_TIER_A):
        return 85
    return 0


def _football_league_score(league_blob: str, country_blob: str) -> Tuple[int, bool]:
    """Return (league_tier_score, is_national_team_competition) for football."""
    is_youth = bool(_YOUTH_RX.search(league_blob))
    is_women = bool(_FOOTBALL_WOMEN_RX.search(league_blob))
    is_non_uefa = bool(_NON_UEFA_CONFED_RX.search(league_blob) or _NON_UEFA_CONFED_RX.search(country_blob))

    base = 150
    is_national = False

    # --- TIER 1: World / UEFA Flagship Competitions ---
    if _any_phrase(league_blob, ("fifa world cup", "coppa del mondo", "mondiali", "world cup")) and not _any_phrase(
        league_blob, ("club world cup", "mondiale per club", "qualif", "qualificazioni", "beach", "futsal")
    ):
        base, is_national = 1150, True
    elif _any_phrase(league_blob, ("uefa champions league", "champions league", "lega dei campioni", "liga de campeones")) and not is_non_uefa:
        base = 1080
    elif _any_phrase(league_blob, ("uefa euro", "european championship", "europei", "copa america")) and not _any_phrase(
        league_blob, ("qualif", "qualificazioni", "futsal")
    ):
        base, is_national = 1060, True
    elif _any_phrase(league_blob, ("uefa europa league", "europa league")) and not is_non_uefa:
        base = 960
    # --- TIER 2: Big 5 European Domestic Leagues (strictly country-verified!) ---
    elif _has_phrase(league_blob, "premier league") and _any_phrase(country_blob, _COUNTRY_ENG) and not _any_phrase(
        league_blob, ("premier league 2", "cup", "international", "asia")
    ):
        base = 920
    elif _has_phrase(league_blob, "serie a") and _any_phrase(country_blob, _COUNTRY_ITA) and not _any_phrase(
        league_blob, ("serie a2", "coppa")
    ):
        base = 910
    elif (
        _any_phrase(league_blob, ("la liga", "laliga", "primera division", "laliga ea sports"))
        and _any_phrase(country_blob, _COUNTRY_ESP)
        and not _any_phrase(league_blob, ("laliga 2", "la liga 2", "hypermotion", "segunda", "rfef"))
    ):
        base = 910
    elif (
        _has_phrase(league_blob, "bundesliga")
        and _any_phrase(country_blob, _COUNTRY_GER)
        and not _any_phrase(league_blob, ("2 bundesliga", "3 bundesliga", "2 liga", "3 liga", "regionalliga"))
    ):
        base = 890
    elif (
        _has_phrase(league_blob, "ligue 1")
        and _any_phrase(country_blob, _COUNTRY_FRA)
        and not _any_phrase(league_blob, ("ligue 2", "national"))
    ):
        base = 870
    # --- TIER 2B: UEFA Conference / Nations / Club World Cup / Libertadores / Major Qualifiers ---
    elif _any_phrase(league_blob, ("conference league", "uefa europa conference")) and not is_non_uefa:
        base = 860
    elif _any_phrase(league_blob, ("nations league", "uefa nations league")) and not is_non_uefa:
        base, is_national = 860, True
    elif _any_phrase(league_blob, ("club world cup", "mondiale per club", "uefa super cup", "supercoppa uefa")):
        base = 860
    elif _any_phrase(league_blob, ("copa libertadores", "libertadores")):
        base = 840
    elif _any_phrase(league_blob, ("world cup qualif", "qualificazioni mondiali", "euro qualif", "qualificazioni europei")):
        base, is_national = (820 if not is_non_uefa else 620), True
    # --- TIER 3A: Top-5 Domestic Cups & Supercups ---
    elif _any_phrase(league_blob, ("fa cup", "coppa italia", "copa del rey", "dfb pokal", "coupe de france")):
        base = 810
    elif _any_phrase(
        league_blob,
        ("efl cup", "carabao cup", "league cup", "supercoppa italiana", "supercopa de espana", "community shield", "dfl supercup", "trophee des champions"),
    ):
        base = 780
    # --- TIER 3B: Strong National Leagues & Continental Cups ---
    elif _any_phrase(league_blob, ("serie a", "brasileirao")) and _any_phrase(country_blob, _COUNTRY_BRA):
        base = 740
    elif _any_phrase(league_blob, ("primeira liga", "liga portugal", "liga nos")) and _any_phrase(country_blob, _COUNTRY_POR):
        base = 735
    elif _has_phrase(league_blob, "eredivisie") and _any_phrase(country_blob, _COUNTRY_NED):
        base = 730
    elif _has_phrase(league_blob, "championship") and _any_phrase(country_blob, _COUNTRY_ENG):
        base = 720
    elif _has_phrase(league_blob, "serie b") and _any_phrase(country_blob, _COUNTRY_ITA):
        base = 710
    elif _any_phrase(league_blob, ("saudi pro league", "pro league", "roshn saudi")) and _any_phrase(country_blob, _COUNTRY_KSA):
        base = 700
    elif _any_phrase(league_blob, ("major league soccer", "mls")) and _any_phrase(country_blob, _COUNTRY_USA):
        base = 695
    elif _any_phrase(league_blob, ("liga profesional", "primera division", "torneo betano", "copa de la liga")) and _any_phrase(country_blob, _COUNTRY_ARG):
        base = 690
    elif _any_phrase(league_blob, ("super lig", "superlig")) and _any_phrase(country_blob, _COUNTRY_TUR):
        base = 685
    elif _any_phrase(league_blob, ("premiership", "scottish premiership")) and _any_phrase(country_blob, _COUNTRY_SCO):
        base = 670
    elif _any_phrase(league_blob, ("pro league", "jupiler pro league", "first division a")) and _any_phrase(country_blob, _COUNTRY_BEL):
        base = 665
    elif _any_phrase(league_blob, ("copa sudamericana", "sudamericana")):
        base = 660
    # --- TIER 4: Secondary European / Strong Global Leagues ---
    elif _any_phrase(league_blob, ("2 bundesliga", "2 liga")) and _any_phrase(country_blob, _COUNTRY_GER):
        base = 560
    elif _any_phrase(league_blob, ("laliga 2", "la liga 2", "segunda division", "hypermotion")) and _any_phrase(country_blob, _COUNTRY_ESP):
        base = 555
    elif _has_phrase(league_blob, "ligue 2") and _any_phrase(country_blob, _COUNTRY_FRA):
        base = 540
    elif _has_phrase(league_blob, "liga mx") and _any_phrase(country_blob, _COUNTRY_MEX):
        base = 540
    elif _any_phrase(league_blob, ("caf champions league", "afc champions league", "concacaf champions", "lega dei campioni caf", "lega dei campioni afc")):
        base = 520
    elif _has_phrase(league_blob, "bundesliga") and _any_phrase(country_blob, _COUNTRY_AUT):
        base = 510
    elif _has_phrase(league_blob, "super league") and _any_phrase(country_blob, _COUNTRY_SUI):
        base = 500
    elif _has_phrase(league_blob, "super league") and _any_phrase(country_blob, _COUNTRY_GRE):
        base = 500
    elif _any_phrase(league_blob, ("j1 league", "j league", "k league 1", "a league", "ekstraklasa", "superliga")):
        base = 460
    elif _any_phrase(league_blob, ("international friendly", "amichevole internazionale", "amichevoli internazionali", "friendlies")):
        base, is_national = 440, True
    elif _any_phrase(league_blob, ("serie c", "league one", "league two")):
        base = 340

    if is_youth:
        base = max(20, base - 380)
    if is_women:
        base = max(40, base - 260)
    return base, is_national


def _other_sport_league_score(sport_type: int, league_blob: str, country_blob: str, match: Dict[str, Any]) -> int:
    is_youth = bool(_YOUTH_RX.search(league_blob))
    base = 220

    if sport_type == 2:  # Basket
        if _has_phrase(league_blob, "nba") and not _any_phrase(league_blob, ("wnba", "g league", "summer")):
            base = 960
        elif _any_phrase(league_blob, ("fiba world cup", "eurobasket", "olympic")):
            base = 910
        elif _any_phrase(league_blob, ("euroleague", "eurolega")) and not _has_phrase(league_blob, "women"):
            base = 880
        elif _has_phrase(league_blob, "ncaa"):
            base = 760
        elif _any_phrase(league_blob, ("eurocup", "champions league", "serie a", "lega basket", "lba", "acb", "liga endesa")):
            base = 710
        elif _has_phrase(league_blob, "wnba"):
            base = 620
        elif _any_phrase(league_blob, ("bbl", "pro a", "betclic", "bsl", "vtb", "aba league", "nbl")):
            base = 540
    elif sport_type == 3:  # Tennis
        if _any_phrase(league_blob, ("australian open", "roland garros", "french open", "wimbledon", "us open")):
            base = 980
        elif _any_phrase(league_blob, ("atp finals", "wta finals", "nitto atp")):
            base = 920
        elif _any_phrase(league_blob, ("masters 1000", "atp 1000", "wta 1000", "indian wells", "miami open", "monte carlo", "madrid open", "internazionali", "rome", "roma", "canada", "cincinnati", "shanghai", "paris masters")):
            base = 840
        elif _any_phrase(league_blob, ("davis cup", "coppa davis", "billie jean king", "united cup", "laver cup")):
            base = 770
        elif _any_phrase(league_blob, ("atp 500", "wta 500")):
            base = 720
        elif _any_phrase(league_blob, ("atp 250", "wta 250", "atp", "wta")):
            base = 620
        elif _has_phrase(league_blob, "challenger"):
            base = 420
        elif _has_phrase(league_blob, "itf"):
            base = 200
        # Tennis star bonus
        h_n = _norm((match.get("home") or {}).get("name", ""))
        a_n = _norm((match.get("away") or {}).get("name", ""))
        s_h = 120 if _any_phrase(h_n, _TENNIS_STARS) else 0
        s_a = 120 if _any_phrase(a_n, _TENNIS_STARS) else 0
        base += s_h + s_a + (100 if (s_h and s_a) else 0)
    elif sport_type == 7:  # Motorsport
        if _any_phrase(league_blob, ("formula 1", "f1", "grand prix")):
            base = 980
        elif _has_phrase(league_blob, "motogp"):
            base = 920
        elif _any_phrase(league_blob, ("wec", "le mans", "wrc", "indycar", "nascar", "formula e", "superbike", "wsbk")):
            base = 740
        elif _any_phrase(league_blob, ("formula 2", "f2", "formula 3", "f3", "moto2", "moto3")):
            base = 620
    elif sport_type == 9:  # Football USA
        base = 950 if _has_phrase(league_blob, "nfl") else (760 if _has_phrase(league_blob, "ncaa") else 400)
    elif sport_type == 11:  # Hockey
        base = 920 if _has_phrase(league_blob, "nhl") else (700 if _any_phrase(league_blob, ("khl", "shl", "champions hockey", "iihf")) else 380)
    elif sport_type == 4:  # Baseball
        base = 900 if _has_phrase(league_blob, "mlb") else (620 if _any_phrase(league_blob, ("npb", "kbo")) else 340)
    elif sport_type == 14:  # Combattimento
        base = 920 if _any_phrase(league_blob, ("ufc", "boxing", "wbc", "wba", "ibf", "wbo")) else 540
    elif sport_type == 8:  # Rugby
        base = 880 if _any_phrase(league_blob, ("six nations", "sei nazioni", "world cup", "champions cup", "rugby championship", "top 14", "urc", "premiership")) else 420
    elif sport_type == 6:  # Cricket
        base = 880 if _any_phrase(league_blob, ("ipl", "world cup", "ashes", "test", "t20", "odi")) else 420
    elif sport_type == 13:  # Pallavolo
        base = 820 if _any_phrase(league_blob, ("champions league", "superlega", "vnl", "nations league", "serie a1", "world championship")) else 380
    elif sport_type == 15:  # Ciclismo
        base = 900 if _any_phrase(league_blob, ("tour de france", "giro d italia", "vuelta", "uci worldtour", "milano sanremo", "paris roubaix")) else 520
    elif sport_type == 17:  # Golf
        base = 860 if _any_phrase(league_blob, ("masters", "pga", "us open", "open championship", "ryder cup", "dp world tour")) else 420
    elif sport_type == 18:  # Freccette
        base = 800 if _any_phrase(league_blob, ("pdc", "premier league", "world championship")) else 360

    if is_youth:
        base = max(40, base - 300)
    return base


def compute_match_importance_score(
    match: Dict[str, Any],
    cached_streams: Optional[List[Dict[str, Any]]] = None,
) -> float:
    """Compute a deterministic popularity/importance score for Top Matches ordering.

    Higher score = more important / higher expected audience.
    Viewer numbers are strictly used internally as ranking signals and NEVER rendered.
    """
    st_type = int(match.get("sport_type") or 0)
    league_blob = _blob([match.get("league_name", ""), *(match.get("league_all_names") or [])])
    country_blob = _blob([match.get("country_name", ""), *(match.get("country_all_names") or [])])

    if st_type == 1:
        score, is_national = _football_league_score(league_blob, country_blob)
        h_bonus = _team_tier_score(match.get("home"), is_national_comp=is_national)
        a_bonus = _team_tier_score(match.get("away"), is_national_comp=is_national)
        score += h_bonus + a_bonus
        # Marquee clash / derby bonus when BOTH sides are major teams
        if h_bonus >= 140 and a_bonus >= 140:
            score += 180
        elif h_bonus >= 85 and a_bonus >= 85:
            score += 95
    else:
        score = _other_sport_league_score(st_type, league_blob, country_blob, match)

    # Implicit audience & broadcast demand signals (NOT displayed in UI)
    viewers_num = int(match.get("viewers_num") or 0)
    if viewers_num > 0:
        score += min(240, int(math.log10(max(1, viewers_num)) * 55))

    if match.get("hot"):
        score += 130

    streams = cached_streams if cached_streams is not None else (match.get("streams") or [])
    n_streams = len(streams)
    if n_streams > 0:
        score += min(140, n_streams * 16)
        brands = set()
        for s in streams:
            raw = f"{s.get('full_name') or ''} {s.get('name') or ''}"
            for hit in _TOP_BROADCASTERS_RX.findall(raw):
                brands.add(hit.lower())
        score += min(60, len(brands) * 15)
    elif match.get("has_stream"):
        score += 25

    has_data = match.get("has_data") or {}
    if isinstance(has_data, dict):
        rich = sum(1 for k in ("lineup", "odds", "teamStats", "standing", "event") if has_data.get(k))
        score += rich * 6

    # Live boost: elevates live matches of comparable prestige without letting minor live games beat UCL/Big-5
    if match.get("is_live") and not match.get("is_finished"):
        score += 110

    return float(score)


def rank_top_matches(
    matches: Iterable[Dict[str, Any]],
    host_detail_cache: Optional[Dict[Any, List[Dict[str, Any]]]] = None,
) -> List[Dict[str, Any]]:
    """Return matches sorted descending by importance/popularity, then live, then earliest kickoff."""
    cache = host_detail_cache or {}

    def _sort_key(m: Dict[str, Any]):
        mid = m.get("match_id")
        sc = compute_match_importance_score(m, cached_streams=cache.get(mid))
        return (-sc, not bool(m.get("is_live")), int(m.get("match_date_ms") or 0), int(mid or 0))

    return sorted(list(matches), key=_sort_key)


def select_featured_dont_miss_match(
    matches: Iterable[Dict[str, Any]],
    is_favorite_fn: Optional[Callable[[Dict[str, Any]], bool]] = None,
    now_ms: Optional[int] = None,
    host_detail_cache: Optional[Dict[Any, List[Dict[str, Any]]]] = None,
) -> Optional[Dict[str, Any]]:
    """Select the single featured match for Home's 'Da non perdere!' spotlight card.

    Window: matches that are currently LIVE or starting within the next 24 hours.
    Priority 1: matches involving a favorite team, favorite nation, or favorite match ID
                (ranked by league/match importance + live priority if multiple qualify).
    Priority 2: highest-importance league/matchup in the live/24h window.
    """
    cache = host_detail_cache or {}
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    horizon_ms = cur_ms + 24 * 3600 * 1000
    past_grace_ms = cur_ms - 3 * 3600 * 1000

    active_pool: List[Dict[str, Any]] = []
    fallback_pool: List[Dict[str, Any]] = []
    for m in matches or ():
        if not isinstance(m, dict) or m.get("is_finished"):
            continue
        is_live = bool(m.get("is_live"))
        dt_ms = int(m.get("match_date_ms") or 0)
        if is_live or (dt_ms > 0 and past_grace_ms <= dt_ms <= horizon_ms):
            active_pool.append(m)
        else:
            fallback_pool.append(m)

    pool = active_pool if active_pool else fallback_pool
    if not pool:
        return None

    def _rank_key(m: Dict[str, Any]):
        mid = m.get("match_id")
        sc = compute_match_importance_score(m, cached_streams=cache.get(mid))
        return (-sc, not bool(m.get("is_live")), int(m.get("match_date_ms") or 0), int(mid or 0))

    if callable(is_favorite_fn):
        fav_candidates = []
        for m in pool:
            try:
                if is_favorite_fn(m):
                    fav_candidates.append(m)
            except Exception:
                continue
        if fav_candidates:
            fav_candidates.sort(key=_rank_key)
            return fav_candidates[0]

    pool.sort(key=_rank_key)
    return pool[0]


# =====================================================================
# ITALIAN MATCH DETECTOR ("Italia" filter — National teams, Italian clubs,
# Italian athletes, and Italian domestic competitions across all sports)
# =====================================================================
_IT_DOMESTIC_LEAGUES = (
    "serie a", "serie b", "serie c", "serie d",
    "coppa italia", "supercoppa italiana", "primavera",
    "lega basket", "lba", "serie a2", "superlega", "serie a1",
    "campionato italiano", "eccellenza",
)

_GLOBAL_TOUR_HOSTED_RX = re.compile(
    r"(?:^|\b)(?:atp|wta|itf|challenger|uefa|fifa|champions league|europa league|conference league|"
    r"euroleague|eurocup|fiba|world cup|olympic|formula 1|f1|motogp|wrc|wec|giro d italia|"
    r"grand prix|masters 1000|internazionali|davis cup|billie jean king|united cup|six nations|sei nazioni)(?:\b|$)"
)

_IT_NATIONAL_EXACT = {
    "italy", "italia", "italien", "italie",
    "italy w", "italia w", "italy women", "italia femminile",
    "italy u23", "italy u21", "italy u20", "italy u19", "italy u18", "italy u17",
    "italia u23", "italia u21", "italia u20", "italia u19", "italia u18", "italia u17",
    "azzurri", "italbasket", "italvolley", "italrugby",
}

_IT_CLUBS_EXACT = {
    # Calcio (short names that need exact matching to avoid foreign collisions like Inter Miami / Romania)
    "inter", "milan", "roma", "juve", "juventus", "napoli", "lazio", "atalanta", "fiorentina",
    "bologna", "torino", "udinese", "genoa", "cagliari", "empoli", "lecce", "parma", "verona",
    "como", "venezia", "monza", "sassuolo", "sampdoria", "palermo", "bari", "cremonese", "pisa",
    "spezia", "salernitana", "frosinone", "brescia", "catanzaro", "cesena", "modena", "reggiana",
    "cosenza", "cittadella", "mantova", "carrarese", "sudtirol", "catania", "vicenza", "padova",
    "perugia", "pescara", "ternana", "benevento", "avellino", "spal", "ascoli", "novara", "triestina",
    "livorno", "ancona", "feralpisalo", "lecco", "pordenone", "reggina", "crotone", "foggia",
    # Basket / Volley / Rugby short names
    "tortona", "derthona", "scafati", "pistoia", "cremona", "trapani", "cantu", "varese", "treviso",
    "trento", "sassari", "conegliano", "scandicci", "piacenza", "civitanova", "chieri", "bergamo",
    "benetton", "zebre", "ferrari", "ducati", "aprilia",
}

_IT_CLUBS_PHRASES = (
    # Calcio
    "inter milan", "fc internazionale", "internazionale milano", "inter milano",
    "ac milan", "as roma", "ss lazio", "ssc napoli", "juventus fc", "juventus next gen",
    "hellas verona", "atalanta bc", "acf fiorentina", "bologna fc", "torino fc", "udinese calcio",
    "genoa cfc", "cagliari calcio", "empoli fc", "us lecce", "parma calcio", "como 1907",
    "venezia fc", "ac monza", "us sassuolo", "uc sampdoria", "palermo fc", "ssc bari",
    "us cremonese", "pisa sc", "spezia calcio", "us salernitana", "frosinone calcio",
    "brescia calcio", "us catanzaro", "cesena fc", "modena fc", "ac reggiana", "juve stabia",
    "fc sudtirol", "lr vicenza", "calcio padova", "ac perugia", "pescara calcio", "ternana calcio",
    "benevento calcio", "us avellino", "milan futuro",
    # Basket
    "olimpia milano", "armani milano", "ea7 emporio armani", "virtus bologna", "virtus segafredo",
    "reyer venezia", "umana reyer", "aquila trento", "dolomiti energia trento", "germani brescia",
    "dinamo sassari", "banco di sardegna", "pallacanestro reggiana", "unahotels reggio emilia",
    "bertram derthona", "derthona basket", "pallacanestro trieste", "pallacanestro varese",
    "napoli basket", "nutribullet treviso", "givova scafati", "estra pistoia", "vanoli cremona",
    "trapani shark", "pallacanestro cantu", "fortitudo bologna",
    # Volley
    "sir safety perugia", "sir susa vim perugia", "trentino volley", "itas trentino",
    "lube civitanova", "cucine lube", "gas sales piacenza", "allianz milano", "vero volley",
    "modena volley", "verona volley", "imoco conegliano", "prosecco doc imoco",
    "savino del bene scandicci", "igor gorgonzola novara", "reale mutua chieri",
    "busto arsizio", "uyba", "volley bergamo", "vallefoglia", "il bisonte firenze",
    # Rugby & Motorsport
    "benetton rugby", "benetton treviso", "zebre parma", "scuderia ferrari", "ducati lenovo",
    "aprilia racing", "af corse", "prema racing",
    # Italian star athletes (Tennis / Motorsport)
    "jannik sinner", "lorenzo musetti", "matteo berrettini", "flavio cobolli", "matteo arnaldi",
    "lorenzo sonego", "luciano darderi", "luca nardi", "fabio fognini", "mattia bellucci",
    "francesco passaro", "andrea vavassori", "simone bolelli", "jasmine paolini",
    "elisabetta cocciaretto", "lucia bronzetti", "sara errani", "martina trevisan",
    "lucrezia stefanini", "francesco bagnaia", "enea bastianini", "marco bezzecchi",
    "franco morbidelli", "fabio di giannantonio", "luca marini", "kimi antonelli", "andrea kimi antonelli",
)

_NON_ITALIAN_FOREIGN_CLUB_OVERRIDES = (
    "inter miami", "inter turku", "inter escaldes", "inter club d escaldes",
    "inter bratislava", "inter zapresic", "inter baku", "inter limeira", "inter de limeira",
    "internacional", "sc internacional", "romania", "fc roma", "real bologna",
)


def _team_is_italian(team_dict: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(team_dict, dict):
        return False
    c_blob = _blob([team_dict.get("country", ""), *(team_dict.get("country_all_names") or [])])
    if c_blob:
        if _any_phrase(c_blob, _COUNTRY_ITA):
            return True
        # Explicit non-Italian country on team -> cannot be an Italian club/athlete
        # (ignore generic "international"/"europe"/"world")
        if not _any_phrase(c_blob, _COUNTRY_EUR_INTL):
            return False

    raw_names = [team_dict.get("name", "")] + list(team_dict.get("all_names") or [])
    norm_names = [_norm(n) for n in raw_names if n]
    if not norm_names:
        return False
    joined = " | ".join(norm_names)

    # Guard known foreign false-friends (e.g. Inter Miami, Inter Turku, Internacional Brazil, Romania)
    if _any_phrase(joined, _NON_ITALIAN_FOREIGN_CLUB_OVERRIDES):
        return False

    for nm in norm_names:
        if nm in _IT_NATIONAL_EXACT or nm in _IT_CLUBS_EXACT:
            return True
        if re.match(r"^(?:italy|italia)(?:\s+(?:u\d+|w|women|femminile|xi|b|a))?$", nm):
            return True

    if _any_phrase(joined, _IT_CLUBS_PHRASES):
        return True
    return False


def is_italian_match(match: Dict[str, Any]) -> bool:
    """Return True if the match involves Italy (national team), any Italian club/athlete,
    or belongs to an Italian domestic league/cup."""
    if not isinstance(match, dict):
        return False

    # 1. Home or Away team is Italy or an Italian club/athlete
    if _team_is_italian(match.get("home")) or _team_is_italian(match.get("away")):
        return True

    # 2. Event title mentions Italy / Italian entity (single-participant or motorsport events)
    ev_title = _norm(match.get("event_title", ""))
    if ev_title and not _any_phrase(ev_title, _NON_ITALIAN_FOREIGN_CLUB_OVERRIDES):
        if _any_phrase(ev_title, ("italy", "italia", "coppa italia", "supercoppa italiana", "serie a", "serie b")):
            if _any_phrase(ev_title, ("italy", "italia")) or _any_phrase(
                _blob([match.get("country_name", ""), *(match.get("country_all_names") or [])]), _COUNTRY_ITA
            ):
                return True

    # 3. Italian domestic league/cup (excluding global tours merely hosted in Italy like ATP Finals / F1 Monza)
    country_blob = _blob([match.get("country_name", ""), *(match.get("country_all_names") or [])])
    if _any_phrase(country_blob, _COUNTRY_ITA):
        league_blob = _blob([match.get("league_name", ""), *(match.get("league_all_names") or [])])
        if _any_phrase(league_blob, _IT_DOMESTIC_LEAGUES):
            return True
        if not _GLOBAL_TOUR_HOSTED_RX.search(league_blob):
            return True

    return False
