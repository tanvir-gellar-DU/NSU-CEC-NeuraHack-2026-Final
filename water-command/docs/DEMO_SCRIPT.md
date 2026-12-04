# Demo script (≈8 minutes)

**Before the demo:** start with `docker compose --profile monitoring up --build`, open http://localhost:8000,
then go to Scenarios & resilience → **Reset to baseline**. Optionally open Grafana (http://localhost:3000)
→ dashboard "NRW Command – platform health".

## 0. Baseline (1 min)
1. Command queue: **#1 DMA-GUL-014** "Night-flow uplift + report cluster" and **#2 DMA-MDP-007**
   "Suspected physical loss + demand surge (multi-cause)".
2. Click GUL-014. Walk through:
   * the **evidence card**: night flow +17% vs 28d baseline, apparent loss +36 kL/day, 3 reports
     (2 distinct), WO-8831 open 13 d, clinic within ~160 m
   * the **Bangla alert**
   * the **factor table**: four roles, each with its contribution and the rank you'd get without it
   * the **rules fired**
3. Point at the crew suggestion: "CREW-N1, 1 slot left; human assignment required".
4. **Case ownership:** Open case → Assign (owner `lead.night1`, crew CREW-N1) → Acknowledge. Show the status
   on the queue card and the Timeline.

## Scenario B – report flood, flat metrics (2 min)
1. Scenarios & resilience → **Replay B**. Back to the Command queue.
2. DMA-DHN-003 jumps from #4 to **#3**, labelled "Report-driven suspicion (unconfirmed by metrics)",
   **confidence 0.50, REVIEW REQUIRED**, rule **R-VERIFY-FIRST**.
3. In the detail panel:
   * **Where signals disagree:** reports 0.70 vs temporal 0.01 and hydraulic 0.06
   * caveat "Echo pattern: 10 raw → 5 distinct (80% social)"
   * the alternatives table includes "Report echo / rumour: possible"
4. **Citizen reports** tab: CL-RPT-B-0001 groups 6 reports. RPT-B-0005 ("WASA line dry Dhanmondi 27") has
   *no* `duplicate_of` and no DMA hint, yet it is grouped by echo signature and mapped to DHN-003 via the
   landmark. RPT-B-0006 (waterlogging) is tagged ambiguous. Also point at RPT-1010: Banglish labelled `en`
   is re-detected as `banglish`.
5. Try to Assign without ticking the review box → **refused** ("No auto-dispatch"). Tick it → allowed.

## Scenario C – stale / offline pressure (2 min)
1. **Replay C**. A yellow banner appears: "Degraded ingest: DMA-GUL-014 stale since 14:32, DMA-MDP-007
   offline since 10:05". The header chip shows `ingest: degraded`.
2. GUL-014 confidence drops from 0.70 to **0.45, low**. MDP-007 drops to **0.30**. Both show **R-STALE-CAP**
   and badges "pressure stale 208m" / "offline 475m".
3. The caveat on the card reads "Pressure feed STALE since 2025-12-01T14:32:00Z (208 min); rank frozen on
   last live values". The metric caveat shows values carried forward from 2025-12-01T00:00.
4. The Bangla alert says "সেন্সর থেকে তথ্য আসতে ২০৮ মিনিট দেরি … আস্থা কম". The next step becomes "Acoustic
   crew – verify before excavation; restore/verify telemetry".
5. DHN-003 (sensor live) is unaffected. Degraded mode applies **per DMA**.
6. (B + C together on the same baseline: Reset → Replay B → Replay C. Both behaviours hold, and a test covers
   it.)

## Resilience (1.5 min)
1. Fault injection → tick **R3 Citizen reports DOWN**. Banner: "Intelligence gap: reports unavailable". Items
   show R-ROLE-GAP and review_required, and the reports factor shows "down".
2. Tick **Model / fusion service DOWN** → red FALLBACK banner. Rule-based ranking, every item needs manual
   review, confidence 0.30.
3. Tick **Database unavailable** → READ-ONLY banner. The cached snapshot is still served and case buttons are
   disabled; `/health` says `degraded`. Untick everything to recover.
4. Show **Run invalid-ingest test** → Ingest log tab: 6 rows rejected, each with a reason.

## Scenario E – closure (optional, 1 min)
With the GUL-014 case assigned, **Replay E**. WO-8831 is merged (owner `crew_lead_night` kept), the case is
auto-resolved and closed in the audit with the resolution note, and GUL-014 drops to #2 (score 72 → 26).

## Evidence to point at
Role ablation table · Grafana dashboard · `docs/LOADTEST.md` (0 errors, p95 110 ms at 77 req/s) ·
`pytest` 36 passing · `scripts/validate_ground_truth.py` 22/22.
