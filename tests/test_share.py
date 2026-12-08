"""Partage par git entre deux « PC » : un faux GitHub (dépôt nu local) et deux clones."""
import shutil
import subprocess

import pytest

from app.share import Share, ShareError, filename_for


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "HOME": str(cwd), "PATH": "/usr/bin:/bin"})


needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git absent (image de test Docker)")


@pytest.fixture
def two_pcs(tmp_path, monkeypatch):
    for k, v in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@t"), ("GIT_COMMITTER_NAME", "t"),
                 ("GIT_COMMITTER_EMAIL", "t@t")):
        monkeypatch.setenv(k, v)
    remote = tmp_path / "github.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(remote), str(seed))
    (seed / "code.py").write_text("print(1)\n")
    git(seed, "add", ".")
    git(seed, "commit", "-q", "-m", "code")
    git(seed, "push", "-q", "origin", "HEAD:main")
    pcs = []
    for name in ("a", "b"):
        repo = tmp_path / name
        git(tmp_path, "clone", "-q", str(remote), str(repo))
        pcs.append(Share(repo, repo / "data" / "partage"))
    return remote, pcs


def payload(cid, pc):
    camp = {"id": cid, "name": f"camp {cid}", "created_at": "2026-11-23T10:00:00+00:00",
            "finished_at": "2026-11-23T10:05:00+00:00", "status": "done", "prompts_version": "x"}
    return {"format": 1, "pc": pc, "campaign": camp, "runs": [{"model": "m", "harness": "direct", "status": "success"}]}


@needs_git
def test_publish_then_other_pc_sees_it(two_pcs):
    remote, (a, b) = two_pcs
    pa = payload(1, "pc-a")
    a.publish(filename_for(pa["campaign"], "pc-a"), pa)  # crée la branche resultats
    pb = payload(1, "pc-b")  # même numéro de campagne sur un autre PC : autre fichier, pas de conflit
    b.publish(filename_for(pb["campaign"], "pc-b"), pb)
    assert a.sync() == 2
    assert sorted(f["pc"] for f in a.files()) == ["pc-a", "pc-b"]
    # main n'a pas bougé : le code n'est jamais touché par le partage
    log = subprocess.run(["git", "log", "--oneline", "main"], cwd=remote, capture_output=True, text=True).stdout
    assert log.count("\n") == 1


@needs_git
def test_push_failure_is_reported(two_pcs, tmp_path):
    _, (a, _) = two_pcs
    subprocess.run(["git", "remote", "set-url", "origin", str(tmp_path / "absent.git")], cwd=a.repo, check=True)
    with pytest.raises(ShareError):
        a.publish("x.json", payload(2, "pc-a"))


def test_disabled_or_no_repo(tmp_path):
    assert "disabled" in Share(tmp_path, tmp_path / "w", enabled=False).available()
    assert "no git repository" in Share(tmp_path, tmp_path / "w").available()


def test_classify_git_errors():
    from app.share import classify
    assert classify("fatal: could not read Username for 'https://github.com': terminal prompts disabled") == "auth"
    assert classify("remote: Permission to x/y.git denied to bob.\nfatal: ... error: 403") == "rights"
    assert classify("remote: Repository not found.") == "rights"
    assert classify("fatal: unable to access 'https://github.com/x/': Could not resolve host: github.com") == "network"


@needs_git
def test_reviews_file_shared(two_pcs):
    """Avis manuels : un fichier par personne et par PC dans avis/, lu par les autres PC, sans toucher aux campagnes."""
    from app.share import REVIEWS_SUBDIR, reviews_filename
    _, (a, b) = two_pcs
    rev = {"format": 1, "author": "Alice", "pc": "pc-a",
           "reviews": [{"prompt_id": "eng-sql", "model": "m", "harness": "direct", "pc": "pc-b", "criterion": "qualite",
                        "verdict": "ok", "comment": "bien", "updated_at": "2026-11-24T10:00:00+00:00"}]}
    a.publish(reviews_filename("Alice", "pc-a"), rev, subdir=REVIEWS_SUBDIR, message="Avis : Alice")
    b.publish(filename_for(payload(1, "pc-b")["campaign"], "pc-b"), payload(1, "pc-b"))
    b.sync()
    got = b.files(REVIEWS_SUBDIR)
    assert [f["file"] for f in got] == ["Alice_pc-a.json"] and got[0]["reviews"][0]["verdict"] == "ok"
    assert [f["pc"] for f in b.files()] == ["pc-b"]  # les avis ne sont pas pris pour des campagnes


@needs_git
def test_notes_file_shared(two_pcs):
    """Notes on a judge or a model: their own folder on the resultats branch, never mixed with the reviews."""
    from app.share import NOTES_SUBDIR, reviews_filename
    _, (a, b) = two_pcs
    notes = {"format": 1, "author": "Alice", "pc": "pc-a",
             "notes": [{"scope": "judge", "target": "glm-5.3", "comment": "too lenient",
                        "updated_at": "2026-12-07T10:00:00+00:00"}]}
    a.publish(reviews_filename("Alice", "pc-a"), notes, subdir=NOTES_SUBDIR, message="Notes : Alice")
    b.sync()
    got = b.files(NOTES_SUBDIR)
    assert [f["file"] for f in got] == ["Alice_pc-a.json"]
    assert got[0]["notes"][0]["scope"] == "judge" and got[0]["notes"][0]["target"] == "glm-5.3"
    assert b.files() == []  # a notes file is not taken for a campaign


def test_author_is_the_github_account_else_the_git_name(monkeypatch):
    """Shared files carry the GitHub account (same name on every PC); without gh, the git name of the PC."""
    from app import share as sh
    monkeypatch.setattr(sh, "_account_cache", {"login": None, "at": -1e9})
    monkeypatch.setattr(sh, "github_account", lambda: "octo-cat")
    assert sh.author() == "octo-cat"
    monkeypatch.setattr(sh, "_account_cache", {"login": None, "at": -1e9})
    monkeypatch.setattr(sh, "github_account", lambda: None)
    # git may be missing (CI image): fake `git config user.name`
    monkeypatch.setattr(sh.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="Git Name\n", stderr=""))
    assert sh.author() == "Git Name"


def test_pc_name_is_anonymous_by_default(monkeypatch):
    """The repository is public: the real host name is never published, only a stable hash of it."""
    import socket
    from app.share import pc_name
    monkeypatch.delenv("PC_NAME", raising=False)
    monkeypatch.setattr(socket, "gethostname", lambda: "alice-laptop")
    name = pc_name()
    assert name.startswith("pc-") and len(name) == 9 and "alice" not in name
    assert pc_name() == name  # stable: the same PC keeps the same name
    monkeypatch.setenv("PC_NAME", "lab-4060")
    assert pc_name() == "lab-4060"


def test_scrub_home_replaces_home_folder(monkeypatch, tmp_path):
    from pathlib import Path
    from app.share import scrub_home
    home = tmp_path / "alice"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    out = scrub_home({"runs": [{"error": f"cannot open {home}/x.txt", "n": 3}]})
    assert out == {"runs": [{"error": "cannot open ~/x.txt", "n": 3}]}


def test_one_per_writer_drops_the_same_pc_under_an_old_author_name():
    """A PC that first shared under its PC name, then under its GitHub account: each comment is shown once."""
    from app.api.common import one_per_writer

    key = ("prompt_id", "model", "harness", "pc", "criterion")
    base = {"prompt_id": "p1", "model": "m", "harness": "direct", "pc": "pc-a", "criterion": "feedback",
            "comment": "same text", "updated_at": "2026-12-07T10:00:00+00:00", "author_pc": "pc-a", "mine": False}
    old_name = {**base, "author": "pc-a"}
    real_name = {**base, "author": "Someone"}
    other_pc = {**base, "author": "Other", "author_pc": "pc-b"}
    out = one_per_writer([old_name, real_name, other_pc], key)
    assert sorted(r["author"] for r in out) == ["Other", "Someone"]
    # The most recent comment wins over the author name.
    newer = {**old_name, "comment": "edited", "updated_at": "2026-12-08T10:00:00+00:00"}
    assert [r["comment"] for r in one_per_writer([real_name, newer], key)] == ["edited"]
