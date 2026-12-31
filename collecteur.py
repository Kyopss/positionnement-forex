# ============================================================
# collecteur.py
# Objectif: relever toutes les heures le pourcentage d'acheteurs (long) et de
#           vendeurs (short) sur les 7 paires majeures, chez les particuliers
#           (moyenne de plusieurs courtiers) et chez les professionnels (CFTC).
# Inputs:  - Dukascopy (sans cle)
#          - Myfxbook (compte gratuit : MYFXBOOK_EMAIL, MYFXBOOK_PASSWORD)
#          - IG (compte gratuit + cle API : IG_API_KEY, IG_USERNAME, IG_PASSWORD, IG_DEMO)
#          - CFTC, rapport "Traders in Financial Futures" (sans cle, hebdomadaire)
#          Les identifiants sont lus dans les variables d'environnement (secrets GitHub),
#          jamais ecrits dans un fichier du projet.
# Outputs: - prive/releves_bruts.csv   : chaque releve brut (heure, courtier, paire, % long),
#                                        JAMAIS publie (garde dans le cache prive de GitHub)
#          - data/retail_moyennes.csv  : moyenne des courtiers par heure et par paire (public)
#          - data/institutions.json    : historique CFTC par paire et par categorie
#          - data/positionnement.json  : fichier lu par la page index.html
#
# Utilisation :
#   python -I collecteur.py            (releve complet)
#   python -I collecteur.py --cftc     (force le rechargement CFTC)
#
# Regles (ecrites avant tout resultat) :
#   - Un releve est range dans l'heure UTC ou il a ete fait (ex. 14h37 -> 14h00).
#   - Moyenne retail d'une heure = moyenne simple des courtiers disponibles. Si un
#     courtier manque une heure, sa derniere valeur de moins de 3 h est reprise (sinon
#     la moyenne sauterait d'un coup selon qui a repondu) ; ces reprises sont comptees.
#   - Dukascopy donne aussi sa valeur d'il y a 6 h, 1 jour et 5 jours : elles servent
#     a combler une heure vide (rattrapage), jamais a ecraser un vrai releve.
#   - CFTC : % long d'une categorie = positions acheteuses / (acheteuses + vendeuses).
#     Les contrats a terme cotent la devise contre le dollar : pour USD/JPY, USD/CHF,
#     USD/CAD, etre acheteur du contrat yen = etre vendeur de USD/JPY. On inverse donc,
#     ce qui est un calcul exact, pas une estimation.
# ============================================================

# ---------------- IMPORTS ----------------
import argparse
import csv
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# ---------------- CONFIGURATION ----------------
DOSSIER = os.path.dirname(os.path.abspath(__file__))

CONFIG = {
    "paires": ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "USDCAD", "AUDUSD", "NZDUSD"],
    # Particuliers seulement (pas de contrat CFTC direct) : les 21 paires sans dollar, l'or et l'argent.
    # La page index.html garde ses 7 paires ; celles-ci sont lues par JOEL ("retail_autres").
    "paires_sup": ["EURGBP", "EURAUD", "EURNZD", "EURCAD", "EURCHF", "EURJPY", "GBPAUD", "GBPNZD",
                   "GBPCAD", "GBPCHF", "GBPJPY", "AUDNZD", "AUDCAD", "AUDCHF", "AUDJPY", "NZDCAD",
                   "NZDCHF", "NZDJPY", "CADCHF", "CADJPY", "CHFJPY", "XAUUSD", "XAGUSD"],
    "fichier_releves": os.path.join(DOSSIER, "prive", "releves_bruts.csv"),
    "fichier_moyennes": os.path.join(DOSSIER, "data", "retail_moyennes.csv"),
    "bande_min_courtiers": 3,      # en dessous, min/max reveleraient chaque courtier
    # Une heure ou UN SEUL courtier a repondu n'est publiee que si ce courtier autorise
    # la reutilisation de ses donnees (sinon la "moyenne" serait sa valeur brute).
    "sources_publiables_seules": ["dukascopy"],
    "conserver_bruts_jours": 30,
    "fichier_institutions": os.path.join(DOSSIER, "data", "institutions.json"),
    "fichier_page": os.path.join(DOSSIER, "data", "positionnement.json"),
    "delai_reseau_s": 30,
    "essais_reseau": 3,
    "pause_entre_essais_s": 5,
    "navigateur": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/156.0 Safari/537.36"),
    # Retail
    "reprise_max_heures": 3,
    "historique_page_jours": 400,
    "dukascopy_url": "https://jetta.dukascopy.com/v1/sentiments/instruments",
    "dukascopy_origine": "https://widgets.dukascopy.com",
    "dukascopy_rattrapage_heures": {"SIX_HOURS": 6, "ONE_DAY": 24},
    "fermeture_vendredi_utc": 21,
    "ouverture_dimanche_utc": 23,
    "myfxbook_login": "https://www.myfxbook.com/api/login.json",
    "myfxbook_outlook": "https://www.myfxbook.com/api/get-community-outlook.json",
    "myfxbook_logout": "https://www.myfxbook.com/api/logout.json",
    # Myfxbook gratuit = 100 requetes / 24 h : un seul releve par heure (3 requetes)
    "une_fois_par_heure": ["myfxbook"],
    "ig_url_demo": "https://demo-api.ig.com/gateway/deal",
    "ig_url_reel": "https://api.ig.com/gateway/deal",
    "noms_sources": {"dukascopy": "Dukascopy Bank", "myfxbook": "Myfxbook (communaute)",
                     "ig": "IG"},
    # CFTC
    "cftc_url": "https://publicreporting.cftc.gov/resource/gpe5-46if.json",
    "cftc_page": "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm",
    "cftc_semaines": 160,
    "cftc_rafraichir_heures": 6,
    # paire -> (code du contrat CFTC, True si le contrat est l'inverse de la paire)
    "cftc_paires": {"EURUSD": ("099741", False), "GBPUSD": ("096742", False),
                    "AUDUSD": ("232741", False), "NZDUSD": ("112741", False),
                    "USDJPY": ("097741", True), "USDCHF": ("092741", True),
                    "USDCAD": ("090741", True)},
    # categorie -> (champ long, champ short)
    "cftc_categories": {
        "banques": ("dealer_positions_long_all", "dealer_positions_short_all"),
        "institutions": ("asset_mgr_positions_long", "asset_mgr_positions_short"),
        "fonds": ("lev_money_positions_long", "lev_money_positions_short"),
        "autres_pros": ("other_rept_positions_long", "other_rept_positions_short"),
        "petits_porteurs": ("nonrept_positions_long_all", "nonrept_positions_short_all"),
    },
}

# Toutes les paires relevees chez les particuliers.
TOUTES = CONFIG["paires"] + CONFIG["paires_sup"]

ENTETE_CSV = ["heure_utc", "source", "paire", "pct_long", "rattrapage", "releve_utc"]

# Journal horodate, sans accents (console Windows cp1252)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S", stream=sys.stdout)
log = logging.getLogger("collecteur")


# ---------------- LOGIQUE : outils ----------------
def maintenant():
    return datetime.now(timezone.utc)


def heure_ronde(dt):
    """Ramene une date a l'heure pleine UTC (14h37 -> 14h00), au format texte."""
    return dt.replace(minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:00Z")


def requete(url, methode="GET", corps=None, entetes=None, renvoyer_entetes=False):
    """Requete HTTP avec plusieurs essais. Leve une erreur explicite si tout echoue."""
    entetes = dict(entetes or {})
    entetes.setdefault("User-Agent", CONFIG["navigateur"])
    entetes.setdefault("Accept", "application/json")
    donnees = None
    if corps is not None:
        donnees = json.dumps(corps).encode("utf-8")
        entetes["Content-Type"] = "application/json; charset=UTF-8"
    derniere = None
    for essai in range(1, CONFIG["essais_reseau"] + 1):
        try:
            req = urllib.request.Request(url, data=donnees, headers=entetes, method=methode)
            with urllib.request.urlopen(req, timeout=CONFIG["delai_reseau_s"]) as rep:
                texte = rep.read().decode("utf-8")
                if renvoyer_entetes:
                    return texte, dict(rep.headers)
                return texte
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            derniere = "HTTP %d : %s" % (e.code, detail)
            if 400 <= e.code < 500 and e.code != 429:
                break  # erreur de notre cote : inutile de reessayer
        except Exception as e:  # reseau coupe, delai depasse...
            derniere = "%s : %s" % (type(e).__name__, e)
        log.warning("Essai %d/%d echoue (%s) : %s", essai, CONFIG["essais_reseau"],
                    url.split("?")[0], derniere)
        time.sleep(CONFIG["pause_entre_essais_s"])
    raise RuntimeError("Requete impossible vers %s -> %s" % (url.split("?")[0], derniere))


def marche_ouvert(dt):
    """Forex ouvert du dimanche 22h UTC au vendredi 22h UTC (marge d'une heure de chaque cote)."""
    j, h = dt.weekday(), dt.hour  # lundi = 0 ... dimanche = 6
    if j == 5:
        return False
    if j == 4 and h >= CONFIG["fermeture_vendredi_utc"]:
        return False
    if j == 6 and h < CONFIG["ouverture_dimanche_utc"]:
        return False
    return True


def verifier_pct(source, paire, pct):
    pct = float(pct)
    assert 0.0 <= pct <= 100.0, "%s %s : pourcentage hors bornes (%s)" % (source, paire, pct)
    return round(pct, 2)


# ---------------- LOGIQUE : sources retail ----------------
def source_dukascopy():
    """Renvoie {paire: pct_long} pour maintenant, et {decalage_h: {paire: pct}} pour le rattrapage."""
    codes = [p[:3] + "-" + p[3:] for p in TOUTES]
    texte = requete(CONFIG["dukascopy_url"], "POST", {"instrumentCodes": codes},
                    {"Origin": CONFIG["dukascopy_origine"],
                     "Referer": CONFIG["dukascopy_origine"] + "/"})
    lignes = json.loads(texte)["instrumentIndexes"]
    actuel, passe = {}, {}
    for ligne in lignes:
        paire = ligne["instrumentCode"].replace("-", "")
        idx = ligne["indexes"]
        actuel[paire] = verifier_pct("dukascopy", paire, idx["LAST"]["long"])
        for cle, heures in CONFIG["dukascopy_rattrapage_heures"].items():
            if cle in idx:
                passe.setdefault(heures, {})[paire] = verifier_pct("dukascopy", paire, idx[cle]["long"])
    return actuel, passe


def source_myfxbook():
    email, mdp = os.environ.get("MYFXBOOK_EMAIL"), os.environ.get("MYFXBOOK_PASSWORD")
    if not email or not mdp:
        return None  # pas de compte configure
    rep = json.loads(requete(CONFIG["myfxbook_login"] + "?" +
                             urllib.parse.urlencode({"email": email, "password": mdp})))
    if rep.get("error"):
        raise RuntimeError("Myfxbook refuse la connexion : %s" % rep.get("message"))
    session = rep["session"]
    try:
        rep = json.loads(requete(CONFIG["myfxbook_outlook"] + "?" +
                                 urllib.parse.urlencode({"session": session})))
        if rep.get("error"):
            raise RuntimeError("Myfxbook : %s" % rep.get("message"))
        resultat = {}
        for s in rep.get("symbols", []):
            if s.get("name") in TOUTES:
                resultat[s["name"]] = verifier_pct("myfxbook", s["name"], s["longPercentage"])
        return resultat
    finally:
        try:
            requete(CONFIG["myfxbook_logout"] + "?" + urllib.parse.urlencode({"session": session}))
        except Exception as e:
            log.warning("Deconnexion Myfxbook impossible (sans gravite) : %s", e)


def source_ig():
    cle, ident, mdp = (os.environ.get("IG_API_KEY"), os.environ.get("IG_USERNAME"),
                       os.environ.get("IG_PASSWORD"))
    if not cle or not ident or not mdp:
        return None
    base = CONFIG["ig_url_demo"] if os.environ.get("IG_DEMO", "1") == "1" else CONFIG["ig_url_reel"]
    entetes = {"X-IG-API-KEY": cle, "Version": "2", "Accept": "application/json; charset=UTF-8"}
    _, ent = requete(base + "/session", "POST", {"identifier": ident, "password": mdp},
                     entetes, renvoyer_entetes=True)
    ent = {k.lower(): v for k, v in ent.items()}
    jetons = {"X-IG-API-KEY": cle, "CST": ent["cst"], "X-SECURITY-TOKEN": ent["x-security-token"],
              "Version": "1", "Accept": "application/json; charset=UTF-8"}
    try:
        rep = json.loads(requete(base + "/clientsentiment?marketIds=" + ",".join(CONFIG["paires"]),
                                 entetes=jetons))
        resultat = {}
        for s in rep.get("clientSentiments", []):
            if s.get("marketId") in CONFIG["paires"]:
                resultat[s["marketId"]] = verifier_pct("ig", s["marketId"], s["longPositionPercentage"])
        return resultat
    finally:
        try:
            requete(base + "/session", "DELETE", entetes=jetons)
        except Exception as e:
            log.warning("Deconnexion IG impossible (sans gravite) : %s", e)


# ---------------- LOGIQUE : stockage retail ----------------
def lire_releves():
    """Renvoie {(heure, source, paire): ligne}."""
    releves = {}
    if os.path.exists(CONFIG["fichier_releves"]):
        with open(CONFIG["fichier_releves"], encoding="utf-8", newline="") as f:
            for ligne in csv.DictReader(f):
                releves[(ligne["heure_utc"], ligne["source"], ligne["paire"])] = ligne
    return releves


def ecrire_releves(releves):
    temporaire = CONFIG["fichier_releves"] + ".tmp"
    with open(temporaire, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=ENTETE_CSV)
        w.writeheader()
        for cle in sorted(releves):
            w.writerow(releves[cle])
    os.replace(temporaire, CONFIG["fichier_releves"])  # ecriture atomique


def ajouter(releves, heure, source, valeurs, rattrapage, releve_utc):
    """Ajoute des valeurs. Un rattrapage ne remplace jamais un vrai releve."""
    ajoutes = 0
    for paire, pct in valeurs.items():
        cle = (heure, source, paire)
        if rattrapage and cle in releves:
            continue
        releves[cle] = {"heure_utc": heure, "source": source, "paire": paire,
                        "pct_long": "%.2f" % pct, "rattrapage": "1" if rattrapage else "0",
                        "releve_utc": releve_utc}
        ajoutes += 1
    return ajoutes


def collecter_retail(etat):
    releves = lire_releves()
    avant = len(releves)
    t = maintenant()
    heure, releve_utc = heure_ronde(t), t.strftime("%Y-%m-%dT%H:%M:%SZ")
    reussites = 0
    for nom, fonction in (("dukascopy", source_dukascopy), ("myfxbook", source_myfxbook),
                          ("ig", source_ig)):
        e = etat.setdefault(nom, {})
        if nom in CONFIG["une_fois_par_heure"] and any(
                (heure, nom, p) in releves and releves[(heure, nom, p)]["rattrapage"] == "0"
                for p in CONFIG["paires"]):
            log.info("%s : deja releve pour %s -> on menage le quota de requetes", nom, heure)
            reussites += 1
            continue
        try:
            resultat = fonction()
            if resultat is None:
                log.info("%s : aucun identifiant configure -> source ignoree", nom)
                e.update(statut="non configure")
                continue
            passe = {}
            if nom == "dukascopy":
                resultat, passe = resultat
                if not marche_ouvert(t):
                    # Le "il y a 6 h / 1 jour / 5 jours" de Dukascopy part de SA derniere mise
                    # a jour (vendredi soir le week-end), pas de maintenant : dates fausses.
                    log.info("dukascopy : marche ferme -> pas de rattrapage (dates non fiables)")
                    passe = {}
            manquantes = [p for p in TOUTES if p not in resultat]
            n = ajouter(releves, heure, nom, resultat, False, releve_utc)
            for heures, valeurs in passe.items():
                h = heure_ronde(t - timedelta(hours=heures))
                k = ajouter(releves, h, nom, valeurs, True, releve_utc)
                if k:
                    log.info("%s : %d valeur(s) de rattrapage ajoutee(s) pour %s", nom, k, h)
            # Pas de valeurs dans le journal : sur un depot public, les journaux GitHub sont publics.
            log.info("%s : %d paires relevees (%s)%s", nom, n, ", ".join(sorted(resultat)),
                     (" ; paires absentes : " + ", ".join(manquantes)) if manquantes else "")
            e.update(statut="ok", dernier_succes=releve_utc, derniere_erreur=e.get("derniere_erreur"))
            reussites += 1
        except Exception as ex:
            log.error("%s : ECHEC -> %s", nom, ex)
            e.update(statut="erreur", derniere_erreur="%s : %s" % (releve_utc, str(ex)[:300]))
    ecrire_releves(releves)
    log.info("Releves retail : %d lignes (+%d)", len(releves), len(releves) - avant)
    return releves, reussites


def moyennes_horaires(releves):
    """Moyenne simple des courtiers pour chaque heure et chaque paire, avec reprise <= 3 h.
    Renvoie {(heure, paire): {"moyenne", "n", "reprises", "min", "max"}} (bruts PRIVES)."""
    par_paire = {p: {} for p in TOUTES}
    for (heure, source, paire), l in releves.items():
        if paire in par_paire:
            par_paire[paire].setdefault(heure, {})[source] = float(l["pct_long"])
    sortie, ignorees = {}, 0
    for paire, heures in par_paire.items():
        derniere = {}  # source -> (datetime, valeur)
        for heure in sorted(heures):
            dt = datetime.strptime(heure, "%Y-%m-%dT%H:00Z").replace(tzinfo=timezone.utc)
            for src, v in heures[heure].items():
                derniere[src] = (dt, v)
            valeurs, sources, reprises = [], [], 0
            for src, (dts, v) in derniere.items():
                age = (dt - dts).total_seconds() / 3600.0
                if age == 0:
                    valeurs.append(v)
                    sources.append(src)
                elif 0 < age <= CONFIG["reprise_max_heures"]:
                    valeurs.append(v)
                    sources.append(src)
                    reprises += 1
            if not valeurs:
                continue
            if len(valeurs) == 1 and sources[0] not in CONFIG["sources_publiables_seules"]:
                ignorees += 1
                continue
            moyenne = sum(valeurs) / len(valeurs)
            assert 0 <= moyenne <= 100
            sortie[(heure, paire)] = {"moyenne": round(moyenne, 2), "n": len(valeurs),
                                      "reprises": reprises, "min": round(min(valeurs), 2),
                                      "max": round(max(valeurs), 2)}
    if ignorees:
        log.info("Moyennes : %d heure(s) x paire(s) non publiee(s) (un seul courtier, "
                 "non reutilisable seul)", ignorees)
    return sortie


# ---------------- LOGIQUE : moyennes publiques ----------------
# Seules ces moyennes sont publiees. Les valeurs de chaque courtier restent dans prive/
# (Myfxbook interdit la reproduction de ses donnees). Avec moins de 3 courtiers, le min et
# le max reveleraient les valeurs de chacun : ils ne sont alors PAS publies.
ENTETE_MOYENNES = ["heure_utc", "paire", "moyenne", "n", "reprises", "min", "max"]


def lire_moyennes():
    moyennes = {}
    if os.path.exists(CONFIG["fichier_moyennes"]):
        with open(CONFIG["fichier_moyennes"], encoding="utf-8", newline="") as f:
            for l in csv.DictReader(f):
                moyennes[(l["heure_utc"], l["paire"])] = l
    return moyennes


def fusionner_moyennes(publiques, calculees):
    """Ajoute les moyennes recalculees. Si le stockage prive a ete perdu (cache GitHub
    efface), une heure deja publiee avec PLUS de courtiers n'est jamais degradee."""
    remplacees = 0
    for cle, m in calculees.items():
        ancienne = publiques.get(cle)
        if ancienne and int(ancienne["n"]) > m["n"]:
            continue
        bande = m["n"] >= CONFIG["bande_min_courtiers"]
        ligne = {"heure_utc": cle[0], "paire": cle[1], "moyenne": "%.2f" % m["moyenne"],
                 "n": str(m["n"]), "reprises": str(m["reprises"]),
                 "min": ("%.2f" % m["min"]) if bande else "", "max": ("%.2f" % m["max"]) if bande else ""}
        if ancienne != ligne:
            publiques[cle] = ligne
            remplacees += 1
    return remplacees


def ecrire_moyennes(moyennes):
    tmp = CONFIG["fichier_moyennes"] + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=ENTETE_MOYENNES)
        w.writeheader()
        for cle in sorted(moyennes):
            w.writerow(moyennes[cle])
    os.replace(tmp, CONFIG["fichier_moyennes"])


def series_page(moyennes, paires):
    """Series des paires demandees, a partir des moyennes publiques uniquement."""
    limite = maintenant() - timedelta(days=CONFIG["historique_page_jours"])
    sortie = {p: {"t": [], "long": [], "n": [], "reprises": [], "min": [], "max": []}
              for p in paires}
    for (heure, paire) in sorted(moyennes):
        if paire not in sortie:
            continue
        dt = datetime.strptime(heure, "%Y-%m-%dT%H:00Z").replace(tzinfo=timezone.utc)
        if dt < limite:
            continue
        l, s = moyennes[(heure, paire)], sortie[paire]
        s["t"].append(int(dt.timestamp()))
        s["long"].append(float(l["moyenne"]))
        s["n"].append(int(l["n"]))
        s["reprises"].append(int(l["reprises"]))
        s["min"].append(float(l["min"]) if l["min"] else None)
        s["max"].append(float(l["max"]) if l["max"] else None)
    for s in sortie.values():
        assert len(s["t"]) == len(s["long"]) == len(s["n"]) == len(s["min"]) == len(s["max"])
    return sortie


def purger_bruts(releves):
    """Ne garde que les releves bruts recents dans le stockage prive (taille du cache)."""
    limite = heure_ronde(maintenant() - timedelta(days=CONFIG["conserver_bruts_jours"]))
    avant = len(releves)
    for cle in [c for c in releves if c[0] < limite]:
        del releves[cle]
    if avant != len(releves):
        log.info("Stockage prive : %d releve(s) de plus de %d jours retire(s)",
                 avant - len(releves), CONFIG["conserver_bruts_jours"])


# ---------------- LOGIQUE : CFTC ----------------
def collecter_cftc(forcer):
    f = CONFIG["fichier_institutions"]
    if not forcer and os.path.exists(f):
        with open(f, encoding="utf-8") as fh:
            ancien = json.load(fh)
        age = (maintenant() - datetime.strptime(ancien["telecharge_utc"], "%Y-%m-%dT%H:%M:%SZ")
               .replace(tzinfo=timezone.utc)).total_seconds() / 3600.0
        if age < CONFIG["cftc_rafraichir_heures"]:
            log.info("CFTC : donnees de moins de %d h (%.1f h), pas de rechargement",
                     CONFIG["cftc_rafraichir_heures"], age)
            return ancien
    champs = ["report_date_as_yyyy_mm_dd", "open_interest_all"]
    for lg, sh in CONFIG["cftc_categories"].values():
        champs += [lg, sh]
    sortie = {"telecharge_utc": maintenant().strftime("%Y-%m-%dT%H:%M:%SZ"),
              "source": CONFIG["cftc_page"], "paires": {}}
    for paire, (code, inverse) in CONFIG["cftc_paires"].items():
        url = ("%s?$select=%s&$where=cftc_contract_market_code=%%27%s%%27"
               "&$order=report_date_as_yyyy_mm_dd%%20DESC&$limit=%d"
               % (CONFIG["cftc_url"], ",".join(champs), code, CONFIG["cftc_semaines"]))
        lignes = json.loads(requete(url))
        assert len(lignes) >= 2, "CFTC : pas assez de semaines pour " + paire
        lignes.reverse()  # du plus ancien au plus recent
        bloc = {"contrat": code, "inverse": inverse, "dates": [], "interet_ouvert": [],
                "categories": {c: {"pct_long": [], "long": [], "short": []}
                               for c in CONFIG["cftc_categories"]}}
        for l in lignes:
            bloc["dates"].append(l["report_date_as_yyyy_mm_dd"][:10])
            bloc["interet_ouvert"].append(int(float(l["open_interest_all"])))
            for cat, (lg, sh) in CONFIG["cftc_categories"].items():
                a, v = int(float(l.get(lg, 0) or 0)), int(float(l.get(sh, 0) or 0))
                if inverse:
                    a, v = v, a  # acheteur du contrat yen = vendeur de USD/JPY
                total = a + v
                bloc["categories"][cat]["long"].append(a)
                bloc["categories"][cat]["short"].append(v)
                bloc["categories"][cat]["pct_long"].append(round(100.0 * a / total, 1) if total else None)
        assert all(len(c["pct_long"]) == len(bloc["dates"]) for c in bloc["categories"].values())
        dernier = {c: bloc["categories"][c]["pct_long"][-1] for c in CONFIG["cftc_categories"]}
        log.info("CFTC %s (contrat %s%s), semaine du %s : %s", paire, code,
                 ", inverse" if inverse else "", bloc["dates"][-1],
                 ", ".join("%s %s%% long" % (c, v) for c, v in dernier.items()))
        sortie["paires"][paire] = bloc
    tmp = f + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(sortie, fh, ensure_ascii=True, indent=0)
    os.replace(tmp, f)
    return sortie


# ---------------- LOGIQUE : fichier de la page ----------------
def lire_etat():
    if os.path.exists(CONFIG["fichier_page"]):
        try:
            with open(CONFIG["fichier_page"], encoding="utf-8") as fh:
                return json.load(fh).get("etat_sources", {})
        except Exception as e:
            log.warning("Fichier de la page illisible, etat des sources remis a zero : %s", e)
    return {}


def ecrire_page(retail, retail_autres, institutions, etat):
    for nom, libelle in CONFIG["noms_sources"].items():
        etat.setdefault(nom, {})["nom"] = libelle
    etat["cftc"] = {"nom": "CFTC (Traders in Financial Futures)", "statut": "ok",
                    "dernier_succes": institutions["telecharge_utc"]}
    for e in etat.values():
        e.pop("valeurs", None)  # securite : aucune valeur de courtier dans le fichier public
    sortie = {"genere_utc": maintenant().strftime("%Y-%m-%dT%H:%M:%SZ"),
              "bande_min_courtiers": CONFIG["bande_min_courtiers"],
              "paires": CONFIG["paires"], "etat_sources": etat,
              "retail": retail, "retail_autres": retail_autres, "institutions": institutions["paires"]}
    tmp = CONFIG["fichier_page"] + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(sortie, fh, ensure_ascii=True, separators=(",", ":"))
    os.replace(tmp, CONFIG["fichier_page"])
    taille = os.path.getsize(CONFIG["fichier_page"]) / 1024.0
    log.info("Fichier de la page ecrit : %s (%.0f Ko)", CONFIG["fichier_page"], taille)


# ---------------- POINT D'ENTREE ----------------
if __name__ == "__main__":
    parseur = argparse.ArgumentParser(description="Releve du positionnement long/short")
    parseur.add_argument("--cftc", action="store_true", help="force le rechargement CFTC")
    args = parseur.parse_args()
    os.makedirs(os.path.dirname(CONFIG["fichier_releves"]), exist_ok=True)
    os.makedirs(os.path.dirname(CONFIG["fichier_moyennes"]), exist_ok=True)
    log.info("Debut du releve (%s UTC)", maintenant().strftime("%Y-%m-%d %H:%M"))
    etat = lire_etat()
    releves, reussites = collecter_retail(etat)
    code_sortie = 0
    try:
        institutions = collecter_cftc(args.cftc)
    except Exception as ex:
        log.error("CFTC : ECHEC -> %s", ex)
        if not os.path.exists(CONFIG["fichier_institutions"]):
            raise
        with open(CONFIG["fichier_institutions"], encoding="utf-8") as fh:
            institutions = json.load(fh)
        log.warning("CFTC : on garde les donnees du %s", institutions["telecharge_utc"])
        code_sortie = 1
    purger_bruts(releves)
    ecrire_releves(releves)
    moyennes = lire_moyennes()
    k = fusionner_moyennes(moyennes, moyennes_horaires(releves))
    ecrire_moyennes(moyennes)
    log.info("Moyennes publiques : %d heures x paires (%d mise(s) a jour)", len(moyennes), k)
    ecrire_page(series_page(moyennes, CONFIG["paires"]), series_page(moyennes, CONFIG["paires_sup"]), institutions, etat)
    if reussites == 0:
        log.error("AUCUN courtier n'a repondu : rien de neuf pour les particuliers cette heure-ci")
        code_sortie = 1
    log.info("Fin du releve : %d courtier(s) sur 3 ont repondu", reussites)
    sys.exit(code_sortie)
