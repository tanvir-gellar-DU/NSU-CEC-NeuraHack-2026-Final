"""R5 – Explanation role: deterministic English + Bangla templates bound to stored evidence fields.

No free generation: every number shown comes from a role's evidence/data, and the `cited_fields` list says
which stored fields were used. Wording follows the guardrails: "suspected loss", "needs verification",
"unusual pattern"; never theft/fraud/confirmed claims.
"""
VERSION = "r5-explain-template-v1.0"
BN_DIGITS = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
BN_CONF = {"high": "উচ্চ", "medium": "মাঝারি", "low": "কম"}
BN_STEP = {
    "data_review": "পরবর্তী নিরাপদ পদক্ষেপ হলো মিটার ও বিলিং তথ্য মিলিয়ে দেখা; মাঠে খোঁড়াখুঁড়ির প্রয়োজন নেই।",
    "verify_first": "পরবর্তী নিরাপদ পদক্ষেপ হলো আগে যাচাই করা: অভিযোগকারীদের সাথে যোগাযোগ ও এলাকায় পানির চাপ মেপে দেখা।",
    "acoustic_verify_stale": "পরবর্তী নিরাপদ পদক্ষেপ হলো শব্দ শনাক্তকারী যন্ত্র দিয়ে পাইপে লিক আছে কি না যাচাই করতে মাঠে দল "
                             "পাঠানো এবং সেন্সরের তথ্য পুনরুদ্ধার করা।",
    "acoustic": "পরবর্তী নিরাপদ পদক্ষেপ হলো শব্দ শনাক্তকারী যন্ত্র দিয়ে পাইপে লিক আছে কি না যাচাই করতে মাঠে দল পাঠানো।",
    "pressure_survey": "পরবর্তী নিরাপদ পদক্ষেপ হলো পানির চাপ জরিপ ও ডিএমএ সীমানা পর্যালোচনা।",
    "analyst_review": "পরবর্তী পদক্ষেপ হলো এনআরডব্লিউ বিশ্লেষকের পর্যালোচনা।",
    "monitor": "এই মুহূর্তে কোনো পদক্ষেপের প্রয়োজন নেই; পর্যবেক্ষণ চলবে।",
    "manual_review": "ব্যবস্থাপকের হাতে পর্যালোচনা প্রয়োজন।",
}


def bn(x):
    return str(x).translate(BN_DIGITS)


def _bn_place(dma_id, landmarks):
    for _, lm in landmarks[landmarks["dma_id"] == dma_id].iterrows():
        for a in str(lm["aliases"]).split("|"):
            if any("ঀ" <= ch <= "৿" for ch in a):
                return a
    return dma_id


def build(item, outs, impact, landmarks):
    """Return {'en': str, 'bn': str, 'card': [...lines], 'cited_fields': [...], 'version': ...}."""
    cited = []
    t, h, r = outs.get("temporal"), outs.get("hydraulic"), outs.get("reports")
    on = lambda o: o is not None and o.status != "down"  # noqa: E731
    ev_lines = []
    if on(t) and t.label not in ("normal", "no_data"):
        td = t.data
        if t.label == "billing_artifact":
            ev_lines.append(f"metered {td['cons_pct']:+.0%} vs inflow {td['inflow_pct']:+.0%} (billing_batch signature)")
            cited += ["metered_consumption_kl", "inflow_kl", "data_quality_flags"]
        else:
            ev_lines.append(f"night flow {td['nf_pct']:+.0%} vs {td['baseline_days']}d baseline")
            cited += ["night_flow_kl_h"]
            if td["loss_excess_kl"] > 5:
                ev_lines.append(f"apparent loss {td['loss_excess_kl']:+.0f} kL/day")
                cited += ["inflow_kl", "metered_consumption_kl"]
            if td.get("demand_surge"):
                ev_lines.append(f"demand {td['cons_pct']:+.0%}")
    if on(r) and r.data.get("raw_reports"):
        rd = r.data
        if rd.get("raw_6h"):
            ev_lines.append(f"{rd['raw_6h']} reports in 6h ({rd['unique_clusters']} distinct)")
        else:
            ev_lines.append(f"{rd['raw_reports']} earlier report(s) ({rd['unique_clusters']} distinct), none in last 6h")
        cited += ["citizen_reports"]
    if on(h):
        for w in h.data.get("open_work_orders", []):
            if w["type"] == "suspected_leak":
                ev_lines.append(f"{w['wo_id']} open {w['age_days']:.0f}d")
                cited += [f"work_orders.{w['wo_id']}"]
    impact_txt = []
    if item.get("nrw_band_kl_day"):
        b = item["nrw_band_kl_day"]
        impact_txt.append(f"suspected loss band {b[0]}-{b[1]} kL/day")
        cited.append("nrw_band_kl_day")
    if impact is not None:
        near = impact.data.get("critical_within_400m") or []
        if near:
            impact_txt.append(f"{near[0]['site_type']} within {near[0]['distance_m']} m")
            cited.append("critical_sites")
        elif impact.data.get("critical_sites"):
            cs = impact.data["critical_sites"][0]
            impact_txt.append(f"{cs['site_type']} in DMA")
            cited.append("critical_sites")
    key_cav = [c for c in item["caveats"] if "synthetic_v1" not in c]
    caveat = (key_cav or item["caveats"] or ["none"])[0]
    card = [
        f"PRIORITY CASE: {item['dma_id']} | Rank #{item.get('rank', '?')}",
        f"Pattern: {item['pattern_label']}",
        f"Evidence: {'; '.join(ev_lines) or 'no unusual signal'}",
        f"Impact: {'; '.join(impact_txt) or 'n/a'}",
        f"Next step: {item['next_safe_step']['action']}",
        f"Confidence: {item['confidence_band']} ({item['confidence']:.2f})"
        + (" – REVIEW REQUIRED" if item["review_required"] else ""),
        f"Caveat: {caveat}",
    ]
    en = (f"{item['dma_name']} ({item['dma_id']}): {item['pattern_label'].lower()}. "
          f"Evidence: {'; '.join(ev_lines) or 'no unusual signal'}. "
          f"Confidence is {item['confidence_band']}" + (", needs verification" if item["review_required"] else "")
          + f". Suggested safe next step: {item['next_safe_step']['action']}.")

    # ---- Bangla -----------------------------------------------------------------------------------------
    place = _bn_place(item["dma_id"], landmarks)
    parts = []
    if on(r) and r.data.get("raw_reports"):
        rd = r.data
        sym = max((rd.get("symptoms_raw") or {"x": 1}).items(), key=lambda kv: kv[1])[0]
        sym_bn = {"low_pressure": "পানির চাপ কম থাকার", "no_water": "পানি না আসার", "leak_visible": "পাইপ লিকের"}.get(
            sym, "পানি সংক্রান্ত")
        if rd.get("raw_6h"):
            parts.append(f"{place} এলাকায় গত ৬ ঘণ্টায় {sym_bn} {bn(rd['raw_6h'])}টি অভিযোগ এসেছে"
                         + (f" (যাচাই করে {bn(rd['unique_clusters'])}টি আলাদা অভিযোগ)।" if rd['unique_clusters'] < rd['raw_reports']
                            else "।"))
        else:
            parts.append(f"{place} এলাকায় আগে {sym_bn} {bn(rd['raw_reports'])}টি অভিযোগ এসেছিল; গত ৬ ঘণ্টায় নতুন অভিযোগ নেই।")
    if on(t):
        td = t.data
        if t.label == "billing_artifact":
            parts.append(f"{item['dma_id']} এলাকায় বিলিং ব্যাচের কারণে মিটারকৃত ব্যবহার বেশি দেখাচ্ছে, কিন্তু সরবরাহ "
                         "অপরিবর্তিত; এটি পাইপ লিকের প্রমাণ নয়।")
        elif td["nf_pct"] >= 0.05:
            parts.append(f"{item['dma_id']} এলাকায় রাতে পানির প্রবাহ স্বাভাবিকের চেয়ে {bn(round(td['nf_pct'] * 100))}% বেশি।")
        elif on(r) and r.data.get("raw_reports"):
            parts.append(f"{item['dma_id']} এলাকায় রাতের প্রবাহ ও মিটারের তথ্য স্বাভাবিক।")
        if td.get("demand_surge") and t.label != "billing_artifact":
            parts.append(f"একই সময়ে চাহিদাও {bn(round(td['cons_pct'] * 100))}% বেড়েছে (গরমের কারণে হতে পারে)।")
    if on(h) and h.data.get("feed_status") in ("stale", "offline"):
        mins = h.data.get("staleness_min")
        if h.data["feed_status"] == "stale":
            parts.append(f"পানির চাপ মাপার সেন্সর থেকে তথ্য আসতে {bn(mins)} মিনিট দেরি হচ্ছে।")
        else:
            parts.append(f"পানির চাপ মাপার সেন্সর বন্ধ (অফলাইন), {bn(mins)} মিনিট ধরে কোনো তথ্য নেই।")
    if not parts:
        parts.append(f"{item['dma_id']} এলাকায় রাতের প্রবাহ, পানির চাপ ও নাগরিক অভিযোগে উল্লেখযোগ্য অস্বাভাবিকতা দেখা যায়নি।")
    parts.append(f"তাই এই মূল্যায়নের ওপর আস্থা {BN_CONF[item['confidence_band']]}।")
    parts.append(BN_STEP.get(item["next_safe_step"]["key"], BN_STEP["analyst_review"]))
    return {"en": en, "bn": " ".join(parts), "card": card, "cited_fields": sorted(set(cited)), "version": VERSION,
            "generated_by": "template (no LLM); numbers drawn only from stored evidence"}
