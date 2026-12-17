"""Faux harnais pour les tests : appelle le modèle via le proxy de mesure, puis écrit son livrable dans un fichier
(comme un agent de code) au lieu de l'afficher. Il laisse aussi un lien symbolique, qui ne doit jamais être lu."""
import json
import os
import sys
import urllib.request

import urllib.error

base = os.environ["OPENAI_BASE_URL"]


def scripted(steps: list[dict]) -> None:
    """FAKE_AGENT_STEPS (tests/test_openrouter.py): JSON list of requests {method, path, body}. Like a real agent it
    prints what it receives on errors (HTTP error bodies, stream lines carrying "error"), so a test can check that
    nothing secret reaches its output. It first copies the files the app wrote for it (and its arguments) into
    seen-config.txt and dumps its environment into env-dump.txt."""
    seen = ["argv: " + json.dumps(sys.argv[1:])]
    for root, _dirs, names in os.walk("."):
        for name in sorted(names):
            path = os.path.join(root, name)
            if name != "AGENTS.md" and os.path.isfile(path):
                with open(path, encoding="utf-8", errors="replace") as f:
                    seen.append(f"--- {path}\n" + f.read())
    with open("seen-config.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(seen))
    with open("env-dump.txt", "w", encoding="utf-8") as f:
        json.dump(dict(os.environ), f)
    for step in steps:
        body = step.get("body")
        if body is not None:
            body.setdefault("model", os.environ.get("FAKE_AGENT_MODEL", "x"))
        req = urllib.request.Request(base + "/" + step["path"], method=step.get("method", "POST"),
                                     headers={"Content-Type": "application/json"},
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                for raw in r:  # line by line, stops at [DONE] (a harness exits right after it)
                    line = raw.decode("utf-8", "replace").strip()
                    if '"error"' in line:
                        print(line)
                    if line == "data: [DONE]":
                        break
        except urllib.error.HTTPError as e:
            print(e.read().decode("utf-8", "replace"))
    if os.environ.get("FAKE_AGENT_PRINT"):  # an agent that found a key and prints it
        print(os.environ["FAKE_AGENT_PRINT"])


if os.environ.get("FAKE_AGENT_STEPS"):
    scripted(json.loads(os.environ["FAKE_AGENT_STEPS"]))
else:
    req = urllib.request.Request(base + "/chat/completions", method="POST", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"model": "good-model", "stream": True,
                                                  "messages": [{"role": "user", "content": sys.argv[1]}]}).encode())
    urllib.request.urlopen(req, timeout=10).read()

page = """<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width">
<style>body{color:#1F3F6E;background:#4A86C5} @media (max-width:600px){body{margin:0}}</style></head>
<body><header>DoctoAnimo</header><p>2,90 € par réservation. RGPD, HDS.</p><section>FAQ</section>
<footer>pied</footer><script>console.log(1)</script></body></html>"""
with open("index.html", "w", encoding="utf-8") as f:
    f.write(page)
try:
    os.symlink("/etc/hostname", "lien-hors-dossier")
except OSError:  # Windows sans mode développeur : pas le droit de créer un lien symbolique
    pass
if os.environ.get("FAKE_AGENT_SILENT"):
    # Comme Qwen + OpenCode (24/11) : livrable écrit dans un fichier, aucun texte final dans la sortie JSON.
    print('{"type":"step_start","part":{"type":"step-start"}}')
else:
    print("J'ai créé index.html.")
sys.exit(int(os.environ.get("FAKE_AGENT_EXIT") or 0))
