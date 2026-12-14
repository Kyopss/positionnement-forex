# Positionnement : qui achète, qui vend ?

Page qui montre, sur les 7 paires majeures (EUR/USD, GBP/USD, USD/JPY, USD/CHF, USD/CAD,
AUD/USD, NZD/USD), le pourcentage d'acheteurs (long) et de vendeurs (short) :

- **Particuliers** : moyenne simple des courtiers qui publient la position de leurs clients,
  relevée toutes les 30 minutes, affichable en 1h, 4h, jour ou semaine.
- **Professionnels** : rapport CFTC « Traders in Financial Futures » (fonds spéculatifs,
  institutions, banques, autres professionnels, petits porteurs), une donnée par semaine.

## Comment ça tourne

| Pièce | Rôle |
|---|---|
| `collecteur.py` | relève les courtiers et la CFTC, écrit les fichiers de `data/` |
| `.github/workflows/releve.yml` | lance `collecteur.py` sur les serveurs de GitHub à h+07 et h+37, puis enregistre `data/` |
| `index.html` | la page (GitHub Pages), relit `data/positionnement.json` toutes les 10 minutes |
| `data/retail_moyennes.csv` | moyenne des courtiers par heure et par paire (+ nombre de courtiers ; écart min/max seulement à partir de 3 courtiers) |
| `prive/releves_bruts.csv` | valeurs de chaque courtier : **jamais publiées**, gardées 30 jours dans le cache GitHub, chiffré |
| `data/institutions.json` | historique CFTC (160 semaines) par paire et par catégorie |
| `data/positionnement.json` | fichier lu par la page |

Ton PC n'intervient pas : le relevé continue quand il est éteint.

## Ce qui est publié, ce qui ne l'est pas

Seule la **moyenne** des courtiers est publiée. Les valeurs de chaque courtier restent privées,
parce que Myfxbook interdit la reproduction de ses données :

- elles ne sont jamais commitées (`prive/` est ignoré par git) ;
- d'un relevé à l'autre, elles passent par le cache de GitHub, chiffrées avec le secret `CLE_PRIVE` ;
- les journaux des relevés n'affichent aucune valeur ;
- avec moins de 3 courtiers, l'écart min/max n'est pas publié (il donnerait chaque valeur) ;
- une heure où seul Myfxbook a répondu n'est pas publiée (la moyenne serait sa valeur brute).

Si le cache est perdu (clé changée, cache effacé), rien de public n'est abîmé : une heure déjà
publiée n'est jamais remplacée par une moyenne faite avec moins de courtiers.

## Sources

| Source | Clé | Historique disponible chez la source |
|---|---|---|
| Dukascopy (SWFX Sentiment Index) | aucune | non (seulement il y a 6 h et 1 jour, utilisés pour boucher un trou) |
| Myfxbook (Community Outlook) | compte gratuit | non |
| IG (Client Sentiment) | compte gratuit + clé API | non |
| CFTC | aucune | oui (depuis 2006) |

Aucun courtier ne donne d'historique continu : l'historique des particuliers commence le jour
du premier relevé et se construit ensuite tout seul.

## Brancher un courtier (secrets GitHub)

Dans le dépôt GitHub : Settings > Secrets and variables > Actions > New repository secret.

- Obligatoire : `CLE_PRIVE` (une longue chaîne aléatoire, sert à chiffrer le stockage privé)
- Myfxbook : `MYFXBOOK_EMAIL`, `MYFXBOOK_PASSWORD`
- IG : `IG_API_KEY`, `IG_USERNAME`, `IG_PASSWORD`, et `IG_DEMO` = `1` si c'est un compte démo
  (`0` pour un compte réel)

Les secrets ne sont jamais écrits dans le dépôt ni dans les journaux.

## Lancer à la main

```powershell
python -I collecteur.py
```

## Limites à connaître

- Chaque courtier ne voit que ses propres clients : c'est un échantillon du marché.
- CFTC : contrats à terme de Chicago seulement, positions du mardi publiées le vendredi.
- Les catégories CFTC « banques (dealers) » reflètent surtout la contrepartie de leurs clients,
  pas leur avis.
- La moyenne publiée et les chiffres de Dukascopy (publics) permettent, par calcul, de retrouver
  approximativement la valeur Myfxbook tant qu'il n'y a que 2 courtiers.
- Ce n'est ni un signal d'entrée ni un conseil d'investissement.
