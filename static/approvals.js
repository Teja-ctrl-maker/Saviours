(() => {
    "use strict";
    const byId = (id) => document.getElementById(id);
    const emailStatus = byId("emailApprovalStatus");
    const runField = byId("emailApprovalRun");
    const keyField = byId("emailApprovalKey");
    const decisionForm = byId("emailDecision");
    const actionField = byId("emailDecisionAction");
    const approveSend = byId("approveAndSendEmail");
    let review = null;
    let reviewKey = "";
    let busy = false;
    let generation = 0;
    let incident = null;

    async function call(path, key, body) {
        const headers = key ? {"X-API-Key": key} : {};
        if (body !== undefined) headers["Content-Type"] = "application/json";
        const response = await fetch(path, {
            cache: "no-store", method: body === undefined ? "GET" : "POST", headers,
            body: body === undefined ? undefined : JSON.stringify(body),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) {
            const detail = Array.isArray(result.detail) ? result.detail.map((item) => item.msg).join(" ") : result.detail;
            throw new Error(typeof detail === "string" ? detail : `Approval request failed (HTTP ${response.status}).`);
        }
        return result;
    }

    function lock() {
        generation += 1;
        review = null;
        reviewKey = "";
        keyField.value = "";
        keyField.required = true;
        byId("emailApprovalCase").hidden = true;
        byId("lockEmailApproval").hidden = true;
        for (const id of ["emailCaseHeading", "emailCaseSummary", "emailCaseReport", "emailFrom", "emailTo",
            "emailSubject", "emailDeliveryReceipt", "emailDeliveryHelp"]) byId(id).textContent = "";
        byId("emailReplyBody").value = "";
        decisionForm.reset();
        emailStatus.textContent = "";
    }

    function path(runId, action = "") {
        return `/api/v1/approval-email/${encodeURIComponent(runId)}${action ? "/" + action : ""}`;
    }

    function toggleEvidence() {
        const reassess = actionField.value === "REASSESS";
        const claim = reassess && byId("emailReviewClaim").value === "CLAIMED";
        byId("emailReviewEvidence").hidden = !reassess;
        byId("emailReviewDate").required = reassess;
        byId("emailClaimFields").hidden = !claim;
        for (const id of ["emailClaimEvent", "emailClaimIssuer", "emailClaimOnset",
            "emailClaimReceived", "emailClaimReference", "emailClaimDays"]) byId(id).required = claim;
    }

    function evidence() {
        const claimType = byId("emailReviewClaim").value;
        let claim = claimType ? {state: claimType} : null;
        if (claimType === "CLAIMED") {
            claim = {
                ...claim, event: byId("emailClaimEvent").value, issuer_type: byId("emailClaimIssuer").value,
                onset_date: byId("emailClaimOnset").value, buyer_received_on: byId("emailClaimReceived").value,
                evidence_ref: byId("emailClaimReference").value,
                documented_attributable_days: byId("emailClaimDays").valueAsNumber,
            };
        }
        const quantity = byId("emailReviewUnits");
        return {
            as_of_ist: byId("emailReviewDate").value,
            complete_quantity_confirmed: byId("emailReviewComplete").checked,
            outstanding_units: quantity.value === "" ? null : quantity.valueAsNumber, claim,
        };
    }

    function render() {
        const {workflow, delivery} = review;
        const report = workflow.report;
        const assessment = workflow.assessment;
        const order = assessment?.purchase_order;
        byId("emailApprovalCase").hidden = false;
        byId("lockEmailApproval").hidden = false;
        byId("emailCaseHeading").textContent = order ? `${order.po_id} · ${order.company_name}` : "Email workflow";
        const summary = [assessment?.response?.summary, assessment?.response?.next_action].filter(Boolean).join(" ");
        byId("emailCaseSummary").textContent = summary || workflow.status.replaceAll("_", " ").toLowerCase();
        byId("emailCaseReport").textContent = JSON.stringify(report ?? workflow, null, 2);

        decisionForm.hidden = workflow.status !== "PAUSED_HITL_REQUIRED";
        if (!decisionForm.hidden) {
            const actions = [["REQUEST_EVIDENCE", "Prepare a clarification reply"], ["REJECT", "Reject and close"]];
            if (!workflow.review_reasons.includes("INCOMPLETE_FINANCIAL_EVIDENCE")) {
                actions.unshift(["APPROVE", "Approve assessment and prepare reply"]);
            }
            if (assessment?.arrival) actions.push(["REASSESS", "Add verified evidence and recalculate"]);
            decisionForm.reset();
            actionField.replaceChildren(...actions.map(([value, label]) => new Option(label, value)));
            byId("emailReviewDate").value = assessment?.as_of_ist ?? "";
            byId("emailReviewUnits").max = order?.quantity ?? "";
            toggleEvidence();
        }

        const plan = delivery.plan;
        const direct = plan?.provider === "gmail_api";
        const draft = byId("emailReplyBody");
        byId("emailReply").hidden = !report?.reply_draft;
        draft.value = plan?.body ?? report?.reply_draft ?? "";
        draft.readOnly = Boolean(plan);
        byId("emailEnvelope").hidden = !plan;
        byId("emailFrom").textContent = plan?.parent?.mailbox ?? "";
        byId("emailTo").textContent = plan?.parent?.sender ?? "";
        byId("emailSubject").textContent = plan?.subject ?? "";
        byId("prepareEmail").hidden = Boolean(plan) || !delivery.direct_ready;
        approveSend.hidden = !(direct && delivery.direct_ready && ["PENDING_APPROVAL", "APPROVED"].includes(delivery.status));
        byId("reconcileEmail").hidden = !(direct && delivery.direct_ready &&
            ["SENDING", "RECONCILIATION_REQUIRED"].includes(delivery.status));
        byId("emailDeliveryHelp").textContent = review.saved_chatgpt
            ? "Saved ChatGPT output from the original procurement test."
            : plan && !direct
            ? "This older reply is already bound to another delivery method. It cannot be sent again here."
            : !delivery.direct_ready
                ? "The company Gmail account needs a direct delivery connection before the website can send."
                : plan ? "Review the complete message and verified recipient before approving the send."
                    : "Edit the draft in your own words, then verify the original Gmail thread to see the exact message for approval.";
        byId("emailDeliveryReceipt").textContent = delivery.status === "SENT"
            ? `Gmail confirmed the reply in the original thread. Message ID ${delivery.sent_message_id}.`
            : ["SENDING", "RECONCILIATION_REQUIRED"].includes(delivery.status)
                ? "Delivery is unconfirmed. Check Gmail for the original send before taking any further action." : "";
    }

    function setBusy(value) {
        busy = value;
        for (const id of ["openEmailApproval", "emailDecision", "emailReply"]) {
            byId(id).querySelectorAll("button").forEach((button) => { button.disabled = value; });
        }
    }

    byId("openEmailApproval").addEventListener("submit", async (event) => {
        event.preventDefault();
        if (busy) return;
        const key = keyField.value || reviewKey;
        const runId = runField.value.trim();
        lock();
        const currentGeneration = generation;
        setBusy(true);
        emailStatus.textContent = "Loading saved approval…";
        try {
            const result = await call(path(runId || "saved-chatgpt"), key);
            if (currentGeneration !== generation) return;
            review = result;
            reviewKey = key;
            keyField.required = false;
            render();
            emailStatus.textContent = result.saved_chatgpt ? "Saved ChatGPT report and reply loaded." : "Saved approval loaded.";
        } catch (error) {
            if (currentGeneration === generation) emailStatus.textContent = error.message;
        } finally {
            setBusy(false);
        }
    });

    async function submit(action, body) {
        if (!review || busy) return;
        const runId = review.workflow.run_id;
        const currentGeneration = generation;
        setBusy(true);
        emailStatus.textContent = action === "send" ? "Sending the approved reply…" : "Saving approval…";
        try {
            const changed = await call(path(runId, action), reviewKey, body);
            if (currentGeneration !== generation) return;
            if (action === "review") review.workflow = changed;
            else review.delivery = {...changed, direct_ready: review.delivery.direct_ready};
            render();
            emailStatus.textContent = action === "prepare" ? "Preview prepared. Review the exact reply before sending." : "";
        } catch (error) {
            if (currentGeneration === generation) emailStatus.textContent = error.message;
        } finally {
            setBusy(false);
        }
    }

    actionField.addEventListener("change", toggleEvidence);
    byId("emailReviewClaim").addEventListener("change", toggleEvidence);
    decisionForm.addEventListener("submit", (event) => {
        event.preventDefault();
        const action = actionField.value;
        void submit("review", {checkpoint_id: review.workflow.checkpoint_id, action,
            evidence: action === "REASSESS" ? evidence() : null, note: byId("emailDecisionNote").value});
    });
    byId("prepareEmail").addEventListener("click", () => {
        const reply = byId("emailReplyBody").value;
        if (!reply.trim()) {
            emailStatus.textContent = "Enter the full reply before preparing it.";
            return;
        }
        void submit("prepare", {checkpoint_id: review.workflow.checkpoint_id, reply_body: reply});
    });
    approveSend.addEventListener("click", () => { void submit("send", {plan_hash: review.delivery.plan_hash}); });
    byId("reconcileEmail").addEventListener("click", () => { void submit("reconcile", {}); });
    byId("lockEmailApproval").addEventListener("click", lock);

    const incidentForm = byId("incidentApprovalForm");
    const backupSelect = byId("incidentBackupPlan");
    const backupSummary = byId("incidentBackupSummary");
    const incidentSubmit = incidentForm.querySelector('button[type="submit"]');

    function closeIncident() {
        incident = null;
        incidentForm.reset();
        incidentForm.hidden = true;
        byId("incidentBackupField").hidden = true;
        backupSelect.replaceChildren();
        backupSummary.textContent = "";
        byId("incidentApprovalReport").textContent = "";
        byId("incidentApprovalStatus").textContent = "";
    }

    function renderBackupSelection() {
        const selected = incident.options.find(plan => plan.plan_id === backupSelect.value);
        backupSummary.textContent = selected
            ? `Simulated ERP · Backup purchase ${money(selected.total_backup_cost)} · Exposure ${money(selected.incremental_cost)} · ${selected.lead_time_days} days`
            : "The simulated offers cannot cover the full quantity by the deadline. This approval keeps the original order.";
        incidentSubmit.textContent = selected ? "Approve selected plan" : "Approve keeping the original order";
    }

    backupSelect.addEventListener("change", renderBackupSelection);
    document.addEventListener("approvals:lock", () => { lock(); closeIncident(); });
    document.addEventListener("approvals:incident", async (event) => {
        const saved = incidents.find((item) => item.incident_id === event.detail);
        if (!saved) return;
        closeIncident();
        const review = {saved, options: null};
        incident = review;
        byId("incidentApprovalTitle").textContent = `Review incident ${short(saved.incident_id)}`;
        byId("incidentApprovalReport").textContent = JSON.stringify(saved.report, null, 2);
        incidentForm.hidden = false;
        backupSummary.textContent = "Loading feasible supplier plans…";
        incidentSubmit.textContent = "Approve incident";
        incidentSubmit.disabled = true;
        try {
            const result = await call(`/api/v1/incidents/${encodeURIComponent(saved.incident_id)}/backup-options`);
            if (incident !== review) return;
            review.options = result.options;
            const choices = result.options.map(plan => {
                const suppliers = plan.allocations.map(row => `${row.supplier_name} (${row.supplier_id}) × ${row.quantity}`).join(" + ");
                const label = `${suppliers} · ${money(plan.total_backup_cost)} · ${plan.lead_time_days} days`;
                return new Option(plan.plan_id === result.recommended_plan_id ? `Recommended · ${label}` : label, plan.plan_id);
            });
            backupSelect.replaceChildren(...choices);
            backupSelect.value = result.recommended_plan_id ?? "";
            backupSelect.disabled = false;
            byId("incidentBackupField").hidden = choices.length === 0;
            renderBackupSelection();
            incidentSubmit.disabled = false;
            (choices.length ? backupSelect : byId("incidentApprovalKey")).focus();
        } catch (error) {
            if (incident !== review) return;
            backupSummary.textContent = "";
            byId("incidentApprovalStatus").textContent = error.message;
        }
    });
    byId("closeIncidentApproval").addEventListener("click", closeIncident);
    incidentForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (!incident?.options || incidentSubmit.disabled) return;
        const review = incident;
        const saved = review.saved;
        const body = {
            comment: "Approved by dashboard reviewer",
            backup_plan_id: backupSelect.value || "keep-original",
        };
        incidentSubmit.disabled = true;
        backupSelect.disabled = true;
        try {
            const report = await call(`/api/v1/incidents/${encodeURIComponent(saved.incident_id)}/approve`,
                byId("incidentApprovalKey").value, body);
            addReport(report, saved.notice);
            if (incident === review) closeIncident();
            toast("Approved plan saved to the incident.");
        } catch (error) {
            if (incident === review) byId("incidentApprovalStatus").textContent = error.message;
        } finally {
            if (incident === review) {
                incidentSubmit.disabled = false;
                backupSelect.disabled = false;
            }
        }
    });

    const query = new URLSearchParams(location.search);
    const linkedRun = query.get("emailApproval");
    if (linkedRun === "saved" || (linkedRun && /^[a-fA-F0-9-]{36}$/.test(linkedRun))) {
        runField.value = linkedRun === "saved" ? "" : linkedRun;
        showPage("approvals");
    } else if (query.get("page") === "approvals") {
        showPage("approvals");
    }
})();
