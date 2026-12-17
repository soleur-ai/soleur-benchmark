# Soleur Bench

Application web qui lance automatiquement les tests du benchmark Soleur (modèles × harnais × prompts DoctoAnimo),
mesure chaque exécution et centralise les résultats pour les comparer.

## Démarrage (après clonage)

```bash
git clone https://github.com/Soleur-ai/soleur-benchmark.git && cd soleur-benchmark
```

`./start.sh` (arrêt : `./start.sh stop`). Rien d'autre à faire : le lanceur choisit seul le mode.
**Sous Windows : `start.bat`** (voir [Windows](#windows)).

- **Conteneur** si Docker est utilisable et qu'il reste au moins 2 Go libres là où Docker stocke ses images
  (souvent `/var/lib/docker`). Il crée `.env` depuis `.env.example`, construit l'image et ouvre <http://127.0.0.1:8000>.
  Sous Linux, Ollama doit alors écouter hors loopback (`OLLAMA_HOST=0.0.0.0`) pour être joint depuis le conteneur.
- **Sans conteneur** sinon (Docker absent, pas les droits, démon arrêté, **`/var` plein**…) : il lance
  `./start-local.sh`, qui installe les dépendances Python dans `.venv` (dans ce dossier, rien dans `/var`), joint
  Ollama sur `127.0.0.1:11434` et réutilise les harnais installés sur la machine (OpenCode…). Ctrl+C ou
  `./start.sh stop` pour arrêter. Le message affiché au lancement dit quel mode a été choisi et pourquoi.
- Forcer un mode : `MODE=local ./start.sh` ou `MODE=docker ./start.sh`. Seuil réglable : `MIN_FREE_MB=1024 ./start.sh`.

Prérequis : **Python 3** (mode sans conteneur) ou **Docker**. **Ollama est géré par le lanceur**
(`scripts/ollama.sh`, utilisable seul) :

| Situation | Ce que fait `./start.sh` |
|---|---|
| Ollama répond | rien |
| Ollama installé mais arrêté | le démarre (journal `data/ollama.log`) ; `./start.sh stop` l'arrête ensuite |
| Ollama absent (Linux) | propose de l'installer dans `~/.local/ollama` **sans droits admin** (version 0.40.7, ~1,5 Go) |
| Ollama absent (macOS) | affiche la marche à suivre (`brew install ollama`) |
| Modèles de `config/models.yaml` absents | le signale en une ligne, sans question : installation depuis l'onglet **Modèles** de l'app |

Sans terminal (lancement automatique), Ollama n'est pas installé sans `ASSUME_YES=1` : le lanceur affiche
seulement quoi faire. Autres réglages : `OLLAMA_VERSION`, `OLLAMA_INSTALL_DIR`, `SKIP_OLLAMA_CHECK=1`.

**Autres serveurs que Ollama** : tout serveur compatible OpenAI (`api: openai` dans `config/models.yaml`, exemple
commenté en bas du fichier). Mesures plus limitées : ni VRAM, ni part GPU, ni tokens/s, et la fenêtre de contexte
se règle côté serveur.

**Modèles en ligne (Scaleway, payant)** : pour tester de gros modèles que nos PC ne font pas tourner
(Mistral Medium 3.5 128B, gpt-oss 120B…). Mettre la clé dans `.env` (copie de `.env.example`) :
`SCW_SECRET_KEY=…` (console Scaleway > IAM > API keys) et `SCW_BASE_URL=https://api.scaleway.ai/<id-du-projet>/v1`
(l'adresse de l'exemple Python de la console : elle choisit le projet facturé), puis relancer l'app. Ces modèles apparaissent alors
dans « Nouvelle campagne », **jamais cochés d'office** (chaque essai coûte des tokens ; 1 million offert au total).
Sans clé, ils sont cachés. La clé ne sort pas de l'app : le proxy l'ajoute, les harnais reçoivent une fausse clé.
Ne jamais committer `.env`.

**Online models (OpenRouter, paid)**: add `OPENROUTER_API_KEY=…` to `.env`, then restart. OpenRouter
(United States) forwards each request to a model provider it chooses, often outside the EU. Sent: the DoctoAnimo
context, the benchmark prompt and, through a harness, any file the agent reads on this computer. Every request
asks OpenRouter (`data_collection: deny`) to route only to providers whose stated policy is not to store or train
on prompts: a routing preference, not a guarantee. The AI judge stays on Scaleway.
Every teammate uses their own OpenRouter key and credits (each person is OpenRouter's customer). The search box lists
OpenRouter's models and prices even without a key; `:free` and `:online` variants are not offered (rate-limited, or
they change the test conditions). Costs are those OpenRouter reports for each call (plus the upstream charge when
you use your own provider keys); a call that reports none is priced at its tokens × the listed price (a harness call cancelled before its usage
report counts $0: see docs/DATA_SCIENCE.md). Set a credit
limit on the key and turn off auto top-up in your OpenRouter settings: an agent run through a harness can read the
key (see Security). The Codex harness (Responses API)
is untested against OpenRouter. Scaleway gives 1 million free tokens in total; OpenRouter has no such allowance.

### Windows

Double-cliquer sur **`start.bat`** (ou `.\start.bat` dans un terminal ; arrêt : `.\start.bat stop`). Il fait la même
chose que `./start.sh` en mode sans conteneur : `.venv`, Ollama, connexion GitHub, ouverture de
<http://127.0.0.1:8000>. Pas besoin de changer la politique d'exécution de PowerShell : `start.bat` lance
`start.ps1` avec `-ExecutionPolicy Bypass` pour ce script seulement.

| Prérequis | Installation (sans droits admin) |
|---|---|
| Python 3.10+ | `winget install Python.Python.3.12` |
| Git | `winget install Git.Git` (partage des résultats) |
| Ollama | proposé par `start.bat` s'il manque (`winget install Ollama.Ollama`) ; s'il est installé mais arrêté, `start.bat` le démarre en arrière-plan |
| Node.js (harnais npm : Codex, Qwen Code, Pi, Continue) | `winget install OpenJS.NodeJS.LTS` |
| uv (harnais Python : Mistral Vibe, OpenHands, Hermes) | `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |

- Mêmes réglages que sous Linux (`.env` ou variables : `PORT`, `HARNESS_TIMEOUT`, `PC_NAME`, `AUTO_SHARE=0`…).
  Ex. : `$env:PC_NAME="pc-4060"; .\start.bat`.
- Connexion GitHub : `scripts\github.bat` (équivalent de `./scripts/github.sh`). Tests : `.\test.bat`.
- Le bouton **Redémarrer maintenant** (après `git pull`) marche aussi : `start.bat` relance l'app.
- Conteneur (Docker Desktop) seulement si demandé : `$env:MODE="docker"; .\start.bat`. Le mode sans conteneur est
  celui qui utilise la carte graphique via Ollama pour Windows, les harnais du PC et le partage git.
- Ce qui change sous Windows, dans le code (`app/compat.py`) : les harnais npm (raccourcis `.cmd`) sont lancés
  directement avec `node` (cmd.exe couperait le prompt au premier retour à la ligne) ; le dossier personnel vide de
  chaque essai est aussi donné par `USERPROFILE` ; un essai arrêté tue tout l'arbre de processus du harnais ; la
  machine (processeur, RAM, carte graphique) est lue dans Windows. OpenCode s'installe depuis l'archive Windows
  officielle (empreinte vérifiée). La version du benchmark est la même que sous Linux : les campagnes faites sous
  Windows sont comparées avec celles des autres PC.

## Tests

`./test.sh` (Windows : `.\test.bat`) : même règle que `./start.sh`. Dans un conteneur si Docker peut servir (étape `test` du Dockerfile,
comme la CI), sinon directement dans `.venv`. Sur une machine où OpenCode est installé, les 2 tests qui supposent
OpenCode absent sont sautés.

## Où sont les résultats

Tout est dans l'application (onglet **Résultats**) : base SQLite dans `./data/bench.sqlite` (persistante entre les
redémarrages), export **CSV** / **JSON** pour les partager. Pas de site statique.

### Résultats de toute l'équipe (partage automatique)

À la fin de chaque campagne **terminée** (pas arrêtée), l'app écrit les **essais réussis** dans
`resultats/<date>_<pc>_c<n°>.json` et les **pousse toute seule** sur la branche **`resultats`** du dépôt GitHub
(jamais sur `main` : le code n'est pas touché). Un fichier par campagne et par PC, donc pas de conflit git.
L'onglet **Résultats** affiche ensuite les campagnes de tout le monde et des agrégats par modèle × harnais × PC ;
bouton **Récupérer les résultats des autres** (fait aussi au démarrage de l'app).

- **Connexion GitHub** (sans elle, rien n'est envoyé) : `./scripts/github.sh`. Il installe
  l'outil `gh` dans `~/.local/gh` si besoin (sans droits admin), ouvre la connexion dans le navigateur (code à
  8 caractères sur github.com/login/device) puis règle git. `./start.sh` vérifie la connexion à chaque lancement et
  propose de la faire. Pour envoyer, il faut aussi le droit d'écrire dans le dépôt (un mainteneur vous l'accorde).
- Si l'envoi est impossible, l'app le dit avec la marche à suivre : encadré dans **Résultats** (pas connecté, pas les
  droits, pas de réseau) et rappel sous « Lancer la campagne ». Les campagnes restent sur le PC (colonne **Partage** :
  « erreur », bouton **Réessayer**) et sont **renvoyées toutes seules** au lancement suivant ou au clic sur
  « Vérifier à nouveau ». Une campagne arrêtée n'est pas envoyée, sauf avec le bouton **Partager**.
- **À chaque lancement**, l'app récupère les derniers résultats de l'équipe (date affichée dans l'onglet), puis
  de nouveau à l'ouverture de l'onglet si la dernière récupération date de plus de 5 minutes.
- **AI judge grades are shared too.** A campaign launched with an AI judge is graded first, then shared: each answer
  of the file carries its grades (verdict, score /5 per criterion, the judge's reasons). History > Answers shows them
  for your campaigns and the team's. An answer graded later from its window pushes the same file again. Failed grades
  stay on the PC. A campaign without a judge only has the automatic format checks (no quality grade).
- Copie locale de la branche : `data/partage/` (git worktree). Nom du PC : `PC_NAME=salle-B-4060 ./start.sh`
  (par défaut, un nom anonyme et stable `pc-xxxxxx`, calculé à partir du nom réseau, qui n'est jamais publié).
  Désactiver : `AUTO_SHARE=0 ./start.sh`.
- **Le dépôt est public** : les résultats partagés sont visibles par tous. Le dossier personnel (`/home/<nom>`) est
  remplacé par `~` dans les fichiers envoyés ; l'auteur est le compte GitHub connecté.
- Mode conteneur : pas de dépôt git dans le conteneur, donc pas de partage. Utiliser `MODE=local ./start.sh`.

## Utilisation

1. **Nouvelle campagne** : **préréglages** en un clic (`config/presets.yaml` : campagne complète, avec / sans
   harnais, modèles seuls, essai rapide), ou cocher modèles, harnais, prompts, répétitions → *Lancer*. Un harnais est
   refusé si la fenêtre de contexte est sous son minimum (`min_ctx` dans `config/harnesses.yaml`, 16 384 tokens : ses
   instructions en prennent ~6 000, ses réponses seraient coupées).
   Un modèle du benchmark **non téléchargé** dans Ollama est grisé, avec la commande `ollama pull` à taper (le serveur
   refuse aussi de le lancer) ; si Ollama ne répond pas, un message le dit. Sous le bouton : **durée estimée** de la
   campagne, d'après la durée moyenne des essais déjà faits sur cette machine (même modèle × harnais × prompt, sinon
   même modèle × harnais) ; « inconnue » tant qu'il n'y a pas d'historique.
2. **Campagnes** : bouton **Relancer les essais en erreur** (dans la même campagne, les réussis sont gardés).
   Avancement en direct (en attente / en cours / réussi / erreur), historique, détail d'un run
   (réponse brute, vérifications, erreur). Pour chaque run en cours : **étape** (chargement du modèle, lecture du
   prompt, réflexion, génération, harnais, contrôles), **tokens générés et tok/s en direct**, chronos, et
   **fin estimée** de chaque essai (durée moyenne sur cette machine) et **temps restant estimé** de la campagne. Partout dans l'app : indicateur « Campagne en cours n/N » dans l'en-tête,
   avancement dans le titre de l'onglet, notification du navigateur à la fin (si autorisée).
3. **Historique et partage** : campagnes de l'**équipe** (qui, machine, modèles, harnais, conformité) et de **ce PC** (statut,
   partage, bouton **Supprimer** avec confirmation). **Réponses** affiche toutes les réponses d'une campagne, groupées par
   prompt. Export **CSV** / **JSON** des essais de ce PC.
4. **Compare** (4 tabs): results of this PC and of the team together.
   - **Answers**: pick one instruction, then the models to read side by side (removable chips, one column per model
     with the verdict, time, tokens, cost, the answer and the automatic checks). Machine and Harness filters on top.
     Only runs of the current prompt version are shown.
   - **Leaderboard**, **Analysis** and **Criteria** share one **filter bar** (test conditions, machine, harness, domain,
     origin, « à refaire » runs hidden by default). By default one machine only (this PC, else the fullest one): speed
     depends mostly on the machine. **Analysis** holds the sub-tabs *Avec / sans harnais*, *Matériel et coût*,
     *Échecs*, *Duel A / B*, *Détail d'une config*; **Criteria** holds *Par prompt*, *Définition des critères*.
   - **Leaderboard** also has a **prompt × configuration matrix** (✔ 2/2, ◐ 1/2, ✘ 0/2, – = no automatic check;
     footer rows: pass rate and median time; a click on a row opens the Answers tab on that prompt).
   - **Leaderboard, key figures and table**: cartes « le plus conforme / le plus rapide / meilleur compromis », puis une ligne par configuration
     (modèle × harnais × machine) : éditeur, origine et licence du modèle, essais réussis et **échecs**, conformité par
     domaine en carte de chaleur, durée (médiane et min–max), **tokens utilisés** (total et par réussite), avis de
     l'équipe, score réglable (curseur conformité ↔ rapidité), tri par colonne. Export **Rapport .md** et **CSV**.
     Filtre **Origine** (Europe, États-Unis, Chine ; d'après `config/catalog.yaml`).
   - **Avec / sans harnais** : pour chaque modèle lancé des deux façons sur une machine, ce que le harnais change, sur les
     prompts testés des deux côtés : conformité, échecs, durée, tokens lus et écrits (×), appels au modèle, tokens par
     réussite ; résumé par harnais.
   - **Matériel et coût** : tokens utilisés (total, par essai, par réussite), durée, tokens/s, VRAM et RAM occupées par le
     modèle (part sur le GPU), charge moyenne du CPU et du GPU pendant l'essai, pic de VRAM de la machine. Mesuré à
     chaque essai (`app/resources.py`, avec `psutil` et `nvidia-smi`), sur Linux comme sous Windows.
   - **Échecs** : taux d'échec, causes (fenêtre de contexte trop petite, temps limite, harnais absent, serveur
     injoignable…) avec la marche à suivre, par configuration et en détail. Les échecs sont partagés avec l'équipe.
   - **Duel A / B** : deux configurations face à face (ex. avec ou sans OpenCode), verdict en une phrase, prompt par
     prompt (conformité, durée, écart, avantage) et les deux réponses côte à côte.
   - **Détail d'une config** : tous les prompts, essais, contrôles ratés, réponses de chaque essai.
   - **Par prompt** : matrice résultats × critères (avis manuels) et réponses côte à côte, filtrées comme le reste ;
     les critères sans aucune donnée sont masqués.
   - **Définition des critères** : chaque critère expliqué, modifiable dans l'app (« Modifier », « + Ajouter »).
     Une modification est **partagée avec toute l'équipe** (branche `resultats`, dossier `criteres/`) ; la plus récente
     l'emporte. Les critères automatiques sont recalculés sur tous les essais ; un avis donné à la main avant qu'un
     critère change de sens est signalé « ancienne version ».
   Les réponses sont **mises en forme** partout (JSON, Markdown, aperçu HTML isolé ; bouton **Brut** pour le texte
   exact). La **machine** (carte graphique et mémoire vidéo, processeur, RAM, système, version d'Ollama) est relevée au
   lancement de chaque campagne et partagée avec elle.
5. **Modèles** : **Installer des modèles** : catalogue de modèles open source (`config/catalog.yaml` : toute la liste
   « Harnais, modèles, API Open source » de l'équipe, marquée *Doc*, plus d'autres modèles utiles), filtrable par origine
   (Europe, États-Unis, Chine). Pour chaque modèle : taille, poids du téléchargement et si le modèle **tient sur ce PC**
   (dans la carte graphique, lent car en mémoire vive, ou trop gros). Bouton **Installer** (avec confirmation, refusé si
   le disque est trop plein) : téléchargement en arrière-plan avec barre de progression et bouton **Annuler** ; le
   modèle apparaît ensuite dans « Nouvelle campagne ». Les modèles absents de la bibliothèque Ollama (EuroLLM, Holo,
   Lucie) sont installés depuis Hugging Face (`hf.co/...`). Ajouter un modèle : une entrée dans `config/catalog.yaml`.
   Aussi : espace disque restant (là où Ollama range ses modèles, ex. `~/.ollama/models`), liste de tous les
   modèles d'Ollama (benchmark, autres, dérivés créés pour les harnais) avec paramètres, compression et taille, et un
   bouton **Supprimer** (avec confirmation ; refusé pendant une campagne). Les modèles du benchmark non téléchargés y
   apparaissent avec la commande `ollama pull`. La taille est aussi affichée à côté de chaque modèle dans
   « Nouvelle campagne ». Sans authentification : ne pas exposer l'app sur un réseau (voir Sécurité).
6. **Harnais** : harnais **installés sur ce PC** (version, emplacement, s'ils sont déjà branchés dans les
   campagnes) et **à installer** (`config/harness-catalog.yaml` : toute la liste de l'équipe, marquée *Doc*). Bouton
   **Installer** sans droits admin, dans `~/.local` (`HARNESS_PREFIX` pour changer), **version fixée** pour toute
   l'équipe : npm (Codex, Gemini CLI, Qwen Code, Pi, Cline, Continue, OpenClaw), uv (Mistral Vibe, Hermes Agent,
   OpenHands) ou archive GitHub à empreinte vérifiée (OpenCode 2.x). Les paquets au nom trompeur (goose-ai,
   deepseek-harness, openharness, grok-cli) sont écartés : ces harnais s'installent à la main (lien officiel).
   **Utilisables dans les campagnes** (branchés dans `config/harnesses.yaml`, vérifiés contre un faux modèle via le
   proxy : bon modèle appelé, contexte DoctoAnimo transmis, réponse finale lue, tokens mesurés) : OpenCode, Qwen Code,
   Mistral Vibe, Codex (API Responses, comprise par Ollama), Pi, Continue, OpenHands, Hermes Agent. Chacun tourne avec
   un dossier personnel (`HOME`) vide propre à l'essai. Pas utilisables, raison affichée : Gemini CLI (API Google
   seulement), Cline (boucle sans fin sans outil de fin), OpenClaw (agent de messagerie).
7. **Benchmark** : le benchmark utilisé, tel qu'il est envoyé aux modèles (version, contexte DoctoAnimo, chaque prompt
   et ses contrôles automatiques).

### Modèles détectés dans Ollama

En plus des modèles de `config/models.yaml` (ceux du benchmark, affichés en premier et cochés), l'app propose tous les
autres modèles installés dans Ollama (`ollama pull …`), sous « Autres modèles installés dans Ollama », **décochés** par
défaut. Ils reprennent les réglages du premier modèle Ollama de la config (adresse, fenêtre de contexte) et un prix nul.
Les modèles dérivés créés par l'app pour les harnais (`…-ctx<N>`, `…-t<N>`) ne sont pas proposés.
Désactiver : `DISCOVER_OLLAMA_MODELS=0` dans `.env`. Pour comparer des machines entre elles, s'en tenir aux modèles
du benchmark.

### Threads CPU

Réglables à chaque campagne (champ « Threads CPU », vide = choix d'Ollama). La valeur est enregistrée dans la
configuration de la campagne (`num_thread`), pour comparer des campagnes à réglage identique.

Ne pas en attendre de miracle sans carte graphique : sur un portable i5-1335U, Gemma 4 E4B génère environ
1,4 à 1,6 token/s avec 2 threads comme avec 10 (la mémoire limite la génération, pas le nombre de cœurs), soit
~13 min pour la réponse « sales ». Plus de threads peut seulement raccourcir le chargement et la lecture du prompt.
Pour des mesures utilisables, lancer les campagnes sur une machine avec GPU (RTX 4060 : ~5 s par réponse).

### Fenêtre de contexte

Réglable à chaque campagne (champ « Fenêtre de contexte », en tokens). Vide = `num_ctx` de `config/models.yaml`.
La valeur est enregistrée sur chaque run (colonne `num_ctx`, aussi dans les exports). Elle ne s'applique qu'aux modèles
Ollama :

- **sans harnais** : envoyée à l'API native d'Ollama (`options.num_ctx`) ;
- **avec un harnais** : l'API compatible OpenAI d'Ollama ignore `num_ctx` (vérifié : le modèle se charge en 4096).
  L'app crée donc une fois un modèle dérivé `<modèle>-ctx<N>` (`/api/create`, `PARAMETER num_ctx N`, sans recopier
  les poids) et le proxy y envoie les requêtes du harnais (vérifié avec Ollama 0.40.7 : `context_length` = N).

## Ce qui est mesuré (par run)

Tokens entrée / sortie / total (`~` = estimés quand le serveur ne les donne pas), latence, temps au premier token,
coût estimé (prix dans `config/models.yaml`), statut, réponse brute complète, résultat des vérifications automatiques.
En plus avec l'API native d'Ollama : tokens/s, `finish_reason` (`length` = réponse tronquée), VRAM et part GPU.
Le chargement du modèle est exclu du chrono (appel à blanc), et la **graine = numéro de répétition** (reproductible).

Une erreur (timeout, HTTP, commande absente…) est notée sur le run, retentée `RETRIES` fois, et **n'arrête pas la campagne**.
Limites de temps : `REQUEST_TIMEOUT` (300 s) pour un appel sans harnais, `HARNESS_TIMEOUT` (1200 s) pour un essai avec
harnais, qui fait plusieurs appels avec environ 6 000 tokens d'instructions. En cas de dépassement, le message indique
le nombre d'appels, les tokens générés et la vitesse, et si le modèle répondait encore. L'erreur d'un essai s'affiche
dès qu'il échoue, sans attendre le nouvel essai. Une réponse du modèle coupée par la fenêtre de contexte pendant un
essai avec harnais est signalée (« coupée (contexte trop petit) »).

## Reproductibilité

Chaque campagne enregistre sa configuration et la **version du jeu de prompts** (hash de `prompts/`). Deux campagnes
avec la même version et la même configuration utilisent exactement les mêmes prompts et contextes.

Since 14/12/2026 each campaign also stores the **version of each prompt** it ran (`prompt_versions` in its config:
hash of the context, of the prompt's entry and of the prompt it is chained to). Two answers to a prompt are compared
when their prompt versions are equal, whatever the rest of the benchmark: adding a prompt, or editing another one,
leaves older answers current. Campaigns made before only stored the global version: `prompts/legacy-versions.yaml`
(written by `scripts/legacy_prompt_versions.py` from the git history) gives the prompt versions of each old global
version.

## Configuration

| Fichier | Rôle |
|---|---|
| `.env` | Réseau, URL Ollama, parallélisme, timeout, retries, température |
| `config/models.yaml` | Modèles du benchmark (`api: ollama` ou `openai`), `num_ctx`, prix. Les autres modèles installés dans Ollama sont aussi proposés (voir ci-dessous) |
| `config/harnesses.yaml` | Harnais : `direct` (sans harnais) ou `cli` (commande non interactive) |
| `prompts/context.md`, `prompts/benchmark.yaml` | Contexte DoctoAnimo + prompts + vérifications automatiques |

Les vérifications reprennent celles de `benchmark.py` (SQL exécuté dans SQLite, clés JSON exactes, valeurs de la
finance, 13 contrôles de la landing page…). Elles contrôlent le **format**, pas la qualité : la notation qualitative
(LLM-as-judge) est hors périmètre. Un prompt sans contrôle automatique est « à noter à la main ».

### Vérification des essais avec harnais

Un agent (OpenCode…) écrit souvent son livrable dans un fichier (`index.html`, `schema.sql`) au lieu de l'afficher.
À la fin de l'essai, l'app garde donc les **fichiers texte créés ou modifiés** dans le dossier de travail (sans
`AGENTS.md` ni la config du harnais, sans suivre les liens symboliques ; 300 Ko par fichier, 1 Mo et 40 fichiers par
essai au plus). Ils s'affichent sous la réponse (aperçu des pages HTML), et sont exportés et partagés avec l'essai.

- Par défaut, les `checks` du prompt s'appliquent à la réponse ; un contrôle qui y échoue est **retenté sur chaque
  fichier produit**. Exceptions : `max_words` (un fichier plus court ne doit pas faire passer une réponse trop
  longue) et les contrôles JSON quand la réponse contient déjà du JSON.
- `file: motif` sur un contrôle le fait porter uniquement sur les fichiers correspondants (chemin ou nom, ex.
  `"*.sql"` ; plusieurs fichiers sont mis bout à bout par ordre de nom). `file_exists: motif` vérifie qu'un fichier
  a été produit.
- `harness_checks:` dans un prompt **remplace** `checks` pour les essais avec harnais :

```yaml
  - id: eng-sql
    checks: [...]               # sans harnais
    harness_checks:             # avec harnais
      - file_exists: "*.sql"
      - sql_sqlite: {cliniques: [3, [clini]]}
        file: "*.sql"
```

Editing a prompt of `prompts/benchmark.yaml` changes the version of that prompt (and of the prompts chained to it):
answers made with the former text are no longer compared with the new ones in Compare, can no longer be judged, and
their campaign is archived automatically. Adding a prompt changes nothing for the existing answers.

### Chained prompts (since 01/12/2026)

The benchmark has 44 prompts in 8 departments (26 until 14/12/2026), each written with a prompting technique
(`technique` field: zero-shot, few-shot, chain-of-thought, tree of thoughts, generate knowledge, self-consistency,
prompt chaining). Among the first 26, four prompts are **chained** (`depends_on`): `eng-tailwind` ← `eng-landing`, `mkt-flyer` ← `mkt-brand-guide`,
`legal-terms` ← `legal-terms-clauses`, `ops-cicd` ← `ops-deploy-scripts`. Their text contains `{{previous_output}}`,
replaced at run time by the answer of the **same model, harness and repetition** to the previous prompt (plus the
files written by a harness). The previous prompt is added to the campaign automatically and runs first; if it fails,
the chained run is marked as an error. The prompt actually sent is saved in `runs.prompt_text` and shown to the AI
judge.

### One task, every technique (since 14/12/2026)

18 more engineering prompts write the **same two tasks with each of the 7 techniques**, to compare the techniques on
one model: `eng-landing-{zs,fs,cot,sc,gk,tot}` and `eng-landing-chain-1` → `-2` → `-3` (landing page, page texts in
French), `eng-sql-{zs,fs,cot,sc,gk,tot}` and `eng-sql-chain-1` → `-2` → `-3` (PostgreSQL database). In New campaign,
pick these prompts only (a chained step brings its previous steps). The judge of `eng-sql-chain-3` runs the schema of
step 2, then the inserts (`inspect: sql_seed`). The "multi-run" variant of self-consistency (3 zero-shot answers
merged by a 4th prompt) is not included: a chained prompt receives one previous answer only.

## Harnais en ligne de commande

Le harnais est lancé dans un dossier neuf, `AGENTS.md` = contexte DoctoAnimo, et branché sur un **proxy de mesure**
(`/proxy/<run>/v1`) qui relaie vers le modèle et cumule les tokens de toutes les requêtes (y compris celles cachées,
comme le titre de session d'OpenCode).

- `INSTALL_OPENCODE=1 docker compose up --build` installe OpenCode dans l'image.
- **OpenCode** : testé dans le conteneur (OpenCode 1.19.6, `INSTALL_OPENCODE=1`) contre un faux serveur de modèles :
  il passe par le proxy et ses tokens sont comptés (y compris la requête cachée de titre de session). **Pas encore
  validé avec un vrai modèle Ollama** ; un harnais absent de l'image est grisé dans l'interface. Mistral Vibe et Codex CLI sont décrits mais **désactivés** (`enabled: false`) : leur branchement
  sur le proxy reste à écrire.
- Alternative : lancer l'app directement sur la machine (sans conteneur) pour réutiliser les harnais déjà installés.

## Podman / disque

Les images sont stockées dans `~/.local/share/containers`. Si `/var` est petit, rediriger les fichiers temporaires des
builds dans `~/.config/containers/containers.conf` : `[engine]` + `image_copy_tmp_dir = "/chemin/sur/home"` et
`env = ["TMPDIR=/chemin/sur/home"]`. `docker compose` sous Podman nécessite un fournisseur compose (`pip install podman-compose`).

## Sécurité

Pas d'authentification (hors périmètre MVP) : l'application écoute sur `127.0.0.1` par défaut. Ne pas l'exposer
sur Internet ; pour partager entre membres, passer par un VPN (ex. Tailscale) avec `HOST_BIND=0.0.0.0` et
`ALLOWED_HOSTS=<adresse du PC>`.

- **Seul ce PC pilote l'app** : un nom d'hôte autre que `127.0.0.1` / `localhost` est refusé (protection contre le
  « DNS rebinding »), et une action (POST, DELETE…) venant d'une autre page web est refusée (CSRF), y compris d'un
  aperçu HTML généré par un modèle. Autres noms autorisés : `ALLOWED_HOSTS=nom1,nom2`.
- **Réponses des modèles = données non fiables** : affichées échappées ; une page HTML générée est montrée dans un
  cadre isolé (`sandbox`, sans accès à l'app) ; le SQL généré est exécuté dans une base en mémoire **sans accès au
  disque** (`ATTACH` / `VACUUM INTO` bloqués).
- **Fichiers partagés par les autres PC** (branche `resultats`) : champs numériques vérifiés, fichiers abîmés ignorés.
- **git** : appelé sans shell, sans question bloquante ; le partage ne touche jamais `main`.
- **gh** (`scripts/github.sh`) : empreinte SHA-256 vérifiée avant installation.
- **Harnais** : ils tournent dans un dossier temporaire neuf, configuration personnelle ignorée. Avec `--auto`, un
  harnais peut lancer des commandes sur le PC (comme si on les tapait) : ne lancer que des harnais et modèles de
  confiance.
- **API keys and harnesses**: a harness gets a fake key and an environment without any provider key
  (`SCW_SECRET_KEY`, `OPENROUTER_API_KEY`, judge keys, `UPSTREAM_API_KEY`); the app's proxy adds the real key. Residual
  risk: an agent runs with your OS user account, so it can still read `.env` or the app's own environment. Give each
  key a credit limit (OpenRouter: key settings, no auto top-up). A key value that reaches a run's
  answer or error is replaced by `[redacted key]` before it is stored or shared.
- Les exports CSV neutralisent l'injection de formules.

## Contenu des tests

`python -m pytest -q` (ou `./test.sh`) : validateurs, agrégats, campagne de bout en bout contre un faux serveur de modèles
(API OpenAI et API native Ollama), isolation des erreurs, exports, reproductibilité.
