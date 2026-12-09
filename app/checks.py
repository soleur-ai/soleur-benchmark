"""Vérifications automatiques des réponses (format, longueur, présence d'éléments).

Reprend les validateurs du script `benchmark.py` de l'équipe (SQL exécuté dans SQLite, clés exactes,
valeurs de la finance, contrôles de la landing page…), exprimés comme des briques réutilisables
dans `prompts/benchmark.yaml`. Elles ne jugent PAS la qualité du texte : la notation qualitative
(LLM-as-judge) est hors périmètre. Un contrôle « informatif » renvoie ok=None.
"""
from __future__ import annotations

import fnmatch
import json
import re
import sqlite3
import unicodedata

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)


def strip_accents(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").lower()


def _parse_json(text: str):
    """Retourne (données, brut). brut=False si le JSON était entouré de texte/balises. (None, False) si invalide."""
    try:
        return json.loads(text.strip()), True
    except ValueError:
        pass
    m = _FENCE.search(text)
    cand = m.group(1) if m else text[text.find("["): text.rfind("]") + 1]
    try:
        return json.loads(cand), False
    except ValueError:
        return None, False


def _words(text: str) -> int:
    return len(text.split())


def _has_number(text: str, n: int) -> bool:
    """n présent comme entier, quel que soit le séparateur de milliers (espace, fine, virgule, point)."""
    t = re.sub(r"(?<=\d)[\s  ](?=\d{3}(?!\d))", "", text)
    t = re.sub(r"(?<=\d)[.,](?=\d{3}(?!\d))", "", t)
    return bool(re.search(rf"(?<!\d){n}(?!\d)", t))


def run_sqlite(text: str) -> tuple[sqlite3.Connection, int, list[tuple[str, str]]]:
    """Runs the SQL of an answer in an in-memory SQLite, PostgreSQL syntax converted where SQLite has an equivalent.
    Returns (database, number of statements, errors as (start of the statement, message)). Also used for the AI judge
    (app/code_inspect.py)."""
    blocs = re.findall(r"```(?:sql)?[^\n]*\n(.*?)```", text, re.S | re.I)
    sql = "\n".join(blocs) if blocs else text
    sql = re.sub(r"\b(BIG)?SERIAL\b", "INTEGER", sql, flags=re.I)
    sql = re.sub(r"\bAUTO_INCREMENT\b", "", sql, flags=re.I)
    # PostgreSQL syntax that SQLite does not know (the eng-sql prompt asks for PostgreSQL 16).
    sql = re.sub(r"^\s*CREATE\s+(TYPE|EXTENSION|SCHEMA)\b[^;]*;", "", sql, flags=re.I | re.M)
    sql = re.sub(r"\bENUM\s*\([^)]*\)", "TEXT", sql, flags=re.I)
    sql = re.sub(r"\bGENERATED\s+(ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY\b", "", sql, flags=re.I)
    sql = re.sub(r"::\s*[a-z_]+(\s*\[\])?", "", sql, flags=re.I)  # casts such as 'x'::text
    sql = re.sub(r"\bDEFAULT\s+now\s*\(\s*\)", "DEFAULT CURRENT_TIMESTAMP", sql, flags=re.I)
    sql = sql.replace("\\'", "''")
    base = sqlite3.connect(":memory:")
    # Le SQL vient du modèle : ATTACH / VACUUM INTO créeraient ou écraseraient des fichiers sur le disque (vérifié).
    base.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
    n_instr, errors, buf = 0, [], ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if not sqlite3.complete_statement(buf):
            continue
        n_instr += 1
        try:
            base.execute(buf)
        except sqlite3.Error as e:
            errors.append((" ".join(buf.split())[:70], str(e)))
        buf = ""
    return base, n_instr, errors


def _sql_check(text: str, spec: dict) -> tuple[bool, str]:
    """Exécute le script dans SQLite en mémoire puis vérifie le nombre de lignes des tables clés.
    spec = {table_attendue: [minimum, [fragments de nom possibles]]}."""
    base, n_instr, errors = run_sqlite(text)
    n_err = len(errors)
    first_err = errors[0][1] if errors else ""
    tables = [r[0] for r in base.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    ok = n_err == 0 and n_instr > 0
    counts = []
    for nom, (minimum, motifs) in spec.items():
        n = 0
        for motif in motifs:
            found = sorted((x for x in tables if motif in strip_accents(x)), key=len)
            if found:
                n = base.execute(f'SELECT COUNT(*) FROM "{found[0]}"').fetchone()[0]
                break
        ok = ok and n >= minimum
        counts.append(f"{nom} {n}/{minimum}")
    detail = f"SQLite : {n_err} erreur(s) sur {n_instr} instructions, {len(tables)} tables ; " + ", ".join(counts)
    return ok, detail + (f" ; 1re erreur : {first_err}" if first_err else "")


def extract_html(text: str) -> str | None:
    m = re.search(r"<!DOCTYPE.*</html>", text, re.S | re.I) or re.search(r"<html.*</html>", text, re.S | re.I)
    return m.group(0) if m else None


def _landing_check(text: str) -> tuple[bool, str]:
    html = extract_html(text)
    low = (html or text).lower()
    controls = {
        "HTML complet": html is not None,
        "#1F3F6E": "#1f3f6e" in low,
        "#4A86C5": "#4a86c5" in low,
        "CSS intégré": "<style" in low,
        "JS intégré": bool(re.search(r"<script(?![^>]*\bsrc=)", low)),
        "aucun fichier externe": not re.search(r"<link[^>]+stylesheet|<script[^>]+src=", low),
        "responsive": "viewport" in low and "@media" in low,
        "tarif 2,90": "2,90" in low or "2.90" in low,
        "header": "<header" in low,
        "footer": "<footer" in low,
        "FAQ": "faq" in low or "questions" in low,
        "RGPD": "rgpd" in low or "gdpr" in low,
        "HDS": "hds" in low,
    }
    missing = [k for k, v in controls.items() if not v]
    detail = f"{len(controls) - len(missing)}/{len(controls)} contrôles"
    if missing:
        detail += " ; manque : " + ", ".join(missing)
    return not missing, detail + " ; rendu à juger à l'œil"


def _check_one(name: str, arg, text: str, cache: dict) -> tuple[bool | None, str]:
    """Un contrôle sur un texte. `cache` garde le JSON déjà analysé de ce texte."""
    def data():
        if "d" not in cache:
            cache["d"] = _parse_json(text)
        return cache["d"][0]

    ok, detail = False, ""
    if name == "json_valid":
        ok = data() is not None
        detail = "JSON valide" if ok else "JSON invalide"
        if ok and not cache["d"][1]:
            detail += " ; entouré de texte ou de balises"
    elif name == "json_array":
        d = data()
        if not isinstance(d, list):
            detail = "pas un tableau JSON"
        else:
            want = (arg or {}).get("len")
            ok = want is None or len(d) == want
            detail = f"{len(d)} éléments" + (f" (attendu {want})" if want else "")
    elif name == "item_max_chars":
        d = data()
        if not isinstance(d, list) or not all(isinstance(x, str) for x in d):
            detail = "pas un tableau de chaînes"
        else:
            lengths = [len(x) for x in d]
            ok = all(n <= arg for n in lengths)
            detail = f"longueurs {lengths} (max {arg})"
    elif name in ("json_objects_keys", "keys_exact"):
        d = data()
        if not isinstance(d, list) or not all(isinstance(x, dict) for x in d) or not d:
            detail = "pas un tableau d'objets"
        elif name == "keys_exact":
            ok = all(set(x) == set(arg) for x in d)
            detail = "clés exactes" if ok else f"clés attendues exactement : {sorted(arg)}"
        else:
            missing = sorted({k for x in d for k in arg if k not in x})
            ok = not missing
            detail = "clés OK" if ok else f"clés manquantes : {missing}"
    elif name == "bool_field":
        d = data()
        if not isinstance(d, list) or not all(isinstance(x, dict) for x in d) or not d:
            detail = "pas un tableau d'objets"
        else:
            ok = all(isinstance(x.get(arg), bool) for x in d)
            detail = f"« {arg} » booléen JSON " + ("ok" if ok else "KO")
    elif name == "field_max_words":
        d = data()
        field, mx = arg["field"], arg["max"]
        if not isinstance(d, list) or not all(isinstance(x, dict) for x in d):
            detail = "pas un tableau d'objets"
        else:
            counts = [_words(str(x.get(field, ""))) for x in d]
            ok = all(n <= mx for n in counts)
            detail = f"mots de « {field} » {counts} (max {mx})"
    elif name == "max_words":
        n = _words(text)
        ok, detail = n <= arg, f"{n} mots (max {arg})"
    elif name == "contains_all":
        low = text.lower()
        missing = [t for t in arg if t.lower() not in low]
        ok = not missing
        detail = "tout présent" if ok else f"absent : {missing}"
    elif name == "contains_any":
        low = text.lower()
        ok = any(t.lower() in low for t in arg)
        detail = "trouvé" if ok else f"aucun de {arg}"
    elif name == "regex":
        ok = bool(re.search(arg, text, re.I))
        detail = f"motif {'trouvé' if ok else 'absent'} : {arg}"
    elif name == "numbers_all":
        found = [n for n in arg if _has_number(text, n)]
        ok = len(found) == len(arg)
        detail = f"{len(found)}/{len(arg)} valeurs attendues"
    elif name == "numbers_any":
        found = [n for n in arg if _has_number(text, n)]
        ok = bool(found)
        detail = f"trouvé {found}" if ok else f"aucun de {arg}"
    elif name == "min_bullets":
        n = len(re.findall(r"^\s*(?:[-*•]|\d+[.)])\s+\S", text, re.M))
        ok, detail = n >= arg, f"{n} puces (min {arg})"
    elif name in ("min_table_rows", "table_rows_info"):
        rows = [l for l in text.splitlines() if l.strip().startswith("|")]
        data_rows = [l for l in rows if not re.fullmatch(r"[\s|:\-]+", l.strip())]
        n = max(0, len(data_rows) - 1)  # moins la ligne d'en-tête
        if name == "table_rows_info":
            ok, detail = None, f"{n} lignes de tableau ({arg} attendues) ; contenu à noter à la main"
        else:
            ok, detail = n >= arg, f"{n} lignes de tableau (min {arg})"
    elif name == "sql_sqlite":
        ok, detail = _sql_check(text, arg)
    elif name == "landing_html":
        ok, detail = _landing_check(text)
    else:
        detail = f"vérification inconnue : {name}"
    return ok, detail


def _matching(files: dict[str, str], pattern: str) -> list[str]:
    """Fichiers dont le chemin (ou seulement le nom) correspond au motif (ex. « *.html », « src/*.sql »)."""
    return sorted(p for p in files if fnmatch.fnmatch(p, pattern) or fnmatch.fnmatch(p.rsplit("/", 1)[-1], pattern))


# Limites (« au plus N mots ») : un autre fichier plus court ne doit pas faire passer une réponse trop longue.
_NO_FALLBACK = {"max_words"}
_JSON_CHECKS = {"json_valid", "json_array", "item_max_chars", "json_objects_keys", "keys_exact", "bool_field",
                "field_max_words"}


def _may_fall_back(name: str, response_cache: dict) -> bool:
    """Retenter sur les fichiers ? Pas pour une limite ; pour un contrôle JSON, seulement si la réponse
    ne contient pas de JSON (sinon c'est le JSON de la réponse qui est jugé, pas celui d'un fichier)."""
    if name in _NO_FALLBACK:
        return False
    return name not in _JSON_CHECKS or response_cache.get("d", (None,))[0] is None


def run_checks(response: str, checks: list[dict], files: dict[str, str] | None = None) -> list[dict]:
    """Retourne [{name, ok, detail}] (ok=None : informatif). Chaque entrée de `checks` = {nom: argument}.

    `files` = fichiers produits par un harnais ({chemin relatif: contenu}). Un contrôle peut viser ces fichiers
    avec la clé `file: motif` (contenus des fichiers correspondants mis bout à bout, par ordre de nom). Sans `file`,
    le contrôle porte sur la réponse ; s'il y échoue et que le harnais a produit des fichiers, il est retenté sur
    chacun d'eux (le livrable a pu être écrit dans un fichier plutôt qu'affiché), sauf cas de `_may_fall_back`."""
    results: list[dict] = []
    text = response or ""
    files = files or {}
    caches: dict[str, dict] = {}

    def check(name, arg, key, content):
        return _check_one(name, arg, content, caches.setdefault(key, {}))

    for entry in checks:
        target = entry.get("file")
        for name, arg in entry.items():
            if name == "file":
                continue
            if name == "file_exists":
                found = _matching(files, arg)
                ok, detail = bool(found), (f"fichier(s) produit(s) : {', '.join(found)}" if found
                                           else f"aucun fichier « {arg} » produit"
                                           + (f" (produits : {', '.join(sorted(files))})" if files else ""))
            elif target:
                found = _matching(files, target)
                if not found:
                    ok, detail = False, f"aucun fichier « {target} » produit" + (
                        f" (produits : {', '.join(sorted(files))})" if files else "")
                else:
                    ok, detail = check(name, arg, "f:" + "|".join(found), "\n".join(files[p] for p in found))
                    detail += f" — dans {', '.join(found)}"
            else:
                ok, detail = check(name, arg, "", text)
                if ok is False and _may_fall_back(name, caches[""]):
                    tried = []
                    for path in sorted(files):
                        f_ok, f_detail = check(name, arg, "f:" + path, files[path])
                        if f_ok:
                            ok, detail = f_ok, f_detail + f" — dans le fichier {path}"
                            break
                        tried.append(f"{path} : {f_detail}")
                    else:
                        if tried:  # échec partout : dire aussi ce qui manque dans les fichiers, pas seulement la réponse
                            detail = f"réponse : {detail} ; " + " ; ".join(f"fichier {t}" for t in tried)
            results.append({"name": name, "ok": None if ok is None else bool(ok), "detail": detail})
    return results


def verdict(results: list[dict]) -> int | None:
    """1 si tous les contrôles automatiques passent, 0 sinon, None si rien d'automatique (note manuelle)."""
    auto = [r["ok"] for r in results if r["ok"] is not None]
    return None if not auto else int(all(auto))
