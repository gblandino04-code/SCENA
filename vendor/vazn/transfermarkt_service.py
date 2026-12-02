"""Transfermarkt.it data service for football clubs and players.

Zero external HTML-parser dependencies (uses stdlib html/re + requests + ThreadPoolExecutor).
Provides:
- Search for football clubs and players (with HD crests, portraits, market values)
- Complete club profile: crest, total market value, stadium, average age, foreigners,
  national players, full squad with EVERY player's portrait photo & market value,
  match schedule & results across all competitions, home/away record, and league standings
- Complete player profile: HD portrait, current club link, current & peak market value,
  complete Italian biographical/contract data, full transfer history, and market value timeline
"""

from __future__ import annotations

import html
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

import requests

TM_BASE = "https://www.transfermarkt.it"
TM_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "it-IT,it;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def _strip_tags(raw: str) -> str:
    if not raw:
        return ""
    txt = re.sub(r"<[^>]+>", " ", raw)
    txt = html.unescape(txt).replace("\xa0", " ")
    return re.sub(r"\s+", " ", txt).strip()


def _parse_mv_eur(mv_str: str) -> float:
    """Parse Italian Transfermarkt market value like '35,00 mln €' or '800 mila €' into EUR float."""
    s = str(mv_str or "").lower().replace("\xa0", " ").strip()
    m = re.search(r"(\d+(?:[.,]\d+)?)", s)
    if not m:
        return 0.0
    val = float(m.group(1).replace(",", "."))
    if "mld" in s or "bn" in s:
        return val * 1_000_000_000.0
    if "mila" in s or re.search(r"\bk\b", s):
        return val * 1_000.0
    if "mln" in s or re.search(r"\bm\b", s):
        return val * 1_000_000.0
    return val


def _classify_pos_it(pos: str) -> Tuple[str, int]:
    p = str(pos or "").strip().lower()
    if "portier" in p or "goalkeep" in p:
        return "Portieri", 0
    if any(k in p for k in ("difens", "terzin", "central", "bracc", "defend")):
        return "Difensori", 1
    if any(k in p for k in ("centrocamp", "mediano", "mezzala", "trequartist", "estern", "midfield")):
        return "Centrocampisti", 2
    if any(k in p for k in ("attacc", "punta", "ala ", "forward", "striker", "winger")):
        return "Attaccanti", 3
    return "Altri Ruoli", 4


def _upgrade_portrait_url(url: str, target: str = "medium") -> str:
    if not url:
        return ""
    if "default.jpg" in url:
        return url
    return re.sub(r"/portrait/(?:tiny|small|medium|big|header)/", f"/portrait/{target}/", url)


def _upgrade_crest_url(url: str, target: str = "head") -> str:
    if not url:
        return ""
    return re.sub(r"/wappen/(?:tiny|verysmall|small|smallquad|medium|normquad|head|big)/", f"/wappen/{target}/", url)


class TransfermarktService:
    """Fetches football clubs and players from transfermarkt.it with TTL caching."""

    def __init__(self, cache_ttl_sec: float = 300.0) -> None:
        self.cache_ttl_sec = float(cache_ttl_sec)
        self._cache: Dict[str, Tuple[float, Any]] = {}
        self._pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="vazn_tm")

    def _cache_get(self, key: str) -> Any:
        ent = self._cache.get(key)
        if ent and (time.time() - ent[0]) < self.cache_ttl_sec:
            return ent[1]
        return None

    def _cache_set(self, key: str, value: Any) -> Any:
        self._cache[key] = (time.time(), value)
        return value

    def _get_text(self, path_or_url: str, params: Optional[Dict[str, Any]] = None, timeout: float = 9.0) -> str:
        url = path_or_url if path_or_url.startswith("http") else f"{TM_BASE}{path_or_url}"
        try:
            r = requests.get(url, params=params, headers=TM_HEADERS, timeout=timeout)
            if r.status_code == 200 and r.text:
                return r.text
        except Exception:
            pass
        return ""

    def _get_json(self, path_or_url: str, timeout: float = 8.0) -> Optional[Dict[str, Any]]:
        url = path_or_url if path_or_url.startswith("http") else f"{TM_BASE}{path_or_url}"
        try:
            hdrs = dict(TM_HEADERS)
            hdrs["Accept"] = "application/json, text/plain, */*"
            r = requests.get(url, headers=hdrs, timeout=timeout)
            if r.status_code == 200 and r.text:
                return r.json()
        except Exception:
            pass
        return None

    # ------------------------------------------------------------------
    # 1. SEARCH CLUBS & PLAYERS ON TRANSFERMARKT.IT
    # ------------------------------------------------------------------
    def search(self, query: str, entity_filter: str = "all", limit: int = 20) -> List[Dict[str, Any]]:
        """Search Transfermarkt.it for clubs ('team'), players ('player'), or both ('all')."""
        q = str(query or "").strip()
        if len(q) < 2:
            return []
        ck = f"tm_search:{entity_filter}:{q.lower()}:{limit}"
        cached = self._cache_get(ck)
        if cached is not None:
            return cached

        html_doc = self._get_text("/schnellsuche/ergebnis/schnellsuche", params={"query": q})
        if not html_doc:
            return []

        clubs: List[Dict[str, Any]] = []
        players: List[Dict[str, Any]] = []
        seen_clubs = set()
        seen_players = set()

        for box_m in re.finditer(
            r'<h2 class="content-box-headline[^"]*">(.*?)</h2>(.*?)(?=<h2 class="content-box-headline|</main>|$)',
            html_doc,
            re.S,
        ):
            htxt = _strip_tags(box_m.group(1)).lower()
            body = box_m.group(2)

            if any(k in htxt for k in ("societ", "club", "squadr")):
                trs = re.findall(r'<tr class="(?:odd|even)">(.*?)(?=<tr class="(?:odd|even)">|</tbody>)', body, re.S)
                for tr in trs:
                    m_link = re.search(r'href="(/[^"]+/startseite/verein/(\d+)[^"]*)"[^>]*title="([^"]+)"', tr)
                    if not m_link:
                        m_link = re.search(r'href="(/[^"]+/startseite/verein/(\d+)[^"]*)"[^>]*>([^<]+)<', tr)
                    if not m_link:
                        continue
                    href, cid, cname = m_link.group(1), m_link.group(2), _strip_tags(m_link.group(3))
                    if not cname or cid in seen_clubs:
                        continue
                    seen_clubs.add(cid)
                    slug = href.split("/")[1] if href.startswith("/") and len(href.split("/")) > 1 else "club"
                    imgs = re.findall(r'(?:data-src|src)="(https://img\.a\.transfermarkt\.technology/(?:wappen|flagge)/[^"]+)"', tr)
                    crest_url = _upgrade_crest_url(imgs[0], "head") if imgs else f"https://img.a.transfermarkt.technology/wappen/head/{cid}.png"
                    # Country & league & market value
                    flags = re.findall(r'flaggenrahmen[^>]+title="([^"]+)"', tr)
                    country = flags[0] if flags else ""
                    mv = _strip_tags((re.findall(r'<td class="rechts[^"]*">(.*?)</td>', tr, re.S) or [""])[0])
                    if "€" not in mv:
                        mv = ""
                    clubs.append({
                        "kind": "tm_club",
                        "source": "transfermarkt",
                        "name": cname,
                        "tm_id": cid,
                        "tm_slug": slug,
                        "sport_label": "Calcio",
                        "league": country or "Calcio",
                        "market_value": mv,
                        "logo_url": crest_url,
                        "local_logo_path": None,
                    })

            elif "giocator" in htxt or "player" in htxt:
                trs = re.findall(r'<tr class="(?:odd|even)">(.*?)(?=<tr class="(?:odd|even)">|</tbody>)', body, re.S)
                for tr in trs:
                    m_link = re.search(r'href="(/[^"]+/profil/spieler/(\d+)[^"]*)"[^>]*title="([^"]+)"', tr)
                    if not m_link:
                        m_link = re.search(r'href="(/[^"]+/profil/spieler/(\d+)[^"]*)"[^>]*>([^<]+)<', tr)
                    if not m_link:
                        continue
                    href, pid, pname = m_link.group(1), m_link.group(2), _strip_tags(m_link.group(3))
                    if not pname or pid in seen_players:
                        continue
                    seen_players.add(pid)
                    slug = href.split("/")[1] if href.startswith("/") and len(href.split("/")) > 1 else "player"
                    imgs = re.findall(r'(?:data-src|src)="(https://img\.a\.transfermarkt\.technology/portrait/[^"]+)"', tr)
                    photo_url = _upgrade_portrait_url(imgs[0], "medium") if imgs else ""
                    # Club name from second link or inline-table
                    club_m = re.search(r'href="/[^"]+/startseite/verein/\d+[^"]*"[^>]*title="([^"]+)"', tr)
                    club_name = _strip_tags(club_m.group(1)) if club_m else ""
                    zents = [_strip_tags(z) for z in re.findall(r'<td class="zentriert">(.*?)</td>', tr, re.S)]
                    pos_short = zents[0] if zents else ""
                    age_txt = next((z for z in zents[1:3] if z.isdigit()), "")
                    mv = _strip_tags((re.findall(r'<td class="rechts hauptlink">(.*?)</td>', tr, re.S) or [""])[0])
                    sub_parts = [p for p in (club_name, pos_short, f"{age_txt} anni" if age_txt else "") if p]
                    players.append({
                        "kind": "tm_player",
                        "source": "transfermarkt",
                        "name": pname,
                        "tm_id": pid,
                        "tm_slug": slug,
                        "sport_label": "Calcio",
                        "league": " • ".join(sub_parts) or "Calciatore",
                        "club_name": club_name,
                        "market_value": mv if "€" in mv else "",
                        "logo_url": photo_url,
                        "local_logo_path": None,
                    })

        if entity_filter == "team":
            out = clubs[:limit]
        elif entity_filter == "player":
            out = players[:limit]
        else:
            # Rank exact club match first when searching club names (e.g. "Roma", "PSG"),
            # and exact player match first when searching player names (e.g. "Dybala", "Mbappé").
            ql = q.lower()
            exact_club = any(ql == c["name"].lower() or c["name"].lower().endswith(" " + ql) for c in clubs[:3])
            exact_player = any(ql in p["name"].lower().split() or ql == p["name"].lower() for p in players[:3])
            if exact_player and not exact_club:
                out = players[:10] + clubs[:10]
            else:
                out = clubs[:10] + players[:10]
            out = out[:limit]

        return self._cache_set(ck, out)

    # ------------------------------------------------------------------
    # 2. FULL CLUB PROFILE (SQUAD WITH PHOTOS + MATCHES + STANDINGS)
    # ------------------------------------------------------------------
    def fetch_club_profile(self, club_id: str, slug: str = "club") -> Dict[str, Any]:
        cid = str(club_id or "").strip()
        sl = str(slug or "club").strip().strip("/")
        ck = f"tm_club:{cid}"
        cached = self._cache_get(ck)
        if cached is not None:
            return cached

        fut_main = self._pool.submit(self._get_text, f"/{sl}/startseite/verein/{cid}")
        fut_sched = self._pool.submit(self._get_text, f"/{sl}/spielplan/verein/{cid}")
        t_main = fut_main.result()
        t_sched = fut_sched.result()

        # Header metadata
        name_m = re.search(r'<h1[^>]*data-header__headline-wrapper[^>]*>(.*?)</h1>', t_main, re.S)
        name = _strip_tags(name_m.group(1)) if name_m else sl.replace("-", " ").title()

        mv_m = re.search(r'<a[^>]*data-header__market-value-wrapper[^>]*>(.*?)</a>', t_main, re.S)
        mv_raw = _strip_tags(mv_m.group(1)) if mv_m else ""
        total_mv = re.sub(r"\s*Valore Giocatori.*$", "", mv_raw, flags=re.I).strip()

        crest_m = re.search(r'data-header__profile-container.*?<img[^>]+src="([^"]+)"', t_main, re.S)
        crest_url = _upgrade_crest_url(crest_m.group(1), "head") if crest_m else f"https://img.a.transfermarkt.technology/wappen/head/{cid}.png"

        league_m = re.search(r'data-header__club[^>]*>(.*?)</span>', t_main, re.S)
        league = _strip_tags(league_m.group(1)) if league_m else "Calcio"

        # Parse all data-header__label items (Rosa, Età media, Stranieri, Nazionali, Stadio, Bilancio trasferimenti, Posizione)
        club_facts: Dict[str, str] = {}
        for li_html in re.findall(r'<li[^>]*data-header__label[^>]*>(.*?)</li>', t_main, re.S):
            txt = _strip_tags(li_html)
            if ":" in txt:
                k, v = txt.split(":", 1)
                club_facts[k.strip()] = v.strip()

        rank_val = club_facts.get("Posizione in classifica") or club_facts.get("Posizione") or ""
        if not rank_val:
            rm = re.search(r"Posizione in classifica:\s*<span[^>]*>(.*?)</span>", t_main, re.S)
            if rm:
                rank_val = _strip_tags(rm.group(1))

        stadium = club_facts.get("Stadio", "")
        avg_age = club_facts.get("Età media", "")
        squad_size = club_facts.get("Rosa", "")
        foreigners = club_facts.get("Stranieri", "")
        nationals = club_facts.get("Nazionali", "")
        transfer_bal = club_facts.get("Bilancio trasferimenti", "")

        # Parse full squad table (id="yw1") with EVERY player's portrait photo & market value!
        roster: List[Dict[str, Any]] = []
        yw1_m = re.search(r'<div id="yw1"[^>]*>(.*?)<div class="keys"', t_main, re.S)
        if yw1_m:
            rows = re.findall(r'<tr class="(?:odd|even)">(.*?)(?=<tr class="(?:odd|even)">|</tbody>)', yw1_m.group(1), re.S)
            for row in rows:
                num = _strip_tags((re.findall(r'rn_nummer[^>]*>(.*?)</div>', row, re.S) or [""])[0])
                plink = re.search(r'<td class="hauptlink">\s*<a[^>]+href="(/[^"]+/profil/spieler/(\d+)[^"]*)"[^>]*>(.*?)</a>', row, re.S)
                if not plink:
                    plink = re.search(r'href="(/[^"]+/profil/spieler/(\d+)[^"]*)"[^>]*>(.*?)</a>', row, re.S)
                if not plink:
                    continue
                phref, pid, pname = plink.group(1), plink.group(2), _strip_tags(plink.group(3))
                if not pname:
                    continue
                pslug = phref.split("/")[1] if phref.startswith("/") and len(phref.split("/")) > 1 else "player"

                # Player portrait photo (lazy data-src takes priority over base64 placeholder src!)
                pimg_m = re.search(r'data-src="(https://img\.a\.transfermarkt\.technology/portrait/[^"]+)"', row)
                if not pimg_m:
                    pimg_m = re.search(r'src="(https://img\.a\.transfermarkt\.technology/portrait/[^"]+)"', row)
                photo_url = _upgrade_portrait_url(pimg_m.group(1), "medium") if pimg_m else ""

                # Position from inline-table row 2
                pos = ""
                itbl = re.search(r'<table class="inline-table">(.*?)</table>', row, re.S)
                if itbl:
                    itrs = re.findall(r"<tr[^>]*>(.*?)</tr>", itbl.group(1), re.S)
                    if len(itrs) >= 2:
                        pos = _strip_tags(itrs[1])
                pos_grp, pos_ord = _classify_pos_it(pos)

                # Birth date / Age
                zents = [_strip_tags(z) for z in re.findall(r'<td class="zentriert">(.*?)</td>', row, re.S)]
                birth_age = next((z for z in zents if "(" in z and "/" in z), zents[0] if zents else "")
                age_m = re.search(r"\((\d+)\)", birth_age)
                age_num = age_m.group(1) if age_m else ""

                # Nationalities
                flags = re.findall(r'flaggenrahmen[^>]+title="([^"]+)"', row)
                nat_str = ", ".join(dict.fromkeys(flags))

                # Market value
                mv_td = _strip_tags((re.findall(r'<td class="rechts hauptlink">(.*?)</td>', row, re.S) or [""])[0])
                mv_str = mv_td if "€" in mv_td else "-"

                roster.append({
                    "tm_id": pid,
                    "tm_slug": pslug,
                    "name": pname,
                    "jersey": num if num != "-" else "",
                    "position": pos or pos_grp,
                    "position_group": pos_grp,
                    "pos_order": pos_ord,
                    "birth_age": birth_age,
                    "age": age_num,
                    "height": "",
                    "nationality": nat_str,
                    "market_value": mv_str,
                    "market_value_eur": _parse_mv_eur(mv_str),
                    "headshot_url": photo_url,
                })

        roster.sort(key=lambda r: (r["pos_order"], -r["market_value_eur"], r["name"]))
        top_players = sorted(roster, key=lambda r: -r["market_value_eur"])[:5]

        # Parse Spielplan: Bilancio + Matches per competition + Standings
        bilancio_rows: List[Tuple[str, str]] = []
        recent_matches: List[Dict[str, Any]] = []
        upcoming_matches: List[Dict[str, Any]] = []
        standings: List[Dict[str, str]] = []

        if t_sched:
            for box_m in re.finditer(
                r'<h2 class="content-box-headline[^"]*">(.*?)</h2>(.*?)(?=<h2 class="content-box-headline|</main>|$)',
                t_sched,
                re.S,
            ):
                ht = _strip_tags(box_m.group(1))
                body = box_m.group(2)
                ht_low = ht.lower()

                if "bilancio" in ht_low:
                    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
                        tds = [_strip_tags(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                        if len(tds) >= 7 and any(k in tds[0].lower() for k in ("casa", "fuori", "totale", "bilancio")):
                            bilancio_rows.append((
                                tds[0],
                                f"{tds[1]}G • {tds[2]}V {tds[3]}P {tds[4]}S • Gol {tds[6]} • Media {tds[5]} pt",
                            ))

                elif "classifica" in ht_low:
                    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
                        tds = [_strip_tags(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                        if len(tds) >= 6 and tds[0].isdigit():
                            standings.append({
                                "pos": tds[0],
                                "team": tds[2] or tds[1],
                                "played": tds[3],
                                "gd": tds[4],
                                "pts": tds[5],
                            })

                else:
                    # Competition match list (Serie A, Champions League, Coppa Italia, etc.)
                    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
                        tds = [_strip_tags(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
                        if len(tds) < 10:
                            continue
                        # Format: [round, date, time, C/T, rank, empty_img, opponent, formation, attendance, score]
                        date_raw = tds[1]
                        if not re.search(r"\d{2}/\d{2}/\d{4}", date_raw):
                            continue
                        m_dt = re.search(r"(\d{2})/(\d{2})/(\d{4})", date_raw)
                        sort_key = f"{m_dt.group(3)}-{m_dt.group(2)}-{m_dt.group(1)}" if m_dt else ""
                        time_str = tds[2]
                        venue = tds[3].upper()  # C (Casa) / T (Trasferta)
                        opp = re.sub(r"\s*\(\d+\.\)\s*$", "", tds[6]).strip()
                        formation = tds[7]
                        attendance = tds[8]
                        score_raw = tds[9]
                        is_home = venue in ("C", "H")
                        home_n = name if is_home else opp
                        away_n = opp if is_home else name

                        m_sc = re.match(r"^(\d+)\s*:\s*(\d+)", score_raw)
                        if m_sc:
                            hs, as_ = m_sc.group(1), m_sc.group(2)
                            vh, va = int(hs), int(as_)
                            if vh == va:
                                res_code = "D"
                            elif (vh > va and is_home) or (va > vh and not is_home):
                                res_code = "W"
                            else:
                                res_code = "L"
                            recent_matches.append({
                                "date": m_dt.group(0) if m_dt else date_raw,
                                "time": time_str,
                                "sort_iso": sort_key,
                                "competition": ht,
                                "home": home_n,
                                "away": away_n,
                                "home_score": hs,
                                "away_score": as_,
                                "result": res_code,
                                "is_home": is_home,
                                "formation": formation,
                                "attendance": attendance,
                            })
                        else:
                            upcoming_matches.append({
                                "date": m_dt.group(0) if m_dt else date_raw,
                                "time": time_str if time_str != "-" else "",
                                "sort_iso": sort_key,
                                "competition": ht,
                                "home": home_n,
                                "away": away_n,
                                "is_home": is_home,
                            })

        recent_matches.sort(key=lambda x: x.get("sort_iso") or "", reverse=True)
        upcoming_matches.sort(key=lambda x: x.get("sort_iso") or "")
        form = [m["result"] for m in recent_matches[:5] if m.get("result") in ("W", "D", "L")]

        key_stats: List[Tuple[str, str]] = []
        if total_mv:
            key_stats.append(("Valore Rosa", total_mv))
        if rank_val:
            key_stats.append(("Classifica", f"{rank_val}° in {league}"))
        if squad_size or roster:
            key_stats.append(("Giocatori in Rosa", squad_size or str(len(roster))))
        if avg_age:
            key_stats.append(("Età Media", avg_age))
        if foreigners:
            key_stats.append(("Stranieri", foreigners))
        if nationals:
            key_stats.append(("Nazionali", nationals))
        if transfer_bal:
            key_stats.append(("Bilancio Mercato", transfer_bal))
        if stadium:
            key_stats.append(("Stadio", stadium))

        season_stats: List[Tuple[str, List[Tuple[str, str]]]] = []
        if bilancio_rows:
            season_stats.append(("Bilancio Stagionale (Transfermarkt)", bilancio_rows))
        if club_facts:
            season_stats.append(("Dati Societari", list(club_facts.items())))

        standing_str = f"{rank_val}° in {league}" if rank_val else league
        prof = {
            "kind": "tm_club",
            "source": "transfermarkt",
            "tm_id": cid,
            "tm_slug": sl,
            "name": name,
            "sport_label": "Calcio",
            "league": league,
            "country": "",
            "founded": "",
            "stadium": stadium,
            "capacity": "",
            "standing": standing_str,
            "record_summary": total_mv,
            "record_caption": "VALORE ROSA",
            "logo_url": crest_url,
            "local_logo_path": None,
            "bio": "",
            "form": form,
            "key_stats": key_stats,
            "roster": roster,
            "top_players": top_players,
            "recent_matches": recent_matches,
            "upcoming_matches": upcoming_matches[:25],
            "standings": standings,
            "season_stats": season_stats,
            "sources": ["Transfermarkt.it"],
        }
        return self._cache_set(ck, prof)

    # ------------------------------------------------------------------
    # 3. FULL PLAYER PROFILE (PORTRAIT + ANAGRAFICA + TRANSFERS + MV HISTORY)
    # ------------------------------------------------------------------
    def fetch_player_profile(self, player_id: str, slug: str = "player") -> Dict[str, Any]:
        pid = str(player_id or "").strip()
        sl = str(slug or "player").strip().strip("/")
        ck = f"tm_player:{pid}"
        cached = self._cache_get(ck)
        if cached is not None:
            return cached

        fut_prof = self._pool.submit(self._get_text, f"/{sl}/profil/spieler/{pid}")
        fut_tr = self._pool.submit(self._get_json, f"/ceapi/transferHistory/list/{pid}")
        fut_mv = self._pool.submit(self._get_json, f"/ceapi/marketValueDevelopment/graph/{pid}")

        t_prof = fut_prof.result()
        j_tr = fut_tr.result() or {}
        j_mv = fut_mv.result() or {}

        # Title & Jersey
        title_m = re.search(r'<h1[^>]*data-header__headline-wrapper[^>]*>(.*?)</h1>', t_prof, re.S)
        title_full = _strip_tags(title_m.group(1)) if title_m else sl.replace("-", " ").title()
        jersey = ""
        m_j = re.match(r"^#(\d+)\s+(.+)$", title_full)
        if m_j:
            jersey, name = m_j.group(1), m_j.group(2).strip()
        else:
            name = title_full

        # HD Portrait
        pimg_m = re.search(r'data-header__profile-image[^>]+src="([^"]+)"', t_prof)
        if not pimg_m:
            pimg_m = re.search(r'src="(https://img\.a\.transfermarkt\.technology/portrait/(?:header|big|medium)/[^"]+)"', t_prof)
        portrait_url = pimg_m.group(1) if pimg_m else ""

        # Current Market Value & update date
        mv_m = re.search(r'<a[^>]*data-header__market-value-wrapper[^>]*>(.*?)</a>', t_prof, re.S)
        mv_raw = _strip_tags(mv_m.group(1)) if mv_m else ""
        mv_upd = ""
        m_upd = re.search(r"(Aggiornato al:\s*\S+)", mv_raw)
        if m_upd:
            mv_upd = m_upd.group(1)
            mv_cur = mv_raw.replace(mv_upd, "").strip()
        else:
            mv_cur = mv_raw or str(j_mv.get("current") or "")

        mv_peak = str(j_mv.get("highest") or "").strip()
        mv_peak_date = str(j_mv.get("highest_date") or "").strip()

        # Current Club + clickable link
        club_name, club_id, club_slug, club_crest = "", "", "", ""
        c_m = re.search(r'data-header__club[^>]*>.*?<a[^>]+href="(/[^"]+/startseite/verein/(\d+)[^"]*)"[^>]*>(.*?)</a>', t_prof, re.S)
        if c_m:
            chref, club_id, club_name = c_m.group(1), c_m.group(2), _strip_tags(c_m.group(3))
            club_slug = chref.split("/")[1] if chref.startswith("/") and len(chref.split("/")) > 1 else "club"
            club_crest = f"https://img.a.transfermarkt.technology/wappen/head/{club_id}.png"

        # Header labels (Nato il, Luogo di nascita, Nazionalità, Altezza, Posizione, Nazionale, Gare/gol)
        hdr_facts: Dict[str, str] = {}
        for li in re.findall(r'<li[^>]*data-header__label[^>]*>(.*?)</li>', t_prof, re.S):
            txt = _strip_tags(li)
            if ":" in txt:
                k, v = txt.split(":", 1)
                hdr_facts[k.strip()] = v.strip()

        # Detailed info-table pairs
        info_rows: List[Tuple[str, str]] = []
        seen_k = set()
        for k_raw, v_raw in re.findall(
            r'<span class="info-table__content info-table__content--regular[^"]*">(.*?)</span>\s*'
            r'<span class="info-table__content info-table__content--bold[^"]*">(.*?)</span>',
            t_prof,
            re.S,
        ):
            k = _strip_tags(k_raw).rstrip(":")
            v = _strip_tags(v_raw)
            if k and v and k.lower() not in seen_k:
                seen_k.add(k.lower())
                info_rows.append((k, v))

        for k, v in hdr_facts.items():
            if k and v and k.lower() not in seen_k:
                seen_k.add(k.lower())
                info_rows.append((k, v))

        info_dict = {k.lower(): v for k, v in info_rows}

        # Transfers from ceapi/transferHistory/list/{id}
        transfers: List[Dict[str, str]] = []
        for tr in j_tr.get("transfers") or []:
            frm = tr.get("from") or {}
            to = tr.get("to") or {}
            transfers.append({
                "season": str(tr.get("season") or ""),
                "date": str(tr.get("date") or ""),
                "from_club": str(frm.get("clubName") or "-"),
                "to_club": str(to.get("clubName") or "-"),
                "from_emblem": str(frm.get("clubEmblem-2x") or frm.get("clubEmblem-1x") or ""),
                "to_emblem": str(to.get("clubEmblem-2x") or to.get("clubEmblem-1x") or ""),
                "market_value": str(tr.get("marketValue") or "-"),
                "fee": str(tr.get("fee") or "-"),
            })
        fee_sum = str(j_tr.get("formattedFeeSum") or "").strip()

        # Market Value history timeline from ceapi/marketValueDevelopment/graph/{id}
        mv_history: List[Dict[str, Any]] = []
        max_y = max((float(x.get("y") or 0) for x in (j_mv.get("list") or [])), default=1.0) or 1.0
        for pt in reversed(j_mv.get("list") or []):
            yv = float(pt.get("y") or 0)
            mv_history.append({
                "date": str(pt.get("datum_mw") or ""),
                "value": str(pt.get("mw") or ""),
                "club": str(pt.get("verein") or ""),
                "age": str(pt.get("age") or ""),
                "ratio": max(0.04, min(1.0, yv / max_y)),
            })

        key_stats: List[Tuple[str, str]] = []
        if mv_cur:
            key_stats.append(("Valore Attuale", mv_cur))
        if mv_peak:
            key_stats.append(("Valore Massimo", f"{mv_peak} ({mv_peak_date})" if mv_peak_date else mv_peak))
        for k_it, lbl in (
            ("posizione", "Posizione"),
            ("nato il", "Nato il (Età)"),
            ("altezza", "Altezza"),
            ("piede", "Piede"),
            ("nazionalità", "Nazionalità"),
            ("scadenza", "Scadenza Contratto"),
            ("procuratore", "Procuratore"),
            ("gare/gol", "Nazionale (Gare/Gol)"),
        ):
            val = info_dict.get(k_it)
            if val:
                key_stats.append((lbl, val))

        prof = {
            "kind": "tm_player",
            "source": "transfermarkt",
            "tm_id": pid,
            "tm_slug": sl,
            "name": name,
            "jersey": jersey,
            "sport_label": "Calcio",
            "league": club_name or info_dict.get("squadra attuale") or "Calciatore",
            "club_name": club_name or info_dict.get("squadra attuale") or "",
            "club_id": club_id,
            "club_slug": club_slug,
            "club_crest": club_crest,
            "country": info_dict.get("nazionalità") or "",
            "position": info_dict.get("posizione") or "",
            "mv_current": mv_cur,
            "mv_updated": mv_upd,
            "mv_peak": mv_peak,
            "mv_peak_date": mv_peak_date,
            "record_summary": mv_cur,
            "record_caption": mv_upd or "VALORE DI MERCATO",
            "logo_url": portrait_url,
            "local_logo_path": None,
            "key_stats": key_stats,
            "info_rows": info_rows,
            "transfers": transfers,
            "fee_sum": fee_sum,
            "mv_history": mv_history[:24],
            "sources": ["Transfermarkt.it"],
        }
        return self._cache_set(ck, prof)
