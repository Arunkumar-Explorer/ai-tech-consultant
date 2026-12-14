const $ = (id) => document.getElementById(id),
  screenArea = $("screen"),
  modal = $("drawer");
const esc = (s) =>
  String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const btn = (title, action, cls = "") =>
  `<button class="${cls}" onclick="${action}">${esc(title)}</button>`;
let timer, info, mails, current, draft, meetings, versions, page;
function notify(s) {
  clearTimeout(timer);
  $("notice").hidden = false;
  $("notice").textContent = s;
  timer = setTimeout(() => ($("notice").hidden = true), 5000);
}
async function api(path, data) {
  if (data) {
    document.body.classList.add("busy");
    notify("Working…");
  }
  try {
    if (window.browserAPI) return await window.browserAPI(path, data);
    const r = await fetch(
      path,
      data
        ? {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(data),
          }
        : {},
    );
    const v = await r.json();
    if (!r.ok)
      throw Error(
        typeof v.detail === "string"
          ? v.detail
          : v.detail?.[0]?.msg || "Check your input.",
      );
    if (data) $("notice").hidden = true;
    return v;
  } catch (e) {
    if (modal.open) modal.close();
    notify(e.message);
    throw e;
  } finally {
    if (data) document.body.classList.remove("busy");
  }
}
function show(html) {
  $("inside").innerHTML = html;
  modal.showModal();
}
async function update() {
  info = await api("/overview");
  $("mode").textContent = window.browserAPI ? "Browser demo · offline" : info.live ? "Claude · live" : "Local · offline";
  $("health").textContent =
    info.articles.toLocaleString() +
    " articles  ·  " +
    (info.sync?.status || "Index status") +
    " ↗";
}
function details() {
  if (window.browserAPI) {
    show(`<h2>Browser demo</h2><p>This tab runs the Python workflows with a sample index of ${info.articles} articles. Drafts, expert answers and proposals disappear on refresh. No email is sent.</p>
    <p>For live Claude responses, screenshot search and the full importer, run the Python project locally.</p>
    <a target="_blank" rel="noopener" href="https://github.com/Arunkumar-Explorer/ai-tech-consultant/tree/codex/python">View Python project</a>`);
    return;
  }
  show(`<h2>Knowledge index</h2><div class="big">${info.articles} articles</div>
<p>${info.images} image links · ${info.captions} searchable captions${info.checked == null ? "" : " · " + info.checked + " checked"}</p><p>${esc(info.sync?.status || "Starter collection")} · ${info.sync?.done || 0} updated · ${info.sync?.errors || 0} errors</p>
<p class="muted">${esc(info.sync?.detail)}<br>Estimated Claude usage $${info.spend.toFixed(4)}</p>
${btn("Refresh index", "syncNow()", "primary")} <a href="/brain/docs" target="_blank">API docs</a>`);
}
async function syncNow() {
  modal.close();
  await api("/brain/sync", {});
  await update();
  notify("Refresh started");
}
function screenshot(image, index) {
  const url = String(image.url || "");
  if (!url.startsWith("https://")) return "";
  const caption = String(image.caption || "");
  const preview = url.startsWith("https://s3.amazonaws.com/cdn.freshdesk.com/data/helpdesk/attachments/")
    ? `<img class="evidence" alt="Help article screenshot ${index + 1}" loading="lazy"
        referrerpolicy="no-referrer" src="${esc(url)}" onerror="this.hidden=true">`
    : "";
  return `<details><summary>Screenshot ${index + 1}</summary>
    <a href="${esc(url)}" target="_blank" rel="noreferrer">${preview}Open full-size image ↗</a>
    <p class="caption">${esc(caption)}</p></details>`;
}
function refs(s) {
  return s
    .map(
      (x) =>
        `<details><summary>${esc(x.title)}</summary><p>${esc(x.excerpt)}</p>${x.url.startsWith("https://") ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">View article ↗</a>` : "Verified expert"} ${x.images.map(screenshot).join("")}</details>`,
    )
    .join("");
}
async function go(name) {
  page = name;
  document
    .querySelectorAll("nav button")
    .forEach((b) => b.classList.toggle("active", b.id === name));
  if (name === "knowledge") {
    screenArea.innerHTML = `<div class="hero"><h1>What would you like to know?</h1><p>Search product guides and answers reviewed by your team.</p>
 <form onsubmit="event.preventDefault();ask()"><input aria-label="Question" required minlength="3" id="q" placeholder="Ask a product question…"><button class="primary">Ask ↗</button></form>
 <div class="actions">${["Can I host WordPress?", "How do I open webmail?", "How to upload a social media sharing image"].map((q) => btn(q, "suggest(this)")).join("")}</div></div>
 <div class="grid"><article id="answers"><h2>Start a conversation</h2><p class="muted">Ask a question above. Open a source to check the evidence, or refer a missing answer to a specialist.</p></article><article><h2>Expert review</h2><div id="queue"></div></article></div>`;
    await queue();
  } else if (name === "inbox") {
    mails = await api("/inbox/samples");
    screenArea.innerHTML = `<div class="row"><h1>Customer inbox</h1><div class="actions">${btn("Local outbox", "outbox()")}${btn("+ New email", "selectMail(-1)", "primary")}</div></div>
 <div class="grid split"><article><h2>Sample emails · ${mails.length}</h2><small>AI-generated practice messages</small><input placeholder="Find a message" oninput="list(this.value)"><div id="list" class="list"></div></article><article id="mail"></article></div>`;
    list("");
    selectMail(0);
  } else {
    meetings = await api("/scope/samples");
    screenArea.innerHTML = `<h1>Meeting to proposal</h1><div class="grid split"><article><h2>Meeting notes</h2><small>The three samples are AI-generated scenarios.</small><label>Sample or own transcript<select id="sample" onchange="fillMeeting()"><option value="-1">Paste your transcript</option><option value="0">Sample · LocalCare</option><option value="1">Sample · TradeGuild</option><option value="2">Sample · LocalCare follow-up</option></select></label>
 <label>Project<input id="project"></label><label>Approved baseline<select id="base"></select></label><label>Hourly rate (USD)<input id="rate" type="number" min="1" value="75"></label><label>Import text file<input type="file" accept=".txt,.md" onchange="readTranscript(this)"></label><label>Transcript<textarea id="transcript" rows="7"></textarea></label>
 ${btn("Generate scope →", "generate()", "primary")}<div id="history"></div></article><article id="scope"><h2>Scope preview</h2><p>Choose a sample or paste meeting notes. Approve the first version before comparing a follow-up.</p></article></div>`;
    await historyList();
  }
}
async function queue() {
  const rows = await api("/brain/tickets");
  $("queue").innerHTML =
    rows
      .map(
        (t) =>
          `<div class="card">${esc(t.question)}<textarea aria-label="Expert answer" id="t${t.id}"></textarea>${btn("Teach answer", "resolveTicket(" + t.id + ")")+btn("Case only","resolveTicket("+t.id+",false)")}</div>`,
      )
      .join("") || '<p class="muted">No open questions.</p>';
}
async function withdraw(id) {
  await api("/brain/tickets/"+id+"/withdraw",{});
  $("undo")?.remove();
  await queue();
}
async function resolveTicket(id,reusable=true) {
  await api("/brain/tickets/" + id + "/resolve", { answer: $("t" + id).value,reusable });
  if(reusable){
    $("undo")?.remove();
    $("queue").insertAdjacentHTML("beforebegin",'<span id="undo">'+btn("Undo last teaching","withdraw("+id+")")+"</span>");
  }
  await queue();
  notify(reusable?"Saved. Ask the question again.":"Closed for this case only.");
}
function suggest(b) {
  $("q").value = b.textContent;
  ask();
}
async function ask() {
  const q = $("q").value,
    r = await api("/brain/query", { question: q });
  if (!$("answers").dataset.used) {
    $("answers").innerHTML = "";
    $("answers").dataset.used = "yes";
  }
  $("answers").insertAdjacentHTML(
    "afterbegin",
    `<div class="card"><h2>${esc(q)}</h2><small>${r.ticket ? "Review #" + r.ticket : r.mode}</small><p class="copy">${esc(r.answer)}</p>${refs(r.sources)}</div>`,
  );
  $("q").value = "";
  await queue();
}
function list(q) {
  $("list").innerHTML = mails
    .map((m, i) =>
      (m.subject + m.name).toLowerCase().includes(q.toLowerCase())
        ? `<button class="item" id="m${i}" onclick="selectMail(${i})">${esc(m.name)}<span>${esc(m.subject)}</span></button>`
        : "",
    )
    .join("");
}
function selectMail(i) {
  document
    .querySelectorAll(".item")
    .forEach((b) => b.classList.remove("active"));
  $("m" + i)?.classList.add("active");
  current = mails[i];
  $("mail").innerHTML =
    (current
      ? `<small>Sample · ${esc(current.name)}</small><h2>${esc(current.subject)}</h2><p class="copy">${esc(current.body)}</p>`
      : '<input id="name" placeholder="Sender"><input id="subject" placeholder="Subject"><textarea id="body" placeholder="Paste an email"></textarea>') +
    '<details><summary>Earlier messages in this thread</summary><textarea id="thread" aria-label="Earlier messages"></textarea></details>'+
    '<p><label><input type="checkbox" style="width:auto" id="localOnly"> Auto-approve to local outbox when eligible (20 unchanged replies)</label></p>'+
    btn("Draft reply", "compose()", "primary") + " " + btn("Write my own","writeReply()") +
    '<div id="reply"></div>';
}
function message() {
 return {...(current || {name:$("name").value||"Customer",subject:$("subject").value,body:$("body").value}),context:$("thread").value}
}
function writeReply(){
 draft=null;
 $("reply").innerHTML='<label>Your reply<textarea id="letter" rows="7"></textarea></label>'+btn("Save to local outbox","manualReply()","primary")
}
async function manualReply(){
 await api("/inbox/manual",{...message(),final:$("letter").value});
 $("reply").textContent="Human reply saved. Category streak reset.";
}
async function compose() {
  draft = await api("/inbox/draft",{...message(),auto_local:$("localOnly").checked});
  if(draft.delivered){
    $("reply").innerHTML='<p>Delivered to local outbox.</p><pre>'+esc(draft.reply)+'</pre>'; return
  }
  $("reply").innerHTML =
    `<div class="card"><div class="row"><h2>Suggested reply</h2><small class="warn">${draft.category.replaceAll("_", " ")} · ${draft.eligible ? "Eligible" : "Review"}</small></div>
 <p class="muted">${esc(draft.risk_reason)}</p><textarea id="letter" rows="8">${esc(draft.reply)}</textarea><div class="muted">${draft.streak}/20 unchanged · ${draft.examples} style examples · No external delivery</div>
 <div class="actions">${btn("Approve to local outbox", "review('send')", "primary")}${btn("Escalate", "review('escalate')")}</div>${refs(draft.sources)}</div>`;
}
async function review(action, id = draft.id) {
  const v = await api("/inbox/" + id + "/review", {
    action,
    final: $("letter")?.value || "",
  });
  if (modal.open) modal.close();
  else $("reply").textContent = "Review recorded.";
  notify(v.status + " · streak " + v.streak);
}
async function outbox() {
  const a = await api("/inbox/activity");
  show(
    "<h2>Local outbox</h2>" +
    Object.entries(a.metrics).map(([k,m])=>`<p><b>${esc(k.replaceAll("_"," "))}</b> · ${a.streaks[k]||0}/20 streak<br>${m.unchanged} unchanged · ${m.edited} edited · ${m.written} written<br>Unchanged rate, latest 10 vs previous 10 · ${[m.recent_unchanged_rate,m.previous_unchanged_rate].map(x=>x==null?"—":Math.round(x*100)+"%").join(" / ")}</p>`).join("")+
      (a.history
        .map(
          (d) =>
            `<details><summary>${esc(d.subject || d.name)} · ${d.status}</summary><p class="copy">${esc(d.final)}</p>${d.active && d.final ? btn("Report incident", "review('incident'," + d.id + ")") + btn("Forget example", "review('forget'," + d.id + ")") : ""}</details>`,
        )
        .join("") || "No reviews yet."),
  );
}
async function historyList() {
  versions = await api("/scope");
  $("base").innerHTML =
    '<option value="">New scope</option>' +
    versions
      .filter((v) => v.approved)
      .map(
        (v) =>
          `<option value="${v.id}">${esc(v.project)} · v${v.version}</option>`,
      )
      .join("");
  $("base").onchange = () => {
    const v = versions.find((x) => x.id === $("base").value * 1);
    if (v) $("project").value = v.project;
  };
  $("history").innerHTML = versions
    .map((v) =>
      btn(
        v.project + " · v" + v.version + (v.approved ? " ✓" : ""),
        "openScope(" + v.id + ")",
        "item",
      ),
    )
    .join("");
}
function fillMeeting() {
  let i = +$("sample").value;
  $("transcript").value = meetings[i] || "";
  $("project").value = ["LocalCare", "TradeGuild", "LocalCare"][i] || "";
  $("base").value =
    i === 2
      ? versions.find((v) => v.project === "LocalCare" && v.approved)?.id || ""
      : "";
}
async function readTranscript(field) {
  const file = field.files[0];
  if (!file) return;
  if (file.size > 640000) return notify("Choose a smaller plain-text transcript.");
  const text = await file.text();
  if (text.length > 160000) return notify("Split the meeting at 160,000 characters.");
  $("sample").value = "-1";
  $("transcript").value = text;
}
async function generate() {
  if ($("sample").value === "2" && !$("base").value)
    return notify("Approve the LocalCare baseline first.");
  const d = await api("/scope", {
    project: $("project").value,
    rate: +$("rate").value,
    transcript: $("transcript").value,
    baseline: +$("base").value || null,
  });
  render(d);
  await historyList();
}
async function openScope(id) {
  render(await api("/scope/" + id));
}
async function approve(id) {
  render(await api("/scope/" + id + "/approve", {}));
  await historyList();
}
async function compareVersion(d) {
  const prior = await api("/scope/" + d.baseline);
  if (!$("diff" + d.id)) return;
  const rows = new Map(prior.items.map(i=>[i.key,{before:i}]));
  for (const item of d.items) rows.set(item.key,{...rows.get(item.key),after:item});
  const money = n => "$"+n.toLocaleString();
  $("diff" + d.id).innerHTML = `<h3>Compared with v${prior.version}</h3>
    <div class="diff"><b>Work item</b><b>Before</b><b>Now</b>
    ${Array.from(rows.values(), ({before,after})=>`
      <span>${esc((after||before).title)}<br><small>${after?.change||"Removed"}</small></span>
      <span>${before?before.hours+" h<br>"+money(before.hours*prior.rate):"—"}</span>
      <span>${after?after.hours+" h<br>"+money(after.hours*d.rate):"—"}</span>`).join("")}
    <b>Total</b><b>${money(prior.price)}</b><b>${money(d.price)}</b></div>`;
}
function render(d) {
  $("scope").innerHTML =
    `<div class="row"><h2>${esc(d.project)} · v${d.version}</h2><small>${d.approved ? "Approved" : "Draft"}</small></div>
 <div class="big">${d.hours} h &nbsp; · &nbsp; $${d.price.toLocaleString()}</div>
 ${d.baseline ? `<p>Change from baseline &nbsp; ${d.delta} h / $${d.cost_delta}</p><div id="diff${d.id}"></div>` : ""}
 ${d.items.map((i) => `<div class="card"><div class="row"><b>${esc(i.title)}</b><b>${i.hours} h · $${i.hours * d.rate}</b></div><small>${i.approach}</small> <small class="${i.extra ? "warn" : ""}">${i.change} ${i.extra ? "· Review separately" : ""}</small><p>${esc(i.acceptance)} ${esc(i.question)}</p>${i.tasks?.length?`<details><summary>Developer estimate</summary>${i.tasks.map(t=>`<p>${esc(t.task)} · ${t.hours} h · $${t.price}</p>`).join("")}</details>`:""}<details><summary>Meeting evidence</summary>${esc(i.quote)}${refs(i.sources)}</details></div>`).join("")}
 ${d.removed.map((r) => "<p>Removed · " + esc(r) + "</p>").join("")}<details><summary>Client proposal</summary><pre>${esc(d.proposal)}</pre></details>
 <div class="actions">${d.approved ? `<a href="/scope/${d.id}/export">Download approved proposal ↓</a>` : btn("Approve version", "approve(" + d.id + ")", "primary")}</div>`;
  if (d.baseline) compareVersion(d);
}
async function boot() {
  const controls = document.querySelectorAll("header button, #health");
  controls.forEach(b => b.disabled = true);
  try {
    await update();
    await go("knowledge");
    controls.forEach(b => b.disabled = false);
    if (!window.browserAPI) setInterval(update, 20000);
  } catch {
    screenArea.innerHTML = '<article><h2>Could not open Consult Desk</h2><p>Check your connection and reload.</p><button onclick="location.reload()">Try again</button></article>';
  }
}
boot();
