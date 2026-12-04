"""R3 – Citizen report intelligence (Bangla / English / Banglish).

Pipeline per report:
  1. normalize (Unicode NFC, Bangla digits -> ASCII, nukta / chandrabindu folding, punctuation)
  2. detect language from script + Banglish lexicon (the supplied label is not always right)
  3. resolve DMA: valid dma_id_hint -> landmark field -> alias found in text -> fuzzy alias (rapidfuzz)
     -> nearest centroid from lat/lon. Matches to more than one DMA are flagged needs_review, never guessed.
  4. tag symptom (no_water / low_pressure / leak_visible / off_topic / vague) with a bilingual lexicon
Then per DMA:
  5. near-duplicate clustering (union-find): explicit duplicate_of, char n-gram TF-IDF cosine >= 0.75,
     same landmark+symptom signature on the same channel within 3 h (echo/repost), and optional
     multilingual sentence-embedding similarity if a model is present in models/report_encoder
  6. evidence weight counts each *cluster* once, by its most credible channel (social = 0.5), times
     symptom relevance and recency, so a viral repost burst cannot look like many independent witnesses.
"""
import logging
import math
import re
import unicodedata
from collections import defaultdict

import numpy as np
import pandas as pd
from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .. import config
from .common import RoleOutput, clip, ev, fmt_ts, haversine_m

ROLE = "reports"
VERSION = "r3-reports-v1.1"
log = logging.getLogger("roles.reports")

BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
CHANNEL_W = {"app": 1.0, "call_center": 1.0, "ward_booth": 1.0, "social": 0.5}
BANGLISH = {"pani", "nai", "nei", "kom", "ashe", "ase", "asche", "matro", "khub", "ekdom", "bondho", "bandho",
            "fata", "lik", "rastay", "jol", "ghore", "e", "te", "na", "ar", "ki", "keno", "theke", "shob"}
LEXICON = {
    "no_water": ["no water", "pani nai", "pani nei", "pani ashe na", "pani ase na", "dry", "পানি নেই", "পানি নাই",
                 "পানি আসে না", "পানি আসেনা", "পানি আসছে না", "পানি আসছেনা", "পানি পাচ্ছি না", "পানি পাচ্ছিনা",
                 "pani asche na", "pani ashche na", "pani pacchi na", "water nai", "water nei", "not coming"],
    "low_pressure": ["low pressure", "pressure", "trickle", " kom", "চাপ", "কম", "weak flow"],
    "leak_visible": ["leak", "burst", "pipe fat", " lik", "লিক", "ফেটে", "ফাটা", "রাস্তায় পানি", "water on road",
                     "overflow"],
    "off_topic": ["জলাবদ্ধতা", "waterlogging", "water logging", "flood", "বন্যা"],
}
RELEVANCE = {"no_water": 1.0, "low_pressure": 1.0, "leak_visible": 1.0, "ambiguous": 0.5, "vague": 0.5,
             "off_topic": 0.2}
WINDOW_6H, WINDOW_24H, WINDOW_72H = 6, 24, 72


def normalize(text):
    if not isinstance(text, str):
        return ""
    t = unicodedata.normalize("NFC", text)
    t = t.replace("ড়", "ড়").replace("ঢ়", "ঢ়").replace("য়", "য়")
    t = t.replace("ঁ", "")  # chandrabindu: বাঁধ ~ বাধ
    t = t.translate(BN_DIGITS).lower()
    t = re.sub(r"[-_/,.;:!?()\[\]\"'।]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def detect_language(text):
    has_bn = bool(re.search(r"[ঀ-৿]", text or ""))
    has_lat = bool(re.search(r"[a-zA-Z]", text or ""))
    if has_bn and has_lat:
        return "mixed"
    if has_bn:
        return "bn"
    toks = set(re.findall(r"[a-z]+", (text or "").lower()))
    return "banglish" if toks & BANGLISH else "en"


def symptoms(norm):
    padded = f" {norm} "
    tags = {k for k, words in LEXICON.items() if any(w in padded for w in words)}
    sym = tags - {"off_topic"}
    if "off_topic" in tags and sym:
        primary = "ambiguous"
    elif "off_topic" in tags:
        primary = "off_topic"
    elif "no_water" in sym:
        primary = "no_water"
    elif "leak_visible" in sym:
        primary = "leak_visible"
    elif "low_pressure" in sym:
        primary = "low_pressure"
    else:
        primary = "vague"
    return primary, sorted(tags)


class Gazetteer:
    def __init__(self, landmarks, dma):
        self.items = []
        for _, r in landmarks.iterrows():
            aliases = {normalize(a) for a in str(r["aliases"]).split("|")} | {normalize(r["landmark"])}
            self.items.append({"landmark_id": r["landmark_id"], "dma_id": r["dma_id"],
                               "aliases": sorted(a for a in aliases if a), "lat": r["lat"], "lon": r["lon"]})
        self.dma = dma

    def _in_text(self, norm):
        hits = []
        for it in self.items:
            for a in it["aliases"]:
                if re.search(rf"(?<![\w]){re.escape(a)}", norm):
                    hits.append((it, a))
                    break
        return hits

    def _fuzzy(self, norm):
        hits = {}
        for tok in set(norm.split()):
            if len(tok) < 4:
                continue
            for it in self.items:
                for a in it["aliases"]:
                    if fuzz.partial_ratio(tok, a) >= 90 and len(tok) >= 0.5 * len(a.split()[0]):
                        hits[it["landmark_id"]] = it
        return list(hits.values())

    def resolve(self, row, valid_dmas):
        """Returns dict(dma_id, method, confidence, landmark_id, needs_review, reason)."""
        hint = row.get("dma_id_hint")
        lm_norm = normalize(row.get("landmark") or "")
        text_norm = normalize(row.get("text") or "")
        lm_hits = self._in_text(lm_norm) if lm_norm else []
        text_hits = self._in_text(text_norm)
        gaz_dmas = {h[0]["dma_id"] for h in lm_hits} or {h[0]["dma_id"] for h in text_hits}
        lm_id = (lm_hits or text_hits or [({"landmark_id": None},)])[0][0]["landmark_id"]
        if hint and hint in valid_dmas:
            if gaz_dmas and hint not in gaz_dmas:
                return dict(dma_id=hint, method="hint_conflicts_gazetteer", confidence=0.5, landmark_id=lm_id,
                            needs_review=True, reason=f"hint {hint} vs gazetteer {sorted(gaz_dmas)}")
            return dict(dma_id=hint, method="dma_id_hint", confidence=0.9, landmark_id=lm_id, needs_review=False,
                        reason=None)
        if len({h[0]["dma_id"] for h in lm_hits}) == 1:
            return dict(dma_id=lm_hits[0][0]["dma_id"], method="landmark_field", confidence=0.8, landmark_id=lm_id,
                        needs_review=False, reason=None)
        if len({h[0]["dma_id"] for h in text_hits}) == 1:
            return dict(dma_id=text_hits[0][0]["dma_id"], method="alias_in_text", confidence=0.7, landmark_id=lm_id,
                        needs_review=False, reason=None)
        fz = self._fuzzy(f"{lm_norm} {text_norm}")
        fz_dmas = {f["dma_id"] for f in fz}
        if len(fz_dmas) == 1:
            return dict(dma_id=fz[0]["dma_id"], method="fuzzy_alias", confidence=0.55, landmark_id=fz[0]["landmark_id"],
                        needs_review=False, reason=None)
        if len(fz_dmas) > 1 or len(gaz_dmas) > 1:
            cands = sorted(fz_dmas | gaz_dmas)
            return dict(dma_id=None, method="ambiguous", confidence=0.0, landmark_id=None, needs_review=True,
                        reason=f"ambiguous place, candidates {cands}")
        lat, lon = row.get("lat"), row.get("lon")
        if lat == lat and lon == lon and lat is not None and lon is not None:
            best = min(((haversine_m(lat, lon, d["centroid_lat"], d["centroid_lon"]), d["dma_id"])
                        for _, d in self.dma.iterrows()), default=(None, None))
            if best[0] is not None and best[0] <= 1500:
                return dict(dma_id=best[1], method="nearest_centroid", confidence=0.5, landmark_id=None,
                            needs_review=False, reason=None)
        return dict(dma_id=None, method="unresolved", confidence=0.0, landmark_id=None, needs_review=True,
                    reason="no landmark/alias/coordinates matched")


_ENCODER = {"loaded": False, "model": None}


def _encoder():
    """Optional multilingual sentence encoder (e.g. fine-tuned on Colab) placed in models/report_encoder."""
    if not _ENCODER["loaded"]:
        _ENCODER["loaded"] = True
        path = config.MODELS_DIR / "report_encoder"
        if path.exists():
            try:
                from sentence_transformers import SentenceTransformer  # optional dependency
                _ENCODER["model"] = SentenceTransformer(str(path), device="cpu")
                log.info("report encoder loaded from models/report_encoder")
            except Exception as exc:  # noqa: BLE001
                log.warning("report encoder unavailable (%s); TF-IDF + lexicon only", exc)
    return _ENCODER["model"]


def analyse_reports(reports, landmarks, dma):
    """Enrich every report (language, DMA, symptom) and cluster near-duplicates. Pure function."""
    gaz = Gazetteer(landmarks, dma)
    valid = set(dma["dma_id"])
    recs = []
    for _, r in reports.iterrows():
        row = r.to_dict()
        norm = normalize(row["text"])
        lang = detect_language(row["text"])
        loc = gaz.resolve(row, valid)
        primary, tags = symptoms(norm)
        label = row.get("language")
        recs.append({**{k: row.get(k) for k in ("report_id", "ts", "channel", "text", "landmark", "dma_id_hint",
                                                  "lat", "lon", "duplicate_of", "source")},
                     "language_label": label, "language_detected": lang,
                     "language_label_mismatch": not (label == lang or (label == "en" and lang == "en")
                                                     or (label == "mixed" and lang in ("mixed", "banglish"))),
                     "norm": norm, "dma_id": loc["dma_id"], "loc_method": loc["method"],
                     "loc_confidence": loc["confidence"], "landmark_id": loc["landmark_id"],
                     "needs_review": loc["needs_review"], "review_reason": loc["reason"],
                     "symptom": primary, "symptom_tags": tags, "ts_dt": pd.to_datetime(row["ts"], utc=True)})
    if not recs:
        return [], []
    n = len(recs)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j, why):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri
        recs[j].setdefault("dup_reasons", []).append(why)

    idx = {r["report_id"]: i for i, r in enumerate(recs)}
    sim = cosine_similarity(TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4)).fit_transform(
        [r["norm"] or "_" for r in recs]))
    enc = _encoder()
    esim = None
    if enc is not None:
        try:
            emb = enc.encode([r["text"] for r in recs], normalize_embeddings=True)
            esim = np.asarray(emb) @ np.asarray(emb).T
        except Exception:  # noqa: BLE001
            esim = None
    for i, r in enumerate(recs):
        d = r.get("duplicate_of")
        if isinstance(d, str) and d in idx:
            union(idx[d], i, f"explicit duplicate_of {d}")
    order = sorted(range(n), key=lambda i: recs[i]["ts_dt"])
    for a in range(n):
        i = order[a]
        for b in range(a + 1, n):
            j = order[b]
            if (recs[j]["ts_dt"] - recs[i]["ts_dt"]).total_seconds() > 3 * 3600:
                break
            if recs[i]["dma_id"] != recs[j]["dma_id"]:
                continue
            if sim[i, j] >= 0.75:
                union(i, j, f"text similarity {sim[i, j]:.2f} with {recs[i]['report_id']}")
            elif esim is not None and esim[i, j] >= 0.85:
                union(i, j, f"embedding similarity {esim[i, j]:.2f} with {recs[i]['report_id']}")
            elif (recs[i]["landmark_id"] and recs[i]["landmark_id"] == recs[j]["landmark_id"]
                  and recs[i]["symptom"] == recs[j]["symptom"] and recs[i]["channel"] == recs[j]["channel"]
                  and recs[i]["symptom"] not in ("vague", "ambiguous")):
                union(i, j, f"same landmark+symptom+channel echo of {recs[i]['report_id']}")
    groups = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    clusters = []
    for k, (root, members) in enumerate(sorted(groups.items(), key=lambda g: recs[g[0]]["ts_dt"])):
        ms = sorted(members, key=lambda i: recs[i]["ts_dt"])
        rep = recs[ms[0]]
        chans = sorted({recs[i]["channel"] for i in ms})
        syms = [recs[i]["symptom"] for i in ms]
        primary = max(set(syms), key=lambda s: (RELEVANCE[s], syms.count(s)))
        cid = f"CL-{rep['report_id']}"
        for i in ms:
            recs[i]["cluster_id"] = cid
            recs[i]["is_cluster_head"] = i == ms[0]
        clusters.append({"cluster_id": cid, "dma_id": rep["dma_id"], "size": len(ms),
                         "report_ids": [recs[i]["report_id"] for i in ms], "channels": chans,
                         "best_channel_weight": max(CHANNEL_W.get(c, 0.5) for c in chans),
                         "symptom": primary, "relevance": RELEVANCE[primary], "first_ts": fmt_ts(rep["ts_dt"]),
                         "last_ts": fmt_ts(recs[ms[-1]]["ts_dt"]), "last_dt": recs[ms[-1]]["ts_dt"],
                         "representative_text": rep["text"], "loc_method": rep["loc_method"]})
    return recs, clusters


def _time_weight(age_h):
    if age_h < 0:
        return 0.0
    if age_h <= WINDOW_6H:
        return 1.0
    if age_h <= WINDOW_24H:
        return 0.5
    if age_h <= WINDOW_72H:
        return 0.2
    return 0.0


def run(ctx):
    now = ctx["now"]
    recs, clusters = analyse_reports(ctx["reports"], ctx["landmarks"], ctx["dma"])
    ctx["report_analysis"] = {"reports": recs, "clusters": clusters}
    outputs = {}
    for dma_id in ctx["dma_ids"]:
        rs = [r for r in recs if r["dma_id"] == dma_id and _time_weight((now - r["ts_dt"]).total_seconds() / 3600) > 0]
        cs = [c for c in clusters if c["dma_id"] == dma_id
              and _time_weight((now - c["last_dt"]).total_seconds() / 3600) > 0]
        if not rs:
            outputs[dma_id] = RoleOutput(ROLE, dma_id, 0.0, 0.6, "ok", VERSION, "no_recent_reports",
                                         data={"raw_reports": 0, "unique_clusters": 0, "effective_reports": 0})
            continue
        eff = 0.0
        repaired = ctx.get("repairs", {}).get(dma_id)
        for c in cs:
            addressed = 0.2 if repaired is not None and c["last_dt"] <= repaired else 1.0
            eff += (c["best_channel_weight"] * c["relevance"] * addressed
                    * _time_weight((now - c["last_dt"]).total_seconds() / 3600))
        raw6 = sum(1 for r in rs if (now - r["ts_dt"]).total_seconds() <= WINDOW_6H * 3600)
        uniq = len(cs)
        amplification = len(rs) / max(uniq, 1)
        social_share = sum(1 for r in rs if r["channel"] == "social") / len(rs)
        non_social_clusters = sum(1 for c in cs if c["best_channel_weight"] >= 1.0)
        mapped_share = sum(1 for r in rs if r["loc_method"] in ("dma_id_hint", "landmark_field")) / len(rs)
        channels = sorted({r["channel"] for r in rs})
        score = 1 - math.exp(-eff / 2.5)
        conf = 0.35 + 0.25 * min(non_social_clusters / 2, 1) + 0.2 * mapped_share + 0.15 * (len(channels) >= 2)
        caveats = []
        if repaired is not None and any(c["last_dt"] <= repaired for c in cs):
            caveats.append(f"Reports before repair closure {fmt_ts(repaired)} treated as addressed (weight 0.2).")
        if amplification >= 1.8:
            caveats.append(f"Echo pattern: {len(rs)} raw reports collapse to {uniq} distinct reports "
                           f"({social_share:.0%} social media). Counted once per cluster.")
            conf *= 0.85
        mism = [r["report_id"] for r in rs if r["language_label_mismatch"]]
        if mism:
            caveats.append(f"Language label corrected for {len(mism)} report(s) (e.g. Banglish labelled en).")
        offt = [r["report_id"] for r in rs if r["symptom"] in ("off_topic", "ambiguous")]
        if offt:
            caveats.append(f"{len(offt)} report(s) mention waterlogging/flooding: may not be a supply problem.")
        coords = [(r["lat"], r["lon"]) for r in rs if r["lat"] == r["lat"] and r["lat"] is not None]
        center = (float(np.mean([c[0] for c in coords])), float(np.mean([c[1] for c in coords]))) if coords else None
        sym_counts = pd.Series([c["symptom"] for c in cs]).value_counts().to_dict()
        evidence = [
            ev("citizen_reports.count_6h", raw6, f"{raw6} reports in last 6 h ({len(rs)} in 72 h)"),
            ev("citizen_reports.unique_clusters", uniq,
               f"{uniq} distinct after dedup ({len(rs) - uniq} near-duplicates/echoes removed)"),
            ev("citizen_reports.effective_weight", round(eff, 2),
               f"Credibility-weighted evidence {eff:.1f} (channels: {', '.join(channels)}; social weighted 0.5)"),
            ev("citizen_reports.symptoms", sym_counts, "Symptoms: " + ", ".join(f"{k}×{v}" for k, v in sym_counts.items())),
        ]
        label = "report_cluster" if score >= 0.4 else "some_reports"
        outputs[dma_id] = RoleOutput(
            ROLE, dma_id, clip(score), clip(min(conf, 0.85)), "ok", VERSION, label, evidence, caveats,
            data={"raw_reports": len(rs), "raw_6h": raw6, "unique_clusters": uniq, "effective_reports": round(eff, 2),
                  "amplification": round(amplification, 2), "social_share": round(social_share, 2),
                  "channels": channels, "center": center, "language_mismatches": mism,
                  "clusters": [{k: v for k, v in c.items() if k != "last_dt"} for c in cs],
                  "symptoms": sym_counts, "symptoms_raw": pd.Series([r["symptom"] for r in rs]).value_counts().to_dict(),
                  "encoder": "multilingual-encoder" if _ENCODER["model"] else "tfidf+lexicon"})
    return outputs
