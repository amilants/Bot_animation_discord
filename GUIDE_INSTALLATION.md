# Guide d'installation : du dossier au bot en ligne

Ce guide part de zéro. Suis les étapes dans l'ordre, sans en sauter.
Compte environ 30 minutes la première fois.

> **Le vocabulaire en bref**
> - **Bot** : un compte Discord automatique piloté par un programme (ici, le dossier `Bot_animation_discord`).
> - **Token** : le mot de passe du bot. Quiconque l'a peut contrôler ton bot. **Ne le montre jamais, à personne, nulle part.**
> - **Serveur Discord** : ta communauté (ce que Discord appelle parfois « guild »).
> - **Héberger** : faire tourner le programme sur un ordinateur allumé en permanence.
> - **Terminal** : la fenêtre où l'on tape des commandes (sous Windows : PowerShell).

---

## Étape 1 : Créer le bot sur le site de Discord

1. Va sur <https://discord.com/developers/applications> et connecte-toi avec ton compte Discord.
2. Clique sur **New Application** (en haut à droite).
3. Donne un nom (par exemple *Animations RP*), coche la case d'acceptation des conditions, puis clique sur **Create**.
4. Dans l'onglet **General Information**, tu peux ajouter une image (l'avatar du bot) et une description.

### Récupérer le token

1. Dans le menu de gauche, clique sur **Bot**.
2. Clique sur **Reset Token**, confirme (Discord peut te demander ton mot de passe ou ton code 2FA).
3. Clique sur **Copy**. Garde-le quelque part pour l'étape 3 ; il ne s'affichera plus jamais.
   Si tu le perds, refais simplement *Reset Token* (l'ancien cesse alors de fonctionner).
4. Toujours sur cette page, dans **Privileged Gateway Intents**, **laisse les trois interrupteurs désactivés**. Le bot n'en a pas besoin.

> ⚠️ Si ton token se retrouve par erreur dans un message, une capture d'écran ou sur GitHub :
> retourne immédiatement sur cette page et clique sur **Reset Token**.

### (Facultatif) Rendre le bot privé

Par défaut, n'importe qui disposant du lien d'invitation peut ajouter ton bot à son serveur.
Pour l'éviter : onglet **Installation** → *Install Link* sur **None** → enregistre, puis onglet
**Bot** → désactive **Public Bot**.

---

## Étape 2 : Inviter le bot sur ton serveur

Il te faut la permission **Gérer le serveur** sur ce serveur (c'est le cas si tu en es propriétaire).

1. Dans le menu de gauche, clique sur **OAuth2**, puis descends jusqu'à **OAuth2 URL Generator**.
2. Dans **Scopes**, coche :
   - `bot`
   - `applications.commands`
3. Une zone **Bot Permissions** apparaît en dessous. Coche uniquement :
   - **View Channels** (voir les salons)
   - **Send Messages** (envoyer des messages)
   - **Send Messages in Threads** (envoyer dans les fils)
   - **Embed Links** (intégrer des liens : nécessaire pour les beaux encadrés)

   Et, uniquement si tu veux utiliser `/nettoyer` (vider un salon) :
   - **Manage Messages** (gérer les messages)
   - **Read Message History** (lire l'historique : parfois absent de la liste, voir l'encadré ci-dessous)

   Ne coche **pas** *Administrator* : le bot n'en a pas besoin, et c'est plus sûr ainsi.

> 💡 **Ajouter des permissions à un bot déjà invité** (ou si une permission n'apparaît pas dans la
> liste) : dans Discord, **Paramètres du serveur → Rôles →** le rôle qui porte le nom du bot →
> **Permissions**, puis active **Gérer les messages** et **Voir les anciens messages**.
> Vérifie aussi que le salon concerné ne retire pas ces permissions au bot.
4. Copie l'URL générée tout en bas, colle-la dans ton navigateur, choisis ton serveur, puis clique sur **Autoriser**.

Le bot apparaît maintenant dans la liste des membres, **hors ligne**. C'est normal : le programme ne tourne pas encore.

### Récupérer l'identifiant de ton serveur

Il permet aux commandes d'apparaître immédiatement pendant tes tests.

1. Dans Discord : **Paramètres utilisateur** (roue dentée) → **Avancés** → active **Mode développeur**.
2. Fais un clic droit sur l'icône de ton serveur (colonne de gauche) → **Copier l'identifiant du serveur**.
   Tu obtiens un grand nombre, par exemple `123456789012345678`.

---

## Étape 3 : Lancer le bot sur ton ordinateur (test)

Le dossier du bot est déjà prêt sur ton PC (`Documents\Bot_animation_discord`), et Python
et les dépendances sont déjà installés dans le sous-dossier `.venv`.

### 3.1 Créer le fichier `.env` (tes secrets)

1. Dans le dossier du bot, fais une copie du fichier `.env.example` et renomme-la **`.env`**
   (juste `.env`, sans rien devant).
   *Astuce Windows : si l'Explorateur cache les extensions, ouvre plutôt le dossier dans VS Code,
   clic droit sur `.env.example` → Copier, Coller, puis renomme la copie.*
2. Ouvre `.env` avec VS Code ou le Bloc-notes et remplis :

   ```dotenv
   DISCORD_TOKEN=colle_ici_ton_token
   TEST_GUILD_ID=colle_ici_l_identifiant_de_ton_serveur
   DATABASE_PATH=data/bot.sqlite3
   ```

   Pas d'espaces autour du `=`, pas de guillemets.
3. Enregistre.

### 3.2 Démarrer

1. Dans VS Code : menu **Terminal** → **Nouveau terminal**. Vérifie que la ligne affiche bien le dossier `Bot_animation_discord`.
2. Tape (copie-colle) puis appuie sur Entrée :

   ```powershell
   .venv\Scripts\python main.py
   ```

3. Tu dois voir, après quelques secondes, des lignes comme :

   ```
   INFO     bot 8 commandes synchronisées sur le serveur de test.
   INFO     bot Connecté en tant que Animations RP#1234 (…) sur 1 serveur(s).
   ```

4. Dans Discord, le bot passe **en ligne**. Tape `/` dans un salon : les commandes du bot apparaissent.

**Pour arrêter le bot** : clique dans le terminal et appuie sur `Ctrl + C`.
Tant que le terminal est ouvert et l'ordinateur allumé, le bot fonctionne. Si tu fermes l'un des deux, il s'arrête.

> 🔁 **Réinstaller les dépendances** (sur un autre PC, par exemple) :
> ```powershell
> python -m venv .venv
> .venv\Scripts\python -m pip install -r requirements.txt
> ```
> Python 3.10 ou plus récent est requis ; il se télécharge sur <https://www.python.org/downloads/>.
> Pendant l'installation, coche **« Add python.exe to PATH »**.

### 3.3 Vérifier que tout fonctionne (tests automatiques)

```powershell
.venv\Scripts\python -m unittest
```

Le terminal doit afficher `OK` à la fin.

---

## Étape 4 : Configurer le bot sur ton serveur

À faire une seule fois, avec un compte qui a la permission **Gérer le serveur**.

1. **Créer un rôle organisateur** (facultatif mais conseillé) : Paramètres du serveur → Rôles →
   Créer un rôle, par exemple *Animateur*, et donne-le aux personnes qui organiseront les jeux.
2. **Créer un salon** pour les animations, par exemple `#animations`, et vérifie que le bot peut
   le voir et y écrire (si le salon est privé, ajoute le rôle du bot dans ses permissions).
3. Dans Discord, tape ces commandes :

   | Commande | Exemple | Effet |
   |---|---|---|
   | `/config salon` | `salon: #animations` | Les annonces de jeux seront publiées là. |
   | `/config role` | `role: @Animateur` | Ce rôle peut lancer, arrêter et gérer les récompenses. |
   | `/config monnaie` | `nom: $ Stereopoly` | Nom affiché pour les récompenses. |
   | `/config fuseau` | `fuseau: Europe/Brussels` | Déjà réglé par défaut, à changer seulement si besoin. |
   | `/config voir` | — | Affiche la configuration actuelle. |

4. **Test rapide** : `/animation lancer jeu: Quiz`, clique sur **Participer**, puis sur
   **🚀 Démarrer**. Les questions doivent arriver.

> 📍 **Faire parler le bot dans un seul salon.** Une fois `/config salon` réglé, tous les messages
> publics du bot (annonces, questions, résultats, classement) partent dans ce salon. Ailleurs, il
> ne répond qu'en éphémère : seule la personne qui a tapé la commande voit la réponse.
> Pour verrouiller aussi côté Discord : Paramètres du serveur → **Intégrations** → ton bot →
> **Salons** : retire « Tous les salons » et ajoute uniquement le salon des animations. Les commandes
> ne pourront alors être utilisées que là.

> 💡 **Qui voit quelles commandes ?** Les commandes `/config` sont masquées aux membres sans la
> permission *Gérer le serveur*. Pour affiner (par exemple masquer `/animation` aux joueurs) :
> Paramètres du serveur → **Intégrations** → ton bot → choisis rôles et salons commande par commande.
> Quoi qu'il arrive, le bot revérifie lui-même les droits à chaque commande sensible.

---

## Étape 5 : Héberger le bot 24 h/24

Sur ton PC, le bot s'arrête dès que tu l'éteins. Pour qu'il reste en ligne en permanence, il faut
le faire tourner sur une machine toujours allumée. Trois possibilités, de la plus simple à la plus solide :

| Option | Coût | Difficulté | Pour qui ? |
|---|---|---|---|
| **A. Ton PC allumé** | Électricité | ⭐ | Tests, petites soirées ponctuelles |
| **B. Hébergeur de bots avec panneau web** | Gratuit à quelques € / mois | ⭐⭐ | Débutants qui veulent du 24 h/24 sans ligne de commande |
| **C. Petit serveur VPS Linux** | Environ 4 à 6 € / mois | ⭐⭐⭐ | La solution la plus fiable et la plus souple |

Les tarifs changent souvent : vérifie-les sur le site de l'hébergeur avant de t'engager.
Quelle que soit l'option, **le bot ne doit tourner qu'à un seul endroit à la fois**. Si tu le lances
sur ton PC et sur un hébergeur avec le même token, les deux vont se gêner.

### Option A : ton PC

Garde le terminal ouvert, et règle Windows pour qu'il ne se mette pas en veille
(Paramètres → Système → Alimentation → Veille : *Jamais*). C'est suffisant pour un événement d'un soir.

### Option B : hébergeur « panneau de bot »

Ces services (souvent basés sur le panneau *Pterodactyl*) proposent un serveur « Python » ou
« discord.py » prêt à l'emploi. Cherche par exemple « discord bot hosting python » et choisis
une offre qui indique :

- **Python 3.10 ou plus récent** ;
- un **stockage persistant** (les fichiers ne doivent pas être effacés à chaque redémarrage : c'est là que vit la base `data/bot.sqlite3`) ;
- un **redémarrage automatique** en cas de plantage.

Démarche générale (les noms varient d'un hébergeur à l'autre) :

1. Crée un serveur de type **Python**.
2. Dans l'onglet **Files** (Fichiers), envoie tout le contenu du dossier du bot,
   **sauf** le dossier `.venv` (inutile et lourd) et `__pycache__`.
3. Crée le fichier `.env` directement dans le gestionnaire de fichiers de l'hébergeur (avec ton token).
   Laisse `TEST_GUILD_ID` vide si le bot sert sur plusieurs serveurs.
4. Dans les réglages de démarrage (**Startup**), indique le fichier principal `main.py`
   et, s'il est demandé, le fichier de dépendances `requirements.txt`.
5. Clique sur **Start** et regarde la **Console** : tu dois voir « Connecté en tant que… ».

### Option C : VPS Linux (pas à pas)

Un VPS est un petit ordinateur loué dans un centre de données. Exemples d'hébergeurs européens :
Hetzner, OVHcloud, Scaleway, IONOS. Choisis l'offre la moins chère avec **Ubuntu 24.04** ;
1 Go de mémoire suffit largement.

**1. Se connecter.** L'hébergeur te donne une adresse IP et un mot de passe (ou te fait créer une clé SSH).
Dans PowerShell sur ton PC :

```powershell
ssh root@ADRESSE_IP_DU_SERVEUR
```

Réponds `yes` à la première question, puis tape le mot de passe (rien ne s'affiche pendant la frappe, c'est normal).

**2. Préparer la machine** (sur le serveur) :

```bash
apt update && apt upgrade -y
apt install -y python3 python3-venv
adduser --disabled-password --gecos "" botrp
```

**3. Récupérer le code depuis GitHub** (sur le serveur). Le dépôt est privé : GitHub te demandera
ton nom d'utilisateur et, à la place du mot de passe, un **jeton d'accès** (GitHub → Settings →
Developer settings → Personal access tokens → *Fine-grained tokens* → accès en lecture seule
au dépôt `Bot_animation_discord`, permission *Contents: Read*).

```bash
apt install -y git
sudo -u botrp git clone https://github.com/amilants/Bot_animation_discord.git /home/botrp/bot
```

Le dépôt ne contient ni `.env` ni la base de données : c'est voulu. Pour reprendre tes données
de test, copie `data/bot.sqlite3` de ton PC vers `/home/botrp/bot/data/` avec **WinSCP**
(<https://winscp.net>), bot arrêté.

**4. Installer le bot** (sur le serveur) :

```bash
cd /home/botrp/bot
rm -rf .venv                       # au cas où le dossier Windows aurait été copié
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
nano .env                          # colle ton token, Ctrl+O, Entrée pour enregistrer, Ctrl+X pour quitter
chown -R botrp:botrp /home/botrp/bot
chmod 600 .env                     # seul le bot peut lire le token
sudo -u botrp .venv/bin/python -m unittest   # doit finir par OK
```

**5. Démarrage automatique** : crée un service qui lance le bot au démarrage et le relance s'il plante.

```bash
cp /home/botrp/bot/deploy/botrp.service /etc/systemd/system/
```

Ce fichier (fourni dans le dépôt, dossier `deploy/`) contient :

```ini
[Unit]
Description=Bot Discord d'animations RP
After=network-online.target
Wants=network-online.target

[Service]
User=botrp
WorkingDirectory=/home/botrp/bot
ExecStart=/home/botrp/bot/.venv/bin/python main.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Puis active-le :

```bash
systemctl daemon-reload
systemctl enable --now botrp
systemctl status botrp        # doit indiquer « active (running) »
```

**Commandes utiles ensuite :**

| Besoin | Commande |
|---|---|
| Voir les journaux en direct | `journalctl -u botrp -f` (quitter : `Ctrl+C`) |
| Redémarrer après une mise à jour | `systemctl restart botrp` |
| Arrêter | `systemctl stop botrp` |

**Mettre à jour le bot** : envoie tes modifications sur GitHub depuis ton PC
(`git add -A`, `git commit -m "…"`, `git push`), puis sur le serveur :

```bash
bash /home/botrp/bot/deploy/update.sh
```

Le script récupère le nouveau code, met à jour les dépendances et redémarre le bot.
`.env` et `data/` ne sont jamais touchés.

---

## Étape 6 : Sauvegardes et sécurité

- Toutes les données (scores, parties, récompenses) sont dans **`data/bot.sqlite3`**.
- Le bot crée automatiquement une copie **toutes les 2 heures** (et à chaque démarrage) dans
  **`data/backups/`**, et supprime celles de **plus de 30 jours**. Inutile de compter sur l'hébergeur.
  Fréquence et durée se changent dans `config.py` (`BACKUP_INTERVAL_HOURS`, `BACKUP_RETENTION_DAYS`).
- Ces copies restent sur le même hébergement que le bot. Pour te protéger si l'hébergement perd ses
  données, un organisateur tape régulièrement **`/sauvegarde`** dans Discord : le bot fait une copie
  immédiate et l'envoie en privé, à télécharger sur ton PC.
- Pour restaurer : arrête le bot, remplace `data/bot.sqlite3` par une sauvegarde (renomme-la
  `bot.sqlite3`), supprime `bot.sqlite3-wal` et `bot.sqlite3-shm` s'ils existent, puis redémarre.
- Les parties en cours **survivent aux redémarrages** : le bot reprend là où il en était.
- Ne donne jamais le fichier `.env` à quelqu'un, même à un « développeur » qui propose de t'aider.

---

## En cas de problème

| Symptôme | Solution |
|---|---|
| `DISCORD_TOKEN manquant` | Le fichier `.env` n'existe pas, est mal nommé (`.env.txt` ?) ou le token est vide. |
| `Improper token has been passed` | Token incorrect ou réinitialisé : refais *Reset Token* et recolle-le. |
| `403 Forbidden … Missing Access` au démarrage | `TEST_GUILD_ID` est faux, ou le bot n'a pas été invité sur ce serveur (étape 2). |
| Les commandes n'apparaissent pas | Avec `TEST_GUILD_ID` vide, Discord peut mettre jusqu'à 1 h. Sinon redémarre Discord (`Ctrl+R`). |
| « Je n'ai pas les permissions nécessaires… » | Donne au rôle du bot : voir le salon, envoyer des messages, intégrer des liens. |
| « Réservé aux organisateurs » | Configure `/config role`, et donne ce rôle à la personne. |
| Le bot est hors ligne | Le programme ne tourne pas : vérifie le terminal ou `systemctl status botrp`. |
| `python` n'est pas reconnu | Réinstalle Python en cochant *Add python.exe to PATH*. |

Documentation officielle : [Discord](https://discord.com/developers/docs/intro) ·
[discord.py](https://discordpy.readthedocs.io/) · [Python](https://docs.python.org/fr/3/).
