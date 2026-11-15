# Goldfish review: market admission, vendor news

_15 Nov 2026. Target: the plan that became `docs/MARKET_ADMISSION_VENDOR_NEWS_SPEC.md`. Five stages, run in order, with the plan revised after each. Reviewers were the plugin's registered `egm:egm-*` agents, which read only the document and the code it names._

## Verdict
The first plan failed at every stage. The plan that was built is about half its size.

## Findings that changed the plan

| Stage | Reviewer | Finding | What changed |
|---|---|---|---|
| 5 | Zoom out | Judging vendor site pages with the LinkedIn question would lose funding, acquisition, people and customer news, which that question does not accept | One rule text for the vendor question; LinkedIn question left alone in the end |
| 5 | Zoom out | Deleting refusal rows would not get vendor pages asked again; the scan skips pages it has linked | The re-ask script asks the refusals itself |
| 5 | Zoom out | "One answer per story" patched a symptom whose cause was a guess | Not built; recorded as an open item with a trace step |
| 6 | Comprehension | The rule said ten kinds and listed eleven; the question wording was not given; the re-ask could not be built as written | Kinds numbered; wording, vendor lookup, yes/no/no-answer behaviour written out |
| 7 | Design | Company news "whatever its subject" would admit a Microsoft 365 certification | A certification only for another product line does not belong |
| 7 | Design, structure | No alternatives weighed against the chosen design; no risks section; no goals or non-goals | All three added |
| 7 | Design | Nothing showed the new wording would lift the four examples | A wording trial on named examples and negatives before anything is written |
| 8 | Zoom out | The LinkedIn change reversed the 20 Oct LiteLLM fix with no refused LinkedIn example | LinkedIn question and its re-ask removed from the change |
| 8 | Zoom out | Eleven kinds specified, three supported by examples | Only rebrand, certification and in-market release added |
| 8 | Zoom out | The nightly counter would never reach the log and nobody was to read it; the 30% stop rested on a biased sample | Both removed |
| 9 | Readiness, codebase | The rollback claim was false: the existing pass does not re-ask admitted rows | `--undo-reask` reads the backup and reverses each row |
| 9 | Readiness, codebase | New interface for `ask` and `Door.admits` not defined; display name source missing; existing tests that would break not listed | Interface, name query and test changes written out |
| 9 | Codebase | "First vendor hit" cannot be recovered from `bw_article_categories` | The re-ask reruns the scan's own name match |

## Findings not adopted
- **Hand-label about 100 refusals before fixing the rule** (stage 7, design). It puts a person in the loop. The dry run prints every title it would admit instead.
- **Exclude ctem's global market until its social-post scores are traced** (stage 7, design). The vendor question does not judge non-vendor social posts, so this change does not widen that.

## What the review did not find
The nightly vendor-content review writing refused articles back into the market. No reviewer could have: the plan did not name `market_post_review.py`. It was found by checking counts after the re-ask (the market grew by 8, not 13).
