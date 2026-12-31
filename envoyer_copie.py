# ============================================================
# envoyer_copie.py
# Objectif: envoyer les moyennes des particuliers a un stockage prive, sans mot de passe
# Inputs: data/positionnement.json, identite signee par GitHub (OIDC), variable URL_RECEPTION
# Outputs: donnees rangees dans le stockage ; code de sortie 1 si l'envoi echoue
# Utilisation: lance par .github/workflows/releve.yml, apres l'enregistrement. Ne modifie jamais ce depot.
# ============================================================
import gzip
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

CONFIG = {
    "fichier": os.path.join("data", "positionnement.json"),
    "nom": "particuliers",
    "audience": "terminal-macro",
    "agent": "positionnement-forex/1.0",
    "delai_s": 30,
}


def log(m):
    print(datetime.now(timezone.utc).strftime("%H:%M:%S"), m, flush=True)


def preparer(chemin):
    """Relit le fichier et le compresse. Un fichier casse leve une erreur : rien n'est envoye."""
    with open(chemin, encoding="utf-8") as f:
        d = json.load(f)
    if not d.get("genere_utc") or not d.get("retail"):
        raise ValueError("fichier du releve incomplet")
    return gzip.compress(json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9)


def main():
    racine = os.path.dirname(os.path.abspath(__file__))
    corps = preparer(os.path.join(racine, CONFIG["fichier"]))
    demande = urllib.request.Request(os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"] + "&audience=" + CONFIG["audience"],
                                     headers={"Authorization": "bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]})
    with urllib.request.urlopen(demande, timeout=CONFIG["delai_s"]) as r:
        jeton = json.load(r)["value"]
    envoi = urllib.request.Request(os.environ["URL_RECEPTION"].rstrip("/") + "/" + CONFIG["nom"], data=corps, method="POST",
                                   headers={"Authorization": "Bearer " + jeton, "Content-Type": "application/gzip", "User-Agent": CONFIG["agent"]})
    with urllib.request.urlopen(envoi, timeout=CONFIG["delai_s"]) as r:  # un refus leve une erreur : le passage devient rouge
        log(f"{CONFIG['nom']}: {len(corps) // 1024} Ko, reponse {r.status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
