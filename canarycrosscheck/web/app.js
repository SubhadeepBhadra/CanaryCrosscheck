"use strict";
const $ = (id) => document.getElementById(id);
const archive = window.RECORDED_RUNS;
const labels = {
  match_flows: "Match checkout flows",
  trace_errors: "Trace internal errors",
  check_timeouts: "Check gateway timeouts",
  replay_pairs: "Replay paired orders",
};
const planners = {
  local: "Adaptive",
  bandit: "Learned · bandit",
  fixed: "Fixed order",
  groq: "Groq",
};
const statuses = {
  approved: "Approved",
  rejected: "Rejected",
  pending: "Awaiting review",
  waiting: "Waiting for traffic",
  complete: "Complete",
};
const num = (v) => v.toLocaleString("en-US");
const pct = (v) => (v == null ? "—" : (100 * v).toFixed(2) + "%");
const pp = (v) => (v > 0 ? "+" : "") + (v * 100).toFixed(2) + " pp";
const esc = (v) =>
  String(v).replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
let current,
  config,
  busy = false;

async function request(path, body) {
  const response = await fetch(
    "/api/" + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
  const output = await response.json();
  if (!response.ok)
    throw new Error(
      typeof output.detail === "string"
        ? output.detail
        : "Check the input fields and try again.",
    );
  return output;
}
function notice(message = "", error = false) {
  $("notice").className = error ? "error" : "";
  $("notice").textContent = message;
}
async function during(action, message) {
  if (busy) return;
  busy = true;
  notice(message);
  const controls = [
    ...document.querySelectorAll(
      "button:not(:disabled),select:not(:disabled),input:not(:disabled)",
    ),
  ];
  controls.forEach((el) => (el.disabled = true));
  try {
    await action();
    notice();
  } catch (e) {
    notice(e.message, true);
  } finally {
    controls.forEach((el) => (el.disabled = false));
    busy = false;
    updateForm();
  }
}

function chart(ov) {
  const all = [...ov.stable.trend, ...ov.canary.trend].filter((v) => v != null);
  const top = Math.max(
    0.04,
    (Math.ceil((Math.max(...all) * 100) / 4) * 4) / 100,
  );
  const x = (i) => 54 + (i / 19) * 518,
    y = (v) => 163 - (v / top) * 147;
  const grid = Array.from({ length: 5 }, (_, i) => {
    const value = (top * i) / 4;
    return `<line x1="54" x2="572" y1="${y(value)}" y2="${y(value)}" stroke="#dfe6e0" stroke-dasharray="3 3"/>
      <text x="42" y="${y(value) + 4}" text-anchor="end">${Math.round(100 * value)}%</text>`;
  }).join("");
  const axis = [0, 4, 9, 14, 19]
    .map(
      (i) => `<text text-anchor="middle" y="187" x="${x(i)}">${i + 1}m</text>`,
    )
    .join("");
  function line(build, color) {
    const points = ov[build].trend;
    const path = points
      .map((v, i) =>
        v == null
          ? ""
          : (points[i - 1] == null ? "M" : "L") + x(i) + "," + y(v),
      )
      .join(" ");
    return (
      `<path d="${path}" fill="none" stroke="${color}" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>` +
      points
        .map((v, i) =>
          v == null
            ? ""
            : `<circle cx="${x(i)}" cy="${y(v)}" r="${i === 19 ? 4.5 : 2.6}" fill="${color}">
        <title>${build} · minute ${i + 1} · ${pct(v)}</title></circle>`,
        )
        .join("")
    );
  }
  const metric = (
    b,
    color,
  ) => `<div class="measure"><div class="legend"><i class="dot ${color}"></i>${b === "stable" ? "Stable" : "Canary"}</div>
    <div class="value ${color}">${pct(ov[b].rate)}</div><small>${num(ov[b].fail)} of ${num(ov[b].n)} failed</small></div>`;
  return `<section class="panel chart">
    <div class="section-head"><h2>Failure rate</h2><small>${num(ov.stable.n + ov.canary.n)} orders · 20 min</small></div>
    <div class="measures">${metric("stable", "green")}${metric("canary", "orange")}
    <div class="measure"><div class="legend">Raw gap</div><div class="value">${pp(ov.gap)}</div><small>Canary − stable</small></div></div>
    <svg viewBox="0 0 598 201" class="plot" role="img" aria-label="Stable and canary failure rates per minute">
      ${grid}${axis}${line("stable", "#117760")}${line("canary", "#d16b34")}
    </svg>
    <div class="caption"><b>Simple 3 pp rule</b> &nbsp; ${ov.signal === "up" ? "Recommend rollback" : "Keep current traffic"}. This rule uses the unrounded raw gap.</div>
  </section>`;
}

function breakdown(run) {
  const matched = run.steps.find((s) => s.tool === "match_flows")?.result;
  const pairs = run.steps.find((s) => s.tool === "replay_pairs")?.result;
  if (!matched && !pairs) return "";
  let body = "";
  if (matched) {
    const bars = ["stable", "canary"]
      .map((b) => {
        const share = matched.cells[1][b].n / run.overview[b].n;
        return `<div class="stack-label"><b>${b === "stable" ? "Stable" : "Canary"}</b><span>${pct(share)} guest · ${pct(1 - share)} saved</span></div>
      <div class="segment"><span class="${b}" style="width:${100 * share}%"></span></div>`;
      })
      .join("");
    const rows = matched.cells
      .map(
        (r) => `<tr><td>${r.flow === "guest" ? "Guest" : "Saved"}</td>
      ${["stable", "canary"].map((b) => `<td>${pct(r[b].rate)} <small>(${num(r[b].n)})</small></td>`).join("")}</tr>`,
      )
      .join("");
    body = `<div class="section-head"><h2>Traffic mix</h2><span class="metric">${matched.gap == null ? "Insufficient overlap" : "Matched gap " + pp(matched.gap)}</span></div>
      <div class="bars">${bars}</div><table><thead><tr><th>Flow</th><th>Stable failures (n)</th><th>Canary failures (n)</th></tr></thead><tbody>${rows}</tbody></table>
      <div class="caption">${matched.gap == null ? esc(matched.summary) : "Matched rates weight both builds by the canary’s flow proportions. Counts in brackets are total orders."}</div>`;
  } else {
    body = `<div class="section-head"><h2>Paired replay</h2><span class="metric">${num(pairs.n)} pairs</span></div>
      <div class="measures"><div class="measure"><span class="quiet">Only stable succeeded</span><div class="value orange">${num(pairs.lost)}</div></div>
      <div class="measure"><span class="quiet">Only canary succeeded</span><div class="value green">${num(pairs.gained)}</div></div></div>
      <p class="caption">Both builds receive each captured order and the same gateway reply. This count covers all orders, including those originally served by stable.</p>`;
  }
  return `<section class="panel breakdown">${body}</section>`;
}
function recovery(run) {
  const info = run.recovery;
  if (!info) return "";
  const rows = info.history
    .map(
      (h) =>
        `<details><summary>${num(h.count)} → ${num(h.received)} orders</summary>
    <p>${esc(h.reason)}</p><small>${h.steps.map((s) => labels[s.tool]).join(" → ") || "Sample check"} · ${h.spent} credits used so far</small></details>`,
    )
    .join("");
  const waiting = run.status === "waiting";
  return `<section class="panel recovery">
     <div class="section-head"><h2>Evidence collection</h2><small>${info.revision} / 2 batches</small></div>
     ${rows}
     ${waiting ? '<p>Waiting for the local collector. The credit limit stays the same.</p><button class="plain" id="refresh">Refresh investigation</button>' : ""}
     ${info.escalation ? "<p><b>Engineer review needed.</b> " + esc(info.escalation) + "</p>" : ""}
     </section>`;
}
function attempts(step) {
  if (!step.attempts?.length) return "";
  return step.attempts.map((attempt, i) => {
    const method = attempt.method === "schema_choice" ? "Constrained choice" : "Function call";
    const result = esc(attempt.outcome).replaceAll("_", " ");
    return `<p>${i ? "Retry" : "First request"} · ${method} · ${result}</p>`;
  }).join("");
}
function trace(run) {
  const steps = run.steps
    .map((s, i) => {
      const scores = Object.entries(s.scores || {})
        .map(
          ([k, v]) =>
            `<div class="pair"><span>${labels[k] || esc(k)}</span><span>${v.toFixed(3)}${s.support ? " · " + num(s.support[k]) + " paths" : ""}</span></div>`,
        )
        .join("");
      return `<details class="step"><summary><div class="step-top"><span class="number">0${i + 1}</span>${labels[s.tool]}<span class="spacer"></span><small>${s.cost} cr</small></div>
      <p>${esc(s.result.summary)}</p></summary>
      <div class="detail"><div class="micro">${s.source} / ${s.tool}</div><p>${esc(s.reason)}</p>${attempts(s)}${s.constraint ? `<p>${esc(s.constraint)}</p>` : ""}${scores}
      <p>Observation · <b>${esc(s.result.signal)}</b></p></div></details>`;
    })
    .join("");
  const selected = run.steps.filter((step) => step.source === "groq").length;
  const retries = run.steps.filter((step) => step.attempts?.length === 2).length;
  const provider = run.mode === "groq" && run.steps.length
    ? `<p class="caption">Groq selected ${selected} of ${run.steps.length} checks${retries ? " · " + retries + (retries === 1 ? " retry" : " retries") : ""}</p>`
    : "";
  const fallback = run.steps.find((s) => s.fallback)?.fallback;
  return `<section class="panel trace"><div class="section-head"><h2>Agent trace</h2><small>${run.spent} / ${run.budget} credits used</small></div>
      ${provider}
      ${fallback ? `<p class="caption">${esc(fallback)}</p>` : ""}
      ${steps || '<div class="caption">The sample-size check stopped this run before any tool calls.</div>'}</section>`;
}
function receipt(r) {
  if (!r.ticket)
    return "<p>Review declined. No ticket was created and traffic was unchanged.</p>";
  const sim = r.simulation;
  return (
    `<p>${config.demo ? "Sandbox" : "Local"} ticket ${esc(r.ticket.id)} created.</p>` +
    (sim
      ? `<p>Rerouting the same ${num(sim.orders)} orders to stable changed simulated failures from <b>${num(sim.before)} to ${num(sim.after)}</b>. No live traffic changed.</p>`
      : "")
  );
}
function verdict(run) {
  const f = run.finding;
  let action = "";
  if (f.action) {
    let control = "";
    if (archive)
      control = `<details><summary>View recorded approval</summary>${receipt(run.receipt)}</details>`;
    else if (run.status === "pending")
      control = `<div class="actions"><button class="primary" id="approve">${config.demo ? "Approve simulation" : "Approve locally"}</button><button class="secondary" id="reject">Reject</button></div>`;
    else control = receipt(run.receipt);
    action = `<div class="proposal"><div class="micro">${archive ? "Recorded proposal" : run.status === "pending" ? "Proposed action" : "Reviewed action"}</div><h3>${esc(f.action)}</h3>${control}</div>`;
  }
  return `<section class="verdict"><div class="section-head"><div class="eyebrow">Agent finding</div>
    <span class="badge">${archive ? "Recorded run" : statuses[run.status]}</span></div><h2>${esc(f.title)}</h2><p>${esc(f.detail)}</p>${action}</section>`;
}
function memory(run) {
  if (archive) return "";
  const cards = (run.related || [])
    .map((m) => {
      const clues = Object.entries(m.signals)
        .map(([key, signal]) => labels[key] + " · " + signal)
        .join(" / ");
      const sim = m.simulation;
      return `<button class="match" data-run="${esc(m.run_id)}">
      <div class="section-head"><b>${esc(m.title)} →</b><small>${pp(m.gap)}</small></div>
      <div>${esc(clues)}</div><small>${new Date(m.created).toLocaleString()}${sim ? " · Simulated failures " + num(sim.before) + " → " + num(sim.after) : ""}</small></button>`;
    })
    .join("");
  return `<section class="panel breakdown"><div class="section-head"><h2>Incident memory</h2><small>${(run.related || []).length} similar</small></div>
  ${cards || '<p class="caption">No comparable approved incident yet. Approve a proposal and rerun a similar case to compare the evidence.</p>'}
  ${cards ? '<p class="caption">These approvals share at least two signals. Each new decision still needs its own evidence.</p>' : ""}
  ${run.trace_id ? '<details class="caption"><summary>OpenTelemetry trace ID</summary><code>' + esc(run.trace_id) + "</code></details>" : ""}</section>`;
}
async function compare() {
  const runs = await request(
    "runs/" + current.run_id + "/compare?learned=true",
    {},
  );
  $("comparison").innerHTML = `<section class="panel compare">
    <div class="section-head"><h2>${current.recovery ? "Final window" : "Same orders"} · ${current.budget} credits each</h2>
    <button id="closeCompare" class="plain">Close ×</button></div>
    <div class="comparison-grid">${runs
      .map(
        (r) => `<div>
      <div class="eyebrow">${planners[r.mode]} · ${r.spent} credits spent</div><h3>${esc(r.title)}</h3>
      <p class="caption">${r.path.map((k) => labels[k]).join(" → ") || "Stopped at the sample check"}</p>
    </div>`,
      )
      .join("")}</div></section>`;
  $("comparison").hidden = false;
  $("closeCompare").onclick = () => {
    $("comparison").hidden = true;
  };
}
function render(run) {
  $("comparison").hidden = true;
  $("compare").hidden = !!archive;
  $("compare").disabled = false;
  current = run;
  $("context").textContent =
    (run.sample === "CSV"
      ? "Imported CSV"
      : "Case " + run.sample + " / Seed " + run.seed) +
    " / " +
    planners[run.mode] +
    (run.confirm ? " / Paired confirmation" : "");
  $("workspace").innerHTML =
    `<div class="column">${chart(run.overview)}${breakdown(run)}${memory(run)}</div><div class="column">${verdict(run)}${recovery(run)}${trace(run)}</div>`;
  if ($("refresh"))
    $("refresh").onclick = () =>
      during(
        async () => load(await request("runs/" + run.run_id)),
        "Checking for more traffic…",
      );
  $("export").disabled = false;
  $("events").hidden = !!archive;
  $("events").href = "/api/runs/" + run.run_id + "/events";
  $("foot").textContent =
    (archive
      ? "Read-only playback"
      : config.demo
        ? "Temporary session"
        : "Single-user lab") +
    " · " +
    (run.sample === "CSV" ? "imported events" : "synthetic traffic");
  document.querySelectorAll(".match").forEach((card) => {
    card.onclick = () =>
      during(
        async () => load(await request("runs/" + card.dataset.run)),
        "Opening reviewed case…",
      );
  });
  for (const choice of ["approve", "reject"]) {
    const button = $(choice);
    if (button)
      button.onclick = () =>
        during(
          async () =>
            render(
              await request("runs/" + run.run_id + "/decision", { choice }),
            ),
          "Recording decision…",
        );
  }
}
function updateForm() {
  const imported = $("sample").value === "CSV";
  $("options").hidden = !!archive || imported;
  $("recoveryBox").hidden =
    $("sample").value !== "G" || $("mode").value === "groq";
  $("policyNote").textContent =
    $("confirm").checked && Number($("budget").value) < 6
      ? "With fewer than 6 credits, confirmation can turn an otherwise clear finding into a hold."
      : "Use 6 credits to check for hidden losses before clearing a release.";
  $("seedbox").hidden = imported || !!archive;
  $("seed").disabled = imported;
  $("uploader").hidden = !imported;
  $("file").required = imported;
  $("consent").hidden = $("mode").value !== "groq";
}
async function runNew() {
  const sample = $("sample").value;
  if (archive) return load(archive.runs[sample]);
  const body = {
    sample,
    seed: Number($("seed").value),
    budget: Number($("budget").value),
    mode: $("mode").value,
    recover:
      sample === "G" && $("mode").value !== "groq" && $("recover").checked,
    confirm: sample !== "CSV" && $("confirm").checked,
  };
  if (sample === "CSV") {
    const file = $("file").files[0];
    if (!file || file.size > 900000)
      throw new Error("Choose a CSV under 900 KB.");
    body.csv_text = await file.text();
  }
  render(await request("runs", body));
}
function toggleHistory(open) {
  $("archive").hidden = !open;
  $("work").hidden = open;
  $("history").classList.toggle("active", open);
  $("home").classList.toggle("active", !open);
}
function load(run) {
  render(run);
  $("sample").value = run.sample;
  $("seed").value = run.seed ?? 42;
  $("budget").value = run.budget;
  $("confirm").checked = !!run.confirm;
  $("recover").checked = run.sample !== "G" || !!run.recovery;
  $("mode").value = run.mode === "groq" && !config.groq ? "local" : run.mode;
  updateForm();
  toggleHistory(false);
}
async function historyList() {
  const rows = await request("runs");
  $("rows").replaceChildren();
  for (const r of rows) {
    const button = document.createElement("button");
    button.className = "history";
    button.innerHTML = `<span class="meta">${r.sample === "CSV" ? "CSV" : "Case " + r.sample + " · " + r.seed}</span>${esc(r.finding.title)}
      <span class="spacer"></span><small>${new Date(r.created).toLocaleString()}</small><span class="badge">${statuses[r.status]}</span>`;
    button.onclick = () =>
      during(
        async () => load(await request("runs/" + r.run_id)),
        "Opening investigation…",
      );
    $("rows").append(button);
  }
  toggleHistory(true);
}
async function init() {
  config = archive || (await request("config"));
  for (const [k, v] of Object.entries(config.samples))
    $("sample").add(new Option(k + " · " + v, k));
  if (archive) {
    document.body.classList.add("preview");
    $("scope").textContent = "Read-only playback";
    $("previewNote").hidden = false;
    $("history").hidden = $("modebox").hidden = $("budgetbox").hidden = true;
    $("run").textContent = "View recorded run →";
    return load(archive.runs.G);
  }
  if (config.demo) {
    $("scope").textContent = "Live sandbox";
    $("llm").hidden = true;
    $("helpLive").textContent =
      "This demo compares three planners on synthetic orders. Approvals and tickets are simulated. Only your browser session can see your runs. Export any results you want to keep.";
    $("help").querySelector("h3:last-of-type").hidden = true;
    $("help").querySelector("p:last-of-type").hidden = true;
    $("previewNote").textContent =
      "Try case I with 4 credits, then compare planners. Cases I–L were excluded from training.";
    $("previewNote").hidden = false;
  } else {
    $("sample").add(new Option("Import CSV…", "CSV"));
  }
  $("llm").disabled = !config.groq;
  if (!config.groq) $("llm").textContent = "Groq · key required";
  const rows = await request("runs");
  if (rows.length) load(await request("runs/" + rows[0].run_id));
  else await runNew();
}
$("home").onclick = () => toggleHistory(false);
$("history").onclick = () => during(historyList, "Opening history…");
$("sample").onchange =
  $("mode").onchange =
  $("confirm").onchange =
  $("budget").onchange =
    updateForm;
$("controls").onsubmit = (e) => {
  e.preventDefault();
  during(runNew, "Investigating the checkout window…");
};
$("guide").onclick = () => $("help").showModal();
$("compare").onclick = () =>
  during(compare, "Running all three planners on the same orders…");
$("export").onclick = () => {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(
    new Blob([JSON.stringify(current, null, 2)], { type: "application/json" }),
  );
  link.download = "canarycrosscheck-" + current.run_id.slice(0, 10) + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
};
during(init, "Loading lab…");
