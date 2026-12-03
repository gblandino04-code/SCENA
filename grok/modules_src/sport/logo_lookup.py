"""
logo_lookup.py - trova il logo giusto a partire dal nome che arriva dal tuo feed.

    from logo_lookup import Logos
    L = Logos("percorso/di/logos_clean")
    L.team("Inter", sport="soccer")        -> ".../teams/soccer/inter-milan.png"  (oppure None)
    L.athlete("Jannik Sinner")             -> ".../athletes/tennis/jannik-sinner.png"
    L.flag("Italia") / L.flag("it")        -> ".../flags/it.png"

Se non trova nulla ritorna None: in quel caso la tua app mostra il cerchio con le iniziali.
Regola di normalizzazione (identica a quella usata per costruire index.json):
accenti via, minuscolo, "&" -> "and", tutto cio' che non e' lettera/numero -> spazio.
"""
import json, os, re, unicodedata, difflib

STRIP = {"fc","cf","ac","sc","afc","cd","ud","ss","ssc","as","sk","fk","bk","ca","cs","fa","kf","nk","hnk","rc","cfc","cb","fs","bc","sd","ad","us","uc","acf","vfl","vfb","sv","tsv","sg","krc","kvc","rsc","fsv","bsc","rb","ae"}

# Multilingual / Italian aliases -> canonical English lookup keys
ALIASES = {
    "olanda": "netherlands",
    "paesi bassi": "netherlands",
    "holland": "netherlands",
    "irlanda": "republic of ireland",
    "eire": "republic of ireland",
    "ireland": "republic of ireland",
    "irlanda del nord": "northern ireland",
    "bosnia": "bosnia and herzegovina",
    "bosnia erzegovina": "bosnia and herzegovina",
    "bosnia ed erzegovina": "bosnia and herzegovina",
    "costa d avorio": "ivory coast",
    "cote d ivoire": "ivory coast",
    "repubblica ceca": "czech republic",
    "cechia": "czech republic",
    "czechia": "czech republic",
    "macedonia del nord": "north macedonia",
    "corea del sud": "south korea",
    "corea del nord": "north korea",
    "stati uniti": "united states",
    "usa": "united states",
    "arabia saudita": "saudi arabia",
    "nuova zelanda": "new zealand",
    "sudafrica": "south africa",
    "sud africa": "south africa",
    "inghilterra": "england",
    "germania": "germany",
    "francia": "france",
    "spagna": "spain",
    "portogallo": "portugal",
    "italia": "italy",
    "belgio": "belgium",
    "croazia": "croatia",
    "svizzera": "switzerland",
    "scozia": "scotland",
    "galles": "wales",
    "svezia": "sweden",
    "norvegia": "norway",
    "danimarca": "denmark",
    "polonia": "poland",
    "ucraina": "ukraine",
    "turchia": "turkey",
    "grecia": "greece",
    "ungheria": "hungary",
    "slovacchia": "slovakia",
    "finlandia": "finland",
    "israele": "israel",
    "islanda": "iceland",
    "lussemburgo": "luxembourg",
    "brasile": "brazil",
    "cile": "chile",
    "messico": "mexico",
    "giappone": "japan",
    "marocco": "morocco",
    "egitto": "egypt",
    "camerun": "cameroon",
    "giamaica": "jamaica",
    "cina": "china",
    "marsiglia": "olympique marseille",
    "olympique marsiglia": "olympique marseille",
    "lione": "olympique lyonnais",
    "olympique lione": "olympique lyonnais",
    "lipsia": "rb leipzig",
    "stella rossa": "crvena zvezda",
    "stella rossa belgrado": "crvena zvezda",
    "bochum": "vfl bochum",
    "reims": "stade de reims",
    "genk": "krc genk",
    "bruges": "club brugge",
    "sporting lisbona": "sporting cp",
    "siviglia": "sevilla",
    "barcellona": "barcelona",
    "bayern monaco": "bayern munich",
    "stoccarda": "vfb stuttgart",
    "francoforte": "eintracht frankfurt",
    "friburgo": "sc freiburg",
    "salisburgo": "red bull salzburg",
    "basilea": "fc basel",
    "copenaghen": "fc copenhagen",
    "dinamo kiev": "dynamo kyiv",
    "dinamo zagabria": "dinamo zagreb",
    "sparta praga": "sparta prague",
    "slavia praga": "slavia prague",
    "fundacion cb canarias": "cb canarias",
    "lenovo tenerife": "cb canarias",
    "la laguna tenerife": "cb canarias",
    "illes balears palma futsal": "palma futsal",
    "vina albali valdepenas": "vina albali valdepenas",
}

def norm(s):
    s = str(s).replace("&", " and ")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()

class Logos:
    def __init__(self, root, fuzzy_cutoff=0.88, index_data=None):
        self.root = root
        self.cut = fuzzy_cutoff
        if index_data is not None:
            self.ix = index_data
        else:
            with open(os.path.join(root, "index.json"), encoding="utf-8") as f:
                self.ix = json.load(f)
        self._keys = {c: [k for k in self.ix[c] if ":" not in k] for c in self.ix}
        self._cache = {}

    def _find(self, cat, name, sport=None, fuzzy=True):
        d = self.ix[cat]
        k = norm(name)
        if not k:
            return None
        sp = norm(sport).replace(" ", "-") if sport else None
        ckey = (cat, k, sp, bool(fuzzy))
        hit = self._cache.get(ckey)
        if hit is not None:
            return hit or None

        k2 = " ".join(w for w in k.split() if w not in STRIP)
        cands = []
        for raw_c in (k, ALIASES.get(k), k2, ALIASES.get(k2), re.sub(r" national team$", "", k)):
            if raw_c and raw_c not in cands:
                cands.append(raw_c)
        for cand in cands:
            if sp and f"{sp}:{cand}" in d:
                res = d[f"{sp}:{cand}"]
                self._cache[ckey] = res
                return res
            if cand in d and not sp:
                res = d[cand]
                self._cache[ckey] = res
                return res
        if sp:  # sport indicato ma nome non trovato in quello sport: prova globale
            for cand in cands:
                if cand in d:
                    res = d[cand]
                    self._cache[ckey] = res
                    return res
        if not fuzzy:
            self._cache[ckey] = ""
            return None
        m = difflib.get_close_matches(cands[0], self._keys[cat], n=1, cutoff=self.cut)
        res = d[m[0]] if m else ""
        self._cache[ckey] = res
        return res or None

    def _abs(self, rel):
        return os.path.join(self.root, rel) if rel else None

    def team(self, name, sport=None, fuzzy=True):    return self._abs(self._find("teams", name, sport, fuzzy=fuzzy))
    def athlete(self, name, sport=None, fuzzy=True): return self._abs(self._find("athletes", name, sport, fuzzy=fuzzy))
    def flag(self, country_or_code, fuzzy=True):     return self._abs(self._find("flags", country_or_code, fuzzy=fuzzy))
