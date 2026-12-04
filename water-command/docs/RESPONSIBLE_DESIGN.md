# Responsible design – human review boundaries

## What the system does and never does
| The platform DOES | The platform NEVER does |
|---|---|
| Rank DMAs for **investigation** and explain why | Dispatch a crew, open or close valves, or change billing/service |
| Suggest a crew that fits constraints | Assign anyone: only a named human can assign |
| Say "suspected loss", "needs verification", "unusual pattern" | Claim theft, fraud, illegal use or a "confirmed leak" |
| Treat `illegal_connection_review` WOs as "connection review – not a finding" | Present any review category as a verdict |
| Lower confidence and say why when data is stale, missing or conflicting | Show high confidence on stale/offline/estimated inputs (capped at 0.55) |
| Fall back to transparent rules when models fail, and flag everything for review | Fail silently or hide which role is missing |

## Human review boundaries (enforced in code, not just in the UI)
1. **`review_required` gate.** For any item flagged review_required (low confidence, stale data, unconfirmed
   reports, a missing role, fallback mode), `assign` is refused with HTTP 409 unless the coordinator sends
   `review_ack=true`. The UI shows the reasons next to that checkbox.
2. **Named ownership.** `assign` needs an `owner`. Every transition records actor, role, from → to, note and
   sim time in the append-only audit (CSV export).
3. **Crew limits.** Crews that are busy, off shift or at `max_jobs_per_shift` can't be assigned (409).
4. **False positives are documented.** `close_false_positive` requires an analyst note, so the learning is
   kept.
5. **Excavation is never recommended directly.** The strongest step is "acoustic crew – verify before
   excavation"; that decision stays with humans (listed under "Humans still decide").
6. **Explanations are bound to evidence.** Templates only (no LLM). Every number comes from a stored field,
   and the fields are listed (`cited_fields`).

## Safe-wording guard
`tests/test_scenarios.py::test_safe_wording_in_all_generated_text` scans every generated string, in English
and Bangla, across scenarios A–D for banned terms (theft, steal, illegal use, fraud, culprit, confirmed leak,
guaranteed).

## Privacy and hygiene
* Synthetic IDs only. Citizen report text is **never logged**: logs keep only its length. Phone numbers,
  e-mails and long ID numbers are redacted from every log line (`logging_setup.redact`).
* The rejection log stores rejected rows without their free-text fields.
* No secrets in code. The admin token and Grafana password come from environment variables. The container
  runs as a non-root user, and the Data_Pack is mounted read-only.
* Input validation: JSON schemas, pydantic request models (length and pattern limits), and size limits on
  uploads.

## Known false positives and how they are handled
| False-positive source | Signature | Handling |
|---|---|---|
| Billing batch (Scenario A, DHN-003 11-30) | metered ↑, inflow flat, loss < 0 | R-ARTIFACT → data review, no crew |
| Demand surge / heat (MDP-007 11-29) | metered and inflow ↑ together, night flow flat | `demand_surge`, score capped at 0.25 |
| Viral / duplicated reports (Scenario B) | many social echoes, flat metrics | dedup + half weight for social → R-VERIFY-FIRST, confidence ≤ 0.5 |
| Waterlogging posts mistaken for supply issues | "জলাবদ্ধতা" | symptom `off_topic`/`ambiguous`, relevance 0.2–0.5 |
| Stale sensor frozen at a bad value (Scenario C) | feed stale/offline | R-STALE-CAP, timestamps shown, review required |
| Ambiguous place names ("Mirpur") | more than one candidate DMA | `needs_review`, not counted toward any DMA |

## Residual risks
* A real leak that produces no reports and lies in a DMA with no pressure sensor relies on R1 alone. R1 is
  still weighted 0.40, but confidence is lower.
* Synthetic baselines can hide seasonality, so the first weeks on real data need analyst review of the
  thresholds.
* Operators may over-trust rank #1. The UI therefore always shows confidence, caveats, alternatives and what
  humans still decide.
