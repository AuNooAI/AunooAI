# EGM Stage 7: Structural Critique (third cut)

Reviewer: `egm:egm-structural`, isolated. Date: 9 Nov 2026, 16:45. Scope: structure, order, duplication, cross-section consistency, table readability.

## Blocker
- **B1. The §4 table is not readable as a table, and AC5 makes it the runbook deliverable.** Four cells are sub-documents: step 1 (fifteen paths), step 4a (a 20-line script in prose), step 6b (24 scenario names), step 7 (a five-part procedure). The Cap column mixes amounts, "owner's" and prose; command cells alternate between full invocations and flag fragments. Remedy: one line per cell; move the long content to appendices (A files to commit; B topics and their 29 scenarios as a table; C `judge_one_topic.py` as a code block; D the step 7 sequence as a numbered list).
- **B2. §5 has no place for what §4 and AC4 say will be written there.** §5 is keyed by item, not step, with no Measured or Duration columns. Remedy: re-key by step with columns Step | Estimate | Cap | Measured cost | Measured duration | Note; sub-rows for 4a and 4c.

## Major
- M1. The decision is not first (17 glossary lines precede it); §0 has no slot for the owner's answer or the confirmed caps; "§Words" is an ad hoc label. Put §0 after the metadata, add the two slots, number the glossary.
- M2. The glossary carries facts and narrative (background-jobs status with a timestamp; the October rule's enforcement points; the three stops). Keep definitions; move facts to the fact table; move the three stops to a Problem section.
- M3. No Problem section; §1 does four jobs in one paragraph. Split into Problem, What this document does; move the v1 history to Alternatives; "the job resumes" becomes a fact row.
- M4. Non-goals sit after plan and cost and duplicate §0's code-change cell. Move to Goals and non-goals after the Problem; shorten the §0 cell.
- M5. Alternatives considered are scattered (§0, §1, §3) with no heading. Add the section: per-topic orchestrator; `[n]` gate; window pre-filter; model study; the "Yes" policy pointer.
- M6. §3 forward-references step 4a three times. Fold items 2, 5, 6 into the plan's preamble as operating rules; items 1, 3, 4 as short justifications under the table.
- M7. Numbers disagree: §0 durations ("two working days" / "one") do not sum from §4 (No ≈ 17–33 h, Yes ≈ 11–14 h); fourteen vs sixteen review rounds; 9 Nov spend $8.14 omits the $0.64 build; coverage $0.60 vs ~$1; the $115 floor assumes a $0 window judge; extraction cost given three ways. Reconcile each.
- M8. The "Yes" branch is attached to AC1; under "Yes" all six stages are still done, what changes is AC2. Move it.
- M9. Risks carry no security or scalability row; add one each, even if "none".

## Nit
Shorten the title; define batch size 18; name the runbook path once; fold "Open checks" into the plan and Alternatives; §0's "No" risk cell should say the 9 Nov stops were a build and two judge calls, not this job; one reference format; Cap column amounts only; "After steps 0–7"; use H3 appendices; label the §0 table's first column "Answer".

## Proposed order
Metadata → §0 Decision (with answer and cap slots) → §1 Words → §2 Problem and purpose → §3 Goals and non-goals → §4 Facts → §5 Plan → §6 Cost (by step, measured columns) → §7 Alternatives → §8 Risks → §9 Acceptance → Appendices A–D.

## Sound
Decision-first intent with the two-answer table and numeric trigger; a glossary; the fact table's "Where checked" column; per-step cap, basis and expected result; measured vs estimated; R- and AC-ids; AC5's runbook deliverable.
