// Team notes on one AI judge or one model: the same read/write block in Compare › Criteria and in the model drawer.
import { JSON_POST, api, esc } from "../core.js";
import { toast } from "./toast.js";

const when = at => {
  const d = at ? new Date(at) : null;
  const lang = document.documentElement.lang || undefined;
  return d && !isNaN(d) ? d.toLocaleDateString(lang, { dateStyle: "medium" }) : "";
};
const noteId = (scope, target) => `note-${scope}-${encodeURIComponent(target)}`;

export async function loadNotes(scope, target) {
  const q = new URLSearchParams();
  if (scope) q.set("scope", scope);
  if (target) q.set("target", target);
  return api("/api/notes" + (q.toString() ? "?" + q : ""));
}

// Existing notes of the team, then this person's note (editable). Empty it and save to delete it.
export function noteBox(scope, target, notes, opts = {}) {
  const title = opts.title === undefined ? T("Team notes") : opts.title,
    placeholder = opts.placeholder || T("What should the team know? Everyone sees it."),
    list = (notes || []).filter(n => n.scope === scope && n.target === target),
    mine = list.find(n => n.mine),
    others = list.filter(n => !n.mine),
    // Same note drawn in several answer columns (one model with two harnesses): keep each label/textarea id unique.
    id = noteId(scope, target) + (opts.idSuffix ? "-" + encodeURIComponent(opts.idSuffix) : "");
  return (
    `<div class="note-box" data-note-scope="${esc(scope)}" data-note-target="${esc(target)}">` +
    (title ? `<h3 class="jc-h note-title">${esc(title)}${list.length ? ` · ${list.length}` : ""}</h3>` : "") +
    (others.length
      ? `<div class="note-list">` +
        others
          .map(
            n =>
              `<div class="note-item"><div class="note-who"><b>${esc(n.author)}</b>` +
              `<span>${esc(when(n.updated_at))}</span></div><p>${esc(n.comment)}</p></div>`
          )
          .join("") +
        `</div>`
      : "") +
    `<label class="note-label" for="${id}">${mine ? T("Your note") : T("Add your note")}</label>` +
    `<textarea id="${id}" class="note-text" rows="3" maxlength="2000" placeholder="${esc(placeholder)}">` +
    `${esc(mine?.comment || "")}</textarea>` +
    `<div class="note-acts"><button type="button" class="sec btn-s" data-note-save="${esc(id)}">${T("Save")}</button>` +
    `<span class="mut">${T("Shared with the team on GitHub. Empty it to delete it.")}</span></div></div>`
  );
}

export async function saveNote(button) {
  const box = button.closest(".note-box"),
    scope = box.dataset.noteScope,
    target = box.dataset.noteTarget,
    text = box.querySelector(".note-text").value.trim();
  const d = await api("/api/notes", JSON_POST({ scope, target, comment: text }));
  // Sharing turned off or GitHub not ready: saved on this PC only, say so (it is sent at the next share).
  const off = d.share && d.share.available;
  toast(
    off
      ? T("Saved on this PC only (not shared: ") + off + ")"
      : text
        ? T("Note saved, shared with the team")
        : T("Note deleted"),
    off ? "" : "ok"
  );
  return d;
}

// Wire the Save button of every note box under `root`; onChange() draws the block again after a save.
export function bindNoteBoxes(root, onChange) {
  root.querySelectorAll(".note-box").forEach(box => {
    const b = box.querySelector("[data-note-save]");
    if (!b) return;
    b.onclick = async () => {
      b.disabled = true;
      try {
        const d = await saveNote(b);
        if (onChange) await onChange(d);
      } catch (e) {
        toast(T("Note not saved: ") + e.message, "ko");
      } finally {
        b.disabled = false;
      }
    };
  });
}
