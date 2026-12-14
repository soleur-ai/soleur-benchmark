"""Spell and grammar check of an answer with LanguageTool, run by the app before the AI judge (SAE-65).

The prompts of prompts/evaluation.yaml with `spellcheck: true` used to list "spell-check with LanguageTool" as a tool
of the judge, but a judge called without a harness cannot call anything: the line was never run. Now the app calls
the API itself and gives the judge the matches in its prompt, so the criterion `language_quality` rests on a
measure, not on the impression of a model.

The URL is in config/judge.yaml (`languagetool_url`, overridden by the LANGUAGETOOL_URL variable; empty = no check).
The public API is free without a key (limit about 20 requests a minute and 20,000 characters): the text of the answer
is sent to that server. Benchmark answers are about a fictitious company, but a team that does not want to send
anything out can set the URL to its own LanguageTool server, or to nothing.
"""
from __future__ import annotations

import re

import httpx

MAX_CHARS = 20_000   # limit of the public API
MAX_SHOWN = 15       # matches listed to the judge (the rest is counted)
_CODE = re.compile(r"```.*?```", re.S)
_URL = re.compile(r"https?://\S+")
# Rules that only complain about the shape of a benchmark answer (a table, a list, a JSON array), not about the language.
_IGNORED = {"WHITESPACE_RULE", "UPPERCASE_SENTENCE_START", "COMMA_PARENTHESIS_WHITESPACE", "EN_QUOTES", "FR_SPELLING_RULE_QUOTES"}


def prose(text: str) -> str:
    """What is worth checking: the text without code blocks and addresses, cut to the API limit."""
    return _URL.sub(" ", _CODE.sub(" ", text or "")).strip()[:MAX_CHARS]


async def check(text: str, url: str, timeout: float = 30.0) -> str:
    """Report for the judge prompt. Never raises: a failed check is reported as such, and the judge grades without it."""
    body = prose(text)
    if not url or not body:
        return ""
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.post(url, data={"text": body, "language": "auto"})
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        return f"The spell check could not run ({e.__class__.__name__}): judge the language from the text alone."
    lang = (data.get("language") or {}).get("detectedLanguage", {}).get("name") or (data.get("language") or {}).get("name") or "?"
    matches = [m for m in data.get("matches") or [] if (m.get("rule") or {}).get("id") not in _IGNORED]
    if not matches:
        return f"LanguageTool (language detected: {lang}): no spelling or grammar problem found."
    lines = []
    for m in matches[:MAX_SHOWN]:
        ctx = m.get("context") or {}
        seen = (ctx.get("text") or "")[ctx.get("offset", 0):ctx.get("offset", 0) + ctx.get("length", 0)]
        fix = ", ".join(x.get("value", "") for x in (m.get("replacements") or [])[:2])
        lines.append(f"- \"{seen}\": {m.get('message', '?')}" + (f" (suggestion: {fix})" if fix else ""))
    more = f"\n(+ {len(matches) - MAX_SHOWN} more)" if len(matches) > MAX_SHOWN else ""
    return (f"LanguageTool (language detected: {lang}) found {len(matches)} possible problem(s). It is wrong on proper "
            "nouns, company words and quoted examples: keep only the real mistakes.\n" + "\n".join(lines) + more)
