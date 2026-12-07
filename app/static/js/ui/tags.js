// Strengths / weaknesses tags of a model (computed by app/strengths.py), shared by the Overview and the Compare tab.
import { esc } from "../core.js";

const DOMAIN = {
  engineering: T("Engineering"),
  marketing: T("Marketing"),
  legal: T("Legal"),
  finance: T("Finance"),
  operations: T("Operations"),
  product: T("Product"),
  sales: T("Sales"),
  support: T("Support"),
};
// Short names of the skills (the criteria the judge scores on every answer), for tags and the filter.
const SKILL = {
  instruction_following: T("Instructions"),
  factual_accuracy: T("Facts"),
  language_quality: T("Writing"),
  usability: T("Usability"),
};
export const catName = (axis, id) => (axis === "domain" ? DOMAIN[id] : SKILL[id]) || id;
export const sign = x => (x > 0 ? "+" : "") + x;

// g = {tags, missing} of one model (see strengths.compute); nDomains = departments of the benchmark.
// Blue tag: the model has no (or too few) graded answers in some departments, whatever its score says.
export function profileTags(g, nDomains) {
  // The tags the AI judge picked (among the computed candidates) when it wrote the profile of the model, else the top ones.
  const tags = g && g.summary ? g.summary.tags : g && g.tags;
  const nope =
    g && g.missing.length
      ? `<span class="badge info" title="${esc(
          g.missing.map(m => `${catName("domain", m.id)} (${m.n ? T`${m.n} answers` : T("none")})`).join(", ")
        )}">${T`Not evaluated: ${g.missing.length}/${nDomains} domains`}</span>`
      : "";
  return g && (tags.length || nope)
    ? `<span class="lb-tags">` +
        tags
          .map(t => {
            const name = esc(catName(t.axis, t.id)),
              txt = t.kind === "strength" ? T`Stronger: ${name}` : T`Weaker: ${name}`;
            return (
              `<span class="badge ${t.kind === "strength" ? "ok" : "err"}" ` +
              `title="${T`${sign(t.rel)} point(s) vs its own average level (${sign(t.gap)} vs the other models), ${t.n} answers`}">${txt}</span>`
            );
          })
          .join("") +
        nope +
        `</span>`
    : "";
}
