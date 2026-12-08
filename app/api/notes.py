"""Team notes on one AI judge or one model (Compare tab), shared with the team like the reviews.

A note is not an answer review: it talks about the judge itself ("too lenient on facts") or about the model
itself ("strong at SQL, weak at French"). One editable note per person, PC and target; an empty note deletes it.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..share import NOTES_SUBDIR, ShareError, pc_name, reviews_filename
from ..state import db, now, reviewer, share
from .common import one_per_writer

router = APIRouter()

NOTE_SCOPES = {"judge", "model"}
note_state: dict = {"status": None, "error": None, "at": None}
_note_task: asyncio.Task | None = None


class NoteIn(BaseModel):
    scope: str = Field(pattern=r"^(judge|model)$")
    target: str = Field(min_length=1, max_length=300)
    comment: str = Field("", max_length=2000)


def _own_notes(scope: str | None = None, target: str | None = None) -> list[dict]:
    sql, where, params = "SELECT * FROM notes", [], []
    if scope:
        where.append("scope=?")
        params.append(scope)
    if target:
        where.append("target=?")
        params.append(target)
    if where:
        sql += " WHERE " + " AND ".join(where)
    return db.query(sql + " ORDER BY scope, target, updated_at DESC", tuple(params))


def _clean_note(raw, author: str, pc: str) -> dict | None:
    """Note read from another PC's file: untrusted, so every field is forced to the expected type."""
    if not isinstance(raw, dict):
        return None
    scope, target, comment = raw.get("scope"), raw.get("target"), raw.get("comment")
    if scope not in NOTE_SCOPES or not isinstance(target, str) or not 0 < len(target) <= 300:
        return None
    if not isinstance(comment, str) or not comment.strip():
        return None
    at = raw.get("updated_at") if isinstance(raw.get("updated_at"), str) else ""
    return {"scope": scope, "target": target, "pc": pc, "comment": comment[:2000], "updated_at": at[:40],
            "author": author, "author_pc": pc, "mine": False}


def _publish_notes() -> str:
    me, pc = reviewer(), pc_name()
    notes = [{k: r[k] for k in ("scope", "target", "comment", "updated_at")} for r in _own_notes()]
    payload = {"format": 1, "author": me, "pc": pc, "notes": notes}
    return share.publish(reviews_filename(me, pc), payload, subdir=NOTES_SUBDIR,
                         message=f"Notes on judges and models: {me} ({pc})")


async def share_notes(delay: float = 0) -> None:
    """Push this PC's notes file to the resultats branch (after a delay: several saves = one push)."""
    if delay:
        await asyncio.sleep(delay)
    why = share.available()
    if why:
        note_state.update(status="non partagé", error=why, at=now())
        return
    note_state.update(status="en cours", error=None)
    try:
        await asyncio.to_thread(_publish_notes)
        note_state.update(status="ok", error=None, at=now())
    except ShareError as e:
        note_state.update(status="erreur", error=str(e), at=now())


@router.get("/api/notes")
def list_notes(scope: str | None = None, target: str | None = None):
    """Notes of the whole team: this PC (local database) + the files pushed by the other PCs."""
    if scope is not None and scope not in NOTE_SCOPES:
        raise HTTPException(400, "unknown note scope")
    me, pc = reviewer(), pc_name()
    out = [{**r, "author": me, "author_pc": pc, "mine": True} for r in _own_notes(scope, target)]
    for fl in share.files(NOTES_SUBDIR):
        who, fpc = str(fl.get("author") or fl.get("pc") or "?")[:80], str(fl.get("pc") or "?")[:80]
        if who == me and fpc == pc:
            continue  # our own file: the local database is the reference
        for r in fl.get("notes") or []:
            c = _clean_note(r, who, fpc)
            if c and (scope is None or c["scope"] == scope) and (target is None or c["target"] == target):
                out.append(c)
    out = one_per_writer(out, ("scope", "target"))
    return {"me": me, "pc": pc, "share": {**note_state, "available": share.available()}, "notes": out}


@router.post("/api/notes")
async def save_note(body: NoteIn):
    """Save (or delete, when empty) this PC's note on a judge or a model, then share it in the background."""
    global _note_task
    target = body.target.strip()
    if not target:
        raise HTTPException(422, "target is empty")
    comment = body.comment.strip()
    pc = pc_name()
    if not comment:
        db.execute("DELETE FROM notes WHERE scope=? AND target=? AND pc=?", (body.scope, target, pc))
    else:
        db.execute("INSERT INTO notes (scope, target, pc, comment, updated_at) VALUES (?,?,?,?,?) "
                   "ON CONFLICT(scope, target, pc) DO UPDATE SET comment=excluded.comment, "
                   "updated_at=excluded.updated_at",
                   (body.scope, target, pc, comment, now()))
    if _note_task and not _note_task.done():
        _note_task.cancel()
    _note_task = asyncio.create_task(share_notes(delay=3))
    return list_notes(body.scope)
