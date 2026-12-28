# Guide des jeux et des fonctionnalités

Ce guide explique comment utiliser le bot au quotidien : pour les **joueurs**, puis pour les
**organisateurs**. Il décrit la version actuelle (phases « socle » et « MVP » du cahier des charges).

---

## 1. Ce que le bot sait faire aujourd'hui

| Disponible ✅ | Prévu plus tard 🔜 |
|---|---|
| Quiz, Juste prix, Boîte mystère | Qui suis-je ?, Dernier survivant |
| Pierre-papier-ciseaux (duel et tournoi), Rébus, Petit bac | |
| Inscriptions avec boutons, places limitées | Contrats mystères, missions privées, preuves RP |
| Parties automatiques et chronométrées | Bingo RP, Mallette disparue, Le traître, Assassin secret |
| XP, niveaux, victoires, classements mensuel et global | Enchères, votes (Fashion Week, Awards…) |
| Registre des récompenses (en attente / versé / annulé) | Événements saisonniers, programmation automatique |
| Reprise des parties après un redémarrage | |

Les commandes `/mission`, `/preuve` et `/validation` du cahier des charges arriveront avec les jeux RP de la phase suivante.

> **Important : le bot ne verse jamais d'argent.** Il ne touche pas à la monnaie Stereopoly.
> Il note qui a gagné quoi ; un organisateur fait le versement dans le jeu, puis le confirme dans le bot.

---

## 2. Pour les joueurs

### Les commandes

| Commande | À quoi ça sert |
|---|---|
| `/jeux` | Voir la liste des animations disponibles. |
| `/participer` | S'inscrire à l'animation ouverte (ou clique simplement sur **Participer**). |
| `/profil` | Voir ton niveau, ton XP, tes victoires et tes récompenses. |
| `/classement` | Le top 10 du mois (ou `periode: Global` pour le classement depuis le début). |
| `/recompenses` | La liste de tes gains et leur statut de versement. |
| `/animation lancer` | Lancer toi-même une animation (voir [section 4](#4-lancer-et-gérer-une-animation)). |

Les réponses du bot qui ne concernent que toi (inscription, profil, erreurs…) sont
**éphémères** : toi seul·e les vois, avec la mention « Seul·e vous pouvez voir ceci ».
Pas besoin d'ouvrir tes messages privés.

### Déroulement d'une partie

1. Un membre ou un organisateur publie une **annonce** avec ces boutons :
   - ✅ **Participer** : t'inscrit (une seule fois) ;
   - 🚪 **Quitter** : te désinscrit, tant que la partie n'a pas commencé ;
   - 📜 **Règles** : affiche les règles du jeu, rien que pour toi ;
   - 🏆 **Classement** : affiche le classement du mois.
2. L'annonce indique le **nombre de places**, la **récompense** et l'heure de **début** (à ton heure locale).
3. Les inscriptions restent ouvertes jusqu'à ce que toutes les places soient prises
   (la partie démarre alors toute seule) ou que l'animateur lance la partie.
   **Seuls les inscrits peuvent jouer.** Le bouton 🚀 **Démarrer** est réservé à la personne qui a
   lancé l'animation et aux organisateurs.
4. À la fin, le bot publie les **résultats** et désactive les boutons.

### Ce que tu gagnes

| Action | XP |
|---|---|
| Participer à une partie terminée | **+10 XP** |
| Gagner | **+50 XP** en plus, et +1 victoire |

Ton **niveau** = 1 + (XP ÷ 100, arrondi à l'unité inférieure). Exemple : 250 XP → niveau 3.
L'XP n'a aucune valeur en dehors du bot.

Si l'animation prévoit une **récompense** (par exemple 5 000 $ Stereopoly), elle apparaît dans
`/recompenses` avec le statut **⏳ En attente de versement**, puis **✅ Versé** quand un organisateur
l'a confirmée. Une partie annulée ne rapporte ni XP ni récompense.

---

## 3. Les jeux en détail

### ❓ Quiz

- **10 questions** à choix multiples (4 réponses), **20 secondes** par question par défaut.
- Chaque question s'affiche avec des boutons **A, B, C, D**. Tu cliques sur ta réponse : elle est
  enregistrée **sans message de confirmation**. Le bot ne t'écrit que si ta réponse est refusée
  (déjà répondu, trop tard, pas inscrit).
- **Une seule réponse par question**, impossible de changer d'avis.
- À la fin du chrono, la bonne réponse s'affiche en vert, avec le nombre de bonnes réponses.
  Une pause de 5 secondes précède la question suivante.
- **Classement** : le plus de bonnes réponses gagne. En cas d'égalité, le **temps cumulé** le plus court
  l'emporte (une question sans réponse compte pour 20 s).
- Pas de vainqueur si personne n'a trouvé une seule réponse.

*Il y a **100 questions**, dans `data/questions.json`. Le bot retient, pour chaque serveur, celles
déjà posées : il pioche d'abord parmi les questions jamais vues, puis parmi les plus anciennes. Avec
10 questions par partie, une question ne revient donc qu'**après 10 parties**. L'ordre reste aléatoire.*

### 💰 Juste prix

- Une partie compte **5 objets** (montre en or, yacht, pizza…), présentés **l'un après l'autre**.
- Pour chaque objet, tu as **15 secondes** : clique sur **✍️ Proposer mon estimation**, une petite
  fenêtre s'ouvre, tape un nombre (`12500`, `12 500` ou `12.500` sont acceptés) et valide : la fenêtre
  se ferme, sans message de confirmation. Sois rapide !
- **Une seule estimation par objet**, et personne ne voit celles des autres.
- À la fin du chrono, le **vrai prix** est révélé avec le **podium de la manche**, puis l'objet suivant
  arrive environ 6 secondes plus tard.
- **Points par objet** : 🥇 **3 pts**, 🥈 **2 pts** et 🥉 **1 pt** pour les trois estimations les plus
  proches (au-dessus ou en dessous). En cas d'égalité parfaite, la plus rapide passe devant.
- **Victoire** : le plus de points après les 5 objets. En cas d'égalité, l'**écart moyen** le plus faible
  (en %) l'emporte. Un objet sans estimation compte comme un écart de 100 %.
- Les résultats finaux rappellent le prix des 5 objets et donnent le classement complet.

*Il y a **100 objets** (de la pizza à l'île privée), tirés au hasard à chaque partie (jamais deux fois
le même dans une partie), chacun avec une illustration. Ils sont dans `data/price_items.json`.*

### 🎁 Boîte mystère *(temporairement indisponible)*

> Ce jeu est désactivé pour le moment. Pour le réactiver : dans `config.py`, remplace
> `DISABLED_GAMES = {"boite_mystere"}` par `DISABLED_GAMES = set()`, puis redémarre le bot.

- Trois boîtes : l'une contient **le gros lot**, une autre **un gage RP**, la dernière **un lot de consolation**.
- Le contenu est **tiré au sort avant** que quiconque choisisse (le bot ne peut pas tricher selon vos choix).
- Clique sur **Boîte 1, 2 ou 3** : **un seul choix**, définitif. Plusieurs joueurs peuvent choisir la même boîte.
- Après **60 secondes**, les boîtes s'ouvrent et le bot montre qui a choisi quoi.
- **Tous** ceux qui ont choisi le gros lot gagnent la récompense annoncée.
- Le **gage RP est facultatif** et toujours bienveillant : on peut le refuser.

*Les gages et les lots de consolation sont dans `data/mystery_box.json`.*

> **Pierre-papier-ciseaux et Petit bac** : la partie démarre dès que c'est complet, ou au
> signal **🚀 Démarrer** (2 joueurs minimum).
>
> **Rébus** : les inscriptions restent ouvertes **2 minutes**. Il faut au moins
> **2 joueurs** : sinon, la partie est annulée automatiquement. La partie démarre dès que c'est complet,
> à la fin des 2 minutes, ou plus tôt avec **🚀 Démarrer**. Seuls les joueurs qui ont réellement joué
> gagnent l'XP de participation.

### ✂️ Pierre-papier-ciseaux

- **`places: 2`** (ou rien) : un **duel**. Le premier qui clique sur **Participer** est l'adversaire.
- **3 à 32 places** : un **tournoi à élimination directe**. Le tableau est tiré au sort ; si le nombre
  de joueurs n'est pas une puissance de deux, certains sont **exemptés** du premier tour, au hasard.
  Tous les duels d'un tour se jouent en même temps, chacun dans son propre message.
- Chaque duel se joue en **2 manches gagnantes**. Une égalité ne compte pas.
- À chaque manche : **🪨 Pierre**, **📄 Papier** ou **✂️ Ciseaux**, en **30 secondes**. Le bot confirme
  ton choix en privé ; il est **définitif**. Le message public indique seulement qui a joué.
- 🪨 bat ✂️ · ✂️ bat 📄 · 📄 bat 🪨. Les deux choix sont révélés quand les deux joueurs ont joué.
- **Absences** : un seul joueur absent perd la manche ; les deux absents, le duel est annulé.
- **Au bout de 15 manches**, le joueur en tête gagne ; à égalité, duel nul.
- En tournoi, un duel nul ou annulé ne qualifie personne : l'adversaire suivant passe sans jouer.
  Le vainqueur du tournoi doit avoir gagné au moins un duel.

### 🧩 Rébus

- **5 rébus**, **45 secondes** chacun. Tout le monde voit le même rébus, avec son **thème**
  (🎬 Cinéma, 💬 Expression…). Un **second indice** arrive à mi-temps.
- **✍️ Proposer une réponse** ouvre une fenêtre privée. Le bot répond en privé : ✅ juste ou ❌ faux.
- **3 tentatives** par rébus, avec 2 secondes d'attente entre deux essais.
- Majuscules, accents, tirets et apostrophes ne comptent pas (« spiderman » = « Spider-Man »),
  mais un mot différent n'est jamais accepté.
- **Points** dans l'ordre des bonnes réponses : 🥇 **10**, 🥈 **7**, 🥉 **5**, puis **3** pour les suivants.
  Si tout le monde a trouvé, la solution est révélée tout de suite.
- Le plus de points gagne ; égalité = victoire partagée.

*Il y a **125 rébus** dans `data/rebus.json`. Comme pour le Quiz, le bot pioche d'abord ceux jamais
posés sur ton serveur.*

### 📝 Petit bac

- **4 joueurs** par défaut : la partie démarre au quatrième. L'option `places` permet d'aller de 2 à 20.
- **5 manches**, **90 secondes** chacune. Une **lettre** commune (jamais deux fois la même dans une
  partie) et **5 catégories** (prénom, animal, ville, métier…).
- **📝 Remplir mes réponses** ouvre ta grille privée. Tu peux la rouvrir et la modifier jusqu'à la fin du
  chrono. Une grille envoyée après la fin est refusée.
- **🔒 Terminer ma grille** la verrouille, après confirmation. La manche se termine quand tout le
  monde a terminé, ou à la fin du chrono.
- **Vérification** : la réponse doit commencer par la lettre. Le bot connaît déjà beaucoup de mots ;
  une réponse **inconnue** n'est pas refusée d'office, elle passe en **validation** :
  1. **Vote anonyme** des autres joueurs pendant 30 secondes (pas de vote sur sa propre réponse).
     Il faut au moins 2 votes et une majorité nette.
  2. Sinon, **les organisateurs tranchent** pendant 60 secondes avec les mêmes boutons. Un clic
     d'organisateur décide tout de suite, même pendant le vote.
  3. Sans décision : réponse **« non vérifiée »**, 0 point.

  À deux joueurs, on passe directement à la décision des organisateurs.
- **Mémoire des mots** : une décision d'organisateur est **retenue pour ce serveur**. Un mot accepté
  est ensuite reconnu tout seul dans cette catégorie, un mot refusé est refusé d'office. Les votes des
  joueurs, eux, ne sont pas retenus.
  - `/petitbac mots` (animateurs) : voir les mots acceptés ✅ et refusés ❌, par catégorie.
  - `/petitbac oublier` (animateurs) : oublier un mot retenu par erreur ; il repassera au vote.
- **Points** : réponse valable **unique 10**, donnée par plusieurs joueurs **5** chacun,
  invalide ou vide **0**.
- Le plus de points sur les 5 manches gagne ; égalité = victoire partagée.

*Lettres, catégories et mots connus sont dans `data/petit_bac.json`.*

### 👗 Concours de tenues

Il se joue dans son **propre salon**, avec ses propres commandes :

| Commande | Qui ? | À quoi ça sert |
|---|---|---|
| `/tenues lancer` | animateurs | Heure du vote (22h30 par défaut), thème, salon, durée du vote en heures (12 par défaut, 24 maximum). |
| `/tenues photos` | tout le monde | Revoir les tenues déjà envoyées. |
| `/tenues retirer` | animateurs | Retirer la photo d'un membre. |

- **📸 Envoyer ma tenue** : une photo par personne, publiée avec son nom et un **message
  facultatif** (300 caractères), remplaçable jusqu'au vote.
- À l'heure choisie (fuseau du serveur), le **vote s'ouvre tout seul**. Si l'heure est déjà passée, c'est
  pour le lendemain. Il faut au moins **2 tenues**, sinon le concours est annulé.
- **Tout le monde** peut voter, même sans avoir participé : une voix, pas pour soi. **Les votes sont publics.**
- La tenue la plus choisie gagne ; égalité = victoire partagée. **Ce jeu ne rapporte pas d'XP** et ne
  compte pas dans le classement.
- Le **gagnant choisit le thème suivant** avec le bouton **🎨 Choisir le thème** sous les résultats (à égalité :
  le premier qui propose). **Le concours suivant s'ouvre aussitôt** sur ce thème, dans le même salon, avec la
  même heure de vote et la même durée. Sans gagnant (aucun vote) ou si ce concours est annulé, relance avec
  `/tenues lancer` : il reprend le thème choisi ; l'option `theme` permet d'en imposer un autre.
- L'option `salon` n'est utile que la première fois : le bot reprend ensuite le salon du dernier concours.
- Le bot y a besoin de : voir le salon, envoyer des messages, intégrer des liens, joindre des fichiers,
  voir les anciens messages.

---

## 4. Lancer et gérer une animation

**Tout membre peut lancer une animation.** Tu es **organisateur** si tu as le rôle organisateur
(réglé avec `/config role`) ou la permission **Gérer le serveur**.

| Action | Membre | Organisateur |
|---|---|---|
| Lancer une animation | ✅ une seule active à la fois | ✅ sans limite |
| Mettre une récompense en jeu | ❌ XP uniquement | ✅ |
| Démarrer la partie (🚀 ou `/animation demarrer`) | ✅ uniquement la sienne | ✅ toutes |
| Annuler une partie (`/animation stop`) | ❌ | ✅ |
| Gérer les récompenses (`/recompense …`) | ❌ | ✅ |

### Lancer une animation : `/animation lancer`

| Option | Obligatoire ? | Par défaut | Explication |
|---|---|---|---|
| `jeu` | oui | — | Quiz ou Juste prix (Boîte mystère quand elle est réactivée). |
| `places` | non | 0 | Nombre maximum de joueurs. **0 = illimité.** |
| `recompense` | non | 0 | Montant **par gagnant**, dans la monnaie du serveur. **0 = XP uniquement.** Réservé aux organisateurs. |
| `duree` | non | selon le jeu | Secondes par manche : 20 par question au quiz, 15 par objet au juste prix, 60 pour la boîte mystère. |

**Exemple** : `/animation lancer jeu: Juste prix places: 20 recompense: 5000`
→ 20 joueurs maximum, 5 000 pour le gagnant.

Une partie qui n'a pas démarré au bout d'**1 heure est annulée automatiquement** (sauf le concours de tenues,
qui attend l'heure du vote). Elle commence :
- **automatiquement dès que toutes les places sont prises** (si tu as fixé un nombre de `places`) ;
- ou quand tu cliques sur le bouton **🚀 Démarrer** de l'annonce, même si toutes les
  places ne sont pas prises. Seuls toi (qui as lancé l'animation) et les organisateurs peuvent l'utiliser.

Avec `places: 0` (illimité), seul le bouton Démarrer lance la partie.

L'annonce est publiée dans le salon configuré (ou, à défaut, dans le salon où tu tapes la commande).
Le bot te répond en privé avec le **numéro de l'animation** (par exemple `#12`).

### Les autres commandes d'animation

| Commande | Effet |
|---|---|
| `/animation demarrer evenement: 12` | Même effet que le bouton 🚀 Démarrer : ferme les inscriptions et lance la partie. |
| `/animation stop evenement: 12 raison: …` | *(organisateurs)* Annule la partie. Boutons désactivés, **aucun XP ni gain** attribué. |
| `/animation liste` | Les animations en cours ou ouvertes, avec le nombre d'inscrits. |

Dans le champ `evenement`, Discord te propose automatiquement les animations actives : pas besoin de retenir les numéros.

Si **personne n'est inscrit** quand tu cliques sur Démarrer, le bot te prévient et les inscriptions
restent ouvertes. Une animation qui n'a jamais démarré s'annule avec `/animation stop`.

### Gérer les récompenses *(désactivées pour le moment)*

> Les récompenses en argent sont désactivées : les parties ne rapportent que de l'XP, et
> l'option `recompense` ainsi que les commandes `/recompenses` et `/recompense` sont masquées.
> Pour les réactiver : dans `config.py`, remplace `REWARDS_ENABLED = False` par
> `REWARDS_ENABLED = True`, puis redémarre le bot. La suite de cette section s'applique alors.

Après chaque partie avec récompense, les gains des vainqueurs sont enregistrés **en attente**.

1. `/recompense attente` : liste ce qu'il reste à verser, par exemple
   `#7 · @Lena · 5 000 $ Stereopoly · animation #12 · ⏳ En attente de versement`.
2. Tu fais le versement **toi-même dans le jeu** (Stereopoly).
3. `/recompense verser numero: 7` : le gain passe à **✅ Versé**, avec ton nom et la date.
4. En cas d'erreur ou de triche : `/recompense annuler numero: 7`.

Un gain ne peut être confirmé ou annulé **qu'une seule fois**. Un joueur ne peut pas recevoir deux
fois le gain d'une même animation. Pour consulter les gains d'un joueur : `/recompenses membre: @Lena`.

### Configuration (administrateurs)

Voir le [guide d'installation](GUIDE_INSTALLATION.md#étape-4--configurer-le-bot-sur-ton-serveur) :
`/config salon`, `/config role`, `/config monnaie`, `/config fuseau`, `/config voir`.
Le nom de la monnaie s'applique aux animations lancées **après** le changement.

### Présenter le bot : `/presentation`

*(organisateurs)* Publie, dans le salon où tu tapes la commande, une carte de bienvenue pour les
joueurs : les jeux disponibles, comment jouer, la progression (XP, niveaux), les récompenses et
les commandes utiles. Pense ensuite à l'épingler (clic droit sur le message → Épingler).

La liste des jeux se met à jour toute seule : un jeu désactivé n'y apparaît pas.

### Message automatique « Venez jouer ! »

Toutes les **4 heures**, le bot poste dans le salon des animations (`/config salon`) un message qui
invite les membres à **lancer une partie** : une phrase d'accroche, les jeux disponibles et la commande
`/animation lancer`.

- **À chaque démarrage du bot**, l'invitation est envoyée tout de suite, puis toutes les 4 heures.
- **Pendant une partie en cours**, rien n'est envoyé : le bot réessaie quelques minutes après la fin.
- **Pas d'encombrement** : la nouvelle invitation remplace la précédente, qui est supprimée.
- Rien n'est envoyé tant que `/config salon` n'est pas réglé.

**Réglages** dans `config.py`, puis redémarre le bot :
- `INVITE_INTERVAL_HOURS = 4` : l'intervalle, en heures ;
- `INVITES_ENABLED = False` : pour couper complètement ces messages.

### Sauvegarder les données : `/sauvegarde`

*(organisateurs)* Fait immédiatement une copie de la base (scores, XP, parties, réglages) et te
l'envoie **en privé** sous forme de fichier `.sqlite3`. Télécharge-le et garde-le sur ton PC : si
l'hébergement perd ses données, c'est ce fichier qui permet de tout récupérer.

- En plus, le bot se sauvegarde **tout seul toutes les 2 heures** et garde les copies **30 jours**
  dans `data/backups/` sur l'hébergement.
- Option `fichier: False` : faire la copie sur l'hébergement sans recevoir le fichier.
- Une sauvegarde par minute au maximum.
- Si le bot est présent sur plusieurs serveurs, le fichier n'est pas envoyé (il contient les
  données de tous les serveurs) ; la copie est quand même faite sur l'hébergement.

### Annonce des nouveaux jeux

Au premier démarrage après la mise à jour, le bot publie **une seule fois** dans le salon des
animations une annonce des trois nouveaux jeux. Elle ne repart pas aux redémarrages suivants.
Si `/config salon` n'est pas encore réglé, elle attend qu'il le soit.

### Messages privés au bot

Si quelqu'un écrit au bot en message privé, il reçoit une réponse automatique : le bot ne lit pas
les messages privés, et pour tout problème il faut s'adresser à **Khaez HARLOW**. Une seule réponse
par personne et par heure. Le nom se change dans `config.py` (`SUPPORT_CONTACT`).

### Vider un salon : `/nettoyer`

Supprime les messages d'un salon, par exemple pour repartir à zéro dans #vos-jeux.

| Option | Par défaut | Explication |
|---|---|---|
| `salon` | le salon actuel | Salon à nettoyer. |
| `nombre` | tous | Ne supprimer que les N messages les plus récents. |
| `garder_epingles` | oui | Conserver les messages épinglés (règles, présentation…). |

- **Qui peut l'utiliser ?** Les membres qui ont la permission **Gérer les messages** dans ce salon.
  La commande est invisible pour les autres.
- **Confirmation obligatoire** : le bot affiche un récapitulatif et attend que tu cliques sur
  **🗑️ Oui, supprimer**. Sans clic dans les 60 secondes, rien n'est supprimé.
- **Toujours conservés** : les messages des animations en cours (sinon la partie serait cassée).
- **⚠️ C'est définitif.** Les messages supprimés ne peuvent pas être récupérés.
- **Durée** : quelques secondes pour les messages récents. Discord impose de supprimer **un par un**
  ceux de plus de 14 jours, ce qui prend environ une seconde par message. Pour un vieux salon
  très rempli, il peut être plus simple de le recréer.
- **Le bot a besoin** des permissions **Gérer les messages** et **Voir les anciens messages**
  (voir le [guide d'installation](GUIDE_INSTALLATION.md#étape-2--inviter-le-bot-sur-ton-serveur)).

---

## 5. Personnaliser le contenu

Tu peux modifier les fichiers du dossier `data/` avec VS Code, puis **redémarrer le bot**.
Garde bien la ponctuation (guillemets, virgules, crochets). En cas d'erreur de syntaxe, le bot refuse de démarrer et indique la ligne fautive.

**Ajouter une question de quiz** (`data/questions.json`) : ajoute un bloc avant le `]` final,
et n'oublie pas la virgule après le `}` du bloc précédent :

```json
  {
    "id": "q101",
    "question": "Quelle est la capitale de la Belgique ?",
    "choices": ["Liège", "Bruxelles", "Namur", "Gand"],
    "answer": 1
  }
```

Une nouvelle question n'a jamais été posée : elle sortira donc dans les toutes prochaines parties.

- `id` : unique, jamais réutilisé ;
- `choices` : 2 à 4 réponses ;
- `answer` : position de la bonne réponse **en comptant à partir de 0** (0 = A, 1 = B, 2 = C, 3 = D) ;
- facultatif : `"explanation": "…"`, affiché sous la correction.

**Ajouter un objet au Juste prix** (`data/price_items.json`) :

```json
{"name": "Piano droit", "emoji": "🎹", "price": 4500, "description": "Il manque juste le do."}
```

- `emoji` : l'illustration affichée en vignette (le bot la convertit en image) ;
- `price` : un nombre entier, sans espace ;
- facultatif : `"unit": "$"` pour changer l'unité (par défaut `€`).

**Mettre une vraie photo** : ajoute `"image"` à l'objet. Elle s'affiche en grand sous le texte.
- Une photo **sur Internet** : `"image": "https://exemple.com/photo.jpg"` (le lien doit finir par
  .png, .jpg, .gif ou .webp et rester en ligne).
- Une photo **de ton ordinateur** : copie-la dans le dossier `data/images/`, puis écris seulement
  son nom : `"image": "piano.jpg"`. C'est la solution la plus fiable. Si le fichier est
  introuvable, le bot refuse de démarrer et te dit lequel manque.

**Ajouter un gage ou une consolation** (`data/mystery_box.json`) : ajoute une phrase entre
guillemets dans la liste `gages` ou `consolations`.

**Ajouter un rébus** (`data/rebus.json`) : copie un bloc existant, donne-lui un nouvel `id`
(`r126`…), puis remplis `symbols` (les emojis), `theme`, `hint` (second indice), `answer`,
`accepted_answers` (autres écritures acceptées), `explanation` et `difficulty`
(`facile`, `moyen` ou `difficile`). Pour retirer un rébus sans le supprimer : `"enabled": false`.
Fais relire les rébus ambigus avant de les activer.

**Petit bac** (`data/petit_bac.json`) : ajoute des mots dans la liste `words` d'une catégorie pour
qu'ils soient acceptés d'office. Les variantes d'un même mot se séparent par `|`
(`"Pays-Bas|Hollande"`). Les lettres possibles sont dans `letters`. Les mots tranchés par les
animateurs pendant les parties sont retenus dans la base de données (voir `/petitbac mots`).

Pour changer le barème d'XP (10 / 50) ou la fréquence des sauvegardes, modifie les valeurs en haut de `config.py`.

---

## 6. Bonnes pratiques et garde-fous intégrés

- Les jeux restent **fictifs et volontaires**. Le gage RP se refuse librement.
- Le bot **ne mentionne (ping) personne** : pas de notifications en rafale.
- Les réponses arrivées après la fin du chrono sont **refusées**, tout comme les doubles clics.
- Les scores et classements de chaque serveur sont **séparés**.
- Toutes les actions sensibles (lancement, annulation, configuration, versements) sont **enregistrées**
  dans un journal interne (table `audit_log` de la base).
- Après un redémarrage, les boutons des anciens messages **continuent de fonctionner** et les parties reprennent.

---

## 7. Questions fréquentes

**Un joueur dit qu'il ne peut pas répondre.**
Il ne s'est probablement pas inscrit avant le début. Les inscriptions ferment au lancement de la partie.

**Le bot a redémarré pendant un quiz.**
La partie reprend : la question en cours est corrigée, puis la suite continue normalement.

**Je me suis trompé·e de récompense en lançant l'animation.**
Annule avec `/animation stop` et relance-la. Si la partie est déjà finie, annule le gain concerné
avec `/recompense annuler` et note la correction à part.

**Peut-on jouer à plusieurs animations en même temps ?**
Oui. Dans ce cas, `/participer` demande de préciser le numéro, ou il suffit de cliquer sur le bouton de la bonne annonce.
