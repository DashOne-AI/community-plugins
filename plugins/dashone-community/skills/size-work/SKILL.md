---
name: size-work
description: Sizes a piece of work so every Linear issue carries exactly one size signal - a Fibonacci estimate (1, 2, 3, 5, 8) or, when the scope is larger than 8, a t-size-l or t-size-xl label - inferred from the scope and written directly, without asking. Use it whenever an issue is created, re-scoped, split or planned, by hand or from another skill (meeting digests, to-do capture, plans, specs, Hub filing), and when asked "how big is this", "estima esto", "ponle puntos", "dale talla", "size this", "/size-work", or to audit issues that have no size. Works with requests in Spanish or English.
---

# Size work

Every Linear issue gets **exactly one** size signal, at the moment it is created:

| Scope | Signal |
|---|---|
| Fits in one verifiable delivery | Native **estimate** `1`, `2`, `3`, `5` or `8`; no size label |
| Larger than 8 | Label **`t-size-l`** (about 13) or **`t-size-xl`** (about 21 or more); no estimate |

Never neither, never both. Never `0`, `13` or `21` as an estimate.

If the workspace has its own estimation standard (for example `.dashone/docs/estimation.md` in the
repo, or a document the team names), read it first: it wins over this file on any difference.

## How to run it

1. **Infer, do not ask.** Decide the size from what is known: title, description, acceptance
   criteria, parent and sub-issues, linked documents and comments that change the scope. Do not ask
   the requester and do not announce the value; it is visible in Linear. Only when the work is
   being planned with the user in the loop (a plan they will approve) does the size appear in the
   plan.
2. **Name the deliverable** in one sentence: what is verifiable at Done and what is out.
3. **Check for double counting.** Read the parent, the children and overlapping issues. A parent
   whose work lives in its sub-issues gets the label of the whole (L or XL) and no estimate; its
   children carry the estimates. A parent with a deliverable of its own is sized like any issue.
4. **Does it fit one delivery?** If not, it is L or XL: set the label and say how it splits (in the
   description or the plan), but do not create sub-issues unless the caller asked for them.
5. **Find the dominant factor** (see below) and pick the anchor it points to.
6. **Contrast with the neighbor size.** A 5 must beat a bounded 3 and fall short of an 8. If an open
   decision is the only thing between two sizes, take the one the evidence supports best and add one
   line to the description: `Sizing assumption: <what would change it>`.
7. **Write it.** With the Linear tools: `save_issue` with `estimate` for 1 to 8, or `addLabels`
   `["t-size-l"]` / `["t-size-xl"]` with `estimate: null`. When re-sizing, remove the signal that
   no longer applies (`removeLabels` or `estimate: null`) so exactly one remains.

If the team has estimates turned off or the size labels are missing, report it to the user once as
a setup gap (team settings → Estimates → Fibonacci; a label group `Size` with `t-size-l` and
`t-size-xl`) and still record the size in the description so nothing is lost.

## Anchors

Points are the **relative difficulty of taking the issue to Done** with the validation its impact
requires. They are not hours and not how fast an agent types code.

| Size | Typical profile | Evidence at Done |
|---|---|---|
| **1** | Isolated micro-change, known fix, local effect; no contracts, critical rules or persisted data. | Spot check, proportional review. |
| **2** | Small fix with a known cause, or a bounded behavior change that is easy to revert. | Behavior check, regression test when it applies. |
| **3** | Small improvement or extension on a known pattern; few interactions, clear criteria. | Applicable tests, affected flow validated. |
| **5** | Bounded feature or integration across several components; known dependencies and failure modes. | Integrated validation, error cases, deploy or rollback plan when it applies. |
| **8** | Relevant delivery, sensitive change or first useful cut of a capability; real impact, bounded scope and risk. | End-to-end tests or equivalent controls; data, security, observability, deploy checks. |
| **`t-size-l`** | Several deliveries; broad but understood. | Split into issues of 8 or less before execution. |
| **`t-size-xl`** | Capability-wide, multi-stage migration, cross-cutting, or real uncertainty. | Research or split into issues of 8 or less first. |

Anchors are not assigned by type: a production change can be a 1, a quick fix can be an 8 if it
touches permissions or data integrity, a new feature can be a 3 on a known pattern.

## Factors (weigh together; never score and add them)

Scope and acceptance · novelty and open decisions · complexity and coupling (contracts, schemas,
consumers) · blast radius (one screen to a shared service) · sensitivity (payments, auth,
permissions, personal data, data integrity) · dependencies that add real work · deploy and
reversibility (migration, external effects, contract change) · validation load (spot check to
post-deploy verification) · agent readiness (context, environment, tests, permissions).

Choose the smallest size that honestly covers the complete delivery without hiding a major risk.

## Rules that are easy to get wrong

- **Priority is not size.** Urgency orders work; it never changes points.
- **Waiting is not size.** A pending access, decision or approval is a blocker. It changes the size
  only if the answer changes the scope.
- **Agent-built work** is sized from agreed scope to validated delivery: no discount because an agent
  writes the code in minutes, no premium for the number of agents, files or lines.
- **Research, coordination and content** are sized by the question, the coordination or the
  deliverables and their review, not by the implementation that may follow.
- **Re-scoping:** when the scope changes, re-size. Past 8 → clear the estimate, add L or XL, propose
  the split. After the split, children get estimates and the parent keeps the label.
- **Completed issues** are not re-sized. A size given after closing is a retrospective classification
  and is labeled as such if it is ever recorded.
- **Legacy labels** `t-size-xs`, `t-size-s`, `t-size-m` are not used on new issues and are never
  removed from old ones. In conversation 3 = XS, 5 = S, 8 = M.
- **No hours.** Never convert points to hours or days, and never size from cycle time or lead time.

## Reading and auditing

Anything that reads issues to plan, prioritize or report shows the estimate or the size label next
to the issue. To audit, list the open issues of a team or project with `estimate` and `labels`
(`list_issues` with `fields: ["id","title","estimate","labels","parentId","status"]`; the Linear
connector returns `estimate` as `{ value, name }` or null) and report the ones with neither or both.
"Both" means an estimate plus `t-size-l` / `t-size-xl`; a legacy `t-size-xs` / `t-size-s` /
`t-size-m` next to an estimate is fine and stays. Fix them only when the user asked for a fix; otherwise list
them with a proposed size each.

## Output

- Called from another skill or tool: no message about the size; just write it.
- Called directly by the user to size or audit: one line per issue, `ID · size · dominant factor`,
  plus any setup gap. In Spanish or English, matching the request.
