// The browser remembers which incident IDs to show. Report state comes from SQLite.
const INCIDENT_TRACKING_KEY = "supplyguard_ui_incidents_v2";
const INCIDENT_ID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
let trackedIncidents = readTrackedIncidents();
let incidents = [];
let syncGeneration = 0;

function readTrackedIncidents() {
    try {
        const entries = JSON.parse(localStorage.getItem(INCIDENT_TRACKING_KEY) || "[]");
        const tracked = new Map();
        for (const entry of entries) {
            if (typeof entry?.incident_id !== "string" || !INCIDENT_ID.test(entry.incident_id)) continue;
            const incident_id = entry.incident_id.toLowerCase();
            tracked.set(incident_id, {
                incident_id, notice: typeof entry.notice === "string" ? entry.notice.slice(0, 150) : "",
                created: typeof entry.created === "string" && Number.isFinite(Date.parse(entry.created))
                    ? entry.created : null,
            });
        }
        return tracked;
    } catch {
        return new Map();
    }
}

function rememberTrackedIncidents() {
    try {
        localStorage.setItem(INCIDENT_TRACKING_KEY, JSON.stringify([...trackedIncidents.values()]));
        return true;
    } catch {
        return false;
    }
}

function incidentSyncStatus(message) {
    for (const id of ["overviewSyncStatus", "incidentSyncStatus"]) {
        const status = document.getElementById(id);
        status.hidden = !message;
        status.textContent = message;
    }
}

async function getSavedReports(ids) {
    const response = await fetch("/api/v1/incidents/lookup", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({incident_ids: ids}),
        cache: "no-store",
    });
    if (!response.ok) throw new Error("Could not load incidents from SQLite.");
    return (await response.json()).reports;
}

async function syncIncidents() {
    const generation = ++syncGeneration;
    const ids = [...trackedIncidents.keys()];
    const loaded = [];
    if (ids.length) incidentSyncStatus("Loading saved incident reports…");
    try {
        for (let start = 0; start < ids.length; start += 100) {
            loaded.push(...await getSavedReports(ids.slice(start, start + 100)));
        }
        if (generation !== syncGeneration) return;
        incidents = loaded.map(report => ({
            ...trackedIncidents.get(report.incident_id), status: report.status, report,
        }));
        const missing = ids.length - loaded.length;
        const localSaved = rememberTrackedIncidents();
        incidentSyncStatus(missing
            ? missing + " tracked incident(s) are missing from the current database."
            : localSaved ? "" : "This browser could not save the list of tracked IDs.");
        refresh();
    } catch {
        if (generation === syncGeneration) incidentSyncStatus(
            "SQLite could not be reached. Any displayed reports are from the last successful lookup."
        );
    }
}

function addReport(report, notice) {
    const id = report.incident_id;
    const reference = trackedIncidents.get(id) || {
        incident_id: id, notice: (notice || "").slice(0, 150), created: new Date().toISOString(),
    };
    trackedIncidents.set(id, reference);
    incidents = [{...reference, status: report.status, report}, ...incidents.filter(item => item.incident_id !== id)];
    rememberTrackedIncidents();
    refresh();
    void syncIncidents();
    void loadWorkspaceOverview();
}

async function trackIncident(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const input = form.elements.incidentId;
    const button = form.querySelector("button");
    const status = document.getElementById("trackStatus");
    const id = input.value.trim().toLowerCase();
    if (!INCIDENT_ID.test(id)) {
        status.textContent = "Enter the full incident UUID.";
        return;
    }
    button.disabled = true;
    status.textContent = "Looking up the incident…";
    try {
        const [report] = await getSavedReports([id]);
        if (!report) {
            status.textContent = "This incident was not found in the current database.";
            return;
        }
        addReport(report, report.source_evidence?.source_name || "Saved disruption");
        form.reset();
        status.textContent = "Saved incident added to this browser.";
    } catch (error) {
        status.textContent = error.message;
    } finally {
        button.disabled = false;
    }
}

window.addEventListener("storage", event => {
    if (event.key !== INCIDENT_TRACKING_KEY) return;
    trackedIncidents = readTrackedIncidents();
    void syncIncidents();
});

let workspaceOverview = null;
let overviewKey = "";
let overviewGeneration = 0;

async function loadWorkspaceOverview(event) {
    event?.preventDefault();
    const input = document.getElementById("overviewKey");
    const key = event ? input.value : overviewKey;
    if (!key) return;
    input.value = "";
    const generation = ++overviewGeneration;
    const message = document.getElementById("workspaceOverviewStatus");
    message.textContent = "Loading workspace incidents…";
    try {
        const response = await fetch("/api/v1/overview", {headers: {"X-API-Key": key}, cache: "no-store"});
        if (generation !== overviewGeneration) return;
        if (response.status === 401) {
            lockWorkspaceOverview();
            message.textContent = "Approval key was rejected.";
            return;
        }
        if (!response.ok) throw new Error("Workspace overview is unavailable.");
        const snapshot = await response.json();
        if (generation !== overviewGeneration) return;
        overviewKey = key;
        workspaceOverview = snapshot;
        document.getElementById("lockOverview").hidden = false;
        message.textContent = "Showing saved workspace incidents.";
        refresh();
    } catch (error) {
        if (generation === overviewGeneration) {
            message.textContent = error.message + (workspaceOverview ? " Showing the last loaded workspace values." : "");
        }
    }
}

function lockWorkspaceOverview() {
    ++overviewGeneration;
    overviewKey = "";
    workspaceOverview = null;
    document.getElementById("lockOverview").hidden = true;
    document.getElementById("workspaceOverviewStatus").textContent = "Showing incidents tracked in this browser.";
    refresh();
}

function finalMitigationMarkup(report) {
    const final = report.final_mitigation;
    if (!final || report.status !== "COMPLETED") return "";
    const a = report.assessment, quotes = a.quote_review, model = final.model, email = final.email;
    const amount = n => n == null ? "Unavailable" : (n / 100).toLocaleString("en-IN", {style:"currency",currency:"INR"});
    const metric = (name, value) => '<div><small>'+esc(name)+'</small><strong>'+esc(value)+'</strong></div>';
    const suppliers = quotes.allocations.map(line =>
        '<div class="mitigation-supplier"><strong>'+esc(line.legal_name)+'</strong> · '+esc(line.sid)+
        '<p>'+esc(line.units)+' '+esc(a.unit)+' · Usable '+esc(line.usable)+' · Quote valid through '+esc(line.expires)+'</p>'+
        '<small>Purchase '+amount(line.units*line.price)+' + freight '+amount(line.freight)+' = '+amount(line.landed_paise)+'</small></div>'
    ).join("");
    return `<section id="finalMitigation">
      <small>SYNTHETIC · REVIEW APPROVED · NO ORDER PLACED</small>
      <h2>Final mitigation report · ${esc(a.po)}</h2>
      <p>Deadline ${esc(a.due)} · Reported arrival ${esc(a.eta)} · ${esc(a.delay_days)} days late</p>
      <div class="mitigation-metrics">
        ${metric("Gross exposure",amount(a.gross_paise))}
        ${metric("Backup spend",amount(quotes.spend_paise))}
        ${metric("Modeled mitigation cost",amount(model?.cost_paise))}
        ${metric("Estimated savings",amount(model?.savings_paise))}
      </div>
      <p>${model ? "Modeled cost includes backup spend. Savings are projected." : "No matching cost scenario. Savings are unknown."}</p>
      <small>Potential supplier charge ${amount(a.potential_supplier_charge_paise)} · Separate from savings · ${esc(a.citation)}</small>
      <h3>Selected backup supplier</h3>
      ${suppliers || "<p>No backup required.</p>"}
      <p>Additional shortage ${esc(a.incremental)} ${esc(a.unit)} · Unfilled after planned allocation ${esc(quotes.unfilled)} ${esc(a.unit)}</p>
      <h3>Email draft <span class="status paused">Unsent</span></h3>
      <div class="mitigation-letter">
        <p>To &nbsp; ${esc(email.recipient || "Verify supplier address")}</p>
        <strong>${esc(email.subject)}</strong>
        <pre id="approvedDraft">${esc(email.body)}</pre>
        <button type="button" class="btn small" id="copyApprovedDraft">Copy draft</button>
        <span role="status" id="copyDraftStatus"></span>
      </div>
    </section>`;
}

document.addEventListener("click", async event => {
    if (event.target.id !== "copyApprovedDraft") return;
    const status = document.getElementById("copyDraftStatus");
    try {
        await navigator.clipboard.writeText(document.getElementById("approvedDraft").textContent);
        status.textContent = "Copied. Nothing sent.";
    } catch {
        status.textContent = "Select the draft text to copy it manually.";
    }
});

async function openSavedReport(id) {
    showPage("incidents");
    try {
        if (!INCIDENT_ID.test(id)) throw Error();
        const response = await fetch("/api/v1/incidents/"+id,{cache:"no-store"});
        if (!response.ok) throw Error();
        const report = await response.json();
        if (report.incident_id !== id) throw Error();
        addReport(report,(report.affected_pos || []).join(", "));
        viewIncident(id);
    } catch {
        document.getElementById("trackStatus").textContent="Could not open this saved incident.";
    }
}
