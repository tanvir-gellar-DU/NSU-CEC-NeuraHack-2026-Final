/* NRW Command – operator UI (vanilla JS, no build step). All untrusted text is escaped via esc(). */
"use strict";
const S = { snap: null, sel: null, map: null, layers: {}, mapData: null, faults: null };
const $ = (q) => document.querySelector(q);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n, d = 2) => (n === null || n === undefined || Number.isNaN(n) ? "–" : Number(n).toFixed(d));
const ROLE_COL = { temporal: "t", hydraulic: "h", reports: "r", impact: "i" };
const ROLE_LABEL = { temporal: "R1 Temporal / NRW anomaly", hydraulic: "R2 Hydraulic / stress", reports: "R3 Citizen reports (NLP)", impact: "R4 Impact ranker" };

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : {}, ...opts });
  let body = null;
  try { body = await res.json(); } catch (_) { /* non-json */ }
  if (!res.ok) throw new Error((body && body.detail) || `${res.status} ${res.statusText}`);
  return body;
}
function toast(msg, err = false) {
  const t = $("#toast"); t.textContent = msg; t.className = "toast" + (err ? " err" : "");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.add("hidden"), err ? 7000 : 3500);
}
const actor = () => $("#actorInp").value.trim() || "operator";
const actorRole = () => $("#roleSel").value;

/* ------------------------------------------------------------------ load + header */
async function refresh(fresh = false) {
  try {
    S.snap = await api(`/api/queue?limit=100${fresh ? "&fresh=true" : ""}`);
  } catch (e) { toast("Queue unavailable: " + e.message, true); return; }
  renderHeader(); renderQueue(); renderMapMarkers(); refreshMapReports();
  if (S.sel) renderDetail(S.sel); else if (S.snap.items.length) selectItem(S.snap.items[0].dma_id);
}

function renderHeader() {
  const s = S.snap; const chips = [];
  chips.push(`<span class="chip">🕒 sim time ${esc(s.sim_now)}</span>`);
  chips.push(`<span class="chip ${s.mode === "fusion" ? "ok" : "bad"}">${s.mode === "fusion" ? "FUSION" : "FALLBACK"} · ${esc(s.policy_version)}</span>`);
  if (s.read_only) chips.push(`<span class="chip bad">READ-ONLY (cached)</span>`);
  chips.push(`<span class="chip ${s.global_ingest_status === "ok" ? "ok" : "warn"}">ingest: ${esc(s.global_ingest_status)}</span>`);
  for (const [r, st] of Object.entries(s.role_health || {})) chips.push(`<span class="chip ${st === "ok" ? "ok" : "bad"}" title="${esc(st)}">${esc(r)} ${st === "ok" ? "●" : "○ down"}</span>`);
  if ((s.scenarios_applied || []).length) chips.push(`<span class="chip">scenarios: ${esc(s.scenarios_applied.join(", "))}</span>`);
  $("#statusStrip").innerHTML = chips.join("");
  const b = [];
  if (s.mode !== "fusion") b.push(`<div class="banner bad">⚠ FALLBACK MODE – ${esc(s.mode_reason || "intelligence pipeline unavailable")}. Rule-based ranking only; every item needs manual review. No dispatch.</div>`);
  if (s.read_only) b.push(`<div class="banner bad">⚠ ${esc(s.mode_reason)}. Showing snapshot from ${esc(s.generated_at)}; case actions disabled.</div>`);
  const down = Object.entries(s.role_health || {}).filter(([, v]) => v !== "ok").map(([k]) => k);
  if (down.length && s.mode === "fusion") b.push(`<div class="banner warn">Intelligence gap: ${esc(down.join(", "))} unavailable – ranking fused from remaining roles (rule R-ROLE-GAP); affected items flagged review_required.</div>`);
  if (s.global_ingest_status !== "ok") {
    const st = (s.sensors || []).filter((x) => x.feed_status !== "live").map((x) => `${x.dma_id} ${x.feed_status} since ${x.last_live_at || "?"}`);
    b.push(`<div class="banner warn">Degraded ingest: ${esc(st.join(" · ") || s.global_ingest_status)}. Affected DMAs run in degraded mode with capped confidence.</div>`);
  }
  $("#banners").innerHTML = b.join("");
  $("#queueMeta").textContent = `${s.items.length} DMAs · computed ${s.compute_ms ?? "–"} ms`;
}

/* ------------------------------------------------------------------ queue */
function freshness(it) {
  const h = it.role_outputs?.hydraulic?.data; if (!h) return "";
  const fs = h.feed_status; if (!fs || fs === "none") return `<span class="b">no pressure sensor</span>`;
  return `<span class="b ${fs}">${fs === "live" ? "pressure live" : `pressure ${fs} ${h.staleness_min ?? "?"}m`}</span>`;
}
function scoreBar(it) {
  if (it.mode !== "fusion") return `<div class="bar"><span class="i" style="width:${Math.min(100, it.priority_score)}%;background:#98a2b3"></span></div>`;
  return `<div class="bar">${["temporal", "hydraulic", "reports", "impact"].map((k) => `<span class="${ROLE_COL[k]}" title="${k}: +${fmt(it.factors[k].contribution, 1)}" style="width:${Math.max(0, it.factors[k].contribution)}%"></span>`).join("")}</div>`;
}
function renderQueue() {
  $("#queue").innerHTML = S.snap.items.map((it) => `
    <div class="qi ${S.sel === it.dma_id ? "sel" : ""}" data-dma="${esc(it.dma_id)}">
      <div class="r1"><div class="rank">#${it.rank}</div>
        <div><div class="name">${esc(it.dma_name)}</div><div class="id">${esc(it.dma_id)}</div></div>
        <div class="score" title="priority score (0–100)">${fmt(it.priority_score, 1)}</div></div>
      ${scoreBar(it)}
      <div class="badges">
        <span class="b ${it.confidence_band}">conf ${it.confidence_band} ${fmt(it.confidence)}</span>
        ${it.review_required ? `<span class="b review">REVIEW REQUIRED</span>` : ""}
        ${freshness(it)}
        ${it.mode !== "fusion" ? `<span class="b fallback">fallback</span>` : ""}
        ${it.case ? `<span class="b case">${esc(it.case.case_id)} · ${esc(it.case.status)}${it.case.owner ? " · " + esc(it.case.owner) : ""}</span>` : ""}
      </div>
      <div class="pat">${esc(it.pattern_label)}</div>
      <div class="step">→ ${esc(it.next_safe_step.action)}</div>
    </div>`).join("");
  document.querySelectorAll(".qi").forEach((el) => el.addEventListener("click", () => selectItem(el.dataset.dma)));
}
function selectItem(dma) {
  S.sel = dma; renderQueue(); renderDetail(dma);
  const it = S.snap.items.find((x) => x.dma_id === dma);
  if (it && S.map) S.map.panTo(it.centroid);
}

/* ------------------------------------------------------------------ detail */
function spark(series) {
  if (!series || series.length < 2) return "";
  const W = 400, H = 70, p = 4;
  const line = (key, color) => {
    const v = series.map((s) => s[key]).filter((x) => x !== null && x !== undefined);
    if (v.length < 2) return "";
    const mn = Math.min(...v), mx = Math.max(...v), rg = mx - mn || 1;
    const pts = series.map((s, i) => `${p + (i * (W - 2 * p)) / (series.length - 1)},${H - p - ((s[key] - mn) / rg) * (H - 2 * p)}`).join(" ");
    return `<polyline fill="none" stroke="${color}" stroke-width="2" points="${pts}"/>`;
  };
  const marks = series.map((s, i) => {
    const x = p + (i * (W - 2 * p)) / (series.length - 1);
    if (s.flags && s.flags !== "ok") return `<line x1="${x}" x2="${x}" y1="0" y2="${H}" stroke="#d92d20" stroke-dasharray="2,2"><title>${esc(s.ts)} ${esc(s.flags)}</title></line>`;
    return s.gen ? "" : `<circle cx="${x}" cy="${H - 3}" r="2" fill="#344054"><title>real row ${esc(s.ts)}</title></circle>`;
  }).join("");
  return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${line("loss", "#e0822b")}${line("nf", "#2f6fdf")}${marks}</svg>
  <div class="small muted"><span style="color:#2f6fdf">━ night flow</span> · <span style="color:#e0822b">━ apparent loss</span> · last ${series.length} rows (${esc(series[0].ts)} → ${esc(series[series.length - 1].ts)}) · dots = real rows, others generated (synthetic_v1) · red = flagged</div>`;
}
function evList(o) {
  if (!o) return `<div class="muted small">role unavailable</div>`;
  const ev = (o.evidence || []).map((e) => `<li>${esc(e.text)} <code>[${esc(e.field)}]</code></li>`).join("");
  const cv = (o.caveats || []).map((c) => `<li class="muted">${esc(c)}</li>`).join("");
  return `<ul class="evl">${ev}${cv}</ul>`;
}
function renderDetail(dma) {
  const it = S.snap.items.find((x) => x.dma_id === dma);
  if (!it) { $("#detail").innerHTML = `<div class="empty">Not in queue.</div>`; return; }
  const fusion = it.mode === "fusion";
  const card = fusion ? it.explanation.card.map((l) => { const i = l.indexOf(":"); return `<span class="k">${esc(l.slice(0, i + 1))}</span>${esc(l.slice(i + 1))}`; }).join("\n") : "";
  const abl = S.snap.ablation || {};
  const factors = fusion ? ["temporal", "hydraulic", "reports", "impact"].map((k) => {
    const f = it.factors[k]; const a = abl[k]?.changes?.find((c) => c.dma_id === dma);
    return `<tr><td><span class="factor-name"><i class="sw ${ROLE_COL[k]}"></i>${ROLE_LABEL[k]}</span><span class="small muted">${esc(f.label || "")}</span></td>
      <td class="num">${fmt(f.score)}</td><td class="num">${fmt(f.confidence)}</td><td class="num">${f.weight}</td>
      <td class="num"><b>+${fmt(f.contribution, 1)}</b></td><td>${esc(f.status)}</td>
      <td class="num" title="rank if this role were removed">${a ? `#${a.rank_without} (${a.score_delta > 0 ? "+" : ""}${a.score_delta})` : "–"}</td></tr>`;
  }).join("") : Object.entries(it.factors).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num" colspan="6">${esc(v)}</td></tr>`).join("");
  const ro = it.role_outputs || {};
  const sugg = it.crew_suggestion;
  $("#detail").innerHTML = `
    <div class="panel-h"><span>#${it.rank} · ${esc(it.dma_name)} <span class="muted small">${esc(it.dma_id)}</span></span>
      <span class="b ${it.confidence_band}">confidence ${it.confidence_band} ${fmt(it.confidence)}</span></div>
    ${it.review_required ? `<div class="cav"><b>review_required</b> – ${esc(it.review_reasons.join("; "))}. A human must review before any crew is assigned (no auto-dispatch).</div>` : ""}
    ${fusion ? `<div class="card">${card}</div>` : `<div class="cav">Fallback ranker output – not fused; manual review required.</div>`}
    ${fusion ? `<h3>Bangla alert (বাংলা সতর্কবার্তা)</h3><div class="bn">${esc(it.explanation.bn)}</div>
      <div class="small muted">${esc(it.explanation.generated_by)} · cites: ${esc(it.explanation.cited_fields.join(", "))}</div>` : ""}
    <h3>Case ownership</h3>${caseBox(it)}
    ${sugg ? `<div class="small" style="margin-top:6px">🚐 Crew suggestion: ${esc(sugg.text)}</div>` : ""}
    <h3>Ranking factors (priority ${fmt(it.priority_score, 1)} / 100)</h3>
    <table><tr><th>Role</th><th>score</th><th>conf</th><th>weight</th><th>contrib.</th><th>status</th><th>rank w/o role</th></tr>${factors}</table>
    <div class="small muted">Policy ${esc(it.policy_version)}: evidence = conf-weighted mean of R1–R3 (+ strongest signal); impact (R4) amplifies evidence. Score = sum of contributions.</div>
    ${fusion ? `<h3>Fusion rules fired</h3>${it.rules_fired.map((r) => `<div><span class="rule">${esc(r)}</span> <span class="small">${esc(it.rule_text[r])}</span></div>`).join("")}` : ""}
    ${it.disagreements?.length ? `<h3>Where signals disagree</h3>${it.disagreements.map((d) => `<div class="dis"><b>${esc(d.roles.join(" vs "))}:</b> ${esc(d.text)}</div>`).join("")}` : ""}
    ${it.caveats?.length ? `<h3>Caveats & data quality</h3>${it.caveats.map((c) => `<div class="cav">${esc(c)}</div>`).join("")}` : ""}
    ${fusion && ro.temporal?.data?.series ? `<h3>Night flow & apparent loss</h3>${spark(ro.temporal.data.series)}` : ""}
    ${fusion ? `<h3>Evidence by role</h3>
      <div class="small"><b>R1 Temporal</b>${evList(ro.temporal)}<b>R2 Hydraulic</b>${evList(ro.hydraulic)}<b>R3 Reports</b>${evList(ro.reports)}<b>R4 Impact</b>${evList(ro.impact)}</div>` : ""}
    ${it.alternatives_considered?.length ? `<h3>Alternatives considered</h3><table><tr><th>Hypothesis</th><th>Verdict</th><th>Why</th></tr>
      ${it.alternatives_considered.map((a) => `<tr><td>${esc(a.hypothesis)}</td><td class="verdict-${a.verdict.startsWith("not") ? "not" : esc(a.verdict.split(" ")[0])}">${esc(a.verdict)}</td><td>${esc(a.why)}</td></tr>`).join("")}</table>` : ""}
    <h3>Humans still decide</h3><ul class="evl">${(it.human_decides || []).map((h) => `<li>${esc(h)}</li>`).join("")}</ul>`;
  bindCaseButtons(it);
}

/* ------------------------------------------------------------------ cases */
const NEXT = {
  open: ["assign", "escalate", "close_false_positive"], assigned: ["acknowledge", "assign", "escalate", "close_false_positive"],
  acknowledged: ["start", "resolve", "escalate", "close_false_positive"], in_progress: ["resolve", "escalate", "close_false_positive"],
  escalated: ["assign", "start", "close_false_positive"], resolved: ["close", "reopen", "close_false_positive"], closed: [], closed_false_positive: [],
};
const ACT_LABEL = { assign: "Assign", acknowledge: "Acknowledge", start: "Start work", resolve: "Resolve", escalate: "Escalate", close: "Close", reopen: "Reopen", close_false_positive: "Close as false positive", note: "Add note" };
function caseBox(it) {
  const ro = S.snap.read_only;
  if (!it.case) return `<div class="casebox"><div class="small">No active case. Opening a case records ownership and an audit trail; it does <b>not</b> dispatch anyone.</div>
    <div class="acts"><button class="btn primary" id="openCaseBtn" ${ro ? "disabled" : ""}>Open case</button></div></div>`;
  const c = it.case;
  return `<div class="casebox"><div><b>${esc(c.case_id)}</b> · status <b>${esc(c.status)}</b></div>
    <div class="small">Owner: <b>${esc(c.owner || "unassigned")}</b> · role: ${esc(c.assignee_role || "–")} · crew: ${esc(c.crew_id || "–")}</div>
    <div class="acts">${(NEXT[c.status] || []).concat(["note"]).map((a) => `<button class="btn ghost" data-act="${a}" ${ro ? "disabled" : ""}>${ACT_LABEL[a]}</button>`).join("")}
      <button class="btn ghost" data-act="__view">Timeline</button></div></div>`;
}
function bindCaseButtons(it) {
  const ob = $("#openCaseBtn");
  if (ob) ob.onclick = async () => {
    try { await api("/api/cases", { method: "POST", body: JSON.stringify({ dma_id: it.dma_id, actor: actor(), actor_role: actorRole() }) }); toast("Case opened"); await refresh(); }
    catch (e) { toast(e.message, true); }
  };
  document.querySelectorAll("#detail [data-act]").forEach((b) => b.onclick = () => b.dataset.act === "__view" ? showTimeline(it.case.case_id) : actionModal(it, b.dataset.act));
}
async function actionModal(it, action) {
  const crews = action === "assign" ? await api("/api/crews") : [];
  const sugg = it.crew_suggestion?.crew_id;
  const needsNote = action === "close_false_positive" || action === "note" || action === "escalate";
  $("#modalBox").innerHTML = `<h3 style="margin-top:0">${ACT_LABEL[action]} · ${esc(it.case.case_id)}</h3>
    ${action === "assign" ? `<label>Owner (named person)</label><input id="mOwner" value="${esc(it.case.owner || "lead.night1")}">
      <label>Crew</label><select id="mCrew"><option value="">– none (desk task) –</option>${crews.map((c) => `<option value="${esc(c.crew_id)}" ${c.crew_id === sugg ? "selected" : ""} ${c.status !== "available" ? "disabled" : ""}>${esc(c.crew_id)} · ${esc(c.crew_name)} · ${esc(c.status)} · ${c.active_jobs}/${c.max_jobs_per_shift} jobs</option>`).join("")}</select>
      <label>Next step</label><input id="mStep" value="${esc(it.next_safe_step.action)}">
      ${it.review_required ? `<div class="cav" style="margin-top:8px"><label style="display:flex;gap:6px;margin:0"><input type="checkbox" id="mAck" style="width:auto"> I reviewed the evidence, caveats and confidence (${esc(it.confidence_band)}). Reasons: ${esc(it.review_reasons.join("; "))}</label></div>` : ""}` : ""}
    <label>Note ${needsNote ? "(required)" : "(optional)"}</label><textarea id="mNote" rows="3" placeholder="${action === "close_false_positive" ? "e.g. billing batch explains spike; no physical loss found" : ""}"></textarea>
    <div class="row gap" style="margin-top:12px;justify-content:flex-end"><button class="btn" id="mCancel">Cancel</button><button class="btn primary" id="mOk">${ACT_LABEL[action]}</button></div>`;
  $("#modal").classList.remove("hidden");
  $("#mCancel").onclick = () => $("#modal").classList.add("hidden");
  $("#mOk").onclick = async () => {
    const body = { action, actor: actor(), actor_role: actorRole(), note: $("#mNote").value || null };
    if (action === "assign") { body.owner = $("#mOwner").value; body.crew_id = $("#mCrew").value || null; body.next_step = $("#mStep").value; body.review_ack = !!$("#mAck")?.checked; }
    try { await api(`/api/cases/${encodeURIComponent(it.case.case_id)}/transition`, { method: "POST", body: JSON.stringify(body) }); $("#modal").classList.add("hidden"); toast(`${ACT_LABEL[action]} ✓`); await refresh(); }
    catch (e) { toast(e.message, true); }
  };
}
async function showTimeline(caseId) {
  const c = await api(`/api/cases/${encodeURIComponent(caseId)}`);
  $("#modalBox").innerHTML = `<h3 style="margin-top:0">${esc(c.case_id)} – audit timeline</h3>
    <div class="small">DMA ${esc(c.dma_id)} · owner <b>${esc(c.owner || "–")}</b> · ${esc(c.assignee_role || "")} · crew ${esc(c.crew_id || "–")} · linked WO ${esc(c.wo_id || "–")}<br>Next step: ${esc(c.next_step || "–")}</div>
    <div class="tl">${c.audit.map((a) => `<div><b>${esc(a.sim_ts)}</b> · ${esc(a.actor)} (${esc(a.actor_role)}) · <b>${esc(a.action)}</b> ${esc(a.from_status || "")} → ${esc(a.to_status || "")}${a.note ? `<br><span class="muted">${esc(a.note)}</span>` : ""}</div>`).join("")}</div>
    <div class="row gap" style="margin-top:12px;justify-content:flex-end"><button class="btn" id="mCancel">Close</button></div>`;
  $("#modal").classList.remove("hidden"); $("#mCancel").onclick = () => $("#modal").classList.add("hidden");
}
async function renderCases() {
  const rows = await api("/api/cases");
  const role = actorRole();
  $("#casesTbl").innerHTML = rows.length ? `<table><tr><th>Case</th><th>DMA</th><th>Status</th><th>Owner</th><th>Role</th><th>Crew</th><th>Next step</th><th>WO</th><th>Rank @open</th><th>Conf</th><th></th></tr>
    ${rows.map((c) => `<tr><td><b>${esc(c.case_id)}</b></td><td>${esc(c.dma_id)}</td><td>${esc(c.status)}</td><td>${esc(c.owner || "–")}</td><td>${esc(c.assignee_role || "–")}</td><td>${esc(c.crew_id || "–")}</td><td>${esc(c.next_step || "")}</td><td>${esc(c.wo_id || "–")}</td><td class="num">${c.priority_rank ?? "–"}</td><td class="num">${fmt(c.confidence)}</td><td><button class="btn ghost" data-tl="${esc(c.case_id)}">Timeline</button></td></tr>`).join("")}</table>`
    : `<div class="empty"><b>No cases yet.</b> Cases are only created by a person – the platform never opens or dispatches one on its own.<br><br>
       To create one: <b>Command queue</b> → click a DMA (e.g. #1) → <b>Open case</b> → <b>Assign</b> an owner and crew.<br>
       <button class="btn primary" id="goQueueBtn" style="margin-top:10px">Go to Command queue</button>${role === "crew_lead" ? "<br><span class='small'>Crew leads see cases assigned to their role here.</span>" : ""}</div>`;
  document.querySelectorAll("[data-tl]").forEach((b) => b.onclick = () => showTimeline(b.dataset.tl));
  const gq = $("#goQueueBtn"); if (gq) gq.onclick = () => showTab("command");
  const wos = await api("/api/work-orders");
  const caseByWo = Object.fromEntries(rows.filter((c) => c.wo_id).map((c) => [c.wo_id, c.case_id]));
  $("#woTbl").innerHTML = `<table><tr><th>WO</th><th>DMA</th><th>Type</th><th>Status</th><th>Priority hint</th><th>Opened</th><th>SLA h left</th><th>Assignee role</th><th>Closed</th><th>Resolution</th><th>Linked case</th></tr>
    ${wos.map((w) => `<tr><td><b>${esc(w.wo_id)}</b></td><td>${esc(w.dma_id)}</td><td>${esc(w.type === "illegal_connection_review" ? "connection review (not a finding)" : w.type)}</td><td>${esc(w.status)}</td><td>${esc(w.priority_hint || "–")}</td><td>${esc(w.opened_at)}</td><td class="num">${w.sla_hours_remaining ?? "–"}</td><td>${esc(w.assignee_role || "unassigned")}</td><td>${esc(w.closed_at || "–")}</td><td>${esc(w.resolution_code || "–")}${w.notes ? `<br><span class="small muted">${esc(w.notes)}</span>` : ""}</td><td>${esc(caseByWo[w.wo_id] || "–")}</td></tr>`).join("")}</table>`;
}

/* ------------------------------------------------------------------ reports */
async function renderReports() {
  const d = await api("/api/reports");
  const byCl = {}; d.reports.forEach((r) => { (byCl[r.cluster_id] = byCl[r.cluster_id] || []).push(r); });
  $("#reportsView").innerHTML = `<div class="small muted" style="margin-bottom:6px">${d.reports.length} reports → ${d.clusters.length} distinct clusters. Social posts are weighted 0.5; each cluster counts once, so a viral repost burst cannot look like many witnesses. Language is re-detected; ambiguous places are flagged, never guessed.</div>
  <table><tr><th>Cluster</th><th>Report</th><th>Time (UTC)</th><th>Channel</th><th>Text</th><th>Lang label → detected</th><th>DMA (method)</th><th>Symptom</th><th>Why grouped</th></tr>
  ${d.clusters.map((c) => (byCl[c.cluster_id] || []).map((r, i) => `<tr style="${i === 0 ? "border-top:2px solid #c7d7fe" : ""}">
    <td>${i === 0 ? `<b>${esc(c.cluster_id)}</b><br><span class="small muted">${c.size} report(s)</span>` : ""}</td>
    <td>${esc(r.report_id)}</td><td>${esc(r.ts)}</td><td>${esc(r.channel)}</td><td>${esc(r.text)}</td>
    <td>${esc(r.language_label)} → <b>${esc(r.language_detected)}</b>${r.language_label_mismatch ? " ⚠" : ""}</td>
    <td>${r.dma_id ? esc(r.dma_id) : `<span class="b review">needs review</span>`}<br><span class="small muted">${esc(r.loc_method)}${r.review_reason ? ": " + esc(r.review_reason) : ""}</span></td>
    <td>${esc(r.symptom)}</td><td class="small muted">${esc((r.dup_reasons || []).join("; ") || (i === 0 ? "cluster head" : ""))}</td></tr>`).join("")).join("")}</table>`;
}

/* ------------------------------------------------------------------ ops */
async function renderOps() {
  const sc = await api("/api/scenarios");
  $("#scenarioBtns").innerHTML = Object.entries(sc.available).map(([k, v]) => `<button class="btn ${sc.applied.includes(k) ? "applied" : ""}" data-sc="${k}">Replay ${k}${sc.applied.includes(k) ? " ✓" : ""}<small>${esc(v)}</small></button>`).join("");
  document.querySelectorAll("[data-sc]").forEach((b) => b.onclick = async () => {
    try { const r = await api(`/api/scenarios/${b.dataset.sc}/replay`, { method: "POST" }); $("#opsOut").textContent = JSON.stringify(r, null, 2); toast(`Scenario ${b.dataset.sc} replayed`); await refresh(); renderOps(); }
    catch (e) { toast(e.message, true); }
  });
  const f = await api("/api/admin/faults"); S.faults = f;
  $("#faults").innerHTML = ["temporal", "hydraulic", "reports", "impact"].map((r) => `<label><input type="checkbox" data-role="${r}" ${f.roles_down.includes(r) ? "checked" : ""}> ${ROLE_LABEL[r]} DOWN</label>`).join("")
    + `<label><input type="checkbox" id="fModel" ${f.model_service_down ? "checked" : ""}> Model / fusion service DOWN (→ fallback ranker)</label>
       <label><input type="checkbox" id="fDb" ${f.db_unavailable ? "checked" : ""}> Database unavailable (→ cached read-only UI)</label>`;
  document.querySelectorAll("#faults input").forEach((i) => i.onchange = setFaults);
  const abl = S.snap?.ablation;
  $("#ablation").innerHTML = abl ? `<table><tr><th>Role removed</th><th>Max |Δscore|</th><th>Rank changes</th><th>Top-5 ranking without this role</th></tr>
    ${Object.entries(abl).map(([r, a]) => `<tr><td>${ROLE_LABEL[r]}</td><td class="num">${a.available ? a.max_abs_score_delta : "–"}</td><td class="num">${a.available ? a.rank_changes : "unavailable"}</td>
    <td class="small">${a.available ? a.changes.slice().sort((x, y) => x.rank_without - y.rank_without).slice(0, 5).map((c) => `#${c.rank_without} ${esc(c.dma_id)} (${c.score_delta > 0 ? "+" : ""}${c.score_delta}${c.rank_with !== c.rank_without ? `, was #${c.rank_with}` : ""})`).join(" · ") : ""}</td></tr>`).join("")}</table>` : `<div class="muted">Ablation available in fusion mode only.</div>`;
  $("#rulesTxt").textContent = await (await fetch("/api/rules")).text();
  $("#policyVer").textContent = S.snap?.policy_version || "";
}
async function setFaults() {
  const body = { roles_down: [...document.querySelectorAll("#faults input[data-role]:checked")].map((i) => i.dataset.role), model_service_down: $("#fModel").checked, db_unavailable: $("#fDb").checked };
  try { await api("/api/admin/faults", { method: "POST", body: JSON.stringify(body) }); toast("Fault settings applied"); await refresh(); renderOps(); }
  catch (e) { toast(e.message, true); }
}
async function renderIngest() {
  const rj = await api("/api/ingest/rejections");
  $("#rejTbl").innerHTML = rj.rows.length ? `<div class="small muted">${rj.count} rejected rows total</div><table><tr><th>When</th><th>File</th><th>Entity</th><th>Row</th><th>Reason</th><th>Row content (text fields redacted)</th></tr>
    ${rj.rows.map((r) => `<tr><td>${esc(r.ts)}</td><td>${esc(r.source_file)}</td><td>${esc(r.entity)}</td><td class="num">${r.row_num}</td><td><b>${esc(r.reason)}</b></td><td class="small"><code>${esc(JSON.stringify(r.raw))}</code></td></tr>`).join("")}</table>` : `<div class="empty">No rejected rows yet. Run the invalid-ingest test from the Scenarios tab.</div>`;
  const runs = await api("/api/ingest/runs");
  $("#runsTbl").innerHTML = `<table><tr><th>When</th><th>File</th><th>Entity</th><th>Accepted</th><th>Rejected</th></tr>${runs.map((r) => `<tr><td>${esc(r.ts)}</td><td>${esc(r.source_file)}</td><td>${esc(r.entity)}</td><td class="num">${r.accepted}</td><td class="num">${r.rejected}</td></tr>`).join("")}</table>`;
}
async function renderAudit() {
  const rows = await api("/api/audit");
  $("#auditTbl").innerHTML = rows.length ? `<table><tr><th>#</th><th>Sim time</th><th>Case</th><th>WO</th><th>Actor</th><th>Role</th><th>Action</th><th>From → To</th><th>Note</th><th>Details</th></tr>
    ${rows.map((a) => `<tr><td class="num">${a.id}</td><td>${esc(a.sim_ts)}</td><td>${esc(a.case_id || "–")}</td><td>${esc(a.wo_id || "–")}</td><td>${esc(a.actor)}</td><td>${esc(a.actor_role)}</td><td><b>${esc(a.action)}</b></td><td>${esc(a.from_status || "")} → ${esc(a.to_status || "")}</td><td>${esc(a.note || "")}</td><td class="small"><code>${esc(JSON.stringify(a.details))}</code></td></tr>`).join("")}</table>` : `<div class="empty">No audit events yet.</div>`;
}

/* ------------------------------------------------------------------ map */
async function initMap() {
  if (typeof L === "undefined") { $("#map").innerHTML = `<div class="empty">Map library unavailable – queue still works.</div>`; return; }
  S.map = L.map("map", { zoomControl: true }).setView([23.775, 90.395], 12);
  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap contributors (basemap only; DMA data synthetic)" }).addTo(S.map);
  S.mapData = await api("/api/map");
  S.mapGen = S.snap?.generated_at;
  L.geoJSON(S.mapData.boundaries, { style: { color: "#0b5cad", weight: 2, fillOpacity: 0.06 } }).bindTooltip((l) => esc(l.feature.properties.name)).addTo(S.map);
  S.mapData.critical_sites.forEach((s) => L.marker([s.lat, s.lon], { icon: L.divIcon({ className: "", html: `<div style="font-size:16px">${s.site_type === "school" ? "🏫" : "🏥"}</div>`, iconSize: [18, 18] }) })
    .bindTooltip(`${esc(s.name)} (${esc(s.site_type)})`).addTo(S.map));
  renderMapMarkers();
}
async function refreshMapReports() {
  // report points change on ingest / Scenario B / reset: re-fetch when the snapshot changes
  if (!S.map || !S.mapData || !S.snap || S.mapGen === S.snap.generated_at) return;
  if (S.snap.read_only) return;  // DB-down: keep the last known points
  try {
    const m = await api("/api/map");
    S.mapData.reports = m.reports; S.mapGen = S.snap.generated_at;
    renderMapMarkers();
  } catch (e) { /* keep last known report points */ }
}
function renderMapMarkers() {
  if (!S.map || !S.snap) return;
  if (S.layers.dmas) S.layers.dmas.remove();
  const g = L.layerGroup();
  S.snap.items.forEach((it) => {
    const col = it.priority_score >= 50 ? "#d92d20" : it.priority_score >= 20 ? "#f79009" : "#98a2b3";
    L.circleMarker(it.centroid, { radius: 8 + it.priority_score / 6, color: col, weight: it.review_required ? 3 : 1.5, dashArray: it.review_required ? "4,3" : null, fillColor: col, fillOpacity: 0.35 })
      .bindTooltip(`#${it.rank} ${esc(it.dma_name)}<br>score ${fmt(it.priority_score, 1)} · conf ${esc(it.confidence_band)}${it.review_required ? "<br><b>review required</b>" : ""}`)
      .on("click", () => selectItem(it.dma_id)).addTo(g);
  });
  (S.mapData?.reports || []).forEach((r) => L.circleMarker([r.lat, r.lon], { radius: 3, color: "#e0822b", fillOpacity: 1 }).bindTooltip(`${esc(r.report_id)} ${esc(r.channel)}`).addTo(g));
  S.layers.dmas = g.addTo(S.map);
}

/* ------------------------------------------------------------------ tabs + boot */
const TAB_RENDER = { cases: renderCases, reports: renderReports, ops: renderOps, ingest: renderIngest, audit: renderAudit };
function showTab(name) {
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === `tab-${name}`));
  if (TAB_RENDER[name]) TAB_RENDER[name]().catch((e) => toast(e.message, true));
  if (name === "command" && S.map) setTimeout(() => S.map.invalidateSize(), 50);
}
document.querySelectorAll(".tabs button").forEach((b) => b.onclick = () => showTab(b.dataset.tab));
$("#roleSel").onchange = () => {
  const r = actorRole(); const names = { coordinator: "coordinator.demo", crew_lead: "lead.night1", nrw_analyst: "analyst.demo" };
  $("#actorInp").value = names[r]; showTab(r === "crew_lead" ? "cases" : r === "nrw_analyst" ? "reports" : "command");
};
$("#resetBtn").onclick = async () => { try { await api("/api/admin/reset", { method: "POST" }); toast("Baseline reloaded"); S.sel = null; await refresh(); renderOps(); } catch (e) { toast(e.message, true); } };
$("#invalidBtn").onclick = async () => { try { const r = await api("/api/ingest-tests/invalid", { method: "POST" }); $("#opsOut").textContent = JSON.stringify(r, null, 2); toast(`${r.rejected} rows rejected and logged`); } catch (e) { toast(e.message, true); } };
$("#holdoutBtn").onclick = async () => { try { const r = await api("/api/ingest-tests/holdout", { method: "POST" }); $("#opsOut").textContent = JSON.stringify(r, null, 2); await refresh(); } catch (e) { toast(e.message, true); } };
$("#upBtn").onclick = async () => {
  const f = $("#upFile").files[0]; if (!f) return toast("Choose a file", true);
  const fd = new FormData(); fd.append("file", f);
  try { const r = await api(`/api/ingest/${$("#upEntity").value}`, { method: "POST", body: fd }); $("#opsOut").textContent = JSON.stringify(r, null, 2); toast(`accepted ${r.accepted ?? "?"}, rejected ${r.rejected ?? 0}`); await refresh(); }
  catch (e) { toast(e.message, true); }
};
(async () => { await refresh(); await initMap(); setInterval(() => refresh(false), 15000); })();
