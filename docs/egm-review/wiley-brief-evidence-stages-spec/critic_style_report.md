# EGM Stage 7: Style Critique (third cut)

Reviewer: `egm:egm-style`, isolated. Date: 9 Nov 2026, 16:45. Verdict: not ready for the owner; §0 is not readable without the glossary.

## Blocker
- **B1. §0's table depends on engineering vocabulary the owner has not been given** (function names, four state values, three gate names never defined, "the controller's argument", "the Opus link pass", "verdicts"). Rewrite the cells in the owner's terms: "Two small changes, both reversible: a topic with no Q4 assessment is marked 'qualified' instead of 'blocked', so the brief can be exported; the publication check stops refusing text written against the older assessment. Every other export check runs unchanged."
- **B2. The fallback trigger and step 4b give two multipliers** ("the five remaining topics" reads as ×5; step 4b says ×24 by events). One rule in both places: scale by event count, 14,334 against 599, about 24 times; if 24 × the 4a figure exceeds $250, stop and decide again.
- **B3. The $250 trigger has no stated basis.** Add the clause that ties it to the §5 range.

## Major
- M1. "Stage" means review rounds and job stages. Rename the review rounds "review pass".
- M2. Spec steps 4a/4b/4c collide with runbook sections 4a/4b. Relabel the steps (4.1/4.2/4.3) and name the runbook file once.
- M3. "§Words" is not a section; number the glossary.
- M4. Cap, budget, "a number in front of it" are one thing; "budget" also means a query quota. Use "cap" for dollars, "query quota" for provider counts; drop the idiom.
- M5. State vs status vs verdict for an assessment's outcome; define `ready`, `qualified`, `blocked` as well as `missing` and `stale`; use "state".
- M6. Brief vs bundle: "brief build", "brief-level keys"; code identifiers stay.
- M7. Numbers that do not reconcile: 19,765 − 4,746 = 15,019, not 14,933 (86 rows unexplained; per-topic sum is 14,934); 9 Nov spend omits the $0.64 build; coverage $0.60 vs ~$1; the $115 floor assumes a $0 window judge (fixed items already sum to $116).
- M8. Numbers without meaning: the decider's pairs/distinct/kept apart; "8,000 tokens"; batch size 18 and "the October rate"; "$1 per scenario" source; "185 batches" is not a cost; the Jev cache's saving; fourteen vs sixteen rounds.
- M9. "The pilot" names two pilots; define both with dates and figures.
- M10. Rules written as facts in the fact table ("`--new-run` is never used"); write them as instructions.
- M11. "The brief's state words" undefined; call it the brief's status text and define it.
- M12. Glossary terms that are themselves jargon: `embed_rejects`, reconcile, TypeSafe, the screen, passage checks, lanes, bounded, preflight, quoting judge, key signal, Three Horizons, scenario tracking; models never said to be models; "gate" used 14 times and never defined.
- M13. Sentences that parse only with system knowledge (seven listed with rewrites), including a contradiction: the proposal count is known inside the call but the operator sees it only when the function returns, so the $15 cap is the protection.
- M14. §1 is one paragraph with six ideas, a fragment opening and a flourish closing; "orchestrator" undefined.
- M15. Step 7 is a 180-word table cell; move to numbered steps 7.1–7.5.
- M16. Place names are not fixed (this site, bugfixing tree, production tree, working copy, service unit); define three places once and use only those.

## Nit
Shorter title; "the decision the owner makes before anything runs"; "code committed 21 Oct" not "job of 21 Oct"; one name for the decider and for the link judge's two passes; "≥ 0.6" once; fold "A cascade."; "Elapsed time"; "for all topics at once"; capitalisation of the forecast tracker; define live rows, deck-included, transiently blocked, cross-format check, precedence; cut the duplicated command-timeout sentence; R3's "by design;" is not a mitigation; two "not X but Y" loops; AC3 names no actor; passives without actors; "the first topic through" is idiom.

## Already right
The glossary exists and covers most terms; the Basis column's arithmetic checks out; measured vs estimated separated; topic and scenario names consistent; the 73,754-pair figure reconciles exactly with the counts.
