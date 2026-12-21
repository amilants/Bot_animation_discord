# Bot Discord : Animations RP

Bot autonome d'animations communautaires et RP (Python, discord.py 2.7, SQLite).
Il gère les inscriptions, les parties chronométrées, l'XP, les classements et un registre des
récompenses. **Le bot ne verse aucune monnaie** : les organisateurs versent les gains
manuellement dans le jeu, puis le confirment dans le bot.

- 📘 **[Guide d'installation](GUIDE_INSTALLATION.md)** : créer le bot, l'inviter, le lancer et l'héberger.
- 🎲 **[Guide des jeux et fonctionnalités](GUIDE_JEUX.md)** : utilisation au quotidien.

## Démarrage rapide

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env      # puis renseigner DISCORD_TOKEN (et TEST_GUILD_ID pour tester)
.venv\Scripts\python main.py
```

Tests : `.venv\Scripts\python -m unittest` (Linux/macOS : `.venv/bin/python`).
Python 3.10 ou plus récent requis.

## État d'avancement

| Phase | Contenu | État |
|---|---|---|
| 1. Socle | Connexion, SQLite et migrations, configuration par serveur, permissions | ✅ |
| 2. MVP | Quiz, Juste prix, Boîte mystère, inscriptions, scores, XP, récompenses | ✅ |
| 2 bis. Multijoueur | Pierre-papier-ciseaux (duel, tournoi), Rébus, Petit bac, Loup-Garou, concours de tenues | ✅ |
| 3. RP | Contrats mystères, `/mission`, `/preuve`, `/validation`, bingo, mallette | 🔜 |
| 4 à 6 | Multijoueur, votes, saisonniers, programmation automatique | 🔜 |

Rien n'a encore été testé sur un vrai serveur Discord : la suite de tests simule les parties.

## Architecture

```text
main.py              Démarrage, synchronisation des commandes, boucle d'échéances, sauvegardes
backups.py           Sauvegardes SQLite : création, rétention (30 jours), liste
config.py            Variables d'environnement et barème (XP, sauvegardes)
database.py          SQLite : migrations (PRAGMA user_version), transactions, requêtes
permissions.py       Contrôle organisateur / administrateur
ui.py                Bouton persistant AnimButton, embeds d'annonce et de classement
utils.py             Fuseaux horaires, formats
games/engine.py      Cycle de vie : registration → running → finished | cancelled
games/base.py        Interface d'un jeu (start, on_deadline, on_action, on_cancel)
games/quiz.py, price.py, mystery_box.py, rps.py, rebus.py, petit_bac.py
games/normalize.py   Normalisation des réponses libres (accents, casse, ponctuation)
cogs/                Commandes slash : admin, backup, games, leaderboard, rewards ;
                     annonces ponctuelles, réponse automatique aux messages privés
data/                Contenus modifiables (questions, objets, boîtes) et base SQLite
tests/               Tests unitaires et parties simulées
```

**Principes de conception :**

- Chaque échéance est stockée en base (`events.next_deadline`). Une boucle d'une seconde traite
  les échéances dépassées sous un verrou par événement. Après un redémarrage, les parties reprennent.
- Les boutons ont des identifiants stables (`anim:<événement>:<action>:<argument>`) gérés par un
  `DynamicItem` : ils restent fonctionnels après un redémarrage.
- La clôture d'une partie est une transaction conditionnelle (`status = 'running'`) : scores, XP et
  gains ne sont créés qu'une seule fois. Les contraintes `UNIQUE` empêchent les doubles inscriptions,
  les doubles réponses et les doubles gains.
- Dates stockées en secondes Unix UTC ; affichage via les horodatages Discord ou dans le fuseau du serveur.
- Aucun intent privilégié, aucune permission Administrateur, mentions désactivées par défaut.

**Ajouter un jeu :** créer une sous-classe de `games.base.Game` (méthodes `start`, `on_deadline` et
`on_action`), l'ajouter à `GAME_CLASSES` dans `games/__init__.py`. Elle apparaît alors dans `/animation lancer`.
Réglages facultatifs d'inscription par jeu : `min_players`, `default_places`, `max_places`,
`registration_seconds` (par défaut : comportement d'origine, inscriptions ouvertes jusqu'au signal).
Un jeu peut renseigner `GameResult.active` pour réserver l'XP de participation aux joueurs ayant joué.
