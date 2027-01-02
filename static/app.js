"use strict";
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmtDate = iso => { if(!iso) return "—"; try{ return new Date(iso).toLocaleDateString(undefined,{day:"numeric",month:"short",year:"numeric"});}catch(e){return iso;} };
const fmtAt = iso => { if(!iso) return "—"; try{ return new Date(iso).toLocaleString(undefined,{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});}catch(e){return iso;} };

async function api(path, opts={}){
  let r, t;
  try{
    r = await fetch(path, {headers:{"Content-Type":"application/json","X-JobPilot":"1"}, ...opts});
    t = await r.text();  /* a dropped connection can also surface here, not just in fetch() */
  }
  catch(e){ throw new Error("JobPilot server is not responding — the app may have been closed or is restarting. Reopen JobPilot AI and try again; your saved settings and data are safe."); }
  let j = {}; try{ j = JSON.parse(t); }catch(e){ j = {error:t}; }
  if(r.status===401){ const ls=$("#lockScreen"); if(ls) ls.style.display="grid"; }
  if(!r.ok) throw new Error(j.error || ("Request failed ("+r.status+")"));
  return j;
}
function toast(msg, err=false){
  const t = document.createElement("div"); t.className = "toast" + (err?" err":""); t.textContent = msg;
  $("#toasts").appendChild(t); setTimeout(()=>t.remove(), 5200);
}
const ICONS = {
  overview:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/></svg>',
  vault:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 20h16"/><path d="M6 16V6a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v10"/><path d="M6 16h12v3H6z"/><circle cx="12" cy="11" r="1.6"/></svg>',
  profile:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-6 8-6s8 2 8 6"/></svg>',
  jobs:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2"/></svg>',
  applications:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M9 13h6M9 17h6"/></svg>',
  handoffs:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><path d="m15 3 6 6-6 6"/></svg>',
  inbox:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.7 4H7.3a2 2 0 0 0-1.8 1.1z"/></svg>',
  analytics:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 3v18h18"/><path d="M8 17v-6M13 17V7M18 17v-3"/></svg>',
  cloud:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 10h-1.26A8 8 0 1 0 9 20h9a5 5 0 0 0 0-10z"/></svg>',
  settings:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3h0a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5h0a1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9v0a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg>',
};
const NAV = [["overview","Overview"],["vault","Career Vault"],["profile","My Profile"],["jobs","Job Discovery"],["applications","Applications"],["handoffs","Manual Handoffs"],["inbox","Inbox & Responses"],["analytics","Analytics"],["cloud","Cloud Hub"],["settings","Settings"]];

let state = {view:"overview", dash:null, profile:null, settings:null, jobs:[], docs:[], apps:[], handoffs:[], messages:[], profiles:[], activeProfileId:null};
let pendingSuggestion = null;

function buildNav(){
  $("#nav").innerHTML = NAV.map(([id,label]) =>
    `<button class="navbtn ${state.view===id?"active":""}" data-go="${id}">${ICONS[id]}<span class="lbl">${label}</span><span class="navbadge" id="badge-${id}" style="display:none"></span></button>`).join("");
  $$("#nav [data-go]").forEach(b => b.onclick = () => go(b.dataset.go));
  document.addEventListener("click", e => { const g = e.target.closest("[data-go]"); if(g && !g.closest("#nav")) go(g.dataset.go); });
}
function go(view){
  state.view = view;
  try{ localStorage.setItem("jp_last_view", view); }catch(e){}  /* relaunch restore (see bootApp) */
  $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-"+view));
  $$("#nav .navbtn").forEach(b => b.classList.toggle("active", b.dataset.go === view));
  const meta = {overview:["Overview","Your job search at a glance"],vault:["Career Vault","CV, certificates & credentials — stored locally"],profile:["My Profile","Verified facts used in every application"],jobs:["Job Discovery","Live openings, scored against your profile"],applications:["Applications","Every draft, send and status in one tracker"],handoffs:["Manual Handoffs","Forms that need you — direct continue links"],inbox:["Inbox & Responses","Employer replies, classified"],analytics:["Analytics","Real numbers from your local database"],cloud:["Cloud Hub","Scheduled & cloud runs — status, schedule and commands"],settings:["Settings & Integrations","Automation, email delivery, privacy"]};
  $("#pageTitle").textContent = meta[view][0]; $("#pageSub").textContent = meta[view][1];
  if(view==="overview") loadOverview(); if(view==="vault") loadVault(); if(view==="profile") loadProfile();
  if(view==="jobs"){ loadHuntControls(); loadJobs(); refreshDashMeta(); } if(view==="applications") loadApps(); if(view==="handoffs") loadHandoffs();
  if(view==="inbox") loadInbox(); if(view==="analytics") loadAnalytics(); if(view==="cloud") loadCloudHub(); if(view==="settings") loadSettings();
}
function setBadge(id, n){ const b = $("#badge-"+id); if(!b) return; b.style.display = n>0?"":"none"; b.textContent = n; }

function scoreRing(score){
  const s = score==null?0:Math.max(0,Math.min(100,score));
  const c = 2*Math.PI*15, off = c-(s/100)*c;
  const col = s>=85?"#34d399":s>=70?"#22d3ee":s>=55?"#fbbf24":"#fb7185";
  return `<svg class="ring" width="38" height="38" viewBox="0 0 38 38"><circle class="bgc" cx="19" cy="19" r="15" fill="none" stroke-width="4"/><circle class="fgc" cx="19" cy="19" r="15" fill="none" stroke="${col}" stroke-width="4" stroke-dasharray="${c}" stroke-dashoffset="${off}"/></svg><b>${score==null?"—":s}</b>`;
}
function scopePill(scope){
  if(!scope || scope==="unknown") return "";
  const map = {"local":'<span class="pill green">Local</span>',"international":'<span class="pill violet">International</span>',"worldwide":'<span class="pill">Worldwide</span>'};
  return map[scope] || "";
}
function bandPill(band, score){
  if(band==null && score==null) return `<span class="pill grey">Not scored</span>`;
  const cls = score>=85?"green":score>=70?"violet":score>=55?"amber":"red";
  return `<span class="pill ${cls}">${esc(band||score)}</span>`;
}
function statusPill(s){
  const map = {"Strong":"green","Submitted":"green","Interview":"green","Offer received":"green","Accepted":"green",
    "Awaiting approval":"amber","Manual action required":"amber","Follow-up due":"amber","Prepared":"violet",
    "Acknowledged":"violet","Assessment requested":"violet","Rejected":"red","Declined":"red","Withdrawn":"grey","Failed / expired":"red"};
  let cls = "grey"; for(const k in map) if((s||"").startsWith(k)) cls = map[k];
  return `<span class="pill ${cls}">${esc(s||"—")}</span>`;
}

/* ---------------- Dashboard ---------------- */
async function refreshDashMeta(){
  try{
    const d = await api("/api/dashboard"); state.dash = d;
    if(d && d.profile) state.profile = d.profile;
    if(!scanPolling){
      const _b = $("#scanJobsBtn"); if(_b && !_b.disabled) _b.innerHTML = scanButtonIdleLabel();
      if(state.view === "jobs"){
        const _st = $("#scanStatusText"), _ct = $("#scanCounters");
        if(_st) _st.textContent = d.scanning ? "Scanning live sources and matching every job against your CV…" : d.agent_enabled ? "Agent is ON — it auto-scans every few minutes and matches jobs to your CV. Scan now below any time to force a fresh pass." : "Agent is paused — automatic scanning is OFF. Start it from the top bar, or press Scan now for a one-off pass.";
        if(_ct && !d.scanning) _ct.textContent = d.agent_enabled ? `Auto-scan ON · next scan ${nextScanRel(d.next_scan_at)} · last: ${d.last_result||"never yet"}` : `Agent paused · last scan: ${d.last_result||"never yet"}`;
      }
    }
    const sd = $("#agentStatusDot"); if(sd){ sd.className = "dot" + (d.agent_enabled ? " on" : ""); sd.style.position="absolute"; sd.style.top="5px"; sd.style.right="5px"; }
    const at = $("#agentToggleTop"); if(at){ at.classList.add("btn"); at.classList.toggle("ghost", d.agent_enabled);
      $("#agentToggleTopLbl").textContent = d.agent_enabled ? (d.scanning ? "Agent scanning… pause" : "Pause agent") : (d.cloud_schedule_state === "active" ? "Local paused · cloud active" : "Start agent");
      $("#agentDotTop").className = "dot" + (d.agent_enabled ? " on" : ""); }
    const cp = $("#cloudExecPill");
    if(cp){ const st = d.cloud_schedule_state || "unknown";
      cp.className = "pill " + (st === "active" ? "green" : "grey");
      cp.textContent = st === "active" ? "☁ Cloud ACTIVE" : st === "disabled" ? "☁ Cloud paused" : "☁ Cloud ?";
      cp.title = st === "active"
        ? "GitHub cloud schedule is ACTIVE — cloud runs are the executor; the local agent is auto-paused so nothing duplicates. Click for Cloud Hub."
        : st === "disabled"
        ? "GitHub cloud schedule is PAUSED — this PC's agent is the executor when started. Click for Cloud Hub."
        : "Could not reach GitHub to check the cloud schedule state. Click for Cloud Hub."; }
    const panel = $("#agentPanel");
    if(panel && panel.style.display !== "none") fetchAgentPanel();
    const np = $("#notifPanel");
    if(np && np.style.display !== "none") fetchNotifications();
    $("#bellBadge").style.display = d.unread>0?"":"none"; $("#bellBadge").textContent = d.unread;
    setBadge("handoffs", d.handoffs_pending); setBadge("applications", d.awaiting_approval); setBadge("inbox", d.responses);
    return d;
  }catch(e){ return null; }
}
/* ---------------- Agent status panel ---------------- */
async function fetchAgentPanel(){
  const panel = $("#agentPanel"); if(!panel) return;
  try{
    const a = await api("/api/agent");
    const d = state.dash || {};
    const stateTxt = a.scanning ? "Scanning…" : (a.enabled ? "Running" : "Paused");
    const statePill = a.scanning ? '<span class="pill amber">Scanning</span>' : (a.enabled ? '<span class="pill green">Running</span>' : '<span class="pill grey">Paused</span>');
    const wPill = s => s==="running" ? '<span class="pill amber">running</span>' : s==="blocked" ? '<span class="pill red">blocked</span>' : s==="paused" ? '<span class="pill grey">paused</span>' : '<span class="pill">ready</span>';
    panel.innerHTML = `
      <div class="row-between mb"><h3>Agent status</h3>${statePill}</div>
      <p class="hint mb">${a.enabled ? "Local background agent is ON — it keeps working after you close this page." : ((d.cloud_schedule_state === "active") ? "Local agent is paused because the GitHub cloud schedule is ACTIVE — cloud runs are the only executor, so local and cloud never run together." : "Local agent is paused. Use Start agent (top bar) to resume local work (this pauses the cloud schedule).")}
      ${a.last_result ? "<br><b style='color:var(--text)'>Last scan:</b> "+esc(a.last_result) : ""}
      ${(a.pipeline && a.pipeline.fetched) ? "<br><b style='color:var(--text)'>Pipeline bucket:</b> "+a.pipeline.fetched+" fetched · "+a.pipeline.applications_created+" converted · "+a.pipeline.auto_approved+" auto-approved · "+a.pipeline.sent+" sent · "+a.pipeline.duplicates_skipped+" duplicates skipped" : ""}
      <br><b style='color:var(--text)'>Run limit:</b> ${(+a.run_limit_minutes>0) ? (a.run_remaining_sec!=null ? Math.ceil(a.run_remaining_sec/60)+" min left of "+a.run_limit_minutes+" min" : a.run_limit_minutes+" min") : "none (runs until paused)"}</p>
      <h4 style="margin-bottom:4px">Running now</h4>
      ${a.running_tasks && a.running_tasks.length ? a.running_tasks.map(t=>`<div class="checkitem"><span class="ok">●</span><span>${esc(t)}</span></div>`).join("") : `<p class="hint mb">No tasks running right now.${a.enabled?" Next scan is scheduled automatically.":""}</p>`}
      <h4 class="mt mb">Specialist agents</h4>
      ${(a.workers||[]).map(w=>`<div class="worker"><div><b>${esc(w.name)}</b><div class="muted" style="font-size:11.5px">${esc(w.task)}</div><div class="muted" style="font-size:11.5px">${esc(w.engine)}</div></div>${wPill(w.status)}</div>`).join("")}
      <p class="hint mt">Live SQLite: ${d.jobs_total??"—"} jobs · ${d.apps_total??"—"} applications · ${d.documents??"—"} documents · ${d.responses??"—"} responses · ${d.handoffs_pending??"—"} handoffs pending.
      Places: mledoze/countries open places dataset (cached locally).</p>
      <div class="mt" style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn ghost sm" onclick="scanNow()">Scan jobs now</button>
        <button class="btn danger sm" onclick="quitApp()">Quit app</button>
        <button class="btn ghost sm" onclick="document.querySelector('#agentPanel').style.display='none'">Close</button>
      </div>`;
  }catch(e){ panel.innerHTML = `<p class="hint">Could not load agent status: ${esc(e.message)}</p>`; }
}
function toggleAgentPanel(force){
  const panel = $("#agentPanel"); if(!panel) return;
  const show = force!==undefined ? force : panel.style.display === "none";
  panel.style.display = show ? "" : "none";
  if(show) fetchAgentPanel();
}
let ALL_COUNTRIES = [];
let userHasAvatar = false;
function attachCountryPicker(input, drop){
  if(!input || !drop || input.dataset.picker) return;
  input.dataset.picker = "1";
  const render = ()=>{
    const q = input.value.trim().toLowerCase();
    const scored = ALL_COUNTRIES.map(c=>{
      const hay = (c.name+" "+(c.code2||"")+" "+(c.code3||"")+" "+(c.capital||"")+" "+(c.region||"")).toLowerCase();
      if(q && !hay.includes(q)) return null;
      const n = c.name.toLowerCase();
      return {c, rank: !q ? 0 : (n.startsWith(q) ? 0 : (n.includes(q) ? 1 : 2))};
    }).filter(Boolean).sort((a,b)=>a.rank-b.rank);
    const list = scored.slice(0, 12).map(x=>x.c);
    drop.innerHTML = list.length
      ? list.map(c=>`<div class="countryopt" data-name="${esc(c.name)}"><b>${esc(c.name)}</b> <span class="muted">${esc(c.code2||"")} · ${esc(c.capital||"")} · ${esc(c.region||"")}</span></div>`).join("")
      : `<div class="countryopt muted">No countries match — type the country name</div>`;
    drop.style.display = "";
    drop.querySelectorAll(".countryopt[data-name]").forEach(el=>{
      el.onmousedown = e=>{ e.preventDefault(); input.value = el.dataset.name; drop.style.display = "none"; input.focus(); };
    });
  };
  input.addEventListener("focus", render);
  input.addEventListener("input", render);
  input.addEventListener("blur", ()=>setTimeout(()=>{ drop.style.display = "none"; }, 180));
}
async function loadCountries(){
  try{
    const r = await api("/api/places/countries");
    ALL_COUNTRIES = r.countries || [];
  }catch(e){ ALL_COUNTRIES = []; }
  attachCountryPicker($("#wCountry"), $("#wCountryDrop"));
  attachCountryPicker($("#homeCountryInput"), $("#homeCountryDrop"));
}
function profileCompleteness(p){
  if(!p) return 0;
  const keys = ["full_name","email","phone","location","summary","skills","education","experience","target_titles","home_country"];
  return Math.round(100 * keys.filter(k=>String(p[k]||"").trim()).length / keys.length);
}
async function loadOverview(){
  const d = await refreshDashMeta(); if(!d) return;
  const p = d.profile, pct = profileCompleteness(p);
  const ready = pct>=60;
  $("#setupCard").innerHTML = ready && d.documents>0 ?
    `<div class="row-between"><div><h3 style="color:var(--accent)">You’re set up</h3><p class="hint">Profile ${pct}% complete · ${d.documents} document(s) in your vault · ${d.email_configured ? "Email sending configured ✓" : '<b style="color:var(--amber)">Email setup still required before sending</b>'} · ${d.ai_configured ? "AI agents connected ✓" : "Local agents active"}</p></div>${d.agent_enabled?"":'<span class="hint">Background agent is paused — use <b>Start agent</b> in the top bar.</span>'}</div>` :
    `<div class="row-between"><div><h3>Finish setup in about 2 minutes</h3><div class="progress mt mb" style="width:280px"><i style="width:${pct}%"></i></div><div class="mt">
      <div class="checkitem"><span class="${p.full_name&&p.email?"ok":""}">${p.full_name&&p.email?"✓":"○"}</span><span><b>1.</b> Add your name &amp; email <button class="btn ghost sm" data-go="profile">My Profile</button></span></div>
      <div class="checkitem"><span class="${d.documents>0?"ok":""}">${d.documents>0?"✓":"○"}</span><span><b>2.</b> Upload your CV <button class="btn ghost sm" data-go="vault">Career Vault</button></span></div>
      <div class="checkitem"><span class="${ready?"ok":""}">${ready?"✓":"○"}</span><span><b>3.</b> Add skills &amp; target titles so matching is accurate <button class="btn ghost sm" data-go="profile">Continue</button></span></div>
      <div class="checkitem"><span class="${d.email_configured?"ok":""}">${d.email_configured?"✓":"○"}</span><span><b>4.</b> Set up email — <b>required before sending</b> applications <button class="btn ghost sm" data-go="settings">Email setup</button></span></div>
      <div class="checkitem"><span class="${d.jobs_total>0?"ok":""}">${d.jobs_total>0?"✓":"○"}</span><span><b>5.</b> ${d.jobs_total>0?"Jobs are being discovered":"Find your first live jobs"} <button class="btn ghost sm" id="ovScan">Scan now</button></span></div></div></div></div>`;
  const os = $("#ovScan"); if(os) os.onclick = scanNow;

  const stats = [
    ["Jobs available now", d.jobs_live ?? d.jobs_total, (d.matches_live ?? "—")+" matching your CV · "+d.jobs_today+" new today"],
    ["Strong matches", d.strong_matches, d.good_matches+" good matches (live)"],
    ["Applications sent", d.apps_submitted, d.apps_total+" prepared"],
    ["Awaiting you", d.awaiting_approval + d.handoffs_pending, d.handoffs_pending+" handoffs · "+d.followups_due+" follow-ups"],
    ["Employer responses", d.responses, d.interviews+" interviews · "+d.offers+" offers"],
  ];
  renderBlockers();
  $("#statCards").innerHTML = stats.map(s=>`<div class="card stat"><div class="lbl2">${s[0]}</div><div class="num">${s[1]}</div><div class="delta">${esc(s[2])}</div></div>`).join("");

  const tjT = $("#topJobsTitle"), tjN = $("#topJobsNote");
  if(tjT){ tjT.textContent = ready ? "Top matches right now" : "Latest discovered jobs";
    tjN.textContent = ready ? "" : "Scores are a preview until your profile is complete — add skills & target titles for real matching."; }
  $("#topJobs").innerHTML = d.recent_jobs.length ? d.recent_jobs.map(j=>`
    <div class="row-between" style="padding:11px 12px;background:#0a1120;border:1px solid var(--line);border-radius:13px;cursor:pointer" onclick="openJob('${j.id}')">
      <div><b>${esc(j.title)}</b><div class="muted">${esc(j.company)} · ${esc(j.location||"")} · ${esc(j.source||"")}</div></div>
      <div class="score">${scoreRing(j.score)}</div></div>`).join("")
    : `<div class="empty"><b>No jobs yet</b>Run a scan to pull live openings.</div>`;

  const att = [];
  if(d.awaiting_approval) att.push([d.awaiting_approval+" application(s) awaiting approval","applications"]);
  if(d.handoffs_pending) att.push([d.handoffs_pending+" manual handoff(s) need you","handoffs"]);
  if(d.followups_due) att.push([d.followups_due+" follow-up(s) due (7+ days, no reply)","applications"]);
  if(d.interviews) att.push([d.interviews+" interview(s) in progress","applications"]);
  $("#attention").innerHTML = att.length ? att.map(a=>`<div class="checkitem"><span>•</span><span style="flex:1">${esc(a[0])}</span><button class="btn ghost sm" data-go="${a[1]}">Review</button></div>`).join("") : `<p class="hint">Nothing needs attention. ${d.agent_enabled?"The agent is watching for new matches.":"Start the agent and it will watch in the background."}</p>`;

  $("#activityList").innerHTML = d.activity.length ? d.activity.map(a=>`
    <div class="act"><div class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4"/></svg></div>
    <div><b style="font-size:13.5px">${esc(a.title)}</b><div class="muted">${esc(a.detail||"")}</div><small>${fmtAt(a.created_at)}</small></div></div>`).join("")
    : `<p class="hint">Activity will appear here.</p>`;
}

/* ---------------- Agent ---------------- */
/* The ONLY local start/pause control is the top-bar button. It always reads
   fresh state from /api/agent first (never a cached dashboard snapshot, which
   the cloud supervisor or another tab may have changed), ignores re-clicks
   while a toggle is in flight, and refreshes every surface afterwards. */
let _agentToggleBusy = false;
async function toggleAgent(){
  if(_agentToggleBusy) return;
  _agentToggleBusy = true;
  const at = $("#agentToggleTop"); if(at) at.disabled = true;
  try{
    const st = await api("/api/agent");
    const on = !st.enabled;
    if(on && state.dash && state.dash.cloud_schedule_state === "active" &&
       !confirm("Start the local agent on this PC?\n\nThis PAUSES the GitHub cloud schedule — local and cloud never run together. Resume the cloud schedule in Cloud Hub to hand execution back to GitHub.")){
      return;
    }
    await api(on?"/api/agent/start":"/api/agent/pause",{method:"POST",body:"{}"});
    toast(on?"Background agent started — it keeps working after you close this page":"Agent paused — background work stopped");
    await refreshDashMeta();
    if(state.view==="overview") loadOverview();
    if(state.view==="cloud") loadCloudHub();
  }catch(e){ toast(e.message,true); refreshDashMeta().catch(()=>{}); }
  finally{ _agentToggleBusy = false; if(at) at.disabled = false; }
}
async function scanNow(){
  setScanUI(true);
  try{ await api("/api/agent/scan-now",{method:"POST",body:"{}"}); toast("Scanning live job sources and matching against your CV…"); pollScan(); }
  catch(e){ setScanUI(false); toast(e.message,true); }
}
async function agentRediscover(){
  if(!confirm("Wipe everything found so far and start a fresh scan?\n\nPreviously discovered jobs and their scores are deleted. Jobs you have already applied to — and all your applications, handoffs, documents and profile — are kept. Then all sources are scanned again.")) return;
  setScanUI(true);
  try{ const r = await api("/api/agent/rediscover",{method:"POST",body:"{}"});
    toast(`Fresh start — removed ${r.removed_jobs} old job(s), kept ${r.kept_jobs} applied. Scanning now…`);
    pollScan();
  }catch(e){ setScanUI(false); toast(e.message,true); }
}
let scanPolling = false;
function scanButtonIdleLabel(){
  return (state.dash && state.dash.agent_enabled) ? "⟳ Scan now (auto-scan on)" : "⟳ Scan for jobs matching my CV";
}
function nextScanRel(iso){
  if(!iso) return "";
  const ms = new Date(iso) - Date.now();
  if(!(ms > 0)) return "due now";
  const m = Math.ceil(ms / 60000);
  return m <= 1 ? "in ~1 min" : `in ~${m} min`;
}
function setScanUI(scanning){
  const btn = $("#scanJobsBtn");
  if(btn){ btn.disabled = scanning;
    btn.innerHTML = scanning ? '<span class="spin"></span> Scanning…' : scanButtonIdleLabel(); }
  const bar = $("#scanBar"); if(bar) bar.classList.toggle("active", scanning);
  if(scanning){ const t = $("#scanStatusText"); if(t) t.textContent = "Scanning live sources and matching every job against your CV — new matches appear here as soon as the scan finishes."; }
}
function updateScanBanner(a){
  const p = a.pipeline || {}, ct = $("#scanCounters"), st = $("#scanStatusText");
  if(ct) ct.textContent = a.scanning
    ? `Fetched ${p.fetched||0} · Scored ${p.scored||0} · New jobs ${p.new_jobs||0} · Applications prepared ${p.applications_created||0} · Queued ${p.in_bucket||0}${(p.errors&&p.errors.length)?" · ⚠ "+p.errors.length+" source error(s)":""}`
    : a.enabled ? `Auto-scan ON · next scan ${nextScanRel(a.next_scan_at)} · ${a.last_result ? "Last scan: "+a.last_result : "no scan yet"}`
    : (a.last_result ? "Last scan: "+a.last_result+" · agent paused — auto-scan is off until you start it" : "Agent paused — press Scan now for a one-off pass, or Start agent (top bar) for automatic scans.");
  if(st && !a.scanning) st.textContent = a.enabled
    ? "Agent is ON — it auto-scans every few minutes and matches jobs to your CV. The button below forces a fresh pass any time."
    : "Agent is paused — automatic scanning is OFF. Start it from the top bar, or press Scan now for a one-off pass.";
}
async function pollScan(){
  if(scanPolling) return; scanPolling = true; setScanUI(true);
  let tries = 0;
  const tick = async ()=>{
    tries++;
    let a = null; try{ a = await api("/api/agent"); }catch(e){}
    const d = await refreshDashMeta();
    if(a) updateScanBanner(a);
    const scanning = a ? a.scanning : (d && d.scanning);
    if(!scanning || tries > 240){ clearInterval(iv); scanPolling = false; setScanUI(false);
      if(a) updateScanBanner(a);
      if(state.view==="overview") loadOverview(); if(state.view==="jobs") loadJobs();
      const done = (a && a.last_result) || (d && d.last_result);
      if(done) toast("Scan finished: "+done);
    }
  };
  const iv = setInterval(tick, 2000);
  tick(); /* first update immediately so the progress banner lights up at once */
}

/* ---------------- Vault ---------------- */
const CATS = ["CV / Resume","Certificate","Transcript","Professional licence","Testimonial","Recommendation letter","Employment letter","Portfolio","Cover letter","Other"];
async function loadVault(){
  if(!state.profiles || !state.profiles.length) await loadProfiles().catch(()=>{});
  state.docs = await api("/api/documents");
  const f = $("#vaultFilter");
  if(f.options.length<=1) CATS.forEach(c=>f.insertAdjacentHTML("beforeend",`<option>${esc(c)}</option>`));
  const cur = f.value;
  const list = cur ? state.docs.filter(d=>d.category===cur) : state.docs;
  $("#vaultCount").textContent = `${list.length} of ${state.docs.length} documents · all stored locally`;
  $("#vaultEmpty").style.display = state.docs.length? "none":"";
  $("#docGrid").innerHTML = list.map(d=>`
    <div class="card doccard">
      <div class="row-between"><span class="pill violet">${esc(d.category||"Other")}</span><span class="muted">${d.size<1024?((d.size||0)+" B"):(Math.round((d.size||0)/1024)+" KB")}</span></div>
      <h4>${esc(d.filename)}</h4>
      <div class="muted">${esc(d.extraction_status||"")} · ${fmtDate(d.created_at)}</div>
      ${d.excerpt?`<p class="hint mt" style="display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden">${esc(d.excerpt)}</p>`:""}
      <div class="mt" style="display:flex;gap:7px;flex-wrap:wrap;align-items:center">
        <select class="inp" style="width:auto;padding:6px 9px;font-size:12px" onchange="setDocCat('${d.id}',this.value)">${CATS.map(c=>`<option ${c===d.category?"selected":""}>${esc(c)}</option>`).join("")}</select>
        <label style="font-size:12px;display:flex;gap:5px;align-items:center"><input type="checkbox" ${d.verified?"checked":""} onchange="setDocVerified('${d.id}',this.checked)"> verified</label>
        <button class="btn ghost sm" onclick="reparseDoc('${d.id}')" title="Re-analyze with AI (if connected) or the built-in parser">Re-parse</button>
        <button class="btn danger sm" onclick="delDoc('${d.id}','${esc(d.filename).replace(/'/g,"")}')">Delete</button>
      </div></div>`).join("");
  refreshDashMeta();
}
async function setDocCat(id, cat){ await api("/api/documents/"+id,{method:"PUT",body:JSON.stringify({category:cat})}); toast("Category updated"); }
async function setDocVerified(id, v){ await api("/api/documents/"+id,{method:"PUT",body:JSON.stringify({verified:v?1:0})}); }
async function delDoc(id, name){ if(!confirm("Delete "+name+"? The original file will be removed from Career Vault.")) return;
  await api("/api/documents/"+id,{method:"DELETE"}); toast("Document deleted"); loadVault(); }
let pendingUploads = []; /* files chosen in the Vault, awaiting a category choice before upload */
function suggestDocCat(name){
  const n = (name||"").toLowerCase();
  if(n.includes("transcript")) return "Transcript";
  if(n.includes("certificate") || n.includes("certification")) return "Certificate";
  if(n.includes("licen")) return "Professional licence";
  if(n.includes("testimonial")) return "Testimonial";
  if(n.includes("recommendation") || n.includes("reference letter")) return "Recommendation letter";
  if(n.includes("employment letter") || n.includes("appointment letter") || n.includes("offer letter")) return "Employment letter";
  if(n.includes("portfolio")) return "Portfolio";
  if(n.includes("cover letter")) return "Cover letter";
  if(n.includes("cv") || n.includes("resume") || n.includes("curriculum")) return "CV / Resume";
  return "Other";
}
/* Persistent upload/parsing progress: a live status box with elapsed time
   while the (single-request) server work runs, then a stayed result —
   toasts alone disappear too fast to tell an upload succeeded. */
function busyStatus(el, title, detail){
  if(!el) return ()=>{};
  el.style.display = "";
  el.innerHTML = `<div class="upload-status"><div style="display:flex;gap:8px;align-items:center"><span class="spin"></span><b>${esc(title)}</b></div><div class="scanbar active"><i></i></div><div class="hint" data-elapsed>${esc(detail||"")}</div></div>`;
  const t0 = Date.now();
  const iv = setInterval(()=>{ const s = Math.round((Date.now()-t0)/1000);
    const e = el.querySelector("[data-elapsed]");
    if(e) e.textContent = `${detail||""} · ${s}s elapsed — still working, keep this tab open…`; }, 500);
  return ()=>clearInterval(iv);
}
function doneStatus(el, html, ok=true){
  if(!el) return;
  el.style.display = "";
  el.innerHTML = `<div class="upload-status ${ok?"ok":"err"}">${html}</div>`;
}
function queuePendingFiles(files){
  let queued = 0;
  for(const file of files){
    if(file.size > 16*1024*1024){ toast(file.name+": over 16 MB, skipped", true); continue; }
    pendingUploads.push({file, cat: suggestDocCat(file.name)}); queued++;
  }
  renderPendingUploads();
  if(queued) toast(`${queued} file(s) ready below — check each category, then click “Add to Vault”. Nothing is saved until you click it.`);
}
function renderPendingUploads(){
  const card = $("#pendingUploadCard"), list = $("#pendingList");
  if(!card || !list) return;
  card.style.display = pendingUploads.length ? "" : "none";
  list.innerHTML = pendingUploads.map((p,i)=>{
    const stateLine = p.status === "working"
      ? `<span class="pill violet"><span class="spin"></span> Uploading &amp; parsing…</span>`
      : p.status === "done"
      ? `<span class="pill green">✓ Added to Career Vault</span> <span class="muted">${esc((p.result||{}).extraction_status||"")} · ${(p.result||{}).ai_used ? "AI-parsed" : "built-in parser"}${p.result && p.result.suggested_profile ? " · " + Object.keys(p.result.suggested_profile).length + " profile field(s) suggested" : ""}</span>`
      : p.status === "error"
      ? `<span class="pill red">✗ Failed</span> <span class="muted">${esc(p.error||"")}</span>`
      : "";
    return `
    <div class="pending-row ${esc(p.status||"")}" style="gap:8px">
      <div class="row-between">
      <span style="font-size:13px"><b>${esc(p.file.name)}</b> <span class="muted">${p.file.size<1024?((p.file.size||0)+" B"):(Math.round((p.file.size||0)/1024)+" KB")}</span> ${stateLine}</span>
      <span style="display:flex;gap:7px;align-items:center">
        <select class="inp" style="width:auto;padding:6px 9px;font-size:12px" ${p.status==="working"?"disabled":""} onchange="pendingUploads[${i}].cat=this.value" aria-label="Category for ${esc(p.file.name)}">${CATS.map(c=>`<option ${c===p.cat?"selected":""}>${esc(c)}</option>`).join("")}</select>
        ${p.status==="working"?"":`<button class="btn ghost sm" type="button" onclick="removePending(${i})">${p.status==="done"?"Clear":"Remove"}</button>`}
      </span>
      </div>
    </div>`; }).join("");
}
function removePending(i){ pendingUploads.splice(i,1); renderPendingUploads(); }
async function addPendingToVault(){
  const queue = pendingUploads.filter(p=>p.status !== "done");
  if(!queue.length){ toast("Nothing new to add — Clear the finished list or drop more files.", true); return; }
  const btn = $("#pendingAddBtn"); const old = btn ? btn.innerHTML : "";
  const statusEl = $("#pendingStatus");
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Adding…'; }
  let added = 0, failed = 0;
  for(let idx=0; idx<queue.length; idx++){
    const p = queue[idx];
    p.status = "working"; p.error = ""; renderPendingUploads();
    const stop = busyStatus(statusEl, `Uploading ${idx+1} of ${queue.length}: ${p.file.name}`,
      "Sending the file, extracting its text, then the Document Agent (AI when connected) reads it — larger/AI-parsed files can take a minute.");
    try{
      const buf = await p.file.arrayBuffer();
      const bytes = new Uint8Array(buf); let bin=""; const CH=0x8000;
      for(let i=0;i<bytes.length;i+=CH) bin += String.fromCharCode(...bytes.subarray(i,i+CH));
      const r = await api("/api/documents",{method:"POST",body:JSON.stringify({filename:p.file.name, mime:p.file.type, content_b64:btoa(bin), category:p.cat})});
      stop();
      p.status = "done"; p.result = r; added++;
      if(p.cat === "CV / Resume" && r.suggested_profile && Object.keys(r.suggested_profile).length)
        pendingSuggestion = r.suggested_profile;
    }catch(e){
      stop();
      p.status = "error"; p.error = e.message; failed++;
    }
    renderPendingUploads();
  }
  if(btn){ btn.disabled = false; btn.innerHTML = old || "Add to Vault"; }
  doneStatus(statusEl,
    failed ? `Upload finished with problems: <b>${added} added ✓</b> · <b>${failed} failed ✗</b> (see the red rows above — fix and Add again). Added files are in Career Vault below.`
           : `✓ <b>Upload complete — ${added} file(s) added to Career Vault</b> (green rows above; also listed in the grid below).` +
             (pendingSuggestion ? ` A CV was parsed — open <b>My Profile → Auto-complete from CV</b> to review its suggested details.` : ""),
    !failed);
  // Show the new documents: clear any category filter that would hide them.
  const vf = $("#vaultFilter"); if(vf) vf.value = "";
  loadVault();
}

/* ---------------- Profiles (several people, one account login) ---------------- */
async function loadProfiles(){
  const r = await api("/api/profiles"); state.profiles = r.profiles || []; state.activeProfileId = r.active_id;
  const sel = $("#profileSelect");
  if(sel) sel.innerHTML = state.profiles.map(p=>`<option value="${esc(p.id)}" ${p.active?"selected":""}>${esc(p.label||p.full_name||p.id)}${p.active?" (signed in)":""}</option>`).join("");
  const list = $("#profileList");
  if(list) list.innerHTML = state.profiles.length ? state.profiles.map(p=>`
    <div class="row-between" style="gap:8px;border:1px solid var(--line);border-radius:10px;padding:9px 12px">
      <span><b>${esc(p.label||p.full_name||"Profile")}</b> ${p.active?'<span class="pill green">Signed in</span>':'<span class="pill grey">Signed out</span>'}${p.id!=="main"&&!p.has_password?' <span class="pill amber">Uses account password</span>':""}
      <span class="muted">${p.documents||0} document(s)${p.full_name?(" · "+esc(p.full_name)):""}${p.target_titles?(" · targets: "+esc(String(p.target_titles).slice(0,80))):""}</span></span>
      <span style="display:flex;gap:6px;flex:none">${p.active?"":`<button class="btn sm" type="button" onclick="switchProfile('${esc(p.id)}')">Sign out &amp; sign in as this account</button>`}${p.id!=="main"?`<button class="btn ghost sm" type="button" onclick="changeProfilePassword('${esc(p.id)}','${esc(p.label||"profile").replace(/'/g,"")}')">Its sign-in password</button>`:""}${p.id!=="main"&&!p.active?`<button class="btn danger sm" type="button" onclick="deleteProfile('${esc(p.id)}','${esc(p.label||"profile").replace(/'/g,"")}')">Delete</button>`:""}</span>
    </div>`).join("") : `<p class="hint">No profiles found.</p>`;
  const vh = $("#vaultProfileHint");
  if(vh){ const a = state.profiles.find(p=>p.active); vh.textContent = a ? `Documents shown belong to the signed-in profile: ${a.label||a.full_name||""} (uploads go to this profile)` : ""; }
  return r;
}
async function switchProfile(id){
  if(!id || id === state.activeProfileId) return;
  const target = (state.profiles||[]).find(p=>p.id===id);
  const current = (state.profiles||[]).find(p=>p.active);
  const name = (target&&(target.label||target.full_name))||id;
  if(!confirm(`Sign in as the "${name}" account instead?\n\nThis pauses the current profile (${(current&&(current.label||current.full_name))||"current"}), stops its local background work and signs you out. You'll then enter "${name}"'s own password to sign in. Only ONE profile runs at a time.`)){
    if($("#profileSelect")) $("#profileSelect").value = state.activeProfileId || "main";
    return;
  }
  try{
    const _acct = await api("/api/account").catch(()=>null);
    if(_acct && (!_acct.has_password || !_acct.require_lock)){ toast("Enable the app password lock in Settings first — switching accounts requires the other profile's password.", true);
      if($("#profileSelect")) $("#profileSelect").value = state.activeProfileId || "main"; return; }
    const a = await api("/api/agent").catch(()=>({scanning:false}));
    if(a.scanning){ toast("A local scan/rescore is still running — wait for it to finish before switching accounts.", true);
      if($("#profileSelect")) $("#profileSelect").value = state.activeProfileId || "main"; return; }
    /* Pause + release the local lease + sign out on the server BEFORE the
       lock screen appears; /api/unlock then switches to the chosen profile
       only after its own password is verified. */
    await api("/api/logout",{method:"POST",body:"{}"});
    location.hash = "signin=" + encodeURIComponent(id);
    location.reload();
  }catch(e){ toast(e.message, true); if($("#profileSelect")) $("#profileSelect").value = state.activeProfileId || "main"; }
}
async function createProfile(){
  const label = ($("#newProfileLabel")||{}).value || "";
  const body = {label, full_name: (($("#newProfileName")||{}).value || "").trim(), email: (($("#newProfileEmail")||{}).value || "").trim()};
  if(!Object.values(body).some(v=>String(v||"").trim())){ toast("Give the new profile at least a label or a name.", true); return; }
  const pw = (($("#newProfilePass")||{}).value || ""), pw2 = (($("#newProfilePass2")||{}).value || "");
  if(pw || pw2){
    if(pw.trim().length < 8){ toast("The new profile's password must be at least 8 characters.", true); return; }
    if(pw !== pw2){ toast("The new profile's passwords do not match.", true); return; }
    body.password = pw;
  }
  try{
    const r = await api("/api/profiles",{method:"POST",body:JSON.stringify(body)});
    ["newProfileLabel","newProfileName","newProfileEmail","newProfilePass","newProfilePass2"].forEach(i=>{ const el=$("#"+i); if(el) el.value=""; });
    const createdId = r.created && r.created.id;
    if(createdId){
      /* Standalone account: switch to it so its setup wizard opens (own
         password if blank above, CV parsing, essentials, its own email). */
      try{
        await api("/api/profiles/"+createdId+"/switch",{method:"POST",body:JSON.stringify({rescore:true, password: pw || ""})});
        toast("Profile account added — opening its setup wizard…");
        setTimeout(()=>location.reload(), 400);
        return;
      }catch(swErr){ toast("Profile added, but switching to it failed: " + swErr.message + " — use Switch below, its wizard will open.", true); }
    }
    loadProfiles();
  }catch(e){ toast(e.message, true); }
}
async function changeProfilePassword(id, label){
  const target = (state.profiles||[]).find(p=>p.id===id);
  let cur = "";
  if(id === state.activeProfileId && target && target.has_password){
    cur = prompt(`Current password for "${label}":`);
    if(cur === null) return;
  }
  const pw = prompt(`New sign-in password for "${label}" (at least 8 characters):`);
  if(pw === null) return;
  if(pw.trim().length < 8){ toast("Password must be at least 8 characters.", true); return; }
  const pw2 = prompt("Confirm the new password:");
  if(pw2 === null) return;
  if(pw !== pw2){ toast("Passwords do not match.", true); return; }
  try{
    await api("/api/profiles/"+id,{method:"POST",body:JSON.stringify({password:pw, current_password:cur})});
    toast(`"${label}" now signs in with its own password.`);
    loadProfiles();
  }catch(e){ toast(e.message, true); }
}
async function deleteProfile(id, label){
  if(!confirm(`Delete the standalone account "${label}" ENTIRELY? Its own password, profile fields, email setup, ALL its Career Vault documents/CV (files on disk) and its jobs/applications/inbox history are permanently deleted — nothing is merged into or kept under the main profile. This cannot be undone.`)) return;
  const wasActive = id === state.activeProfileId;
  try{ await api("/api/profiles/"+id,{method:"DELETE"}); toast("Account deleted entirely with all its data."); if(wasActive){ location.reload(); } else { loadProfiles(); } }
  catch(e){ toast(e.message, true); }
}

/* ---------------- Profile ---------------- */
async function loadProfile(){
  loadProfiles().catch(()=>{});
  const p = await api("/api/profile"); state.profile = p;
  const form = $("#profileForm");
  for(const f of form.elements){
    if(!f.name) continue;
    if(f.name==="summary_main") f.value = p.summary||"";
    else if(f.name in p) f.value = p[f.name] ?? "";
  }
  if(pendingSuggestion){
    renderSuggestionReview(pendingSuggestion, false, p);
    pendingSuggestion = null;
  }
  const pct = profileCompleteness(p);
  $("#profilePct").textContent = pct+"% complete"; $("#profileBar").style.width = pct+"%";
  $("#profileSavedAt").textContent = p.updated_at ? ("Saved "+fmtAt(p.updated_at)) : "";
}

/* ---------------- Auto-complete from CV ---------------- */
const SUGGEST_FIELDS = [["full_name","Full name"],["email","Email"],["phone","Phone"],["portfolio_url","Portfolio URL"],["location","Location"],
  ["languages","Languages"],["skills","Skills"],["education","Education"],["experience","Experience"]];
function renderSuggestionReview(sug, aiUsed, current){
  const box = $("#suggestionReview"); if(!box) return;
  sug = sug || {};
  const keys = SUGGEST_FIELDS.map(f=>f[0]).filter(k=>String(sug[k]||"").trim());
  box.style.display = "";
  if(!keys.length){
    box.innerHTML = `<div class="checkitem"><span style="color:var(--amber)">!</span><span><b>No details could be extracted from that file.</b>
      <span class="muted">It may be a scanned PDF/image (OCR isn't built in) — fill the profile manually below, or upload a text-based PDF/DOCX/TXT CV.</span></span></div>`;
    return;
  }
  const rows = SUGGEST_FIELDS.filter(([k])=>keys.includes(k)).map(([k,label])=>{
    const cur = String((current && current[k]) || "").trim();
    const val = String(sug[k]||"");
    const differs = cur && cur !== val.trim();
    const input = val.length>45 || k==="education" || k==="experience" || k==="skills"
      ? `<textarea class="inp sug-val" data-field="${k}" rows="2">${esc(val)}</textarea>`
      : `<input class="inp sug-val" data-field="${k}" value="${esc(val)}">`;
    return `<div class="suggest-row">
      <input type="checkbox" class="sug-check" data-field="${k}" checked style="margin-top:9px;width:16px;height:16px">
      <div class="sug-lbl"><b style="font-size:13px">${label}</b>${cur?`<div class="muted" style="font-size:11.5px">${differs?"Will replace: ":"Currently: "}${esc(cur.slice(0,90))}</div>`:'<div class="muted" style="font-size:11.5px">Not filled yet</div>'}</div>
      <div>${input}</div></div>`;
  }).join("");
  box.innerHTML = `
    <div class="row-between mb"><h3>Review extracted details</h3>
    ${aiUsed?'<span class="pill violet">Filled by AI Document Agent</span>':'<span class="pill">Built-in parser · connect AI to enhance</span>'}</div>
    <p class="hint mb">Edit anything that looks misparsed, untick fields you don't want, then apply. Omitted details stay blank for you to fill in the form below.</p>
    ${rows}
    <div class="mt" style="display:flex;gap:8px;flex-wrap:wrap">
      <button class="btn" type="button" onclick="applySuggestions()">Apply selected &amp; save</button>
      <button class="btn ghost" type="button" onclick="document.querySelector('#suggestionReview').style.display='none'">Cancel</button>
    </div>`;
  box.scrollIntoView({behavior:"smooth", block:"nearest"});
}
async function applySuggestions(){
  const patch = {};
  $$(".sug-check:checked").forEach(c=>{
    const inp = document.querySelector(`.sug-val[data-field="${c.dataset.field}"]`);
    const v = inp ? inp.value.trim() : "";
    if(v) patch[c.dataset.field] = v;
  });
  if(!Object.keys(patch).length){ toast("Nothing selected to apply — tick at least one field.", true); return; }
  try{
    await api("/api/profile",{method:"POST",body:JSON.stringify(patch)});
    await api("/api/agent/rescore",{method:"POST",body:"{}"}).catch(()=>{});
    toast(`Applied ${Object.keys(patch).length} field(s) from your CV and saved them. Fill any gaps below, then Save.`);
    const box = $("#suggestionReview"); if(box) box.style.display = "none";
    loadProfile();
  }catch(e){ toast(e.message,true); }
}
async function uploadProfileCV(file){
  if(!file) return;
  const statusEl = $("#profileCvStatus");
  if(file.size > 16*1024*1024){ doneStatus(statusEl, `✗ <b>${esc(file.name)}</b> is over 16 MB — nothing was uploaded.`, false); return; }
  const btn = $("#profileCvBtn"); const old = btn ? btn.innerHTML : "";
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Reading CV…'; }
  const stop = busyStatus(statusEl, `Uploading CV: ${file.name}`,
    "Reading the file → extracting its text → the Document Agent (AI model when connected, else built-in parser) reads it for profile fields. Nothing is saved into your profile until you review below.");
  try{
    const bytes = new Uint8Array(await file.arrayBuffer());
    let bin = ""; const CH = 0x8000;
    for(let i=0;i<bytes.length;i+=CH) bin += String.fromCharCode(...bytes.subarray(i,i+CH));
    const r = await api("/api/documents",{method:"POST",body:JSON.stringify({filename:file.name, mime:file.type, content_b64:btoa(bin)})});
    stop();
    const sug = r.suggested_profile || {}; const nFields = Object.keys(sug).length;
    renderSuggestionReview(sug, r.ai_used, state.profile);
    doneStatus(statusEl,
      `✓ <b>CV uploaded &amp; saved to Career Vault</b> — ${esc(file.name)} · ${esc(r.category||"CV / Resume")} · ${esc(r.extraction_status||"text extracted")} · ${r.ai_used ? "parsed by AI Document Agent" : "parsed by built-in parser"} · ${nFields} suggested field(s) to review below. ` +
      (nFields ? `Tick what to keep, then “Apply selected &amp; save”.` : `No text details could be read from it (scanned/image PDF?) — it is still saved in the Vault; fill the profile form manually or re-parse after installing OCR.`),
      nFields > 0);
    if(nFields) toast("CV read — review the extracted details below before applying.");
  }catch(e){
    stop();
    doneStatus(statusEl, `✗ <b>Upload failed:</b> ${esc(e.message)} — nothing was saved. Check the file (text-based PDF/DOCX/TXT, under 16 MB) and try again.`, false);
  }
  if(btn){ btn.disabled = false; btn.innerHTML = old; }
}

/* ---------------- Jobs ---------------- */
function _homeCountryOf(p){
  p = p || {};
  const hc = String(p.home_country || "").trim();
  if(hc) return hc;
  const loc = String(p.location || "").trim();
  if(loc.includes(",")) return loc.split(",").pop().trim();
  return "";
}
let CITY_CACHE = {};
function huntSummary(p){
  p = p || {};
  const sc = String(p.apply_scope || "all").toLowerCase();
  const city = String(p.restrict_city || "").trim();
  const country = String(p.restrict_country || _homeCountryOf(p) || "").trim();
  if(sc === "local")
    return `Local mode - searches local boards${country ? " in " + country : ""}${city ? " / " + city : ""}; applications target ${city || country || "your home country"} only.`;
  if(sc === "international")
    return `International mode - searches global sources only (local boards skipped)${city ? "; results filtered to " + city : ""}; jobs in your home country are excluded.`;
  if(sc === "restricted")
    return `Restricted places: ${p.locations_pref || city || country || "not set - set preferred locations in My Profile"}`;
  return "All countries - no scope filter.";
}
function updateHuntHint(){
  const qh = $("#quickScopeHint");
  if(qh) qh.textContent = huntSummary(state.profile || {});
}
async function loadHuntControls(){
  let p = state.profile;
  try{ p = await api("/api/profile"); state.profile = p; }catch(e){ p = state.profile || {}; }
  const scope = String(p.apply_scope || "all").toLowerCase();
  const qs = $("#quickScope"); if(qs) qs.value = scope;
  const localBtn = $("#quickModeLocal"), intlBtn = $("#quickModeIntl");
  if(localBtn) localBtn.className = "btn sm modeBtn" + (scope === "local" ? "" : " ghost");
  if(intlBtn) intlBtn.className = "btn sm modeBtn" + (scope === "international" ? "" : " ghost");
  const modeForCities = scope === "international" ? "international" : "local";
  const country = _homeCountryOf(p);
  const ck = modeForCities + "|" + (modeForCities === "international" ? country.toLowerCase() : country.toLowerCase());
  let cities = CITY_CACHE[ck];
  if(!cities){
    try{
      const r = await api(`/api/places/cities?scope=${modeForCities}&country=${encodeURIComponent(country)}`);
      cities = r.cities || [];
    }catch(e){ cities = []; }
    CITY_CACHE[ck] = cities;
  }
  const sel = $("#quickCity");
  if(sel){
    const cur = String(p.restrict_city || "").trim();
    const anyLbl = modeForCities === "international" ? "Any international city"
      : (scope === "restricted" ? "Use Preferred locations (My Profile)"
      : (country ? `Any city in ${country}` : "Any city (set country in Profile)"));
    const opts = [`<option value="">${esc(anyLbl)}</option>`];
    if(cur && !cities.some(c => String(c).toLowerCase() === cur.toLowerCase()))
      opts.push(`<option value="${esc(cur)}">${esc(cur)}</option>`);
    opts.push(...cities.map(c => `<option value="${esc(c)}">${esc(c)}</option>`));
    sel.innerHTML = opts.join("");
    sel.value = cur;
  }
  updateHuntHint();
}
function _cityModeFor(scope){ return String(scope || "").toLowerCase() === "international" ? "international" : "local"; }
async function saveHuntSelection(scopeOverride, cityOverride){
  const p = state.profile || {};
  const sc = String(scopeOverride || ($("#quickScope") || {}).value || "local").toLowerCase();
  const pick = cityOverride !== undefined ? String(cityOverride || "") : String(($("#quickCity") || {}).value || "");
  const home = _homeCountryOf(p);
  const patch = {apply_scope: sc};
  if(sc === "local"){ patch.restrict_city = pick; patch.restrict_country = home; }
  else if(sc === "international"){ patch.restrict_city = pick; patch.restrict_country = ""; }
  else if(sc === "restricted"){ patch.restrict_city = pick; patch.restrict_country = ""; }
  else { patch.restrict_city = ""; patch.restrict_country = ""; }
  try{
    const saved = await api("/api/profile",{method:"POST",body:JSON.stringify(patch)});
    state.profile = saved;
    await api("/api/agent/rescore",{method:"POST",body:"{}"}).catch(()=>{});
    await loadHuntControls();
    toast("Saved - " + huntSummary(state.profile));
    let started = false;
    if(!(state.dash && state.dash.scanning)){
      try{ await api("/api/agent/scan-now",{method:"POST",body:"{}"}); started = true; }catch(e){}
    }
    if(started) pollScan(); else refreshDashMeta();
    loadJobs();
  }catch(e){ toast(e.message,true); }
}
function currentJobsParams(){
  const bandVal = $("#jobBand")?.value || "";
  const relevant = bandVal === "relevant"; /* default view: CV matches only (55+), not the whole fetched dump */
  return new URLSearchParams({
    search: $("#jobSearch")?.value || $("#globalSearch").value || "",
    band: relevant ? "" : bandVal, source: $("#jobSource")?.value || "", scope: $("#jobScope")?.value || "",
    strong: $("#jobStrong")?.checked ? "1":"", min_score: relevant ? "55" : ""
  });
}
async function loadJobs(){
  const bandVal = $("#jobBand")?.value || "";
  const relevant = bandVal === "relevant";
  const params = currentJobsParams();
  const qs = $("#quickScope");
  if(qs && state.profile && state.profile.apply_scope) qs.value = state.profile.apply_scope;
  updateHuntHint();
  selectedJobs.clear();
  state.jobs = await api("/api/jobs?"+params);
  if(state.dash && state.dash.scanning) pollScan(); /* live-scan in progress: light up the banner + auto-refresh on finish */
  const _liveTxt = state.dash && state.dash.jobs_live!=null ? ` · ${state.dash.jobs_live} available on live feeds now (${state.dash.jobs_total} found all-time; stale/discarded hidden)` : "";
  $("#jobCount").textContent = relevant
    ? `${state.jobs.length} job(s) matched to your CV (score 55+)${_liveTxt}`
    : (state.jobs.length>60 ? `Showing 60 of ${state.jobs.length} jobs available now${_liveTxt} — search or filter to narrow down` : `${state.jobs.length} jobs available now${_liveTxt}`);
  $("#jobsEmpty").style.display = state.jobs.length? "none":"";
  $("#jobGrid").innerHTML = state.jobs.slice(0,60).map(j=>`
    <article class="jobcard" onclick="openJob('${j.id}')">
      <div class="row-between"><span style="display:flex;gap:7px;align-items:center">${(!j.app_status && j.status!=="discarded")?`<input type="checkbox" class="jobSel" value="${j.id}" title="Select for bulk discard" onclick="event.stopPropagation()" onchange="toggleJobSel(this)">`:""}<span class="pill">${esc(j.source||"")}</span></span>${bandPill(j.band,j.score)}</div>
      <h4>${esc(j.title)}</h4><div class="co">${esc(j.company||"")} ${j.location?"· "+esc(j.location):""}</div>
      ${j.excerpt?`<p class="hint mt" style="display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden">${esc(j.excerpt.replace(/<[^>]+>/g,""))}</p>`:""}
      <div class="meta"><span class="pill grey">${esc(j.arrangement||"—")}</span>${scopePill(j.scope)}${j.salary?`<span class="pill grey">${esc(j.salary)}</span>`:""}${j.apply_email?`<span class="pill green">Email apply</span>`:`<span class="pill amber">Online form</span>`}${j.app_status?statusPill(j.app_status):""}${j.status==="discarded"?`<span class="pill red">Discarded</span>`:""}</div>
      <div class="foot"><div class="score">${scoreRing(j.score)}</div><div class="muted">${fmtDate(j.published_at||j.discovered_at)}</div></div>
    </article>`).join("");
  updateBulkBars();
}
async function openJob(id){
  try{
    const j = await api("/api/jobs/"+id); const m = j.match||{};
    let missing = [], expl = [];
    try{ expl = JSON.parse(m.explanation||"[]"); missing = JSON.parse(m.missing||"[]"); }catch(e){}
    $("#jmTitle").textContent = j.title; $("#jmCompany").textContent = `${j.company||""} · ${j.location||""} · via ${j.source||""}`;
    $("#jmBody").innerHTML = `
      <div class="row-between mb"><div class="score">${scoreRing(m.score)} ${bandPill(m.band,m.score)} ${scopePill(m.scope)}</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        ${j.url?`<a class="btn ghost sm" href="${esc(j.url)}" target="_blank" rel="noopener">Open original listing ↗</a>`:""}
        ${j.application?`<button class="btn sm" onclick="closeModal('jobModal');openApp('${j.application.id}')">View application</button>`
          : j.status==="discarded" ? `<span class="pill red">Discarded</span><button class="btn sm" onclick="restoreJob('${j.id}')">Restore job</button>`
          :`<button class="btn sm" onclick="prepareJob('${j.id}')">Prepare application</button>`}
      </div></div>
      ${j.apply_email?`<p class="mb"><span class="pill green">Employer-published email:</span> <b>${esc(j.apply_email)}</b></p>`:`<p class="mb"><span class="pill amber">No published email</span> <span class="muted">Preparing this creates a manual handoff with the direct link — never a fake “sent”.</span></p>`}
      ${(state.dash && state.dash.ai_configured) ? `<div class="mt mb"><button class="btn ghost sm" onclick="aiSummary('${j.id}')">✦ Matching Agent (AI): explain this match</button><div id="aiSummaryOut" class="hint mt"></div></div>` : ""}
      ${expl.length?`<h3 class="mb">Why this score</h3>${expl.map(x=>`<div class="checkitem"><span class="ok">✓</span><span>${esc(x)}</span></div>`).join("")}`:""}
      ${missing.length?`<h3 class="mt mb">Missing / uncertain</h3>${missing.map(x=>`<div class="checkitem"><span style="color:var(--amber)">!</span><span>${esc(x)}</span></div>`).join("")}`:""}
      <h3 class="mt mb">About the role</h3><pre class="wrap">${esc((j.description||"").replace(/<[^>]+>/g," ").replace(/\s+/g," ").trim() || "No description provided by the source.")}</pre>
      <p class="hint mt">Published ${fmtDate(j.published_at)} · discovered ${fmtAt(j.discovered_at)} · <a href="${esc(j.url||"#")}" target="_blank" rel="noopener">source</a></p>`;
    openModal("jobModal");
  }catch(e){ toast(e.message,true); }
}
async function aiSummary(jobId){
  const out = $("#aiSummaryOut"); if(out) out.textContent = "Matching Agent (AI) is thinking…";
  try{ const r = await api(`/api/jobs/${jobId}/ai-summary`,{method:"POST",body:"{}"});
    if(out) out.innerHTML = "<b style='color:var(--text)'>AI summary:</b> "+esc(r.summary)+` <span class="muted">(${esc(r.model||"")})</span>`;
  }catch(e){ if(out) out.textContent = e.message; }
}
async function prepareJob(jobId){
  try{ const a = await api(`/api/jobs/${jobId}/prepare`,{method:"POST",body:"{}"});
    toast(a.method==="email" ? "Draft prepared — review it in Applications" : "This needs a manual handoff (direct link saved)");
    closeModal("jobModal"); loadJobs(); refreshDashMeta();
    if(a.id) openApp(a.id);
  }catch(e){ toast(e.message,true); }
}

/* ---------------- Applications ---------------- */
const STATUSES = ["Prepared","Awaiting approval","Submitted","Acknowledged","Manual action required","Follow-up due","Interview","Assessment requested","Rejected","Offer received","Accepted","Declined","Withdrawn","Failed / expired"];
async function loadApps(){
  const st = $("#appStatusFilter").value;
  state.apps = await api("/api/applications"+(st?("?status="+encodeURIComponent(st)):""));
  selectedApps.clear(); updateBulkBars();
  $("#appCount").textContent = state.apps.length+" applications";
  $("#appsEmpty").style.display = state.apps.length? "none":"";
  const tw = $("#appTableWrap"); if(tw) tw.style.display = state.apps.length? "" : "none";
  $("#appRows").innerHTML = state.apps.map(a=>`
    <tr style="cursor:pointer" onclick="openApp('${a.id}')">
      <td>${["Awaiting approval","Prepared","Manual action required"].includes(a.status)?`<input type="checkbox" class="appSel" value="${a.id}" title="Select for bulk discard" onclick="event.stopPropagation()" onchange="toggleAppSel(this)">`:""}</td>
      <td><b>${esc(a.title)}</b><div class="muted">${esc(a.company||"")} · ${esc(a.source||"")}</div></td>
      <td><div class="score">${scoreRing(a.score)}</div></td>
      <td>${a.method==="email"?'<span class="pill green">Email</span>':'<span class="pill amber">Manual form</span>'}</td>
      <td>${statusPill(a.status)}</td><td class="muted">${fmtAt(a.updated_at)}</td>
      <td style="white-space:nowrap">${a.status==="Awaiting approval"?`<button class="btn sm" title="Approving sends the email immediately when email setup is complete" onclick="event.stopPropagation();approveApp('${a.id}')">Approve &amp; send</button> `:""}${(a.status==="Awaiting approval"||a.status==="Prepared"||a.status==="Manual action required")?`<button class="btn ghost sm" title="Discard this pending item permanently — it won't be rediscovered (restore from Jobs → Discarded)" onclick="event.stopPropagation();discardApp('${a.id}')">Discard</button> `:""}<button class="btn ghost sm">Open</button></td></tr>`).join("");
}
async function openApp(id){
  try{
    if(!state.dash) await refreshDashMeta();
    const emailOk = !!(state.dash && state.dash.email_configured);
    const emailMissing = (state.dash && state.dash.email_missing) || [];
    const a = await api("/api/applications/"+id);
    let displayBody = a.body||"";
    const _sig = (((state.settings||{}).email_signature)||"").trim();
    if(a.method==="email" && _sig && !displayBody.includes(_sig.split("\n")[0].trim()))
      displayBody = displayBody.replace(/\s+$/,"") + "\n\n" + _sig + "\n"; /* preview shows the signature that will be appended at send time */
    $("#amTitle").textContent = a.title; $("#amSub").textContent = `${a.company||""} · ${a.method==="email"?("Email → "+a.recipient):"Manual handoff"} · ${fmtAt(a.created_at)}`;
    const atts = JSON.parse(a.attachments||"[]");
    $("#amBody").innerHTML = `
      <div class="row-between mb">${statusPill(a.status)}<span class="muted">Match ${a.score??"—"} · attachments: ${esc(atts.join(", ")||"none")}</span></div>
      ${a.provider_ref?`<p class="mb"><span class="pill green">Submission evidence</span> <span class="muted">${esc(a.provider_ref)} · ${fmtAt(a.submitted_at)}</span></p>`:""}
      ${a.method!=="email" && a.job_url?`<p class="mb"><a class="btn sm" href="${esc(a.job_url)}" target="_blank" rel="noopener">Continue application ↗</a></p>`:""}
      <h3 class="mb">${a.method==="email" ? "Application email" : "Application text (paste into the form)"}</h3><pre class="wrap">${esc(a.subject||"")}

${esc(displayBody)}</pre>
      <details class="mt"><summary style="cursor:pointer;font-weight:700">Cover letter</summary><pre class="wrap mt">${esc(a.cover_letter||"")}</pre></details>
      ${(a.checklist&&a.checklist.length)?`<details class="mt" open><summary style="cursor:pointer;font-weight:700">Pre-send checklist (${a.checklist.filter(c=>c.ok).length}/${a.checklist.length} passed)</summary><div class="mt">${a.checklist.map(c=>`<div class="checkitem"><span class="${c.ok?"ok":""}">${c.ok?"✓":"✗"}</span><span>${esc(c.item)}${!c.ok&&c.detail?` — <span class="muted">${esc(c.detail)}</span>`:""}</span></div>`).join("")}</div></details>`:""}
      <div class="mt" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        ${a.method==="email" && a.status==="Awaiting approval" ? (emailOk
          ? `<button class="btn" onclick="approveAndSend('${a.id}')">Approve &amp; send</button><button class="btn ghost" onclick="approveOnlyApp('${a.id}')">Approve only</button>`
          : `<button class="btn" onclick="approveOnlyApp('${a.id}')">Approve draft</button><span class="pill amber">Email setup required to send</span><button class="btn ghost sm" onclick="closeModal('appModal');go('settings')">Set up email now</button><span class="hint">Missing: ${esc(emailMissing.join(", ")||"SMTP settings")}</span>`) : ""}
        ${a.method==="email" && a.status==="Prepared" ? (emailOk
          ? `<button class="btn" onclick="submitApp('${a.id}')">Send application</button>`
          : `<span class="pill amber">Approved — email setup required to send</span><button class="btn" disabled title="Configure email in Settings first">Send locked</button><button class="btn ghost sm" onclick="closeModal('appModal');go('settings')">Set up email now</button><span class="hint">Missing: ${esc(emailMissing.join(", ")||"SMTP settings")}</span>`) : ""}
        ${(a.status==="Awaiting approval"||a.status==="Prepared"||a.status==="Manual action required")?`<span style="display:flex;gap:6px;align-items:center"><select id="regenStyle" class="inp" style="width:auto" title="Draft style"><option value="standard">Standard</option><option value="short">Shorter</option><option value="detailed">More detail</option></select><button class="btn ghost sm" onclick="regenerateApp('${a.id}')">↻ Regenerate draft</button></span>`:""}
        ${(a.status==="Awaiting approval"||a.status==="Prepared"||a.status==="Manual action required")?`<button class="btn danger sm" onclick="discardApp('${a.id}')">Discard draft</button>`:""}
        ${a.job_url?`<a class="btn ghost sm" href="${esc(a.job_url)}" target="_blank" rel="noopener">Original listing ↗</a>`:""}
        <select class="inp" style="width:auto" onchange="setAppStatus('${a.id}',this.value)">${STATUSES.map(s=>`<option ${s===a.status?"selected":""}>${s}</option>`).join("")}</select>
      </div>
      <h3 class="mt mb">Timeline</h3>
      <div class="tl">${(a.events||[]).map(e=>`<div class="ev"><b style="font-size:13.5px">${esc(e.event)}</b> <small>${fmtAt(e.created_at)}</small><div class="muted">${esc(e.detail||"")}</div></div>`).join("")||'<p class="hint">No events yet.</p>'}</div>
      ${(a.messages||[]).length?`<h3 class="mt mb">Employer responses</h3>${a.messages.map(m=>`<div class="checkitem"><span>✉</span><span><b>${esc(m.category)}</b> — ${esc(m.subject)}<div class="muted">${fmtAt(m.created_at)}</div></span></div>`).join("")}`:""}`;
    openModal("appModal");
  }catch(e){ toast(e.message,true); }
}
/* ---- bulk selection + discard ---- */
let selectedApps = new Set(), selectedHands = new Set(), selectedJobs = new Set();
function _bulkBar(barId, countId, n, label){
  const b = $(barId), c = $(countId);
  if(b) b.style.display = n ? "" : "none";
  if(c) c.textContent = n ? `${n} selected — ${label}` : "";
}
function updateBulkBars(){
  _bulkBar("#bulkAppsBar", "#bulkAppsCount", selectedApps.size, "discarding deletes the drafts and tombstones their jobs.");
  _bulkBar("#bulkHandoffsBar", "#bulkHandsCount", selectedHands.size, "discarding deletes those drafts/handoffs and tombstones their jobs.");
  _bulkBar("#bulkJobsBar", "#bulkJobsCount", selectedJobs.size, "discarding tombstones them (hidden, never rediscovered, restorable).");
}
function toggleAppSel(cb){ cb.checked ? selectedApps.add(cb.value) : selectedApps.delete(cb.value); updateBulkBars(); }
function toggleHandSel(cb){ cb.checked ? selectedHands.add(cb.value) : selectedHands.delete(cb.value); updateBulkBars(); }
function toggleJobSel(cb){ cb.checked ? selectedJobs.add(cb.value) : selectedJobs.delete(cb.value); updateBulkBars(); }
async function discardSelectedApps(){
  if(!selectedApps.size) return;
  if(!confirm(`Discard ${selectedApps.size} pending application(s)?\n\nThe drafts are deleted permanently and their jobs tombstoned so they won't be rediscovered. Submitted applications are never included.`)) return;
  try{
    const r = await api("/api/applications/discard-bulk",{method:"POST",body:JSON.stringify({ids:[...selectedApps]})});
    toast(`Discarded ${r.discarded} pending application(s)${r.skipped?`, skipped ${r.skipped} submitted/closed`:""}`);
    selectedApps.clear(); updateBulkBars(); loadApps(); refreshDashMeta();
  }catch(e){ toast(e.message,true); }
}
async function discardSelectedHandoffs(){
  if(!selectedHands.size) return;
  if(!confirm(`Discard ${selectedHands.size} manual handoff(s) and their drafts?\n\nTheir jobs are tombstoned so they won't be rediscovered.`)) return;
  try{
    const r = await api("/api/handoffs/discard-bulk",{method:"POST",body:JSON.stringify({ids:[...selectedHands]})});
    toast(`Discarded ${r.discarded} handoff(s)${r.skipped?`, skipped ${r.skipped}`:""}`);
    selectedHands.clear(); updateBulkBars(); loadHandoffs(); loadApps(); refreshDashMeta();
  }catch(e){ toast(e.message,true); }
}
async function discardSelectedJobs(){
  if(!selectedJobs.size) return;
  if(!confirm(`Discard ${selectedJobs.size} job(s)?\n\nThey will be tombstoned — hidden from lists and never rediscovered (restore anytime via Match band → Discarded).`)) return;
  try{
    const r = await api("/api/jobs/discard-bulk",{method:"POST",body:JSON.stringify({ids:[...selectedJobs]})});
    toast(`Discarded ${r.discarded} job(s)${r.skipped?`, skipped ${r.skipped} (already discarded or has an application)`:""}`);
    selectedJobs.clear(); updateBulkBars(); loadJobs(); refreshDashMeta();
  }catch(e){ toast(e.message,true); }
}
async function discardFilteredJobs(){
  const n = (state.jobs||[]).length;
  if(!n){ toast("No jobs are currently shown to discard.", true); return; }
  if(!confirm(`Discard all ${n} shown job(s) matching the current filters that have no application?\n\nThey will be tombstoned (restore via Match band → Discarded). Jobs with applications are kept.`)) return;
  try{
    const p = currentJobsParams();
    const r = await api("/api/jobs/discard-filtered",{method:"POST",body:JSON.stringify({band:p.get("band"),source:p.get("source"),scope:p.get("scope"),search:p.get("search"),min_score:p.get("min_score"),strong:p.get("strong")})});
    toast(`Discarded ${r.discarded} of ${r.matched} matching job(s)`);
    selectedJobs.clear(); updateBulkBars(); loadJobs(); refreshDashMeta();
  }catch(e){ toast(e.message,true); }
}
async function applyScopeRescan(){
  const sc = ($("#quickScope")||{}).value || "restricted";
  const city = ($("#quickCity")||{}).value || "";
  const p = state.profile || {};
  const home = _homeCountryOf(p);
  const label = {restricted:"Restricted — my places only", local:`Local only — ${city || home || "my country"}`, international:`International only${city ? " — " + city : ""}`, all:"All countries"}[sc] || sc;
  if(!confirm(`Set Hunt mode / scope to “${label}” and rescan fresh?\n\nPreviously found (unapplied) jobs are wiped, then sources are scanned again under the new mode/city. Applied jobs, applications and handoffs are kept.`)) return;
  setScanUI(true);
  try{
    const patch = {apply_scope: sc};
    if(sc === "local"){ patch.restrict_city = city; patch.restrict_country = home; }
    else if(sc === "international"){ patch.restrict_city = city; patch.restrict_country = ""; }
    else if(sc === "restricted"){ patch.restrict_city = city; patch.restrict_country = ""; }
    else { patch.restrict_city = ""; patch.restrict_country = ""; }
    const saved = await api("/api/profile",{method:"POST",body:JSON.stringify(patch)});
    state.profile = saved;
    const r = await api("/api/agent/rediscover",{method:"POST",body:"{}"});
    toast(`Mode set to ${label} — removed ${r.removed_jobs} old job(s), scanning fresh…`);
    await loadHuntControls();
    pollScan();
  }catch(e){ setScanUI(false); toast(e.message,true); }
}
async function discardApp(id){
  if(!confirm("Discard this pending application?\n\nThe draft will be deleted permanently (this cannot be undone). The job itself stays in Jobs, so you can prepare it again later if you change your mind.")) return;
  try{
    await api(`/api/applications/${id}`,{method:"DELETE"});
    toast("Discarded — this job won't be rediscovered (restore it anytime from Jobs → Discarded)");
    if($("#appModal").classList.contains("open")) closeModal('appModal');
    if(state.view==="handoffs") loadHandoffs();
    loadApps(); refreshDashMeta();
  }catch(e){ toast(e.message,true); }
}
async function regenerateApp(id){
  const style = ($("#regenStyle")||{}).value || "standard";
  try{
    await api(`/api/applications/${id}/regenerate`,{method:"POST",body:JSON.stringify({style})});
    toast("Draft regenerated ("+style+") — review it before approving");
    if($("#appModal").classList.contains("open")) openApp(id); else loadApps();
  }catch(e){ toast(e.message,true); }
}
async function restoreJob(id){
  try{
    await api(`/api/jobs/${id}/restore`,{method:"POST",body:"{}"});
    toast("Job restored — it can be prepared again");
    closeModal('jobModal'); loadJobs(); refreshDashMeta();
  }catch(e){ toast(e.message,true); }
}
async function approveOnlyApp(id){
  await api(`/api/applications/${id}/approve`,{method:"POST",body:"{}"});
  toast("Approved — ready to send");
  if($("#appModal").classList.contains("open")) openApp(id); else { loadApps(); refreshDashMeta(); }
}
/* Approval sends immediately: approving an email draft also submits it in
   the same action (SMTP is mandatory — if missing it stays approved-unsent
   with a clear message, never silently dropped). */
async function approveApp(id){
  try{
    const a = await api(`/api/applications/${id}/approve`,{method:"POST",body:"{}"});
    if(a && a.method === "email"){
      const r = await api(`/api/applications/${id}/submit`,{method:"POST",body:"{}"});
      if(r.ok) toast("Approved and sent ✓");
      else if(r.detail==="smtp-not-configured") toast("Approved, but NOT sent — email setup is mandatory. Complete SMTP in Settings.");
      else toast("Approved, but not sent: "+r.detail, true);
    } else toast("Approved — ready to send");
    if($("#appModal").classList.contains("open")) openApp(id); else { loadApps(); refreshDashMeta(); }
  }catch(e){ toast(e.message,true); }
}
async function approveAndSend(id){ return approveApp(id); }
async function sendPendingApps(btn){
  const old = btn ? btn.innerHTML : "";
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Sending…'; }
  try{
    const r = await api("/api/agent/send-pending",{method:"POST",body:"{}"});
    toast(`Pending sweep done: ${r.sent} sent, ${r.failed} not sent (${r.checked} approved draft(s) checked)`, r.failed>0);
    loadApps(); refreshDashMeta();
  }catch(e){ toast(e.message,true); }
  if(btn){ btn.disabled = false; btn.innerHTML = old; }
}
async function recheckManual(btn){
  const old = btn ? btn.innerHTML : "";
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Rechecking posting pages…'; }
  try{
    const r = await api("/api/agent/recheck-manual",{method:"POST",body:"{}"});
    toast(`Recheck done: ${r.converted} converted to email drafts, ${r.expired} expired, ${r.still_manual} remain manual (checked ${r.checked})`);
    if(state.view==="handoffs") loadHandoffs(); if(state.view==="applications") loadApps(); refreshDashMeta();
  }catch(e){ toast(e.message,true); }
  if(btn){ btn.disabled = false; btn.innerHTML = old; }
}
async function submitApp(id){
  try{ const r = await api(`/api/applications/${id}/submit`,{method:"POST",body:"{}"});
    if(r.ok) toast("Application sent ✓");
    else if(r.detail==="smtp-not-configured") toast("Not sent — email setup is mandatory. Complete SMTP in Settings (missing: "+(((state.dash||{}).email_missing)||[]).join(", ")+").");
    else toast("Not sent: "+r.detail, true);
    openApp(id); loadApps(); refreshDashMeta();
  }catch(e){ toast(e.message,true); }
}
async function setAppStatus(id, st){ await api(`/api/applications/${id}/status`,{method:"POST",body:JSON.stringify({status:st})}); toast("Status → "+st); openApp(id); loadApps(); }

/* ---------------- Handoffs ---------------- */
async function loadHandoffs(){
  state.handoffs = await api("/api/handoffs");
  selectedHands.clear(); updateBulkBars();
  const open = state.handoffs.filter(h=>h.status==="pending");
  $("#handoffsEmpty").style.display = open.length? "none":"";
  $("#handoffList").innerHTML = state.handoffs.map(h=>`
    <div class="card"><div class="row-between"><div><h3>${esc(h.title||"Application")}</h3><p class="hint">${esc(h.company||"")} · created ${fmtAt(h.created_at)} ${h.deadline?"· closing "+esc(h.deadline):""}</p></div>
    <span style="display:flex;gap:7px;align-items:center">${h.status==="pending"?`<input type="checkbox" class="handSel" value="${h.id}" title="Select for bulk discard" onchange="toggleHandSel(this)">`:""}${h.status==="pending"?'<span class="pill amber">Needs you</span>':`<span class="pill ${h.status==="completed"?"green":"grey"}">${esc(h.status)}</span>`}</span></div>
    <p class="mt"><b>Why automation stopped:</b> <span class="muted">${esc(h.reason||"")}</span></p>
    <p class="mt"><b>What to do:</b> <span class="muted">${esc(h.remaining||"Complete the form at the link.")}</span></p>
    ${h.status==="pending"?`<div class="mt" style="display:flex;gap:8px;flex-wrap:wrap">
      ${h.url?`<a class="btn" href="${esc(h.url)}" target="_blank" rel="noopener">Continue application ↗</a>
      <button class="btn sm" onclick="handoffAssist('${h.id}')">✦ Assist form — fill it for me</button>`:""}
      <button class="btn ghost sm" onclick="handoffAct('${h.id}','complete')">I submitted it</button>
      <button class="btn danger sm" onclick="handoffAct('${h.id}','skip')">Not pursuing</button>
      ${h.application_id?`<button class="btn danger sm" title="Discard this handoff and its draft permanently — the job won't be rediscovered again" onclick="discardApp('${h.application_id}')">Discard</button>`:""}</div>`:""}
    </div>`).join("");
}
async function handoffAct(id, act){ await api(`/api/handoffs/${id}/${act}`,{method:"POST",body:"{}"}); toast(act==="complete"?"Marked submitted — nice one":"Handoff closed"); loadHandoffs(); refreshDashMeta(); }
async function handoffAssist(id){
  try{
    const r = await api(`/api/handoffs/${id}/assist`,{method:"POST",body:"{}"});
    toast(r.detail || "Form opening in a browser — review and submit yourself");
  }catch(e){ toast(e.message,true); }
  setTimeout(loadHandoffs, 4000);
}

/* ---------------- Inbox ---------------- */
async function loadInbox(){
  state.messages = await api("/api/messages");
  if(!state.apps.length) state.apps = await api("/api/applications");
  const sel = $("#msgApp");
  sel.innerHTML = '<option value="">— none —</option>' + state.apps.map(a=>`<option value="${a.id}">${esc(a.company||"")} — ${esc(a.title||"")}</option>`).join("");
  $("#msgsEmpty").style.display = state.messages.length? "none":"";
  const icons = {"Interview":"◉","Offer":"★","Assessment":"✎","Rejected":"✕","Acknowledgement":"✓","Document request":"▤","Other":"✉"};
  $("#msgList").innerHTML = state.messages.map(m=>`
    <div class="act"><div class="ic">${icons[m.category]||"✉"}</div><div style="flex:1">
      <div class="row-between"><b style="font-size:13.5px">${esc(m.category)}</b>${m.deadline?`<span class="pill amber">Due ${esc(m.deadline)}</span>`:""}</div>
      <div>${esc(m.subject||"(no subject)")}</div><div class="muted">${esc(m.sender||"")} ${m.company?("· "+esc(m.company)):""} · ${fmtAt(m.received_at||m.created_at)}</div>
      ${m.excerpt && m.excerpt!==m.subject?`<div class="hint mt">${esc(m.excerpt)}</div>`:""}
    </div><button class="btn danger sm" onclick="delMsg('${m.id}')">✕</button></div>`).join("");
}
async function delMsg(id){ await api("/api/messages/"+id,{method:"DELETE"}); loadInbox(); }

/* ---------------- Analytics ---------------- */
async function loadAnalytics(){
  const a = await api("/api/analytics");
  const cards = [["Jobs available now",a.jobs_live ?? a.jobs_discovered],["Matching now (55+)",a.matches_live],["Discovered all-time",a.jobs_discovered],["Strong matches (85+)",a.strong_matches],["Applications prepared",a.prepared],["Submitted",a.submitted],["Employer responses",a.responses],["Interviews",a.interviews]];
  $("#anaStats").innerHTML = cards.map(c=>`<div class="card stat"><div class="lbl2">${c[0]}</div><div class="num">${c[1]}</div></div>`).join("");
  const bars = (rows, key) => { const mx = Math.max(1,...rows.map(r=>r.c||0));
    return rows.length? rows.map(r=>`<div class="bar-row"><span>${esc(r[key]||r.status||"—")}</span><div class="bar"><i style="width:${100*(r.c||0)/mx}%"></i></div><b>${r.c}</b></div>`).join("") : '<p class="hint">No data yet.</p>'; };
  $("#anaStatus").innerHTML = bars(a.by_status,"status");
  $("#anaSource").innerHTML = bars(a.by_source,"source");
}

/* ---------------- Cloud Hub ---------------- */
async function loadCloudHub(){
  const h = await api("/api/cloud/hub");
  const pill = $("#cloudModePill");
  if(pill){ pill.className = "pill " + (h.cloud_mode ? "green" : "grey");
    pill.textContent = h.cloud_mode ? "Cloud mode ON — this server runs unattended" : "Interactive mode — scheduled GitHub runs use these settings"; }
  const d = h.dashboard || {};
  const statCards = [["Jobs live now", d.jobs_live],["Matching now", d.matches_live],["Jobs discovered (all-time)", d.jobs_total],
    ["Applications", d.apps_total],["Submitted", d.apps_submitted],["Manual handoffs pending", d.handoffs_pending],
    ["Employer responses", d.responses],["Documents in vault", d.documents]];
  const cs = $("#cloudStats"); if(cs) cs.innerHTML = statCards.map(c=>`<div class="card stat"><div class="lbl2">${c[0]}</div><div class="num">${c[1] ?? "—"}</div></div>`).join("");
  const sch = h.schedule || {};
  const mins = parseInt(sch.interval_min || "300", 10);
  const every = isNaN(mins) ? "—" : (mins >= 60 && mins % 60 === 0 ? `every ${mins/60} hour(s)` : `every ${mins} minute(s)`);
  const a = h.agent || {};
  const csSched = $("#cloudSchedule");
  if(csSched) csSched.innerHTML = `
    <div class="checkitem"><span class="ok">●</span><span>Scheduled scans: <b>${esc(every)}</b> (GitHub Actions cloud runs: every 30 min) — <b>local agent</b> ${a.enabled ? "enabled (this PC is the executor; cloud schedule auto-paused)" : (h.cloud_run && h.cloud_run.schedule_state === "active" ? "paused (cloud is the only executor)" : "paused")}${a.scanning ? ", scanning now" : ""}${a.next_scan_at ? ` · next local scan ${fmtAt(a.next_scan_at)}` : ""}</span></div>
    <div class="checkitem"><span class="ok">●</span><span>Daily cloud report at <b>${esc(sch.daily_report_time || "18:00")}</b> (Africa/Nairobi on GitHub runners) — ${sch.report_enabled ? "enabled" : "disabled"}${sch.last_report_date ? ` · last sent ${esc(sch.last_report_date)}` : ""} to <b>${esc(sch.report_email || "not set (falls back to your From address)")}</b></span></div>
    <div class="checkitem"><span class="${h.smtp_ready ? "ok" : ""}">●</span><span>Email sending: <b>${h.smtp_ready ? "configured — cloud runs can auto-send eligible matches" : "NOT configured — cloud scans prepare but cannot send until SMTP is set in Settings (auto-synced while the cloud schedule is active)"}</b></span></div>
    <div class="checkitem"><span class="ok">●</span><span>Scope: <b>${esc((h.scope||{}).apply_scope || "all")}</b>${[((h.scope||{}).restrict_city), ((h.scope||{}).restrict_country)].filter(Boolean).map(esc).join(" / ") ? ` — ${[((h.scope||{}).restrict_city), ((h.scope||{}).restrict_country)].filter(Boolean).map(esc).join(" / ")}` : ""}${(h.scope||{}).home_country ? ` · home country ${esc(h.scope.home_country)}` : ""} · Sources: ${esc(h.sources || "defaults")}</span></div>
    <div class="checkitem"><span class="ok">●</span><span>Target roles: ${esc((h.scope||{}).target_titles || "—")}</span></div>`;
  const lr = a.last_run || {};
  const cl = $("#cloudLastRun");
  if(cl) cl.innerHTML = (a.last_scan_at || lr.detail) ? `<b>Last scan:</b> ${fmtAt(a.last_scan_at || lr.started_at)}<br><span class="hint">${esc(a.last_result || lr.detail || "")}</span>` : '<span class="hint">No scan has run yet on this server.</span>';
  const wk = $("#cloudWorkers");
  if(wk) wk.innerHTML = (a.workers && a.workers.length) ? a.workers.map(w=>`<div class="checkitem"><span class="${w.status==="blocked"||String(w.status||"").startsWith("blocked") ? "" : "ok"}">●</span><span><b>${esc(w.name)}</b> — ${esc(w.task)}<br><span class="hint">${esc(w.engine)} · ${esc(w.status)}</span></span></div>`).join("") : '<p class="hint">No agent status available.</p>';
  const rd = $("#cloudReady");
  if(rd) rd.innerHTML = `<span class="hint">AI configured: <b>${h.ai_configured ? "yes" : "no (local rules agents run instead)"}</b> · App version: ${esc(h.version || "-")} · Updates: <b>forced auto-install</b>${h.manifest_url ? ` · manifest ${esc(h.manifest_url)}` : ""}</span>`;
  const pb = $("#cloudLocalState");
  if(pb){ const _active = h.cloud_run && h.cloud_run.schedule_state === "active";
    pb.className = "pill " + (a.enabled ? "green" : "grey");
    pb.textContent = a.scanning ? "Local agent: scanning…" : a.enabled ? "Local agent: ON (this PC is the executor)" : (_active ? "Local agent: paused (cloud is the executor)" : "Local agent: paused"); }
  const rb = $("#cloudReportBtn");
  if(rb) rb.textContent = h.cloud_mode ? "Send cloud-run report now" : "Send local report now";
  const out = msg => { const el = $("#cloudCmdOut"); if(el) el.textContent = msg; };
  const bind = (id, fn) => { const b = $(id); if(b && !b.dataset.bound){ b.dataset.bound = "1"; b.onclick = fn; } };
  bind("#cloudScanBtn", async () => { try{ await api("/api/agent/scan-now",{method:"POST",body:"{}"}); toast("Scanning live job sources and matching against your CV…"); out("Scan started on this server — results appear in Job Discovery and here when it finishes."); setTimeout(loadCloudHub, 4000); }catch(e){ toast(e.message, true); } });
  bind("#cloudReportBtn", async () => { try{ const r = await api("/api/cloud/report-now",{method:"POST",body:"{}"}); out(`Report generated — emailed: ${r.sent ? "yes" : "no"} · ${r.detail || ""} ${r.path ? "· saved to " + r.path : ""}`); toast(r.sent ? "Daily report sent ✓" : "Report saved (email not sent — check Settings)"); loadCloudHub(); }catch(e){ toast(e.message, true); } });
  bind("#cloudOnlineBtn", async () => { try{ const r = await api("/api/online"); out(r.online ? `Internet OK — reached ${r.via}` : `Internet check failed (${r.detail || "unknown"}) — live sources need internet.`); }catch(e){ toast(e.message, true); } });
  /* --- GitHub Actions controls --- */
  const gr = h.cloud_run || {};
  const gpill = $("#cloudGhPill");
  if(gpill){ const active = gr.schedule_state === "active";
    const runningNow = (gr.last_runs && gr.last_runs[0] && gr.last_runs[0].status && gr.last_runs[0].status !== "completed");
    gpill.className = "pill " + (active ? "green" : (gr.schedule_state && gr.schedule_state !== "unknown" ? "amber" : "grey"));
    gpill.textContent = runningNow ? "▶ RUNNING NOW" : active ? "Schedule ACTIVE" : (gr.schedule_state && gr.schedule_state !== "unknown" ? "Schedule " + gr.schedule_state : "GitHub status unknown"); }
  const sb = $("#cloudSchedBtn");
  if(sb) sb.textContent = gr.schedule_state === "active" ? "⏸ Pause cloud schedule" : "▶ Resume cloud schedule";
  const gsel = $("#cloudCronSel");
  if(gsel && gr.cron && [...gsel.options].some(o => o.value === gr.cron)) gsel.value = gr.cron;
  const repoInp = $("#ghRepo"); if(repoInp && gr.repo) repoInp.value = gr.repo;
  const tokState = $("#ghTokenState");
  if(tokState) tokState.textContent = gr.token_set ? "A token is saved — leave blank to keep it." : (gr.gh_cli ? "No token saved — the signed-in gh CLI on this PC will be used." : "No token saved and no gh CLI found — paste a token or sign in with gh.");
  const gsEl = $("#cloudGhStatus");
  if(gsEl){ const b = gr.bundle || {}; const runs = (gr.last_runs || []).map(r =>
      `#${r.number} ${r.conclusion || r.status || ""} · ${r.event || ""} · ${r.created_at ? fmtAt(r.created_at) : ""}`).join("<br>");
    const as = h.auto_sync || {}; const ast = as.state || {}; const lk = h.local_lock || {};
    const asTxt = as.enabled
      ? `ON${ast.dirty ? " · local edits pending sync" : ""}${ast.conflict ? " · CONFLICT paused — resolve before pushing" : ""}${ast.last_sync_at ? ` · last sync ${fmtAt(ast.last_sync_at)}` : ""}${ast.last_error ? ` · ${esc(ast.last_error)}` : ""}`
      : "OFF (enable in Settings → Automation policy)";
    gsEl.innerHTML = `
    <div class="checkitem"><span class="${gr.schedule_state==="active" ? "ok" : ""}">●</span><span>GitHub schedule: <b>${esc(gr.schedule_state || "unknown")}</b> · cron <b>${esc(gr.cron || "—")}</b> · repo <b>${esc(gr.repo || "—")}</b>${gr.schedule_state==="active" ? ` — <b>cloud is the executor</b>; the local agent auto-pauses and local scans are skipped (no duplicates)` : ""}</span></div>
    <div class="checkitem"><span class="${as.enabled && !ast.conflict ? "ok" : ""}">●</span><span>Automatic local ⇄ cloud sync: <b>${asTxt}</b></span></div>
    <div class="checkitem"><span class="${lk.active ? "" : "ok"}">●</span><span>Local executor lease: <b>${lk.active ? "ACTIVE — cloud workflow skips scheduled runs until it expires" : "idle"}</b>${lk.last_write_at ? ` · last published ${fmtAt(lk.last_write_at)}` : ""}</span></div>
    <div class="checkitem"><span class="ok">●</span><span>Cloud bundle last updated: <b>${b.updated_at ? esc(fmtAt(b.updated_at)) : "unknown"}</b>${b.files ? ` · ${esc(b.files)} files` : ""}</span></div>
    ${runs ? `<div class="mt"><span class="hint">Recent cloud runs:</span><br><span class="hint">${runs}</span></div>` : ""}`; }
  const gout = msg => { const el = $("#cloudGhOut"); if(el) el.textContent = msg; };
  const gbind = (id, fn) => { const b = $(id); if(b && !b.dataset.bound){ b.dataset.bound = "1"; b.onclick = fn; } };
  gbind("#cloudSyncDownBtn", async e => {
    if(!confirm("Sync PC ← cloud?\n\nDownloads the latest cloud-run state (sent applications, replies, jobs). A backup of the current local data is made first. The app's agent restarts afterwards; takes ~30s.")) return;
    const btn = e.target; btn.disabled = true;
    try{ const r = await api("/api/cloud/sync-down",{method:"POST",body:"{}"});
      gout(`Synced ✓ — ${r.jobs} jobs, ${r.applications} applications now on this PC. Backup: ${r.backup}`);
      toast("PC synced from cloud ✓"); loadCloudHub(); }
    catch(err){ gout("Sync failed: " + err.message); toast(err.message, true); }
    finally{ btn.disabled = false; } });
  gbind("#cloudSyncUpBtn", async e => {
    if(!confirm("Sync cloud ← PC (seed)?\n\nPublishes this PC's current profile/settings/data as the encrypted bundle the next cloud run will use.")) return;
    const btn = e.target; btn.disabled = true;
    try{ const r = await api("/api/cloud/sync-up",{method:"POST",body:"{}"});
      gout(`Seeded ✓ — ${r.files} files pushed${r.warning ? " ⚠ " + r.warning : ""}`);
      toast("Cloud bundle updated ✓"); loadCloudHub(); }
    catch(err){ gout("Seed failed: " + err.message); toast(err.message, true); }
    finally{ btn.disabled = false; } });
  gbind("#cloudRunNowBtn", async e => {
    const btn = e.target; btn.disabled = true;
    try{ await api("/api/cloud/gh/dispatch",{method:"POST",body:"{}"});
      gout("Cloud scan dispatched on GitHub ✓ — watch Recent runs / the dashboard in a minute.");
      toast("Cloud scan dispatched ✓"); setTimeout(loadCloudHub, 8000); }
    catch(err){ gout("Dispatch failed: " + err.message); toast(err.message, true); }
    finally{ btn.disabled = false; } });
  gbind("#cloudSchedBtn", async e => {
    const hh = await api("/api/cloud/hub").catch(() => h);
    const active = (hh.cloud_run || {}).schedule_state === "active";
    if(!confirm(active ? "Pause the GitHub schedule? No new scheduled cloud scans will run until you resume. A run already in progress will finish normally — pausing does NOT cancel it, and scheduled work picks up again when you resume." : "Resume the GitHub schedule? Scheduled cloud scans will pick up again.")) return;
    const btn = e.target; btn.disabled = true;
    try{ const r = await api("/api/cloud/gh/schedule",{method:"POST",body:JSON.stringify({enabled:!active})});
      gout(active
        ? (r.confirmed ? "Cloud schedule paused ⏸ — GitHub confirmed. No new scheduled runs; any run in progress finishes (not cancelled) and scheduled work picks up on resume."
                       : "Pause sent ⏸ — GitHub hasn't confirmed the flipped state yet (usually seconds); refresh shortly. Nothing was cancelled.")
        : (r.confirmed ? "Cloud schedule resumed ▶ — GitHub confirmed; scheduled scans pick up again."
                       : "Resume sent ▶ — GitHub hasn't confirmed yet; refresh shortly."));
      toast(active ? "Cloud schedule paused" : "Cloud schedule resumed"); loadCloudHub(); }
    catch(err){ gout("Schedule change failed: " + err.message); toast(err.message, true); }
    finally{ btn.disabled = false; } });
  gbind("#cloudCronBtn", async e => {
    const sel = $("#cloudCronSel"); const cron = sel ? sel.value : ""; const label = sel ? sel.selectedOptions[0].textContent : cron;
    if(!confirm(`Publish scan schedule: every ${label} (cron "${cron}")?\nThis commits the workflow file on GitHub main.`)) return;
    const btn = e.target; btn.disabled = true;
    try{ await api("/api/cloud/gh/cron",{method:"POST",body:JSON.stringify({cron})});
      gout(`Schedule published ✓ — scans every ${label} (GitHub re-registers within minutes).`);
      toast("Schedule published ✓"); loadCloudHub(); }
    catch(err){ gout("Schedule publish failed: " + err.message); toast(err.message, true); }
    finally{ btn.disabled = false; } });
  gbind("#ghSaveBtn", async () => {
    const body = {github_repo: ($("#ghRepo") || {}).value || ""};
    const tok = (($("#ghToken") || {}).value || "").trim();
    if(tok) body.github_token = tok;
    try{ await api("/api/settings",{method:"POST",body:JSON.stringify(body)});
      const t = $("#ghToken"); if(t) t.value = "";
      toast("GitHub connection saved ✓"); loadCloudHub(); }
    catch(err){ toast(err.message, true); } });
  gbind("#ghForgetBtn", async () => {
    if(!confirm("Forget the saved GitHub token on this PC?")) return;
    try{ await api("/api/settings",{method:"POST",body:JSON.stringify({clear_github_token:true})});
      toast("GitHub token forgotten"); loadCloudHub(); }
    catch(err){ toast(err.message, true); } });
}

/* ---------------- AI model pool (auto-delegation) ---------------- */
function aiModelScore(model, task){
  const m = (model||"").toLowerCase();
  const fast = ["mini","flash","haiku","lite","nano","instant","turbo","small","8b","7b","3b","2b","1b"].some(w=>m.includes(w));
  const strong = !fast && ["gpt-5","gpt-4.1","gpt-4o","claude-sonnet","claude-opus","gemini-2.5-pro","gemini-2.0-pro","gemini-1.5-pro","llama-3.3-70b","deepseek","qwen2.5-72b","qwen3","mistral-large"].some(w=>m.includes(w));
  if(task === "generation") return 10 + (strong ? 60 : (fast ? -15 : 0));
  return 10 + (fast ? 60 : (strong ? -5 : 0));
}
function collectAiPool(){
  return $$(".ai-pool-row").map(r=>({
    id: r.dataset.id,
    label: r.querySelector(".pool-label").value.trim(),
    base_url: r.querySelector(".pool-base").value.trim(),
    model: r.querySelector(".pool-model").value.trim(),
    api_key: r.querySelector(".pool-key").value,
    enabled: r.querySelector(".pool-enabled").checked,
  }));
}
function aiPoolUsable(e){
  return e.enabled && e.base_url && e.model && (e.api_key || e.base_url.includes("localhost") || e.base_url.includes("127.0.0.1"));
}
function pickAiModel(pool, task){
  const usable = pool.filter(aiPoolUsable);
  usable.sort((a,b)=>aiModelScore(b.model,task)-aiModelScore(a.model,task));
  return usable[0] || null;
}
function renderAiAutoAssign(){
  const box = $("#aiAutoAssign"); if(!box) return;
  const pool = collectAiPool();
  const usable = pool.filter(aiPoolUsable);
  if(!usable.length){ box.innerHTML = "No usable models added — every specialist uses its built-in local engine. Add a model above (local Ollama needs no key)."; return; }
  const tasks = [["generation","Generation (applications)"],["document","Document (CV extraction)"],["matching","Matching (match summaries)"],["inbox","Inbox (reply classification)"]];
  box.innerHTML = "<b style='color:var(--text)'>Auto-delegated by ability:</b><br>" + tasks.map(([t,label])=>{
    const p = pickAiModel(pool, t);
    return `${label} → <b style="color:var(--text)">${esc(p ? p.model : "—")}</b> <span class="muted">(${t==="generation"?"strongest writing model":"fastest model"})</span>`;
  }).join("<br>") + "<br><span class='muted'>If the picked model fails, the next-best available model is tried, then local rules.</span>";
}
function rowAiEntry(div){
  return {id: div.dataset.id,
    label: div.querySelector(".pool-label").value.trim(),
    base_url: div.querySelector(".pool-base").value.trim(),
    model: div.querySelector(".pool-model").value.trim(),
    api_key: div.querySelector(".pool-key").value,
    enabled: div.querySelector(".pool-enabled").checked};
}
function aiRowStatus(div){
  const pill = div.querySelector(".pool-status"); if(!pill) return;
  const e = rowAiEntry(div);
  const local = e.base_url.includes("localhost") || e.base_url.includes("127.0.0.1");
  const missing = [];
  if(!e.base_url) missing.push("base URL");
  if(!e.model) missing.push("model");
  if(!e.api_key && div.dataset.keySaved !== "1" && !local) missing.push("API key");
  let cls, txt;
  if(div.dataset.dirty === "1"){ cls = "pill amber"; txt = "● Unsaved changes — test, then Save this model"; }
  else if(missing.length){ cls = "pill red"; txt = "✗ Not configured — missing " + missing.join(", "); }
  else if(!e.enabled){ cls = "pill grey"; txt = "Saved · disabled"; }
  else { cls = "pill green"; txt = div.dataset.tested === "1" ? "✓ Configured · tested OK" : "✓ Configured"; }
  pill.className = cls; pill.textContent = txt;
}
async function testAiPoolRow(div, btn){
  const out = div.querySelector(".pool-out"); const e = rowAiEntry(div);
  const old = btn.innerHTML;
  btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Testing…';
  if(out) out.textContent = "Testing this model as typed (a blank key reuses the saved key for the same base URL + model)…";
  try{
    const r = await api("/api/ai/test",{method:"POST",body:JSON.stringify({base_url:e.base_url, model:e.model, api_key:e.api_key})});
    div.dataset.tested = "1"; aiRowStatus(div);
    if(out) out.innerHTML = `✓ <b>Connected</b> — “${esc(r.reply||"")}”` +
      (r.model_listed===false ? ` · <span style="color:var(--amber)">⚠ model not in the provider's model list — check the spelling</span>` : "") +
      (div.dataset.dirty === "1" ? " · <b>now click Save this model</b>" : " · saved ✓");
    toast("AI connection OK ("+r.model+")");
  }catch(err){
    if(out) out.innerHTML = `✗ <span style="color:var(--red)">${esc(err.message)}</span>`;
  }
  btn.disabled = false; btn.innerHTML = old;
}
async function saveAiPoolRow(div, btn){
  const out = div.querySelector(".pool-out"); const e = rowAiEntry(div);
  const old = btn.innerHTML;
  btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Saving…';
  if(out) out.textContent = "Saving this model…";
  try{
    const r = await api("/api/ai/model-save",{method:"POST",body:JSON.stringify(e)});
    renderAiPool(r.ai_models_pool || []);
    const ais = $("#aiStatus");
    if(ais){ if(r.ai_configured){ const ms=(r.ai_models_pool||[]).filter(x=>x.enabled).map(x=>x.model).join(", ");
        ais.className="pill green"; ais.textContent="AI connected · "+(ms||r.ai_model||""); }
      else { ais.className="pill grey"; ais.textContent="Local agents only"; } }
    toast(`Model saved ✓ — ${e.model||e.label||"model"} is now configured (see its green pill).`);
  }catch(err){
    if(out) out.innerHTML = `✗ <span style="color:var(--red)">${esc(err.message)}</span>`;
    btn.disabled = false; btn.innerHTML = old;
  }
}
function aiPoolRow(entry){
  entry = entry || {};
  const div = document.createElement("div");
  div.className = "ai-pool-row";
  div.dataset.id = entry.id || ("m" + Date.now() + Math.floor(Math.random()*9999));
  div.dataset.keySaved = entry.api_key_set ? "1" : "0";
  div.innerHTML = `
    <div class="pool-head"><input class="inp pool-label" style="max-width:220px" placeholder="Label (e.g. OpenAI)" value="${esc(entry.label||"")}">
      <label style="display:flex;gap:6px;align-items:center;font-size:12.5px"><input type="checkbox" class="pool-enabled" ${entry.enabled===false?"":"checked"} style="width:15px;height:15px"> Enabled</label>
      <span class="pool-status pill grey">…</span>
      <button class="btn danger sm pool-remove" type="button" style="margin-left:auto">Remove</button></div>
    <div class="grid3">
      <div class="field"><label>Base URL</label><input class="inp pool-base" placeholder="https://api.openai.com/v1" value="${esc(entry.base_url||"")}"></div>
      <div class="field"><label>Model</label><input class="inp pool-model" placeholder="gpt-4o-mini" value="${esc(entry.model||"")}"></div>
      <div class="field"><label>API key</label><input class="inp pool-key" type="password" autocomplete="new-password" placeholder="${entry.api_key_set ? "Saved ✓ — leave blank to keep" : (((entry.base_url||"").includes("localhost")||(entry.base_url||"").includes("127.0.0.1")) ? "No key needed (local)" : "Paste your API key")}"></div>
    </div>
    <div style="display:flex;gap:7px;flex-wrap:wrap;align-items:center;margin-top:9px">
      <button class="btn ghost sm pool-test" type="button">Test this model</button>
      <button class="btn sm pool-save" type="button">Save this model</button>
      <span class="hint pool-out"></span>
    </div>`;
  div.querySelector(".pool-remove").onclick = ()=>{ div.remove(); renderAiAutoAssign(); };
  div.querySelector(".pool-test").onclick = (ev)=>testAiPoolRow(div, ev.currentTarget);
  div.querySelector(".pool-save").onclick = (ev)=>saveAiPoolRow(div, ev.currentTarget);
  div.querySelectorAll("input").forEach(i=>i.addEventListener("input", ()=>{
    div.dataset.dirty = "1"; div.dataset.tested = ""; aiRowStatus(div); renderAiAutoAssign();
  }));
  aiRowStatus(div);
  return div;
}
function renderAiPool(pool){
  const box = $("#aiPoolList"); if(!box) return;
  box.innerHTML = "";
  (pool||[]).forEach(e=>box.appendChild(aiPoolRow(e)));
  renderAiAutoAssign();
}

/* ---------------- Settings ---------------- */
function syncBeginnerModeLabel(){
  const bm = $("#beginnerModeToggle"), st = $("#beginnerModeState");
  if(st) st.textContent = "Internships & entry-level jobs only — " + (bm && bm.checked ? "ON" : "OFF");
}
async function onBeginnerModeChange(){
  /* Beginner mode saves IMMEDIATELY for the active profile (per-profile pref):
     flipping the switch must not wait for the Automation form's Save button,
     or the hint's promise is a lie and a stray Save reverts it silently. */
  const bm = $("#beginnerModeToggle"); if(!bm) return;
  const on = bm.checked; syncBeginnerModeLabel();
  bm.disabled = true;
  try{
    await api("/api/settings",{method:"POST",body:JSON.stringify({beginner_mode: on ? "true" : "false"})});
    if(state.settings) state.settings.beginner_mode = on ? "true" : "false";
    toast(on ? "Beginner mode ON — saved for this profile. New scans keep internships & entry-level jobs only; press Rediscover (Jobs view) for a clean beginner-only pool."
             : "Beginner mode OFF — saved for this profile.");
  }catch(e){
    bm.checked = !on; syncBeginnerModeLabel();
    toast("Beginner mode could not be saved: " + e.message, true);
  }
  bm.disabled = false;
}
async function loadSettings(){
  const s = await api("/api/settings"); state.settings = s;
  $$('#view-settings [name]').forEach(f=>{
    if(f.type==="password" || f.type==="checkbox" || f.type==="file") return;
    if(f.name in s) f.value = s[f.name] ?? "";
  });
  const am = document.querySelector('[name="automation_mode"]'); if(am) am.value = (s.automation_mode==="auto" ? "auto" : "hybrid");
  ["generation","document","matching","inbox"].forEach(a=>{
    const c = document.querySelector(`[name="agent_ai_${a}"]`); if(c) c.checked = s["agent_ai_"+a] !== "false";
  });
  const nc = document.querySelector('[name="notifications"]'); if(nc) nc.checked = s.notifications !== "false";
  const acs = document.querySelector('[name="auto_cloud_sync"]'); if(acs) acs.checked = s.auto_cloud_sync !== "false";
  const fas = document.querySelector('[name="form_autosubmit_enabled"]'); if(fas) fas.checked = s.form_autosubmit_enabled === "true";
  const bm = document.querySelector('[name="beginner_mode"]'); if(bm) bm.checked = s.beginner_mode === "true";
  syncBeginnerModeLabel();
  const ads = document.querySelector('[name="auto_discover_sources"]'); if(ads) ads.checked = s.auto_discover_sources !== "false";
  $$(".cf-tunnel-share").forEach(c=>{ c.checked = s.cloud_tunnel_share_profiles === "true"; c.disabled = !!(state.activeProfileId && state.activeProfileId !== "main"); });
  if(state.activeProfileId && state.activeProfileId !== "main"){
    /* Shared machine settings (AI models etc.) are main-managed: visible but
       not editable from another profile's console (the server enforces too). */
    ["ai_base_url","ai_model","reliefweb_appname","tesseract_cmd","form_browser_path","ocr_space_key","update_manifest_url","update_local_installer"].forEach(n=>{ const el=document.querySelector(`[name="${n}"]`); if(el) el.disabled=true; });
    document.querySelectorAll('input[name^="agent_ai_"],select[name^="ai_model_"]').forEach(el=>{ el.disabled=true; });
    const aiForm = document.querySelector('form[data-group="AI agents"]');
    if(aiForm) aiForm.querySelectorAll("button").forEach(b=>{ if(b.type!=="submit") b.disabled=true; });
  }
  const cs = $("#cloudStatus");
  if(cs){ const d = state.dash||{}; if(d.cloud_ready){ cs.className="pill green"; cs.textContent="Cloud-ready (Docker)"; }
    else { cs.className="pill grey"; cs.textContent="Local only — Dockerfile included"; } }
  $("#smtpPassState").textContent = s.smtp_pass_set ? "A password is saved — leave blank to keep it." : "No password saved yet.";
  const uc = $("#updateCurrent");
  if(uc && s.app_version){ uc.className = "pill violet"; uc.textContent = "v" + s.app_version; }
  if(s.app_version && !loadedAppVersion) loadedAppVersion = s.app_version;
  const gs = $("#gmailState");
  if(gs){ if(s.gmail_connected){ gs.className="pill green"; gs.textContent="Connected ✓ XOAUTH2"; }
    else { gs.className="pill grey"; gs.textContent="Not connected"; } }
  const gsec = $("#gmailSecretState");
  if(gsec) gsec.textContent = s.gmail_client_secret_set ? "A client secret is saved — leave blank to keep it." : "";
  const os_ = $("#ocrState");
  if(os_) os_.innerHTML = (s.ocr_available ? "✓ <b>OCR ready</b> — scanned CVs will be read. " : "OCR not ready yet. ") + 'Fastest setup: add a free OCR.space key below (online, nothing to install). Local alternative: Tesseract OCR + <span class="kbd">pip install pytesseract</span>.';
  const oss = $("#ocrSpaceState");
  if(oss) oss.textContent = s.ocr_space_key_set
    ? "A key is saved — leave blank to keep it. Online OCR is active when local Tesseract is absent (page images go to OCR.space only)."
    : "Free key: ocr.space. Only used when local Tesseract isn't installed — page images are then sent to OCR.space for reading (your originals stay local; nothing is sent without a key here).";
  const fbs = $("#formBrowserState");
  if(fbs){ const st = s.form_browser_status || {};
    fbs.innerHTML = (st.remote_headless
      ? "<b>Desktop-only:</b> ✦ Assist form needs the desktop app's interactive browser — on this server, complete handoffs manually via their links. "
      : (st.ready
        ? `✓ <b>Auto-configured:</b> ${esc(st.effective || "browser ready")} — form assist is ready, nothing to install or download. `
        : "<b>No browser detected yet</b> — install Google Chrome or Microsoft Edge (preinstalled on Windows), or set a path above. "))
      + "Set a path above only to override the auto-detected browser."; }
  const quitBtn = $("#quitAppBtn");
  if(quitBtn) quitBtn.style.display = s.server_mode ? "none" : "";
  $("#imapPassState").textContent = s.imap_pass_set ? "A password is saved — leave blank to keep it." : "No password saved yet.";
  const ss = $("#smtpStatus");
  if(ss){ if(s.email_configured){ ss.className="pill green"; ss.textContent="Configured ✓ sending enabled"; }
    else { ss.className="pill amber"; ss.textContent="Required — missing: "+((s.email_missing||[]).join(", ")||"SMTP settings"); } }
  renderAiPool(s.ai_models_pool || []);
  const ais = $("#aiStatus");
  if(ais){ if(s.ai_configured){ const ms=(s.ai_models_pool||[]).filter(e=>e.enabled).map(e=>e.model).join(", ");
      ais.className="pill green"; ais.textContent="AI connected · "+(ms||s.ai_model||""); }
    else { ais.className="pill grey"; ais.textContent="Local agents only"; } }
  try{
    const d = await api("/api/dashboard");
    $("#dbCounts").innerHTML = `<b style="color:var(--text)">Live counts from SQLite queries:</b> ${d.jobs_live ?? d.jobs_total} jobs available now (${d.jobs_total} found all-time) · ${d.apps_total} applications (${d.apps_submitted} sent) · ${d.documents} documents · ${d.responses} employer responses · ${d.handoffs_pending} pending handoffs · agent ${d.agent_enabled?"running":"paused"}. Last scan: ${esc(d.last_result||"never yet")}`;
  }catch(e){ const c=$("#dbCounts"); if(c) c.textContent="Could not load counts: "+e.message; }
  loadLinked();
  checkUpdates(); /* opening Settings auto-checks for updates (cached 1h) and surfaces the Upgrade button */
}
let updateCheckCache = null, lastUpdateCheckAt = 0, loadedAppVersion = null, _verTick = 0;
async function checkAppVersion(){
  /* An upgraded server keeps serving this old tab's in-memory JS until it
     reloads — detect the version change and refresh into the new UI. */
  if(!loadedAppVersion) return;
  try{
    const s = await api("/api/settings");
    if(s.app_version && s.app_version !== loadedAppVersion){
      toast("New JobPilot version (v" + s.app_version + ") is running — refreshing…");
      setTimeout(()=>location.reload(), 700);
    }
  }catch(e){}
}
function renderUpdateCheck(r){
  const out = $("#updateOut"), btn = $("#updateApplyBtn");
  updateCheckCache = r; if(r) lastUpdateCheckAt = Date.now();
  if(btn) btn.style.display = r && r.update_available ? "" : "none";
  if(!out) return;
  if(!r){ out.textContent = ""; return; }
  let t = `Current v${r.current}`;
  if(r.installer_supported === false) t += ` — ${r.detail || "Server deployment: update by redeploying (git pull + docker compose up -d --build), not the Windows installer."}`;
  else if(r.update_available) t += ` — ✓ v${r.latest} available!${r.local_installer ? " Installer: " + r.local_installer.split(/[\\/]/).pop() : " (forced automatic upgrade: will download & install now)"}`;
  else if(r.latest) t += ` — newest found v${r.latest} (you're up to date).`;
  else t += " — no newer installer found locally.";
  if(r.error) t += " ⚠ " + r.error;
  if(r.notes) t += " · " + r.notes;
  out.textContent = t;
}
async function checkUpdates(force){
  /* Auto-called when Settings opens: reuse a fresh (<1h) result instead of
     hitting the release API on every visit; the Check button forces (it
     passes the click event, which is truthy). */
  if(!force && updateCheckCache && Date.now() - lastUpdateCheckAt < 3600000){ renderUpdateCheck(updateCheckCache); return; }
  const out = $("#updateOut"); if(out) out.textContent = "Checking for updates…";
  try{ renderUpdateCheck(await api("/api/updates/check")); }
  catch(e){ if(out) out.textContent = "✕ " + e.message; }
}
async function runCleanup(btn){
  const old = btn ? btn.innerHTML : "";
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Cleaning…'; }
  try{
    const r = await api("/api/agent/cleanup",{method:"POST",body:"{}"});
    toast(r.items ? `Cleanup done — removed ${r.items} artefact(s), freed ~${(r.bytes/1048576).toFixed(1)} MB` : "Cleanup done — nothing to remove, already tidy");
  }catch(e){ toast(e.message,true); }
  if(btn){ btn.disabled = false; btn.innerHTML = old; }
}
async function applyUpdate(){
  if(updateCheckCache && updateCheckCache.update_available &&
     !confirm(`Upgrade JobPilot AI to v${updateCheckCache.latest}?\n\nThe installer will open, this app will close, your data is kept, and the upgraded app will reopen with a success message.`)) return;
  const out = $("#updateOut"); if(out) out.textContent = "Preparing upgrade…";
  try{
    const r = await api("/api/updates/apply",{method:"POST",body:"{}"});
    if(out) out.textContent = (r.applied ? "✓ " : "") + (r.detail || "");
    toast(r.detail || "Upgrade started", !r.applied);
  }catch(e){ if(out) out.textContent = "✕ " + e.message; toast(e.message,true); }
}
async function gmailConnect(){
  const out = $("#gmailOut");
  const val = n => { const f = document.querySelector(`#view-settings [name="${n}"]`); return f ? f.value.trim() : ""; };
  try{
    if(out) out.textContent = "Preparing Google consent… (save email settings first if you just typed the client ID/secret)";
    const r = await api("/api/gmail/auth-url",{method:"POST",body:JSON.stringify({
      gmail_client_id: val("gmail_client_id"), gmail_client_secret: val("gmail_client_secret"),
      smtp_user: val("smtp_user"), smtp_from: val("smtp_from")})});
    window.open(r.url, "_blank");
    if(out) out.textContent = "Google consent opened in a new tab — approve there, then return here. Status updates after saving/refreshing Settings."
      + (r.remote ? ` Remote server: register this exact redirect URI on a Web application OAuth client first: ${r.redirect_uri}` : "");
    toast("Complete the Google consent in the new tab");
  }catch(e){ if(out) out.textContent = "✕ "+e.message; toast(e.message,true); }
}
async function gmailDisconnect(){
  const out = $("#gmailOut");
  try{ await api("/api/gmail/disconnect",{method:"POST",body:"{}"});
    if(out) out.textContent = "Gmail disconnected — app-password sending (if configured) still applies.";
    toast("Gmail disconnected"); loadSettings(); refreshDashMeta();
  }catch(e){ toast(e.message,true); }
}
let srcCandidates = [];
async function discoverSources(){
  const out = $("#srcDiscoverNote"), box = $("#srcCandidates");
  const old = out ? out.textContent : "";
  if(out) out.textContent = "Discovering and live-checking sources — this can take a minute…";
  try{
    const r = await api("/api/sources/discover-ai",{method:"POST",body:"{}"});
    srcCandidates = r.candidates || [];
    if(box) box.innerHTML = srcCandidates.length ? srcCandidates.map((c,i)=>`
      <label style="display:flex;gap:8px;align-items:flex-start;padding:7px 0;border-bottom:1px solid var(--line)">
        <input type="checkbox" data-src="${i}" ${c.valid?"checked":"disabled"} style="margin-top:3px;flex:none">
        <span><b>${esc(c.name||c.url)}</b> <span class="pill ${c.valid?"green":"red"}">${c.valid?"Live ✓":"Not usable"}</span><br>
        <span class="hint">${esc(c.url)} · ${esc(c.kind)} · ${esc(c.detail||"")}${c.sample_titles&&c.sample_titles.length?"<br>Sample listings: "+esc(c.sample_titles.slice(0,3).join(" · ")):""}${c.reason?"<br>"+esc(c.reason):""}</span></span>
      </label>`).join("") + `<div class="mt"><button class="btn sm" type="button" id="srcAddBtn">Add selected sources</button></div>`
      : '<span class="hint">No new sources found this time — update your profile targets and retry.</span>';
    const addBtn = $("#srcAddBtn"); if(addBtn) addBtn.onclick = addSelectedSources;
    if(out) out.textContent = `Found ${srcCandidates.length} candidate(s) via ${r.source||"discovery"} — tick the live ones and add them.`;
  }catch(e){ if(out) out.textContent = old; toast(e.message,true); }
}
async function addSelectedSources(){
  const chosen = $$("#srcCandidates input[data-src]:checked").map(el=>{ const c = srcCandidates[+el.dataset.src]; return {name:c.name, url:c.url, kind:c.kind}; });
  if(!chosen.length){ toast("Select at least one live source", true); return; }
  try{
    const r = await api("/api/sources/add-custom",{method:"POST",body:JSON.stringify({sources:chosen})});
    toast(`Added ${(r.added||[]).length} source(s)` + ((r.skipped||[]).length ? ` · skipped ${(r.skipped||[]).length}` : "") + " — effective next scan");
    loadSettings();
  }catch(e){ toast(e.message,true); }
}
async function testAI(){
  const out = $("#aiTestOut"); if(out) out.textContent = "Testing… save settings first if you just typed a key.";
  try{ const r = await api("/api/ai/test",{method:"POST",body:"{}"});
    if(out) out.textContent = "✓ Connected — model replied: "+r.reply + (r.detail ? " · "+r.detail : "");
    toast("AI connection OK ("+r.model+")");
  }catch(e){ if(out) out.textContent = "✕ "+e.message; toast(e.message,true); }
}

/* ---------------- Account, wizard, notifications, blockers ---------------- */
let acctHasPass = false;
async function loadAccountMeta(){
  try{
    const a = await api("/api/account"); acctHasPass = !!a.has_password; userHasAvatar = !!a.has_avatar;
    const nm = $("#acctName"); if(nm) nm.value = a.name||"";
    const em = $("#acctEmail"); if(em) em.value = a.email||"";
    const lk = $("#acctLock"); if(lk) lk.checked = !!a.require_lock;
    const st = $("#accountState"); if(st){ st.className = a.has_password ? "pill green" : "pill grey";
      st.textContent = a.has_password ? "Password protected" : "No password set"; }
    if(a.has_avatar){
      const src = "/api/account/avatar?t="+Date.now();
      const ia = $("#accountAvatar"); if(ia){ ia.src = src; ia.style.display = ""; }
      const bl = $("#brandLogo"); if(bl) bl.innerHTML = `<img src="${src}" alt="Your profile picture" title="Your profile picture">`;
      const wp = $("#wizAvatarPrev"); if(wp){ wp.src = src; wp.style.display = ""; }
    }
    return a;
  }catch(e){ return null; }
}
async function uploadAvatarFile(file){
  if(!file) return;
  // Resize large phone photos to max 512px JPEG in-browser so any
  // size/format the browser can decode uploads reliably.
  let blob = file, fname = file.name || "avatar.jpg";
  try{
    const bmp = await createImageBitmap(file).catch(()=>null);
    if(bmp){
      const scale = Math.min(1, 512 / Math.max(bmp.width, bmp.height));
      const cv = document.createElement("canvas");
      cv.width = Math.max(1, Math.round(bmp.width * scale));
      cv.height = Math.max(1, Math.round(bmp.height * scale));
      cv.getContext("2d").drawImage(bmp, 0, 0, cv.width, cv.height);
      const out = await new Promise(res=>cv.toBlob(res, "image/jpeg", 0.88));
      if(out){ blob = out; fname = "avatar.jpg"; }
    }
  }catch(e){ /* fall back to the original file */ }
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let bin = ""; const CH = 0x8000;
  for(let i=0;i<bytes.length;i+=CH) bin += String.fromCharCode(...bytes.subarray(i,i+CH));
  const r = await api("/api/account/avatar",{method:"POST",body:JSON.stringify({filename:fname, content_b64:btoa(bin)})});
  toast("Profile picture saved");
  loadAccountMeta();
  return r;
}
async function saveSettingsForm(form){
  const fd = new FormData(form); const body = {};
  for(const [k,v] of fd.entries()){ if(v!=="" || ["smtp_host","imap_host","ai_base_url","cloud_url","update_manifest_url","update_local_installer","tesseract_cmd","form_browser_path","career_pages","email_signature","reliefweb_appname"].includes(k)) body[k]=v; }
  form.querySelectorAll('input[name^="agent_ai_"]').forEach(c=>{ body[c.name] = c.checked ? "true" : "false"; });
  if(form.dataset.group === "AI agents") body.ai_models_pool = JSON.stringify(collectAiPool());
  const nc = form.querySelector('[name="notifications"]'); if(nc) body.notifications = nc.checked ? "true" : "false";
  const acs = form.querySelector('[name="auto_cloud_sync"]'); if(acs) body.auto_cloud_sync = acs.checked ? "true" : "false";
  const fas = form.querySelector('[name="form_autosubmit_enabled"]'); if(fas) body.form_autosubmit_enabled = fas.checked ? "true" : "false";
  const bm = form.querySelector('[name="beginner_mode"]'); if(bm) body.beginner_mode = bm.checked ? "true" : "false";
  const ads = form.querySelector('[name="auto_discover_sources"]'); if(ads) body.auto_discover_sources = ads.checked ? "true" : "false";
  const btn = form.querySelector('button[type="submit"]');
  const old = btn ? btn.innerHTML : "";
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Saving…'; }
  try{
    await api("/api/settings",{method:"POST",body:JSON.stringify(body)});
    toast("Saved: " + (form.dataset.group || "settings"));
    loadSettings(); refreshDashMeta();
  }catch(err){ toast(err.message,true); }
  if(btn){ btn.disabled = false; btn.innerHTML = old; }
}

/* ---- linked machines: admin inspection + remote fixes ---- */
let linkedState = {accounts: [], admin_token_set: false};
async function loadLinked(){
  try{ const r = await api("/api/linked"); linkedState = r; renderLinked(); }catch(e){}
}
function renderLinked(){
  const st = $("#linkAdminState");
  if(st){ st.className = linkedState.admin_token_set ? "pill green" : "pill grey";
    st.textContent = linkedState.admin_token_set ? "Admin token active ✓" : "No admin token"; }
  const box = $("#linkedList"); if(!box) return;
  if(!linkedState.accounts.length){
    box.innerHTML = `<div class="empty"><b>No linked machines yet</b>Add the other machine's JobPilot address + the admin token generated on it (its Settings → Linked machines card, top half).</div>`;
    return;
  }
  box.innerHTML = linkedState.accounts.map(a=>linkedCardHtml(a)).join("");
}
function linkedCardHtml(a){
  const c = a.cached || {}; const s = c.summary || {}; const cnt = s.counts || {};
  const ag = s.agent || {}; const rd = s.readiness || {}; const tun = rd.tunnel || {};
  const issues = s.issues || [];
  const pill = c.ok ? '<span class="pill green">Online ✓</span>' : (c.at ? '<span class="pill amber">Offline / error</span>' : '<span class="pill grey">Not checked yet</span>');
  let body = "";
  if(c.ok && s.kind){
    const emailLine = rd.email_configured ? "Email ✓ configured" : ("Email ✗ missing: " + ((rd.email_missing||[]).join(", ") || "SMTP settings"));
    const aiLine = rd.ai_configured ? ("AI ✓ " + Object.entries(rd.ai_agents||{}).map(([k,v])=>k+": "+v).join("; ")) : "AI ✗ local rules only";
    const profs = (s.profiles||[]).map(p=>esc(p.label||p.full_name||p.id)+(p.active?" (active)":"")).join(", ");
    body = `
      <div class="hint" style="font-size:13px;line-height:1.55">
        <b style="color:var(--text)">${cnt.jobs_live ?? "—"} live jobs</b> · ${cnt.strong_matches ?? "—"} strong matches · ${cnt.apps_submitted ?? "—"} sent / ${cnt.apps_total ?? "—"} prepared · ${cnt.awaiting_approval ?? "—"} awaiting · ${cnt.responses ?? "—"} responses · ${cnt.interviews ?? "—"} interviews · ${cnt.offers ?? "—"} offers<br>
        Agent: <b style="color:var(--text)">${ag.enabled ? (ag.scanning ? "SCANNING now" : "running, idle") : "PAUSED"}</b> · last scan ${esc(fmtAt(ag.last_scan_at)||"never")} · version ${esc(s.app_version||"?")}<br>
        ${esc((ag.last_result||"").slice(0,260))}<br>
        Readiness: ${emailLine} · ${aiLine} · Tunnel: ${tun.running ? ("running ("+esc(tun.public_url||tun.mode||"")+")") : "OFF"} · IMAP ${rd.imap_configured?"✓":"✗"} · Gmail ${rd.gmail_connected?"✓":"✗"}<br>
        Profile: ${esc((s.profile||{}).full_name||"")} · targets: ${esc((s.profile||{}).target_titles||"—")} · profiles on that machine: ${profs||"—"}
      </div>
      ${issues.length ? `<div class="mt"><b>Needs fixing there:</b>${issues.map(i=>`<div class="checkitem"><span style="color:var(--amber)">!</span><span><b>${esc(i.title||"")}</b> <span class="muted">${esc(i.detail||"")}</span></span></div>`).join("")}</div>` : ""}
      ${(s.recent_activity||[]).length ? `<div class="mt"><b>Recent activity there:</b>${s.recent_activity.slice(0,5).map(x=>`<div class="hint">· ${esc(fmtAt(x.created_at)||"")} <b>${esc(x.title||"")}</b> ${esc((x.detail||"").slice(0,140))}</div>`).join("")}</div>` : ""}
      <div class="mt" style="display:flex;gap:7px;flex-wrap:wrap;align-items:center">
        <button class="btn ghost sm" type="button" onclick="linkedAction('${esc(a.id)}','scan')">▶ Start scan now</button>
        <button class="btn ghost sm" type="button" onclick="linkedAction('${esc(a.id)}','rescore')">↻ Rescore jobs</button>
        <button class="btn ghost sm" type="button" onclick="linkedAction('${esc(a.id)}','${ag.enabled?"agent-pause":"agent-start"}')">${ag.enabled?"⏸ Pause agent":"▶ Start agent"}</button>
        <button class="btn ghost sm" type="button" onclick="linkedAction('${esc(a.id)}','${tun.running?"tunnel-stop":"tunnel-start"}')">${tun.running?"Stop tunnel":"Start tunnel"}</button>
        <button class="btn ghost sm" type="button" onclick="linkedAction('${esc(a.id)}','check-update')">Check for update</button>
      </div>
      <div class="mt" style="display:flex;gap:7px;flex-wrap:wrap;align-items:center">
        <input class="inp" id="linkUpg-${esc(a.id)}" style="flex:1;min-width:260px" placeholder="Optional: Setup.exe URL to ship (e.g. GitHub Release) — blank = use that machine's update source">
        <button class="btn sm" type="button" onclick="linkedShipUpgrade('${esc(a.id)}')">⬆ Ship upgrade &amp; install remotely</button>
      </div>
      <p class="hint mt">Remote actions run with that machine's admin token — no physical visit needed. An install closes that app, installs silently (data kept) and reopens it upgraded; it will show Offline until it is back (a minute or two).</p>`;
  } else if(c.at){
    body = `<p class="hint">Last check ${esc(fmtAt(c.at)||"")} — <span style="color:var(--amber)">${esc(c.error||"unreachable")}</span></p>`;
  }
  return `<div class="card" style="border-color:#2b4a7d">
    <div class="row-between"><div><b>${esc(a.name||a.url)}</b> <span class="muted">${esc(a.url)}</span></div>
    <span style="display:flex;gap:6px;align-items:center">${pill}
      <button class="btn ghost sm" type="button" onclick="linkedAction('${esc(a.id)}','refresh')">↻ Refresh</button>
      <button class="btn danger sm" type="button" onclick="removeLinked('${esc(a.id)}','${esc(a.name||"").replace(/'/g,"")}')">Remove</button></span></div>
    <div class="mt">${body}</div></div>`;
}
async function linkedAction(id, action){
  const msg = $("#linkMsg"); if(msg) msg.textContent = "Working on that machine…";
  try{
    if(action === "refresh"){
      const r = await api("/api/linked/"+id+"/refresh",{method:"POST",body:"{}"});
      linkedState.accounts = r.accounts; renderLinked(); if(msg) msg.textContent = "";
      return;
    }
    const r = await api("/api/linked/"+id+"/"+action,{method:"POST",body:"{}"});
    linkedState.accounts = r.accounts; renderLinked();
    toast("Remote action done on linked machine: " + action);
  }catch(e){ toast(e.message, true); if(msg) msg.textContent = e.message; }
  loadLinked();
}
async function linkedShipUpgrade(id){
  const inp = document.getElementById("linkUpg-"+id);
  const url = inp ? inp.value.trim() : "";
  if(!confirm("Ship an upgrade to that machine now? It will download + silently install (its data is kept), close, and reopen upgraded. The linked machine shows as offline until it returns.")) return;
  try{
    const r = await api("/api/linked/"+id+"/install-update",{method:"POST",body:JSON.stringify(url?{installer_url:url}:{})});
    linkedState.accounts = r.accounts; renderLinked();
    toast("Upgrade shipped — that machine is installing now and will reopen upgraded.");
  }catch(e){ toast(e.message, true); loadLinked(); }
}
async function removeLinked(id, name){
  if(!confirm("Remove linked machine "+name+"? Its admin token is deleted from this machine (generate a new one there later to re-link).")) return;
  try{ const r = await api("/api/linked/"+id,{method:"DELETE"}); linkedState.accounts = r.accounts; renderLinked(); }
  catch(e){ toast(e.message, true); }
}
async function addLinked(){
  const body = {name: (($("#linkName")||{}).value||"").trim(), url: (($("#linkUrl")||{}).value||"").trim(), token: (($("#linkToken")||{}).value||"").trim()};
  const msg = $("#linkMsg");
  if(!body.url || !body.token){ toast("Enter the linked machine's address AND the admin token generated on it.", true); return; }
  if(msg) msg.textContent = "Adding + testing…";
  try{
    const r = await api("/api/linked",{method:"POST",body:JSON.stringify(body)});
    linkedState.accounts = r.accounts; renderLinked();
    const tk = $("#linkToken"); if(tk) tk.value = "";
    const added = r.added || {};
    toast(added.cached && added.cached.ok ? "Linked machine is ONLINE — diagnostics loaded below." :
      "Machine saved but not reachable right now (" + (((added.cached||{}).error)||"offline") + ") — Refresh later or check its tunnel/address.");
    if(msg) msg.textContent = "";
  }catch(e){ toast(e.message, true); if(msg) msg.textContent = e.message; }
}
async function genAdminToken(){
  if(!confirm("Generate a NEW admin token for this machine? Any previous token stops working immediately — machines linked with the old token must be re-added with the new one.")) return;
  try{
    const r = await api("/api/linked/admin-token",{method:"POST",body:JSON.stringify({action:"generate"})});
    const out = $("#linkAdminTokenOut");
    if(out){ out.style.display = ""; out.value = r.token || ""; out.focus(); out.select(); }
    linkedState.admin_token_set = true; renderLinked();
    toast("New admin token generated — shown once below. Copy it NOW and send it privately to the linked machine's admin.");
  }catch(e){ toast(e.message, true); }
}
async function revokeAdminToken(){
  if(!confirm("Revoke this machine's admin token? Linked admins lose remote access to this machine immediately.")) return;
  try{
    await api("/api/linked/admin-token",{method:"POST",body:JSON.stringify({action:"revoke"})});
    const out = $("#linkAdminTokenOut"); if(out){ out.style.display = "none"; out.value = ""; }
    linkedState.admin_token_set = false; renderLinked();
    toast("Admin token revoked.");
  }catch(e){ toast(e.message, true); }
}

/* ---- notifications panel ---- */
let notifSeen = new Set(), notifSeeded = false;
function kindToView(kind){
  return {"scan":"applications","email":"applications","apply":"applications","followup":"applications",
          "handoff":"handoffs","inbox":"inbox","ai":"settings","document":"vault","profile":"profile",
          "agent":"overview","blocker":"overview","account":"settings","test":"overview","update":"settings"}[kind] || "overview";
}
async function checkNewNotifications(){
  try{
    const acts = await api("/api/activity");
    if(!notifSeeded){ acts.forEach(a=>notifSeen.add(a.id)); notifSeeded = true; return; }
    for(const a of acts){
      if(notifSeen.has(a.id)) continue;
      notifSeen.add(a.id);
      if(["scan","email","inbox","update"].includes(a.kind) && "Notification" in window && Notification.permission === "granted"){
        try{ new Notification(a.title, {body: a.detail || "", icon: location.origin + (userHasAvatar ? "/api/account/avatar" : "/jobpilot-avatar.png")}); }catch(e){}
      }
    }
  }catch(e){}
}
async function fetchNotifications(){
  const panel = $("#notifPanel"); if(!panel) return;
  try{
    const acts = await api("/api/activity");
    const perm = ("Notification" in window) ? Notification.permission : "unsupported";
    panel.innerHTML = `<div class="row-between mb"><h3>Notifications</h3>
      <div style="display:flex;gap:7px">${perm!=="granted" && perm!=="unsupported" ? '<button class="btn ghost sm" onclick="enableBrowserNotif()">Enable browser alerts</button>' : ""}
      <button class="btn ghost sm" onclick="markAllRead()">Mark all read</button></div></div>`
      + (acts.length ? acts.slice(0,15).map(a=>`
        <div class="act"><img class="notif-av" src="${userHasAvatar ? "/api/account/avatar" : "/jobpilot-avatar.png"}" alt=""><div style="flex:1"><b style="font-size:13px">${esc(a.title)}</b>
        <div class="muted">${esc(a.detail||"")}</div><small>${fmtAt(a.created_at)}${a.is_read?"":" · unread"}</small></div>
        <button class="btn ghost sm" onclick="reviewNotif('${kindToView(a.kind)}')">Review</button></div>`).join("")
        : `<p class="hint">No notifications yet. Completed scans, sent applications and employer replies will appear here with a Review button.</p>`);
  }catch(e){ panel.innerHTML = `<p class="hint">${esc(e.message)}</p>`; }
}
function toggleNotifPanel(force){
  const panel = $("#notifPanel"); if(!panel) return;
  const show = force!==undefined ? force : panel.style.display === "none";
  panel.style.display = show ? "" : "none";
  if(show){ $("#agentPanel").style.display = "none"; fetchNotifications(); }
}
async function markAllRead(){ await api("/api/activity/read",{method:"POST",body:"{}"}).catch(()=>{}); refreshDashMeta(); fetchNotifications(); }
async function reviewNotif(view){
  await markAllRead().catch(()=>{});
  $("#notifPanel").style.display = "none";
  go(view);
  if(view === "settings"){ /* update notifications land on the upgrade wizard itself */
    setTimeout(()=>{ const c = $("#appUpdatesCard"); if(c) c.scrollIntoView({behavior:"smooth", block:"start"});
      checkUpdates(true); }, 250);
  }
}
async function enableBrowserNotif(){
  if(!("Notification" in window)){ toast("Browser notifications not supported here — in-app + Windows toasts still work.", true); return; }
  const p = await Notification.requestPermission();
  toast(p === "granted" ? "Browser alerts on — you'll get a notification for completed scans, sends and replies." : "Browser alerts not granted (in-app bell still works).");
  fetchNotifications();
}

/* ---- blockers ---- */
async function renderBlockers(){
  const card = $("#blockersCard"); if(!card) return;
  try{
    const bs = await api("/api/blockers");
    if(!bs.length){ card.style.display = "none"; card.innerHTML = ""; return; }
    card.style.display = "";
    card.innerHTML = `<div class="row-between mb"><h3>⚠ Blockers needing you</h3><span class="pill red">${bs.length} active</span></div>`
      + bs.map(b=>`<div class="checkitem"><span style="color:var(--red)">●</span>
        <div style="flex:1"><b>${esc(b.title)}</b><div class="muted">${esc(b.detail||"")}</div><div class="mt" id="fix-${b.id}"></div></div>
        <div style="display:flex;gap:7px;flex:none;flex-wrap:wrap">${b.fix!=="none"?`<button class="btn ghost sm" onclick="suggestFix('${b.id}')">✦ AI suggest fix</button>`:""}<button class="btn ghost sm" onclick="go('${esc(b.view)}')">Review</button></div></div>`).join("")
      + `<p class="hint mt">“AI suggest fix” proposes a solution — nothing is applied until you click Approve.</p>`;
  }catch(e){}
}
async function suggestFix(id){
  const slot = document.getElementById("fix-"+id);
  if(slot) slot.innerHTML = '<span class="hint"><span class="spin"></span> Agent is thinking…</span>';
  try{
    const prop = await api(`/api/blockers/${id}/ai-fix`,{method:"POST",body:"{}"});
    window._lastProposal = {id, prop};
    if(slot) slot.innerHTML = `<div class="hint" style="background:#0a1120;border:1px solid var(--line);border-radius:11px;padding:10px 12px">
      <b style="color:var(--text)">Suggested fix (${prop.via==="ai"?"AI agent":"local rules"})</b><br>${esc(prop.summary)}
      <div class="mt" style="display:flex;gap:7px"><button class="btn sm" onclick="applyFix('${id}')">Approve &amp; apply fix</button>
      <button class="btn ghost sm" onclick="document.getElementById('fix-${id}').innerHTML=''">Dismiss</button></div></div>`;
  }catch(e){ if(slot) slot.textContent = e.message; }
}
async function applyFix(id){
  const p = (window._lastProposal||{}).prop; if(!p){ toast("Ask for a suggestion first.", true); return; }
  try{
    const r = await api(`/api/blockers/${id}/apply-fix`,{method:"POST",body:JSON.stringify({proposal:p})});
    toast(r.detail || "Fix applied");
    renderBlockers(); loadSettings(); refreshDashMeta();
    if(state.view === "overview") loadOverview();
  }catch(e){ toast(e.message,true); }
}

/* ---- Cloudflare connect (wizard step 6 + Settings card) ---- */
let cfPollTimer = null;
function updateCloudUI(st){
  if(!st) return;
  const pill = $("#cloudStatus");
  let txt, cls = "pill grey";
  if(!st.installed) txt = "cloudflared not installed";
  else if(st.running && st.mode==="named"){ txt = "Named tunnel live"; cls = "pill green"; }
  else if(st.running && st.mode==="quick"){ txt = "Quick tunnel live (temporary)"; cls = "pill amber"; }
  else if(st.logged_in){ txt = "Connected to Cloudflare"; cls = "pill green"; }
  else txt = "Local only — no Cloudflare sign-in";
  if(pill){ pill.className = cls; pill.textContent = txt; }
  const detail = st.server_managed ? (st.disabled_reason || "Tunnel managed by this server's deployment (Cloudflare Tunnel → your subdomain).")
    : !st.installed ? "cloudflared downloads automatically (one-time ~50 MB) the first time you start a tunnel or sign in — nothing to install manually."
    : st.running ? `Tunnel running (${st.mode}) via ${st.cloudflared_path || "cloudflared"}.`
    : st.login_running ? "Sign-in started — complete it in the browser window cloudflared opened, then this updates automatically…"
    : st.logged_in ? "Signed in to Cloudflare ✓ — create your named tunnel below, or use a Quick Tunnel."
    : "Not signed in. Quick Tunnel needs no account; Named Tunnel needs your free Cloudflare sign-in (button 1).";
  $$(".cf-status").forEach(el=>{ el.innerHTML = `<b style="color:var(--text)">Cloudflare:</b> ${esc(detail)}`; });
  $$(".cf-url").forEach(el=>{
    el.innerHTML = st.public_url
      ? `🌐 Public URL: <a href="${esc(st.public_url)}" target="_blank" rel="noopener"><b>${esc(st.public_url)}</b></a> <span class="muted">(sign in with your JobPilot password)</span>`
      : (st.cloud_url ? `Your named URL will be <b>${esc(st.cloud_url)}</b> once the tunnel is running.` : "");
    if(st.manual_cname) el.innerHTML += `<br>⚠ Manual DNS needed: add a <b>CNAME</b> record for your hostname pointing to <span class="kbd">${esc(st.manual_cname)}</span> at your DNS provider (DuckDNS/free subdomain works), then Start tunnel.`;
  });
  $$(".cf-login-btn").forEach(b=>{ b.textContent = st.logged_in ? "✓ Signed in to Cloudflare" : "1 · Sign in to Cloudflare (free account)"; b.disabled = !!st.logged_in || !!st.server_managed; });
  $$(".cf-quick-btn,.cf-run-btn,.cf-setup-btn").forEach(b=>{ b.disabled = !!st.running || !!st.server_managed; });
  $$(".cf-stop-btn").forEach(b=>{ b.disabled = !st.running || !!st.server_managed; });
}
async function refreshCloudStatus(){
  try{ const st = await api("/api/cloud/status"); updateCloudUI(st); return st; }catch(e){ return null; }
}
function cfPollStart(){
  if(cfPollTimer) clearInterval(cfPollTimer);
  let tries = 0;
  cfPollTimer = setInterval(async ()=>{
    const st = await refreshCloudStatus();
    if((st && st.logged_in) || ++tries > 40){ clearInterval(cfPollTimer); cfPollTimer = null;
      if(st && st.logged_in) toast("Connected to Cloudflare ✓ — now create your tunnel below."); }
  }, 3000);
}
async function cfAction(path, body, btn){
  const old = btn ? btn.innerHTML : "";
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Working…'; }
  try{
    const st = await api(path,{method:"POST",body:JSON.stringify(body||{})});
    updateCloudUI(st);
    if(st && st.already_running) toast("A tunnel is already running"+(st.public_url?(" — "+st.public_url):"")+". Stop it first to switch.", true);
    return st;
  }catch(e){ toast(e.message,true); refreshCloudStatus(); return null; }
  finally{ if(btn){ btn.disabled = false; btn.innerHTML = old; } }
}
function cfRootOf(btn){ return btn ? btn.closest("[data-cf-root]") : null; }
function wireCloudButtons(){
  $$(".cf-login-btn").forEach(b=>b.onclick = async e=>{ await cfAction("/api/cloud/login/start", {}, b); toast("cloudflared sign-in opened in your browser — choose your Cloudflare account there."); cfPollStart(); });
  $$(".cf-setup-btn").forEach(b=>b.onclick = async e=>{
    const root = cfRootOf(b);
    const hostname = root ? root.querySelector(".cf-domain").value.trim() : "";
    const name = (root && root.querySelector(".cf-name").value.trim()) || "jobpilot";
    if(!hostname){ toast("Enter your subdomain hostname first (e.g. jobpilot.yourdomain.com).", true); return; }
    const st = await cfAction("/api/cloud/named/setup", {name, hostname}, b);
    if(st && st.warning) toast(st.warning, true);
    else if(st) toast("Named tunnel created and routed ✓ — now click Start named tunnel.");
  });
  $$(".cf-run-btn").forEach(b=>b.onclick = async e=>{ const st = await cfAction("/api/cloud/named/run", {}, b); if(st) toast("Named tunnel running ✓"); });
  $$(".cf-quick-btn").forEach(b=>b.onclick = async e=>{
    const st = await cfAction("/api/cloud/quick/start", {}, b);
    if(st && st.public_url) toast("Quick Tunnel live: " + st.public_url + " (temporary — changes on restart, sign in with your password)");
  });
  $$(".cf-stop-btn").forEach(b=>b.onclick = async e=>{ await cfAction("/api/cloud/stop", {}, b); });
  $$(".cf-tunnel-share").forEach(c=>{ c.onchange = async e=>{ try{ await api("/api/settings",{method:"POST",body:JSON.stringify({cloud_tunnel_share_profiles: c.checked ? "true" : "false"})}); toast(c.checked ? "Cloud tunnel will be shared with profiles that have none of their own." : "Cloud tunnel sharing off — each profile uses only its own tunnel."); refreshCloudStatus(); }catch(err){ toast(err.message,true); c.checked = !c.checked; } }; });
}

/* ---- setup wizard ---- */
let wizStep = 1;
/* Profile mode (v1.1.38): a newly added profile is a standalone account like
   the main one, so it runs the SAME wizard scoped to itself — its own
   password step (only when it has none yet), CV parsing, essentials and its
   own email (SMTP/IMAP). Shared account steps are skipped entirely: main
   account & security (1, unless the password sub-step is needed), AI model
   connection (2 — models are account-wide, never duplicated) and the
   Cloudflare connect step (7 — the tunnel is account-wide). */
let wizProfileMode = false, _wizHasPw = true, _wizProfileId = "";
function wizStepList(){
  if(!wizProfileMode) return [1,2,3,4,5,6,7];
  return _wizHasPw ? [3,4,5,6] : [1,3,4,5,6];
}
const WIZ_LABELS = ["Account & security","Connect an AI model","CV auto-complete","Career profile essentials","Email sending (SMTP)","Optional extras","Connect & start"];
function openWizard(profileMode, opts){
  const ov = $("#wizardOverlay"); if(!ov) return;
  wizProfileMode = !!profileMode;
  _wizHasPw = !!(opts && opts.hasPassword);
  _wizProfileId = (opts && opts.profileId) || state.activeProfileId || "";
  const t = $("#wizTitle"); if(t) t.textContent = wizProfileMode ? "Set up this profile account" : "Set up JobPilot AI";
  const p = $("#wizPill"); if(p) p.textContent = wizProfileMode ? "New profile setup" : "First-run setup";
  /* Shared AI fields on the extras step: hidden (never duplicated) per profile */
  ["wAiBase","wAiModel","wAiKey"].forEach(id=>{
    const e = document.getElementById(id), f = e && e.closest(".field");
    if(f) f.style.display = wizProfileMode ? "none" : "";
  });
  ov.style.display = "grid"; wizStep = wizStepList()[0]; showWizStep(); prefillWizard(); loadWizPresets();
}
async function prefillWizard(){
  try{
    const a = await api("/api/account");
    if(a.name) $("#wName").value = a.name; if(a.email) $("#wEmail").value = a.email;
    const p = await api("/api/profile");
    if(wizProfileMode){
      /* This person's own identity, never the main account's */
      $("#wName").value = p.full_name || ""; $("#wEmail").value = p.email || "";
    }
    const set = (id,v)=>{ const e=$(id); if(e && v) e.value=v; };
    set("#wLocation", p.location); set("#wSkills", p.skills); set("#wTargets", p.target_titles);
    set("#wSummary", p.summary); set("#wExperience", p.experience); set("#wEducation", p.education);
    set("#wCountry", p.home_country); if(p.apply_scope) $("#wScope").value = p.apply_scope;
    const s = await api("/api/settings");
    set("#wSmtpHost", s.smtp_host); if(s.smtp_port) $("#wSmtpPort").value = s.smtp_port;
    set("#wSmtpFrom", s.smtp_from); set("#wSmtpUser", s.smtp_user); if(s.smtp_tls) $("#wSmtpTls").value = s.smtp_tls;
    set("#wImapHost", s.imap_host); set("#wImapUser", s.imap_user);
    set("#wAiBase", s.ai_base_url); set("#wAiModel", s.ai_model);
    const pool0 = (s.ai_models_pool||[])[0];
    if(pool0){ const b2=$("#wAiBase2"), m2=$("#wAiModel2"), k2=$("#wAiKey2");
      if(b2) b2.value=pool0.base_url||""; if(m2) m2.value=pool0.model||"";
      if(k2 && pool0.api_key_set) k2.placeholder="Saved — leave blank to keep"; }
    if(a.has_password) $("#wPass").placeholder = "Leave blank to keep your password";
  }catch(e){}
}
function showWizStep(){
  const list = wizStepList(), idx = Math.max(0, list.indexOf(wizStep)), last = idx === list.length-1;
  $$(".wiz-step").forEach(s=>{ s.style.display = (+s.dataset.step === wizStep) ? "" : "none"; });
  if(wizStep===1){
    /* Step 1 doubles as the new profile's own-password step in profile mode */
    const av = $("#wizAvatarBlock"), lf = $("#wizLockField"), tt = $("#wizStep1Title");
    if(av) av.style.display = wizProfileMode ? "none" : "";
    if(lf) lf.style.display = wizProfileMode ? "none" : "";
    if(tt) tt.innerHTML = wizProfileMode ? 'This profile\'s own account &amp; password <span class="pill red">Mandatory</span>' : '1 · Account &amp; security <span class="pill red">Mandatory</span>';
  }
  $("#wizStepLabel").textContent = `Step ${idx+1} of ${list.length} — ${WIZ_LABELS[wizStep-1]}${(wizStep===1||wizStep===4) ? " (mandatory)" : (wizStep===5 ? " (mandatory to send)" : " (optional)")}`;
  $("#wizBar").style.width = ((idx+1)/list.length*100) + "%";
  $("#wizBack").style.visibility = idx===0 ? "hidden" : "visible";
  $("#wizSkip").style.display = (wizProfileMode ? [3,5].includes(wizStep) : [2,3,5,6,7].includes(wizStep)) ? "" : "none";
  $("#wizSkip").textContent = wizStep===5 ? "Skip for now (sending stays locked)" : (wizStep===7 ? "Use on this computer only" : "Skip this step");
  $("#wizNext").textContent = last ? (wizProfileMode ? "Finish — use this profile" : "Start using JobPilot") : "Continue";
  if(wizStep===2) checkOnline();
  if(wizStep===4) loadProfessionTemplates();
  if(wizStep===7) refreshCloudStatus();
  $("#wizNote").textContent = wizStep===5 ? "Mandatory to SEND applications — can be finished later in Settings." : "";
  if(wizStep===6){
    const emailSet = $("#wSmtpHost").value.trim() && $("#wSmtpFrom").value.trim();
    $("#wReview").innerHTML = `<div class="hint" style="background:#0a1120;border:1px solid var(--line);border-radius:11px;padding:12px">
      <b style="color:var(--text)">Review before finishing</b><br>
      ${wizProfileMode
        ? `Profile account: ${esc($("#wName").value||"—")} &lt;${esc($("#wEmail").value||"—")}&gt; · Country: ${esc($("#wCountry").value||"—")}${_wizHasPw ? "" : " · own password: set on step 1 ✓"}<br>`
        : `Account: ${esc($("#wName").value||"—")} &lt;${esc($("#wEmail").value||"—")}&gt; · Country: ${esc($("#wCountry").value||"—")}<br>`}
      Profile: location ${esc($("#wLocation").value||"—")} · scope ${esc($("#wScope").value)}<br>
      Email sending: ${emailSet ? "configured ✓ (add the app password in Settings if not entered)" : "<span style='color:var(--amber)'>not set up — sending locked until Settings → Email is completed</span>"}<br>
      ${wizProfileMode ? "AI models and tunnel stay shared with the main account — nothing is duplicated. After finishing, this profile becomes the one running." : "After finishing, the agent starts scanning in the background."}</div>`;
  }
}
function wizHomeCountry(){
  /* Home country drives the local/international search scope; fall back to
     the country suffix of "city, country" when the picker is left blank. */
  const loc = $("#wLocation") ? $("#wLocation").value.trim() : "";
  const ctr = $("#wCountry") ? $("#wCountry").value.trim() : "";
  return ctr || (loc.includes(",") ? loc.split(",").pop().trim() : "");
}
function wizValidate(){
  const v = id => $(id).value.trim();
  if(wizStep===1){
    if(!v("#wName") || !v("#wEmail").includes("@")){ toast("Mandatory: enter your full name and a valid email.", true); return false; }
    const pw = $("#wPass").value;
    if(wizProfileMode){
      /* Standalone profile account: its OWN password is mandatory here */
      if(pw.trim().length < 8){ toast("This profile's own password must be at least 8 characters (mandatory step).", true); return false; }
      if(pw !== $("#wPass2").value){ toast("Passwords do not match.", true); return false; }
    }else if(pw || !acctHasPass){
      if(pw.trim().length < 8){ toast("Password must be at least 8 characters (mandatory step).", true); return false; }
      if(pw !== $("#wPass2").value){ toast("Passwords do not match.", true); return false; }
    }
  }
  if(wizStep===4){
    if(!v("#wLocation") || !v("#wSkills") || !v("#wTargets")){ toast("Mandatory: location, skills and target job titles are required.", true); return false; }
    if(!wizHomeCountry()){
      toast("Home country is required — it sets your local/international search scope. Pick your home country to continue.", true);
      const wIn = $("#wCountry"); if(wIn) wIn.focus();
      return false;
    }
  }
  if(wizStep===5){
    const any = v("#wSmtpHost") || v("#wSmtpFrom") || v("#wSmtpUser");
    if(any && (!v("#wSmtpHost") || !v("#wSmtpFrom").includes("@"))){ toast("Email step: add host + a valid From address, or Skip for now.", true); return false; }
  }
  return true;
}
function wizMergePool(entry){
  /* Merge a wizard AI entry into the existing pool instead of replacing it:
     previously configured models must survive a wizard save, and an entry
     matching a saved (base_url, model) keeps that entry's id (the server
     then preserves its saved API key when the form key field is blank). */
  const existing = (window._wizPresets || []).slice();
  const sameBM = e => e && e.base_url===entry.base_url && e.model===entry.model;
  let merged = entry;
  if(typeof wizAiEntry !== "undefined" && wizAiEntry && sameBM(wizAiEntry)) merged = wizAiEntry;
  else {
    const i = existing.findIndex(sameBM);
    if(i>=0) merged = {...existing[i], ...entry, id: existing[i].id, api_key: entry.api_key || ""};
  }
  const pool = existing.filter(e=>!sameBM(e));
  pool.push(merged);
  return {pool, entry: merged};
}
let professionTemplates = [];
async function loadProfessionTemplates(){
  if(professionTemplates.length) return professionTemplates;
  try{ const r = await api("/api/profession-templates"); professionTemplates = r.templates || []; }
  catch(e){ professionTemplates = []; }
  ["wTemplate","pTemplate"].forEach(id=>{
    const sel = document.getElementById(id); if(!sel) return;
    const cur = sel.value;
    sel.innerHTML = '<option value="">Choose your profession…</option>' + professionTemplates.map(t=>`<option value="${esc(t.id)}">${t.custom?"✦ ":""}${esc(t.label)} (${(t.target_titles||[]).length} roles)${t.custom?" · custom":""}</option>`).join("");
    sel.value = cur;
  });
  return professionTemplates;
}
async function applyProfessionTemplate(id, targetsEl, skillsEl, industriesEl){
  if(!id){ toast("Choose a profession template first", true); return; }
  if(!professionTemplates.length) await loadProfessionTemplates();
  const t = professionTemplates.find(x=>x.id===id);
  if(!t){ toast("Template not found — reopen the picker", true); return; }
  if(targetsEl) targetsEl.value = (t.target_titles||[]).join(", ");
  if(skillsEl && (t.skills||[]).length){
    const cur = skillsEl.value.trim();
    if(!cur) skillsEl.value = t.skills.join(", ");
    else {
      const have = new Set(cur.toLowerCase().split(",").map(s=>s.trim()).filter(Boolean));
      const add = t.skills.filter(s=>!have.has(s.toLowerCase()));
      if(add.length) skillsEl.value = cur + ", " + add.join(", ");
    }
  }
  if(industriesEl && (t.industries||[]).length && !industriesEl.value.trim())
    industriesEl.value = t.industries.join(", ");
  toast("Template applied — edit the titles freely before saving");
}
function syncTemplateDeleteButtons(){
  [["wTemplate","wTemplateDelete"],["pTemplate","pTemplateDelete"]].forEach(([sid,bid])=>{
    const sel=document.getElementById(sid), btn=document.getElementById(bid);
    if(sel&&btn){ const t=professionTemplates.find(x=>x.id===sel.value); btn.style.display=(t&&t.custom)?"":"none"; }
  });
}
async function createCustomTemplateFromCv(selectId, targetsEl, skillsEl, industriesEl){
  const statusEl = document.getElementById(selectId === "wTemplate" ? "wTemplateStatus" : "pTemplateStatus");
  const btn = document.getElementById(selectId === "wTemplate" ? "wTemplateCustom" : "pTemplateCustom");
  const btnOld = btn ? btn.innerHTML : "";
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Analysing CV…'; }
  const stop = busyStatus(statusEl, "✦ Tailoring a custom template from your CV",
    "1) Load your newest CV's extracted text → 2) built-in parser suggests profile facts → 3) your configured AI models (best available, with fallthrough) draft an extensive profession template → 4) save + apply it here. AI drafting can take 30–90 seconds — the elapsed timer below shows it is genuinely working.");
  try{
    const r = await api("/api/profession-templates/from-cv",{method:"POST",body:"{}"});
    stop();
    professionTemplates = [];
    await loadProfessionTemplates();
    const sel = document.getElementById(selectId); if(sel) sel.value = r.id;
    syncTemplateDeleteButtons();
    await applyProfessionTemplate(r.id, targetsEl, skillsEl, industriesEl);
    doneStatus(statusEl, `✓ <b>Custom template created &amp; applied:</b> ${esc(r.label||"Custom template")} (${esc(r.source||"AI")}) — ${(r.target_titles||[]).length} target title(s) filled in below. Edit them freely, then save your profile.`, true);
    toast("Custom template created from your CV ("+(r.source||"AI")+") — edit the titles freely");
  }catch(e){
    stop();
    doneStatus(statusEl, `✗ <b>Template creation failed:</b> ${esc(e.message)} — upload a text-based CV in Career Vault first, or pick a standard template instead.`, false);
    toast(e.message,true);
  }
  if(btn){ btn.disabled = false; btn.innerHTML = btnOld; }
}
async function deleteCustomTemplate(selectId){
  const sel = document.getElementById(selectId); const id = sel && sel.value;
  const t = professionTemplates.find(x=>x.id===id);
  if(!t || !t.custom){ toast("Select a custom template first", true); return; }
  if(!confirm('Delete custom template "'+t.label+'"? Titles already filled into your profile stay as they are.')) return;
  try{
    await api("/api/profession-templates/custom-delete",{method:"POST",body:JSON.stringify({id})});
    professionTemplates = [];
    await loadProfessionTemplates();
    if(sel) sel.value = "";
    syncTemplateDeleteButtons();
    toast("Custom template deleted");
  }catch(e){ toast(e.message,true); }
}
async function saveWizardData(){
  const btn = $("#wizNext"); const old = btn ? btn.innerHTML : "";
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Saving…'; }
  try{
    const loc0 = $("#wLocation") ? $("#wLocation").value.trim() : "";
    const country0 = wizHomeCountry();
    if(!country0){
      /* Home country drives the local/international search scope — mandatory
         during onboarding so a new account never scans scope-blind. */
      toast("Home country is required — it sets your local/international search scope. Pick your home country to continue.", true);
      const wIn = $("#wCountry"); if(wIn) wIn.focus();
      if(btn){ btn.disabled = false; btn.innerHTML = old; }
      return false;
    }
    if(!wizProfileMode){
      /* Full first-run only: the shared account identity + its password.
         Profile mode NEVER touches the main account (name/email/password). */
      const acctBody = {name: $("#wName").value.trim(), email: $("#wEmail").value.trim(),
        require_lock: $("#wLock").checked, setup_complete: true};
      if($("#wPass").value) acctBody.password = $("#wPass").value;
      await api("/api/account",{method:"POST",body:JSON.stringify(acctBody)});
    }
    const loc = loc0; const country = country0;
    state.profile = await api("/api/profile",{method:"POST",body:JSON.stringify({
      full_name: $("#wName").value.trim(), email: $("#wEmail").value.trim(), location: loc,
      home_country: country, apply_scope: $("#wScope").value, skills: $("#wSkills").value.trim(),
      target_titles: $("#wTargets").value.trim(), summary: $("#wSummary").value.trim(),
      experience: $("#wExperience").value.trim(), education: $("#wEducation").value.trim()})});
    if(wizProfileMode && !_wizHasPw && $("#wPass").value){
      /* Standalone profile account: persist its OWN sign-in password */
      const pid = _wizProfileId || state.activeProfileId;
      if(pid) await api("/api/profiles/"+pid,{method:"POST",body:JSON.stringify({password: $("#wPass").value})});
      _wizHasPw = true;
    }
    const sp = {};
    const put = (k,id)=>{ const e=$(id); if(e && e.value.trim()) sp[k]=e.value.trim(); };
    put("smtp_host","#wSmtpHost"); put("smtp_port","#wSmtpPort"); put("smtp_from","#wSmtpFrom");
    put("smtp_user","#wSmtpUser"); put("smtp_tls","#wSmtpTls");
    if($("#wSmtpPass").value) sp.smtp_pass = $("#wSmtpPass").value;
    put("imap_host","#wImapHost"); put("imap_user","#wImapUser");
    if($("#wImapPass").value) sp.imap_pass = $("#wImapPass").value;
    const aiBase2 = !wizProfileMode && $("#wAiBase2") ? $("#wAiBase2").value.trim() : "";
    const aiModel2 = !wizProfileMode && $("#wAiModel2") ? $("#wAiModel2").value.trim() : "";
    if(aiBase2 && aiModel2){
      const entry = (wizAiEntry && wizAiEntry.base_url===aiBase2 && wizAiEntry.model===aiModel2) ? wizAiEntry
        : {id:"wizard-ai", label:((($("#wAiPreset")||{}).selectedOptions||[])[0]?.textContent||"My model").split(" — ")[0],
           base_url:aiBase2, model:aiModel2, api_key:$("#wAiKey2").value, enabled:true};
      sp.ai_models_pool = JSON.stringify(wizMergePool(entry).pool);
    } else if(!wizProfileMode) {
      /* AI models are account-wide: a profile wizard never touches them */
      put("ai_base_url","#wAiBase"); put("ai_model","#wAiModel");
      if($("#wAiKey").value) sp.ai_api_key = $("#wAiKey").value;
    }
    if(Object.keys(sp).length) await api("/api/settings",{method:"POST",body:JSON.stringify(sp)});
    if(btn){ btn.disabled = false; btn.innerHTML = old; }
    return true;
  }catch(e){ toast(e.message,true); }
  if(btn){ btn.disabled = false; btn.innerHTML = old; }
  return false;
}
async function finishWizard(alreadySaved){
  if(!alreadySaved && !(await saveWizardData())) return;
  $("#wizardOverlay").style.display = "none";
  toast(wizProfileMode
    ? "Profile setup complete — this standalone profile is now the one running, with its own password, CV/documents and email setup. AI models stay shared."
    : "Setup complete — welcome to JobPilot AI. The agent is finding jobs in the background.");
  loadAccountMeta(); loadSettings(); refreshDashMeta();
  if(state.view==="profile") loadProfile(); else go("overview");
  scanNow();
}
let wizAiEntry = null;
async function checkOnline(){
  const el = $("#wOnlineStatus"); if(!el) return;
  el.textContent = "Checking internet connection…";
  try{
    const r = await api("/api/online");
    el.innerHTML = r.online
      ? "🌐 Internet: <b style='color:var(--accent)'>Connected</b> — live jobs &amp; AI parsing available."
      : "⚠ <b style='color:var(--red)'>No internet detected.</b> JobPilot needs a connection for live jobs and AI features — setup can still finish with the built-in CV parser; features activate when reconnected.";
  }catch(e){ el.textContent = (e.message && e.message.includes("not responding"))
    ? e.message
    : "Could not check connection — JobPilot is an online app (live jobs need internet)."; }
}
async function loadWizPresets(){
  try{
    const s = await api("/api/settings");
    const pool = s.ai_models_pool || [];
    window._wizPresets = pool;
    const sel = $("#wAiPreset"); if(!sel) return;
    sel.innerHTML = pool.map(p=>`<option value="${esc(p.id)}">${esc(p.label||p.model)} — ${esc(p.model)}</option>`).join("");
    sel.onchange = ()=>{ const p = pool.find(x=>x.id===sel.value); if(p){ $("#wAiBase2").value=p.base_url||""; $("#wAiModel2").value=p.model||""; } };
    if(pool[0] && !$("#wAiBase2").value){ $("#wAiBase2").value=pool[0].base_url||""; $("#wAiModel2").value=pool[0].model||""; }
  }catch(e){}
}
async function wizConnectAI(){
  const base = $("#wAiBase2").value.trim(), model = $("#wAiModel2").value.trim(), key = $("#wAiKey2").value;
  const out = $("#wAiTestOut");
  if(!base || !model){ toast("Enter base URL and model (or pick a preset).", true); return; }
  const sel = $("#wAiPreset");
  const entry = {id:"wizard-ai", label:((sel&&sel.selectedOptions[0])?sel.selectedOptions[0].textContent.split(" — ")[0]:"My model"),
                 base_url:base, model:model, api_key:key, enabled:true};
  if(out) out.textContent = "Connecting…";
  try{
    const merged = wizMergePool(entry);
    await api("/api/settings",{method:"POST",body:JSON.stringify({ai_models_pool:JSON.stringify(merged.pool)})});
    const r = await api("/api/ai/test",{method:"POST",body:JSON.stringify({base_url:base, model:model, api_key:key})});
    wizAiEntry = merged.entry;
    if(out) out.innerHTML = "✓ Connected — <b>"+esc(r.model)+"</b> will parse &amp; enhance your CV on the next step." + (r.detail ? "<br>"+esc(r.detail) : "");
    toast("AI connected: " + r.model);
  }catch(e){
    if(out) out.innerHTML = "✕ " + esc(e.message) + " — you can still continue; the built-in parser will be used and you can re-parse later after connecting AI.";
  }
}
async function quitApp(){
  if(!confirm("Quit JobPilot AI completely?\n\nThe background agent, Cloudflare tunnel and server will stop. Your data stays saved.")) return;
  try{ await api("/api/app/quit",{method:"POST",body:"{}"}); }catch(e){}
  document.body.innerHTML = `<div style="min-height:100vh;display:grid;place-items:center;background:radial-gradient(1000px 600px at 85% -10%,#13294d,#070b14 55%);color:#e8eefc;font-family:'Segoe UI',system-ui">
    <div style="text-align:center;max-width:420px;padding:24px">
      <div class="logo" style="margin:0 auto 14px">J</div>
      <h2>JobPilot AI has stopped</h2>
      <p style="color:#8ea0bf;line-height:1.6;margin-top:10px">Background agents and the tunnel are off. Relaunch JobPilot AI (Start JobPilot.bat / your shortcut / the installed app) to start again — your data is saved.</p>
    </div></div>`;
}
async function reparseDoc(id){
  const statusEl = $("#profileCvStatus");
  const stop = busyStatus(statusEl, "Re-parsing document…",
    "Extracting its text again (OCR when installed), then the Document Agent (AI when connected) re-reads it — the review box below updates when done.");
  go("profile");
  try{
    const r = await api(`/api/documents/${id}/reparse`,{method:"POST",body:"{}"});
    stop();
    pendingSuggestion = r.suggested_profile;
    doneStatus(statusEl, `✓ <b>Re-parse finished</b> (${r.ai_used ? "AI Document Agent" : "built-in parser"}) — review the ${Object.keys(r.suggested_profile||{}).length} suggested field(s) below, tick what to keep, then Apply.`, true);
    loadProfile();
  }catch(e){
    stop();
    doneStatus(statusEl, `✗ <b>Re-parse failed:</b> ${esc(e.message)}`, false);
    toast(e.message,true);
  }
}
async function reparseLatest(){
  try{
    const docs = await api("/api/documents");
    const doc = docs.find(d=>d.category==="CV / Resume") || docs[0];
    if(!doc){ toast("No documents in the Vault yet — upload a CV first.", true); return; }
    reparseDoc(doc.id);
  }catch(e){ toast(e.message,true); }
}
async function wizardUploadCV(file){
  if(!file) return;
  const note = $("#wCvNote");
  const statusEl = $("#wCvStatus");
  const wbtn = $("#wCvBtn"); const wold = wbtn ? wbtn.innerHTML : "";
  if(wbtn){ wbtn.disabled = true; wbtn.innerHTML = '<span class="spin"></span> Reading CV…'; }
  const stop = busyStatus(statusEl, `Uploading & parsing CV: ${file.name}`,
    "Extracting text → Document Agent (AI model from step 2 when connected, else built-in parser) → filled fields appear in the profile step.");
  try{
    const bytes = new Uint8Array(await file.arrayBuffer());
    let bin = ""; const CH = 0x8000;
    for(let i=0;i<bytes.length;i+=CH) bin += String.fromCharCode(...bytes.subarray(i,i+CH));
    const r = await api("/api/documents",{method:"POST",body:JSON.stringify({filename:file.name, mime:file.type, content_b64:btoa(bin)})});
    stop();
    doneStatus(statusEl, `✓ <b>CV uploaded &amp; saved to Career Vault</b> — ${esc(file.name)} · ${esc(r.extraction_status||"text extracted")} · ${r.ai_used ? "AI Document Agent parsed it" : "built-in parser parsed it"}.`, true);
    const s = r.suggested_profile || {};
    const map = {full_name:"#wName", email:"#wEmail", location:"#wLocation", skills:"#wSkills", summary:"#wSummary",
                 education:"#wEducation", experience:"#wExperience"};
    let filled = [];
    for(const k in map){ if(s[k] && $(map[k])){ $(map[k]).value = s[k]; filled.push(k); } }
    if(s.languages) filled.push("languages (add it in My Profile)");
    const rb = $("#wCvReviewBtn"); if(rb) rb.style.display = filled.length ? "" : "none";
    if(note) note.textContent = filled.length
      ? `Filled from your CV (${r.ai_used?"AI Document Agent":"built-in parser — connect a model in step 2 or Settings, then re-parse from the Vault to enhance"}): ${filled.join(", ")}. Saved straight to your Career Vault either way.`
      : "No details could be extracted from that file — fill the profile step manually. It is saved in your Career Vault.";
    toast(filled.length ? "CV read & saved to Vault — review the filled fields in the profile step." : "CV saved to Vault, but no text details extracted.", !filled.length);
  }catch(e){
    stop();
    doneStatus(statusEl, `✗ <b>Upload failed:</b> ${esc(e.message)} — nothing was saved; try a text-based PDF/DOCX/TXT under 16 MB.`, false);
    if(note) note.textContent = e.message;
  }
  if(wbtn){ wbtn.disabled = false; wbtn.innerHTML = wold; }
}

/* ---------------- Modals ---------------- */
function openModal(id){ $("#"+id).classList.add("open"); }
function closeModal(id){ $("#"+id).classList.remove("open"); }
$$(".modal").forEach(m => m.addEventListener("click", e => { if(e.target===m) m.classList.remove("open"); }));
$$("[data-close]").forEach(b => b.onclick = () => closeModal(b.dataset.close));

/* ---------------- Wiring ---------------- */
async function init(){
  let acct = null;
  try{ acct = await api("/api/account"); }catch(e){}
  if(acct && acct.locked_now){
    const ls = $("#lockScreen"); if(ls) ls.style.display = "grid";
    /* Never claim a single identity up front: with several standalone profile
       accounts the subtitle follows the picker's selection (below). */
    $("#lockSub").textContent = "Choose the profile account you're signing in as, then enter its password.";
    const lps = $("#lockProfile");
    /* Picker is always shown (even with a single profile) so it is discoverable,
       and a create-a-second-profile option sits right on the sign-in screen.
       Creation still requires the account password: unlock is verified first,
       so nobody who can merely reach this page can add a profile. */
    if(lps && (acct.profiles||[]).length){
      $("#lockProfileWrap").style.display = "";
      lps.innerHTML = acct.profiles.map(p=>`<option value="${esc(p.id)}" ${p.active?"selected":""}>${esc(p.label)}${p.active?" (signed in)":""}${p.id!=="main"?(p.has_password?" — own password":" — account password"):""}</option>`).join("");
      /* Coming from "switch account": the server already paused + signed us
         out; preselect the requested profile so its password is the only step. */
      const _want = /^#signin=([^&]+)/.exec(location.hash || "");
      if(_want){
        const _target = decodeURIComponent(_want[1]);
        if([...lps.options].some(o=>o.value===_target)) lps.value = _target;
        history.replaceState(null, "", location.pathname + location.search);
      }
    }
    let lockCreateMode = false;
    const updLockSub = ()=>{
      const el = $("#lockSub"); if(!el) return;
      if(lockCreateMode){
        el.textContent = "Creating a new standalone profile account — authorize with your current account password below, and set the new account's own password above.";
        return;
      }
      const profs = acct.profiles || [];
      const sel = profs.find(p=>p.id===(lps ? lps.value : "")) || profs.find(p=>p.active) || profs[0];
      if(!sel){ el.textContent = "Enter your account password to sign in."; return; }
      const own = sel.id!=="main" && sel.has_password;
      el.textContent = `Signing in to the "${sel.label}" account — enter ${own ? "its own password" : "the account password"}.`;
    };
    updLockSub();
    if(lps) lps.onchange = updLockSub;
    const lct = $("#lockCreateToggle"), lcw = $("#lockCreateWrap"), lsub = $("#lockSubmit");
    if(lct) lct.addEventListener("click", ()=>{
      lockCreateMode = !lockCreateMode;
      if(lcw) lcw.style.display = lockCreateMode ? "" : "none";
      const pw = $("#lockProfileWrap"); if(pw) pw.style.display = lockCreateMode ? "none" : "";
      lct.textContent = lockCreateMode ? "← Sign in as an existing profile instead" : "＋ Create a new profile instead";
      if(lsub) lsub.textContent = lockCreateMode ? "Create profile & sign in" : "Sign in";
      const lpl = $("#lockPassLabel");
      if(lpl) lpl.textContent = lockCreateMode ? "Your CURRENT account password (authorizes creating the new standalone account)" : "Password";
      updLockSub();
      $("#lockErr").textContent = "";
    });
    $("#lockForm").addEventListener("submit", async e=>{
      e.preventDefault();
      const newBody = lockCreateMode ? {label: (($("#lockNewLabel")||{}).value||"").trim(),
                                        full_name: (($("#lockNewName")||{}).value||"").trim(),
                                        email: (($("#lockNewEmail")||{}).value||"").trim()} : null;
      if(newBody && !Object.values(newBody).some(v=>String(v||"").trim())){
        $("#lockErr").textContent = "Give the new profile at least a label or a name."; return;
      }
      if(newBody){
        /* The new standalone account gets its OWN password (checked here and
           again server-side); the password field below only AUTHORIZES the
           creation with the current account password. */
        const npw = ($("#lockNewPass")||{}).value || "", npw2 = (($("#lockNewPass2")||{}).value || "");
        if(npw.trim().length < 8){ $("#lockErr").textContent = "The new profile's own password must be at least 8 characters."; return; }
        if(npw !== npw2){ $("#lockErr").textContent = "The new profile's passwords do not match."; return; }
        newBody.password = npw;
      }
      try{
        /* Sign-in as a picked profile: unlock verifies THAT profile's own
           password when it has one (main/legacy: the account password).
           Create mode: unlock verifies the authorizing account password. */
        const chosenPre = !newBody && lps ? lps.value : "";
        await api("/api/unlock",{method:"POST",body:JSON.stringify({password: $("#lockPass").value, profile_id: chosenPre})});
        if(newBody){
          let created = null;
          try{
            const cr = await api("/api/profiles",{method:"POST",body:JSON.stringify(newBody)});
            created = cr.created || (cr.profiles||[]).find(p=>p.id && !(acct.profiles||[]).some(o=>o.id===p.id));
          }catch(cErr){ $("#lockErr").textContent = "Signed in, but creating the profile failed: " + cErr.message + " (you can add it in My Profile → Profiles on this account)"; return; }
          if(created && created.id){
            try{ await api("/api/profiles/"+created.id+"/switch",{method:"POST",body:JSON.stringify({rescore:true, password: newBody.password || ""})}); }
            catch(swErr){ $("#lockErr").textContent = "Profile created and signed in, but switching to it failed: " + swErr.message + " (use the sidebar switcher after sign-in)"; return; }
          }
        }
        /* For sign-in (not create), /api/unlock already verified the picked
           profile's own password and activated it on the server — no second
           unauthenticated profile switch is possible or needed. */
        /* Reload into the CURRENT server build: a tab opened before an upgrade
           would otherwise keep running its stale in-memory JS (no new
           buttons/banner) even after signing back in. The session cookie
           persists across the reload, so bootApp runs straight away. */
        location.reload();
      }catch(err){ $("#lockErr").textContent = err.message; }
    });
    return;
  }
  bootApp();
}
async function bootApp(){
  buildNav();
  const sf = $("#appStatusFilter"); STATUSES.forEach(s=>sf.insertAdjacentHTML("beforeend",`<option>${s}</option>`));

  const att = $("#agentToggleTop"); if(att) att.onclick = toggleAgent;
  const asb = $("#agentStatusBtn");
  if(asb) asb.onclick = e=>{ e.stopPropagation(); toggleAgentPanel(); };
  document.addEventListener("click", e=>{
    $$(".agentpanel").forEach(p=>{
      const btn = p.id === "agentPanel" ? $("#agentStatusBtn") : $("#bellBtn");
      if(p.style.display!=="none" && !p.contains(e.target) && !(btn && btn.contains(e.target))) p.style.display = "none";
    });
  });
  loadCountries();
  wireCloudButtons();
  refreshCloudStatus();
  const ait = $("#aiTestBtn"); if(ait) ait.onclick = testAI;
  const bmt = $("#beginnerModeToggle");
  if(bmt && !bmt.dataset.bmBound){ bmt.dataset.bmBound = "1"; bmt.addEventListener("change", onBeginnerModeChange); }
  loadProfiles().catch(()=>{});
  const psel = $("#profileSelect"); if(psel) psel.onchange = ()=>{ const id = psel.value; psel.value = state.activeProfileId || "main"; switchProfile(id); };
  const apb = $("#addProfileBtn"); if(apb) apb.onclick = createProfile;
  const lab = $("#linkAddBtn"); if(lab) lab.onclick = addLinked;
  const lrb = $("#linkRefreshAllBtn"); if(lrb) lrb.onclick = async ()=>{ try{ const r = await api("/api/linked/refresh-all",{method:"POST",body:"{}"}); linkedState.accounts = r.accounts; renderLinked(); toast("All linked machines refreshed."); }catch(e){ toast(e.message,true); } };
  const lag = $("#linkAdminGenBtn"); if(lag) lag.onclick = genAdminToken;
  const lar = $("#linkAdminRevokeBtn"); if(lar) lar.onclick = revokeAdminToken;
  const ucb = $("#updateCurrent");
  const gcb = $("#gmailConnectBtn"); if(gcb) gcb.onclick = gmailConnect;
  const upb = $("#updateCheckBtn"); if(upb) upb.onclick = checkUpdates;
  const clb = $("#cleanupBtn"); if(clb) clb.onclick = ()=>runCleanup(clb);
  const upa = $("#updateApplyBtn"); if(upa) upa.onclick = applyUpdate;
  const gdb = $("#gmailDisconnectBtn"); if(gdb) gdb.onclick = gmailDisconnect;
  const aab2 = $("#aiAddBtn"); if(aab2) aab2.onclick = ()=>{
    const box = $("#aiPoolList"); if(!box) return;
    const row = aiPoolRow({}); box.appendChild(row); renderAiAutoAssign();
    const f = row.querySelector(".pool-label"); if(f) f.focus();
  };
  $("#quickScanTop").onclick = scanNow;
  $("#bellBtn").onclick = e=>{ e.stopPropagation(); toggleNotifPanel(); };
  const ntb = $("#notifyTestBtn"); if(ntb) ntb.onclick = async ()=>{
    if("Notification" in window && Notification.permission === "default") Notification.requestPermission().catch(()=>{});
    try{ await api("/api/notify/test",{method:"POST",body:"{}"}); toast("Test notification sent — check the bell (and your OS toasts)."); refreshDashMeta(); }
    catch(err){ toast(err.message,true); }
  };
  $("#globalSearch").addEventListener("input", ()=>{ if(state.view!=="jobs") go("jobs"); else loadJobs(); });

  const dz = $("#dropZone"), fi = $("#fileInput");
  dz.onclick = ()=>fi.click();
  fi.onchange = ()=>{ queuePendingFiles([...fi.files]); fi.value=""; };
  ["dragenter","dragover"].forEach(ev=>dz.addEventListener(ev,e=>{e.preventDefault();dz.classList.add("over");}));
  const pcv = $("#profileCvBtn"); if(pcv) pcv.onclick = ()=>$("#profileCvInput").click();
  const pci = $("#profileCvInput"); if(pci) pci.onchange = ()=>{ uploadProfileCV(pci.files[0]); pci.value=""; };
  ["dragleave","drop"].forEach(ev=>dz.addEventListener(ev,e=>{e.preventDefault();dz.classList.remove("over");}));
  dz.addEventListener("drop", e=>queuePendingFiles([...e.dataTransfer.files]));
  const pAdd = $("#pendingAddBtn"); if(pAdd) pAdd.onclick = addPendingToVault;
  const pCancel = $("#pendingCancelBtn"); if(pCancel) pCancel.onclick = ()=>{ pendingUploads = []; renderPendingUploads(); const ps=$("#pendingStatus"); if(ps){ ps.style.display="none"; ps.innerHTML=""; } };
  $("#vaultFilter").onchange = loadVault;

  $("#profileForm").addEventListener("submit", async e=>{
    e.preventDefault();
    const fd = new FormData(e.target); const body = {};
    for(const [k,v] of fd.entries()){ if(k==="summary_main") body.summary=v; else if(k!=="") body[k]=v; }
    const btn = $("#saveProfileBtn"); btn.disabled=true; btn.innerHTML='<span class="spin"></span> Saving…';
    try{ const saved = await api("/api/profile",{method:"POST",body:JSON.stringify(body)});
      state.profile = saved;
      await api("/api/agent/rescore",{method:"POST",body:"{}"}).catch(()=>{});
      toast("Profile saved - jobs rescored against it"); loadProfile();
      loadHuntControls();
    }catch(err){ toast(err.message,true); }
    btn.disabled=false; btn.textContent="Save profile & rescore jobs";
  });

  ["jobSearch","jobBand","jobSource","jobScope","jobStrong"].forEach(id=> $("#"+id).addEventListener("input", loadJobs));
  const scanBtnTop = $("#scanJobsBtn"); if(scanBtnTop) scanBtnTop.onclick = scanNow;
  const rdbtn = $("#rediscoverBtn"); if(rdbtn) rdbtn.onclick = agentRediscover;
  const spb = $("#sendPendingBtn"); if(spb) spb.onclick = ()=>sendPendingApps(spb);
  const rmb = $("#recheckManualBtn"); if(rmb) rmb.onclick = ()=>recheckManual(rmb);
  const asr = $("#applyScopeRescanBtn"); if(asr) asr.onclick = applyScopeRescan;
  const qml = $("#quickModeLocal");
  if(qml) qml.onclick = ()=>{ const cur = String((state.profile||{}).apply_scope||"").toLowerCase(); const pick = (cur === "local" || cur === "restricted") ? (($("#quickCity")||{}).value || "") : ""; saveHuntSelection("local", pick); };
  const qmi = $("#quickModeIntl");
  if(qmi) qmi.onclick = ()=>{ const cur = String((state.profile||{}).apply_scope||"").toLowerCase(); const pick = cur === "international" ? (($("#quickCity")||{}).value || "") : ""; saveHuntSelection("international", pick); };
  const qsc = $("#quickScope");
  if(qsc) qsc.onchange = ()=>{ const cur = String((state.profile||{}).apply_scope||"").toLowerCase(); const pick = _cityModeFor(cur) === _cityModeFor(qsc.value) ? (($("#quickCity")||{}).value || "") : ""; saveHuntSelection(qsc.value, pick); };
  const qct = $("#quickCity");
  if(qct) qct.onchange = ()=>saveHuntSelection(($("#quickScope")||{}).value || "local", qct.value || "");
  const bda = $("#bulkDiscardAppsBtn"); if(bda) bda.onclick = discardSelectedApps;
  const bcac = $("#bulkAppsClearBtn"); if(bcac) bcac.onclick = ()=>{ selectedApps.clear(); document.querySelectorAll(".appSel").forEach(c=>c.checked=false); const sa=$("#appsSelectAll"); if(sa) sa.checked=false; updateBulkBars(); };
  const asa = $("#appsSelectAll"); if(asa) asa.onchange = ()=>{ document.querySelectorAll(".appSel").forEach(c=>{ c.checked=asa.checked; if(c.checked) selectedApps.add(c.value); else selectedApps.delete(c.value); }); updateBulkBars(); };
  const hsa = $("#handsSelectAll"); if(hsa) hsa.onchange = ()=>{ document.querySelectorAll(".handSel").forEach(c=>{ c.checked=hsa.checked; if(c.checked) selectedHands.add(c.value); else selectedHands.delete(c.value); }); updateBulkBars(); };
  const bdh = $("#bulkDiscardHandsBtn"); if(bdh) bdh.onclick = discardSelectedHandoffs;
  const bdj = $("#bulkDiscardJobsBtn"); if(bdj) bdj.onclick = discardSelectedJobs;
  const dfj = $("#discardFilteredJobsBtn"); if(dfj) dfj.onclick = discardFilteredJobs;
  const bcj = $("#bulkJobsClearBtn"); if(bcj) bcj.onclick = ()=>{ selectedJobs.clear(); document.querySelectorAll(".jobSel").forEach(c=>c.checked=false); updateBulkBars(); };
  $("#rescoreBtn").onclick = async ()=>{ await api("/api/agent/rescore",{method:"POST",body:"{}"}); toast("All jobs rescored"); loadJobs(); };
  $("#addJobBtn").onclick = ()=>openModal("manualJobModal");
  $("#manualJobForm").addEventListener("submit", async e=>{
    e.preventDefault(); const fd = new FormData(e.target); const body={};
    for(const [k,v] of fd.entries()) body[k]=v;
    try{ const r = await api("/api/jobs/manual",{method:"POST",body:JSON.stringify(body)});
      toast(`Job saved — scored ${r.match?.score ?? "—"} (${r.match?.band||""})`); closeModal("manualJobModal"); e.target.reset(); loadJobs();
      if(r.id) openJob(r.id);
    }catch(err){ toast(err.message,true); }
  });
  $("#appStatusFilter").onchange = loadApps;

  $("#msgForm").addEventListener("submit", async e=>{
    e.preventDefault();
    const body = {application_id:$("#msgApp").value, subject:$("#msgSubject").value, sender:$("#msgSender").value,
      category:$("#msgCat").value||undefined, excerpt:$("#msgExcerpt").value, deadline:$("#msgDeadline").value};
    try{ const r = await api("/api/messages",{method:"POST",body:JSON.stringify(body)});
      toast("Response saved as: "+r.category); e.target.reset(); loadInbox(); refreshDashMeta();
    }catch(err){ toast(err.message,true); }
  });

  $$(".settings-group").forEach(form=>form.addEventListener("submit", e=>{ e.preventDefault(); saveSettingsForm(form); }));

  /* account card */
  const aab = $("#accountAvatarBtn"); if(aab) aab.onclick = ()=>$("#accountAvatarInput").click();
  const aai = $("#accountAvatarInput");
  if(aai) aai.onchange = ()=>{ uploadAvatarFile(aai.files[0]).catch(e=>toast(e.message,true)); aai.value=""; };
  $("#accountForm").addEventListener("submit", async e=>{
    e.preventDefault();
    const newPass = $("#acctNewPass").value;
    if(newPass){
      if(newPass.trim().length < 8){ toast("Password must be at least 8 characters.", true); return; }
      if(newPass !== $("#acctNewPass2").value){ toast("New passwords do not match.", true); return; }
      if(acctHasPass && !$("#acctCurPass").value){ toast("Enter your current password to change it.", true); return; }
    }
    try{
      if(newPass && acctHasPass){
        await api("/api/account/password",{method:"POST",body:JSON.stringify({current_password: $("#acctCurPass").value, new_password: newPass})});
      }
      const body = {name: $("#acctName").value.trim(), email: $("#acctEmail").value.trim(), require_lock: $("#acctLock").checked};
      if(newPass && !acctHasPass) body.password = newPass;
      await api("/api/account",{method:"POST",body:JSON.stringify(body)});
      $("#acctNewPass").value = ""; $("#acctNewPass2").value = ""; $("#acctCurPass").value = "";
      toast("Account saved"); loadAccountMeta();
    }catch(err){ toast(err.message,true); }
  });
  async function signOut(){
    await api("/api/logout",{method:"POST",body:"{}"}).catch(()=>{});
    location.reload();
  }
  $("#logoutBtn").onclick = signOut;
  const sob = $("#signOutBtn"); if(sob) sob.onclick = signOut;
  $("#runWizardBtn").onclick = ()=>openWizard();

  /* wizard wiring */
  $("#wizAvatarBtn").onclick = ()=>$("#wizAvatarInput").click();
  $("#wizAvatarInput").onchange = async e=>{
    const f = e.target.files[0]; if(!f) return;
    try{ await uploadAvatarFile(f); const wp = $("#wizAvatarPrev"); /* loadAccountMeta already refreshes it */ }catch(err){ toast(err.message,true); }
    e.target.value = "";
  };
  $("#wCvBtn").onclick = ()=>$("#wCvInput").click();
  const wat = $("#wAiTestBtn"); if(wat) wat.onclick = wizConnectAI;
  const wta = $("#wTemplateApply"); if(wta) wta.onclick = ()=>applyProfessionTemplate($("#wTemplate").value, $("#wTargets"), $("#wSkills"), null);
  const pta = $("#pTemplateApply"); if(pta) pta.onclick = ()=>applyProfessionTemplate($("#pTemplate").value,
    document.querySelector('[name="target_titles"]'), document.querySelector('[name="skills"]'), document.querySelector('[name="industries"]'));
  const wtc = $("#wTemplateCustom"); if(wtc) wtc.onclick = ()=>createCustomTemplateFromCv("wTemplate", $("#wTargets"), $("#wSkills"), null);
  const ptc = $("#pTemplateCustom"); if(ptc) ptc.onclick = ()=>createCustomTemplateFromCv("pTemplate",
    document.querySelector('[name="target_titles"]'), document.querySelector('[name="skills"]'), document.querySelector('[name="industries"]'));
  const sdb = $("#srcDiscoverBtn"); if(sdb) sdb.onclick = discoverSources;
  const wtd = $("#wTemplateDelete"); if(wtd) wtd.onclick = ()=>deleteCustomTemplate("wTemplate");
  const ptd = $("#pTemplateDelete"); if(ptd) ptd.onclick = ()=>deleteCustomTemplate("pTemplate");
  ["wTemplate","pTemplate"].forEach(id=>{ const s=document.getElementById(id); if(s) s.onchange = syncTemplateDeleteButtons; });
  loadProfessionTemplates();
  const wsp = $("#wAiPreset"); if(wsp) wsp.onchange = ()=>{ const p=(window._wizPresets||[]).find(x=>x.id===wsp.value); if(p){ $("#wAiBase2").value=p.base_url||""; $("#wAiModel2").value=p.model||""; } };
  const wrb = $("#wCvReviewBtn"); if(wrb) wrb.onclick = ()=>{ wizStep = 4; showWizStep(); };
  const rlb = $("#reparseLatestBtn"); if(rlb) rlb.onclick = reparseLatest;
  const qab = $("#quitAppBtn"); if(qab) qab.onclick = quitApp;
  $("#wCvInput").onchange = e=>{ wizardUploadCV(e.target.files[0]); e.target.value = ""; };
  $("#wizBack").onclick = ()=>{
    const l = wizStepList(), i = l.indexOf(wizStep);
    if(i>0){ wizStep = l[i-1]; showWizStep(); }
  };
  $("#wizSkip").onclick = async ()=>{
    const l = wizStepList(), last = wizStep === l[l.length-1];
    if(last) finishWizard(!wizProfileMode);
    else if(wizStep===6){ if(await saveWizardData()){ wizStep=7; showWizStep(); } }
    else { wizStep = l[l.indexOf(wizStep)+1]; showWizStep(); }
  };
  $("#wizNext").onclick = async ()=>{
    if(!wizValidate()) return;
    const l = wizStepList(), last = wizStep === l[l.length-1];
    if(last) finishWizard(!wizProfileMode);
    else if(wizStep===6){ if(await saveWizardData()){ wizStep=7; showWizStep(); } }
    else { wizStep = l[l.indexOf(wizStep)+1]; showWizStep(); }
  };
  $("#exportBtn").onclick = async ()=>{
    const data = await api("/api/export");
    const blob = new Blob([JSON.stringify(data,null,2)],{type:"application/json"});
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = "jobpilot-export.json"; a.click();
    toast("Export downloaded");
  };
  $("#resetBtn").onclick = async ()=>{
    if(!confirm("Delete ALL local JobPilot data (profile, documents, jobs, applications)? This cannot be undone.")) return;
    await api("/api/data/reset",{method:"POST",body:"{}"}); toast("Local data reset"); go("overview");
  };

  /* Relaunch (upgrade, restart, or returning after sign-in) takes the user
     back to the last view used in this browser; no/unknown saved view lands
     on Overview. If the session ended, bootApp only runs after sign-in —
     until then the lock (sign-in) page is shown, which is the fallback. */
  const _savedView = (()=>{ try{ return localStorage.getItem("jp_last_view"); }catch(e){ return null; } })();
  go(_savedView && NAV.some(n=>n[0]===_savedView) ? _savedView : "overview");
  setInterval(()=>{ refreshDashMeta(); checkNewNotifications(); if(++_verTick % 8 === 0) checkAppVersion(); }, 8000);
  const acct = await loadAccountMeta();
  checkNewNotifications();
  if(acct && !acct.setup_complete) openWizard();
  else if(acct){
    /* A freshly added standalone profile that has not finished setup (blank
       essentials and/or no own password yet) opens ITS setup wizard whenever
       it becomes active — after lock-screen creation, in-app creation, or a
       sidebar switch. Shared steps (AI models, tunnel) are skipped there. */
    const actP = (acct.profiles||[]).find(p=>p.active);
    if(actP && actP.id && actP.id!=="main"){
      try{
        const p = await api("/api/profile");
        const blank = !(p.location||"").trim() && !(p.skills||"").trim() && !(p.target_titles||"").trim();
        if(blank || !actP.has_password){
          await loadProfiles().catch(()=>{});
          openWizard(true, {hasPassword: !!actP.has_password, profileId: actP.id});
        }
      }catch(e){}
    }
  }
}
document.addEventListener("DOMContentLoaded", init);
