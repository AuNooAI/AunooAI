# Stage 8: intermediate zoom-out review

Target: `docs/pipelines/08e_NEWS_PROCESSING_REVIEW_FIXES_SPEC.md` (full file), 15 Nov 2026.
Reviewer: `egm:egm-zoom-out`, isolated, given the Stage 5, 6 and 7 reports. The spec was not
edited between stages, so this stage judged the requests those reports make: which do three
small fixes need, and which would over-build the spec or the code?

**Result: no Blockers, 3 Majors, 12 Nits.** No fix should be dropped. Fix 1 should lose its
second change, and the stored-row repair should stop gating anything. Most Stage 6 and 7
requests should be declined or cut to one sentence.

## Verdict per fix

| Fix | Verdict |
|---|---|
| Fix 1, change 1 (stricter rule) | Keep as written. |
| Fix 1, change 2 (answer check) | Drop. |
| Fix 1, stored-row repair | Keep, but the code fix ships without waiting on it. |
| Fix 2 | Keep at one method. No option flag, no caller inventory. |
| Fix 3 | Keep. It also removes a latent `TypeError`. |
| One spec or three | One. |

## Major

1. **Drop Fix 1's answer check (spec lines 82-84).** After change 1 none of the 26 headlines
   reaches the model. An unchanged answer is already discarded (`title_translation.py:294`), and
   an answer in another script too (`:222`). The check does not cover the backfill scripts or
   social titles, and it rejects correct answers such as "Banco de España raises rates". The
   Stage 7 replacement rule still rejects that example. The spec cites no case the check stops
   that change 1 does not.
2. **Fix the repair gate by deleting it (lines 109-116).** The word-overlap test Stage 7
   proposes cannot work: "Nvidia, KAIST…" and "Samsung, SKT…" share no words, exactly like a
   real translation. Say instead that the repair makes stored rows match the new rule. A
   reverted real translation gets its original headline back, which the spec already accepts
   for new rows, and the CSV undoes it. The dry run becomes information, not a pass or fail.
3. **Per-site evidence: reuse the repair dry run, no hand-labelling (lines 248-249).** A miss
   costs one untranslated headline over an English summary. Both rules apply the same script
   test first (`:130`, `:156`), so Japanese and accented Turkish headlines are still sent. The
   real exposure is unaccented Latin-script headlines with no listed function word, such as a
   short German one. The repair's dry run on each site already counts those. Add one sentence:
   read it before enabling, and add function words first if it shows many real translations.

## Needed, with a smaller change than Stages 6 and 7 propose

4. **The test that cannot fail.** Patch `translate_title` to raise, or have the fake count calls.
5. **The fixture.** Not needed. Use the five headlines in the spec's table, "Penguin Solutions",
   and the two known misses, inline, in `tests/test_ingest_translation_and_collectors.py`.
6. **The backfill scripts.** Change `looks_english` to `looks_english_text` at
   `scripts/backfill_english_titles.py:88` and `scripts/backfill_english_text.py:133`. Leave
   `market_assessment.py:1270`, which compares two headlines' languages.
7. **Fix 3.** Keep one `try`. Return `RELEVANCE_FLOOR` in the `except` and when the site value
   `is None` (not `or`, so an explicit 0 survives). Replace the false sentence about groups with
   the consequence: a failed read applies 0.4 to every topic for that run. Drop "so the health
   alerts see it". Decline separate `try` blocks and the `TypeError` log search.
8. **Fix 2 callers.** Decline the inventory and the flag. Auspex lowercases its terms, so "ai"
   already matches "said" today; the noise comes from `%term%`, not from case. The real change:
   an uppercase acronym typed in a search box now also matches lowercase substrings. One
   sentence. The "56 call sites" figure looks stale (about 13 facade call sites found).
9. **Fix 2 speed.** Replace the two-column timing with one timing of the six-column condition.
10. **Fix 2 test database.** `tests/test_query_facade.py` already runs against PostgreSQL and
    has keyword tests at lines 183-190. Name it.
11. **Derived copies.** The analysis cache expires after 24 hours (`app/analyzers/cache.py:15`),
    so no purge. Add one sentence that embeddings, duplicate links and published pages are left
    as they are.

## Decline

12. **Alternatives sections for Fix 2 and Fix 3** (a Stage 7 Blocker). Ceremony for a one-token
    and a three-line change. One sentence each at most. `max(threshold, RELEVANCE_FLOOR)` would
    override a group set at 0.25.
13. **Risks, Goals and Non-goals, a uniform layout, per-fix rollback.** One sentence in Rollout:
    Fix 2 and Fix 3 roll back by revert.
14. **A full repair-script contract.** One sentence: it follows
    `scripts/backfill_english_titles.py`. Guard the update with `AND original_title = :o`. Drop
    `--sample N`. Move the CSV out of `/var/tmp`.
15. **Most glossary and wording requests.** Define Auspex. Move "Open question" and "Seen while
    measuring" out, which removes the other undefined terms. Fix the eleven/three/eight count,
    "usually does" against "ignored it", and "defects with evidence". Add one sentence that a
    headline that still reaches the model can still be mistranslated.
