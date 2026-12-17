"""Partage des résultats entre les PC de l'équipe, par git.

À la fin d'une campagne terminée (pas arrêtée), les essais réussis sont écrits dans un fichier JSON
(un fichier par campagne : jamais de conflit) puis commités et poussés sur la branche `resultats` du dépôt.
Cette branche est séparée de `main` : le code n'est jamais touché, et on ne pousse pas par erreur un
travail en cours. L'app en garde une copie de travail dans data/partage (git worktree), qu'elle relit pour
afficher les résultats de tout le monde.

Le push utilise les identifiants GitHub déjà présents sur le PC (gh auth login, clé SSH, gestionnaire de
mots de passe). Sans identifiants ou sans droits, l'erreur est affichée dans l'app ; rien ne bloque.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import threading
from pathlib import Path

BRANCH = "resultats"
SUBDIR = "resultats"
_README = """# Résultats partagés de Soleur Bench

Un fichier JSON par campagne, poussé automatiquement par l'application à la fin de chaque campagne terminée
(seulement les essais réussis). Nom : `<date>_<pc>_c<numéro de campagne>.json`.
Ne pas modifier à la main : l'onglet Historique et partage de l'application les affiche tous.
"""


LOGIN_CMD = r"scripts\github.bat" if os.name == "nt" else "./scripts/github.sh"
HELP = {
    "auth": ["Ce PC n'est pas connecté à GitHub : rien ne peut être envoyé.",
             f"Dans un terminal, dans le dossier de l'application, taper : {LOGIN_CMD}",
             "Il installe l'outil gh si besoin (sans droits admin), ouvre la connexion GitHub dans le navigateur "
             "(code à 8 caractères), puis règle git. Ensuite, cliquer sur « Vérifier à nouveau » : les campagnes "
             "en erreur sont renvoyées toutes seules."],
    "rights": ["Ce compte GitHub est connecté mais n'a pas le droit d'écrire dans le dépôt.",
               "Demander à un mainteneur du dépôt de vous ajouter : GitHub > Settings > Collaborators > Add people.",
               "Accepter l'invitation reçue par e-mail, puis cliquer sur « Vérifier à nouveau »."],
    "network": ["GitHub ne répond pas (pas de connexion Internet, proxy ?).",
                "Vérifier la connexion puis cliquer sur « Vérifier à nouveau » ; les résultats restent sur ce PC en attendant."],
    "other": ["Erreur git inattendue : voir le message ci-dessus."],
}


def classify(msg: str) -> str:
    m = msg.lower()
    if any(k in m for k in ("could not read username", "could not read password", "terminal prompts disabled",
                            "authentication failed", "invalid username or password", "permission denied (publickey)",
                            "no credential", "askpass")):
        return "auth"
    if any(k in m for k in ("403", "permission to", "repository not found", "write access")):
        return "rights"
    if any(k in m for k in ("could not resolve host", "délai dépassé", "timed out", "connection refused",
                            "unable to access", "network is unreachable", "failed to connect")):
        return "network"
    return "other"


class ShareError(Exception):
    def __init__(self, msg: str, kind: str | None = None):
        super().__init__(msg)
        self.kind = kind or classify(msg)


def pc_name() -> str:
    """PC name in shared files: PC_NAME if set, otherwise an anonymous but stable name derived from the
    machine's network name ("pc-3fa2c1"), so the real host name is never published."""
    if os.environ.get("PC_NAME"):
        return os.environ["PC_NAME"]
    return "pc-" + hashlib.sha256((socket.gethostname() or "pc").encode()).hexdigest()[:6]


def scrub_home(payload: dict) -> dict:
    """Replace this user's home folder (/home/<name>, C:\\Users\\<name>) by "~" everywhere in a shared file."""
    home = str(Path.home())
    if len(home) < 4:
        return payload
    needle = json.dumps(home)[1:-1]  # as it appears inside JSON strings (backslashes doubled on Windows)
    return json.loads(json.dumps(payload, ensure_ascii=False).replace(needle, "~"))


REDACTED = "[redacted key]"
_OPENROUTER_KEY = re.compile(r"sk-or-v1-[0-9a-f]{20,}")


def scrub_secrets(text):
    """Replace every configured API key value (8+ characters: provider key_envs, judge keys, UPSTREAM_API_KEY) and
    anything shaped like an OpenRouter key by "[redacted key]". A harness agent has a shell: its output (stored in
    runs.error / runs.response, then shared publicly) could print a key it found. Works on plain text and on JSON
    text (the key as it appears inside a JSON string is replaced too). None and "" are returned as they are."""
    if not text:
        return text
    from .runner import secret_values  # lazy: runner imports the config, share stays light for its other users
    for v in sorted(secret_values(), key=len, reverse=True):
        for needle in {v, json.dumps(v)[1:-1]}:
            text = text.replace(needle, REDACTED)
    return _OPENROUTER_KEY.sub(REDACTED, text)


def scrub_payload_secrets(payload: dict) -> dict:
    """scrub_secrets over every string of a shared file."""
    return json.loads(scrub_secrets(json.dumps(payload, ensure_ascii=False)))


def _slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-")[:40] or "pc"


class Share:
    def __init__(self, repo: Path | None, worktree: Path, remote: str = "origin", enabled: bool = True):
        self.repo, self.wt, self.remote, self.enabled = repo, worktree, remote, enabled
        self._lock = threading.Lock()

    # ---------- git ----------
    def _git(self, *args: str, cwd: Path | None = None, timeout: float = 60) -> str:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C", "LANGUAGE": "C"}  # jamais de question bloquante
        try:
            p = subprocess.run(["git", *args], cwd=cwd or self.wt, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace",
                               timeout=timeout)
        except FileNotFoundError:
            raise ShareError("git n'est pas installé", "other") from None
        except subprocess.TimeoutExpired:
            raise ShareError(f"git {args[0]} : délai dépassé (pas de connexion ?)") from None
        if p.returncode:
            full = (p.stderr or p.stdout).strip()
            lines = [x for x in full.splitlines() if x.strip()]
            raise ShareError(f"git {args[0]} : " + (lines[-1] if lines else f"code {p.returncode}"), classify(full))
        return p.stdout.strip()

    def available(self) -> str | None:
        """None si le partage peut marcher, sinon la raison (une phrase)."""
        if not self.enabled:
            return "sharing disabled (AUTO_SHARE=0)"
        if self.repo is None or not (self.repo / ".git").exists():
            return "no git repository here (container mode or folder copied without .git)"
        return None

    def _remote_has_branch(self) -> bool:
        return bool(self._git("ls-remote", "--heads", self.remote, BRANCH, cwd=self.repo))

    def _ensure(self) -> None:
        """Prépare data/partage : copie de travail de la branche `resultats` (créée si elle n'existe pas encore)."""
        why = self.available()
        if why:
            raise ShareError(why)
        if (self.wt / ".git").exists():
            return
        self._git("worktree", "prune", cwd=self.repo)  # data/ effacé à la main : on oublie l'ancienne copie
        self.wt.parent.mkdir(parents=True, exist_ok=True)
        if self._remote_has_branch():
            self._git("fetch", self.remote, BRANCH, cwd=self.repo)
            self._git("worktree", "add", "-f", "-B", BRANCH, str(self.wt), f"{self.remote}/{BRANCH}", cwd=self.repo)
        else:
            # Première fois pour toute l'équipe : branche vide, sans l'historique du code.
            self._git("worktree", "add", "-f", "--detach", str(self.wt), cwd=self.repo)
            self._git("checkout", "--orphan", BRANCH)
            self._git("rm", "-rfq", "--ignore-unmatch", ".")
            (self.wt / SUBDIR).mkdir(exist_ok=True)
            (self.wt / "README.md").write_text(_README, encoding="utf-8")
            self._git("add", "README.md")
            self._git("commit", "-q", "-m", "Résultats partagés : création de la branche")

    def _pull(self) -> None:
        if self._remote_has_branch():
            self._git("pull", "-q", "--rebase", self.remote, BRANCH)

    # ---------- actions ----------
    def publish(self, filename: str, payload: dict, subdir: str = SUBDIR, message: str | None = None) -> str:
        """Écrit le fichier, commit, pull --rebase, push. Renvoie le chemin dans la branche.
        subdir « avis » : avis manuels sur les critères (un fichier par personne et par PC : jamais de conflit)."""
        with self._lock:
            self._ensure()
            self._pull()
            rel = f"{subdir}/{filename}"
            (self.wt / subdir).mkdir(exist_ok=True)
            (self.wt / rel).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            self._git("add", rel)
            if self._git("status", "--porcelain", "--", rel):
                msg = message or f"Résultats : {payload['campaign']['name']} ({payload['pc']})"
                self._git("commit", "-q", "-m", msg, "--", rel)
            for attempt in range(3):  # quelqu'un a poussé entre-temps : on se remet à jour et on réessaie
                try:
                    self._git("push", "-q", self.remote, f"HEAD:{BRANCH}", timeout=120)
                    return rel
                except ShareError:
                    if attempt == 2:
                        raise
                    self._pull()
            return rel

    def check(self) -> dict:
        """Vérifie la connexion GitHub sans rien modifier : lecture (ls-remote) puis écriture (push --dry-run)."""
        why = self.available()
        if why:
            return {"ok": False, "kind": "disabled", "message": why, "help": []}
        try:
            with self._lock:
                self._ensure()
                self._git("ls-remote", "--heads", self.remote, cwd=self.repo, timeout=30)
                self._git("push", "--dry-run", "-q", self.remote, f"HEAD:{BRANCH}", timeout=60)
        except ShareError as e:
            help_ = list(HELP.get(e.kind, HELP["other"]))
            acc = github_account()
            if e.kind == "rights" and acc:
                help_.insert(1, f"Compte GitHub utilisé sur ce PC : {acc}. Si ce n'est pas le bon : gh auth logout puis {LOGIN_CMD}.")
            return {"ok": False, "kind": e.kind, "message": str(e), "help": help_, "account": acc}
        return {"ok": True, "kind": None, "message": "connecté à GitHub, envoi possible", "help": [],
                "account": github_account()}

    def sync(self) -> int:
        """Récupère les fichiers poussés par les autres PC. Renvoie le nombre de fichiers disponibles."""
        with self._lock:
            self._ensure()
            self._pull()
            return len(list((self.wt / SUBDIR).glob("*.json")))

    def files(self, subdir: str = SUBDIR) -> list[dict]:
        """Contenu de tous les fichiers partagés déjà récupérés (sans réseau)."""
        d = self.wt / subdir
        out = []
        for p in sorted(d.glob("*.json")) if d.is_dir() else []:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):  # fichier abîmé : ignoré
                continue
            data["file"] = p.name
            out.append(data)
        return out


REVIEWS_SUBDIR = "avis"
NOTES_SUBDIR = "notes"


def reviews_filename(who: str, pc: str) -> str:
    return f"{_slug(who)}_{_slug(pc)}.json"


def filename_for(campaign: dict, pc: str) -> str:
    day = (campaign.get("finished_at") or campaign["created_at"])[:16].replace(":", "").replace("T", "_").replace("-", "")
    return f"{day}_{_slug(pc)}_c{campaign['id']}.json"


def github_account() -> str | None:
    """Compte GitHub connecté via gh (pour dire « connecté en tant que … »), None si gh absent ou pas connecté."""
    import shutil
    gh = shutil.which("gh") or str(Path.home() / ".local" / "gh" / "bin" / ("gh.exe" if os.name == "nt" else "gh"))
    try:
        p = subprocess.run([gh, "api", "user", "--jq", ".login"], capture_output=True, text=True, timeout=15,
                           encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.strip() or None if p.returncode == 0 else None


_account_cache: dict = {"login": None, "at": 0.0}


def author() -> str | None:
    """Name written in shared files (campaigns, reviews): the GitHub account connected with gh, so a person has the
    same name on every PC. Falls back to the git name of this PC (git config user.name) when gh is not connected.
    A found account is kept for the life of the app; a failed lookup is retried after 5 minutes."""
    import time
    if not _account_cache["login"] and time.monotonic() - _account_cache["at"] > 300:
        _account_cache["at"] = time.monotonic()
        _account_cache["login"] = github_account()
    if _account_cache["login"]:
        return _account_cache["login"]
    try:
        return subprocess.run(["git", "config", "user.name"], capture_output=True, text=True, timeout=5).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None
