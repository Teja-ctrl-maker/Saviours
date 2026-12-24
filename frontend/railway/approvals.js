(() => {
    "use strict";
    const byId = (id) => document.getElementById(id);
    const emailStatus = byId("emailApprovalStatus");
    const queueStatus = byId("emailQueueStatus");
    const runField = byId("emailApprovalRun");
    const keyField = byId("emailApprovalKey");
    const decisionForm = byId("emailDecision");
    const actionField = byId("emailDecisionAction");
    const approveSend = byId("approveAndSendEmail");
    const approveChat = byId("approveChatEmail");
    const approveSample = byId("approveSampleReply");
    let review = null;
    let reviewKey = "";
    let busy = false;
    let generation = 0;
    let refreshTimer = null;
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

    function clearPreview() {
        clearTimeout(refreshTimer);
        review = null;
        byId("emailApprovalCase").hidden = true;
        byId("emailLlmReview").hidden = true;
        for (const id of ["emailCaseHeading", "emailCaseSummary", "emailCaseReport", "emailFrom", "emailTo",
            "emailSubject", "emailDeliveryReceipt", "emailDeliveryHelp", "emailPenaltyFact", "emailBackupFact",
            "emailPenaltyStudy", "emailBackupStudy", "emailReplyRationale", "sampleReplySubject"]) byId(id).textContent = "";
        byId("emailReplyBody").value = "";
        byId("emailReceiptLink").hidden = true;
        byId("emailReceiptLink").removeAttribute("href");
        decisionForm.reset();
        emailStatus.textContent = "";
    }

    function lock() {
        generation += 1;
        clearPreview();
        reviewKey = "";
        keyField.value = "";
        keyField.required = true;
        byId("emailUnlockField").hidden = false;
        byId("unlockEmailQueue").hidden = false;
        byId("lockEmailApproval").hidden = true;
        byId("refreshEmailQueue").hidden = true;
        byId("emailQueue").hidden = true;
        byId("emailQueueRows").replaceChildren();
        queueStatus.textContent = "Enter your approval key to view pending replies.";
        updateApprovalCount(null);
    }

    function path(runId, action = "") {
        return `/api/v1/approval-email/${encodeURIComponent(runId)}${action ? "/" + action : ""}`;
    }

    function renderQueue(replies, warning) {
        const rows = replies.map(({run_id, subject, kind}) => {
            const row = document.createElement("tr");
            row.insertCell().textContent = subject;
            const status = document.createElement("span");
            status.className = "status paused";
            status.textContent = kind === "sample" ? "Sample · awaiting approval" : "Awaiting approval";
            row.insertCell().append(status);
            const open = document.createElement("button");
            open.type = "button";
            open.className = "btn primary small";
            open.textContent = "Review reply";
            open.setAttribute("aria-label", `Review reply for ${subject}`);
            open.addEventListener("click", () => { void openPreview(run_id); });
            row.insertCell().append(open);
            return row;
        });
        byId("emailQueueRows").replaceChildren(...rows);
        byId("emailQueueTable").hidden = replies.length === 0;
        queueStatus.textContent = replies.length
            ? `${replies.length} supplier ${replies.length === 1 ? "reply awaits" : "replies await"} approval.`
            : warning ? "No sample replies are awaiting approval." : "No supplier replies are awaiting approval.";
        if (warning) queueStatus.textContent += " " + warning;
        updateApprovalCount(replies.length);
    }

    async function refreshQueue() {
        const currentGeneration = generation;
        try {
            const result = await call(path("queue"), reviewKey);
            if (currentGeneration === generation) renderQueue(result.replies, result.warning);
        } catch (error) {
            if (currentGeneration === generation) queueStatus.textContent = error.message;
        }
    }

    async function openPreview(runId) {
        if (!reviewKey || busy) return;
        const currentGeneration = ++generation;
        clearPreview();
        setBusy(true);
        emailStatus.textContent = "Loading reply…";
        try {
            const result = await call(path(runId), reviewKey);
            if (currentGeneration !== generation) return;
            review = result;
            render();
            emailStatus.textContent = result.saved_chatgpt ? "Saved ChatGPT report and reply loaded." : "";
            byId("emailCaseHeading").focus();
        } catch (error) {
            if (currentGeneration === generation) emailStatus.textContent = error.message;
        } finally {
            setBusy(false);
        }
    }

    const arrivalFields = ["emailReviewArrivalDay", "emailReviewArrivalKind", "emailReviewArrivalRef"];

    function toggleEvidence() {
        const reassess = actionField.value === "REASSESS";
        const claim = reassess && byId("emailReviewClaim").value === "CLAIMED";
        byId("emailReviewEvidence").hidden = !reassess;
        byId("emailReviewDate").required = reassess;
        const enteringArrival = reassess && (arrivalFields.some(id => byId(id).value.trim())
            || byId("emailReviewComplete").checked);
        for (const id of arrivalFields) byId(id).required = Boolean(enteringArrival);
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
        const day = byId("emailReviewArrivalDay").value;
        const arrival = day ? {
            day, kind: byId("emailReviewArrivalKind").value,
            evidence_ref: byId("emailReviewArrivalRef").value.trim(),
        } : null;
        return {
            as_of_ist: byId("emailReviewDate").value,
            arrival,
            complete_quantity_confirmed: byId("emailReviewComplete").checked,
            outstanding_units: quantity.value === "" ? null : quantity.valueAsNumber, claim,
        };
    }

    function watchHandoff() {
        clearTimeout(refreshTimer);
        if (!review || review.saved_chatgpt || !review.chat_handoff_ready) return;
        const {workflow, delivery} = review;
        const awaitingDraft = workflow.status === "COMPLETED" && !delivery.plan && !delivery.direct_ready;
        const awaitingReceipt = delivery.plan?.provider === "chatgpt" &&
            ["PENDING_APPROVAL", "APPROVED", "SENDING"].includes(delivery.status);
        if (!awaitingDraft && !awaitingReceipt) return;
        const currentGeneration = generation;
        refreshTimer = setTimeout(async () => {
            if (currentGeneration !== generation) return;
            if (!busy) {
                try {
                    const current = await call(path(workflow.run_id), reviewKey);
                    if (currentGeneration !== generation) return;
                    if (current.delivery.status !== delivery.status || current.delivery.plan_hash !== delivery.plan_hash) {
                        const revised = delivery.status === "PENDING_APPROVAL" && delivery.plan_hash &&
                            current.delivery.plan_hash !== delivery.plan_hash;
                        review = current;
                        render();
                        if (revised) emailStatus.textContent = "The reply was updated. Review the revised message before approving.";
                        if (current.delivery.status !== delivery.status) void refreshQueue();
                        return;
                    }
                } catch {
                    // Keep the last verified approval visible if a refresh fails.
                }
            }
            watchHandoff();
        }, 4000);
    }

    function render() {
        const {workflow, delivery} = review;
        const report = workflow.report;
        const plan = delivery.plan;
        const assessment = workflow.assessment;
        const order = assessment?.purchase_order;
        byId("emailApprovalCase").hidden = false;
        byId("emailCaseHeading").textContent = order ? `${order.po_id} · ${order.company_name ?? order.plant_id}` : "Email workflow";
        const summary = [assessment?.response?.summary, assessment?.response?.next_action].filter(Boolean).join(" ");
        byId("emailCaseSummary").textContent = summary || workflow.status.replaceAll("_", " ").toLowerCase();
        // The reply panel shows the current preview. Keep the report focused on the underlying evidence.
        const evidenceReport = report && plan ? {...report, reply_draft: undefined} : report ?? workflow;
        byId("emailCaseReport").textContent = JSON.stringify(evidenceReport, null, 2);
        const study = plan?.llm_review;
        byId("emailLlmReview").hidden = !study;
        if (study) {
            const penalty = assessment.contract_penalty;
            const backup = assessment.sourcing;
            const rate = penalty.clause_references?.rate_and_basis;
            const rule = rate ? ` · ${penalty.agreement_id} §${rate.section}` : "";
            const moneyOrPending = value => value == null ? "Undetermined" : `INR ${value}`;
            const allocations = backup.allocations.map(allocation => `${allocation.supplier_id} × ${allocation.units}`).join(" + ");
            byId("emailPenaltyFact").textContent = `${moneyOrPending(penalty.penalty_inr)}${rule}`;
            byId("emailBackupFact").textContent = [moneyOrPending(backup.backup_cost_inr), allocations].filter(Boolean).join(" · ");
            byId("emailPenaltyStudy").textContent = study.penalty_analysis;
            byId("emailBackupStudy").textContent = study.backup_analysis;
            byId("emailReplyRationale").textContent = study.reply_rationale;
        }

        decisionForm.hidden = workflow.status !== "PAUSED_HITL_REQUIRED";
        if (!decisionForm.hidden) {
            const actions = [["REQUEST_EVIDENCE", "Prepare a clarification reply"], ["REJECT", "Reject and close"]];
            if (!workflow.review_reasons.includes("INCOMPLETE_FINANCIAL_EVIDENCE")) {
                actions.unshift(["APPROVE", "Approve assessment and prepare reply"]);
            }
            actions.push(["REASSESS", "Add verified evidence and recalculate"]);
            decisionForm.reset();
            actionField.replaceChildren(...actions.map(([value, label]) => new Option(label, value)));
            byId("emailReviewDate").value = assessment?.as_of_ist ?? "";
            byId("emailReviewArrivalDay").value = assessment?.arrival?.day ?? "";
            byId("emailReviewArrivalKind").value = assessment?.arrival?.kind ?? "";
            byId("emailReviewArrivalRef").value = assessment?.arrival?.evidence_ref ?? "";
            byId("emailReviewUnits").max = order?.quantity ?? "";
            toggleEvidence();
        }

        const direct = plan?.provider === "gmail_api";
        const chat = plan?.provider === "chatgpt";
        const sample = plan?.provider === "sample";
        const draft = byId("emailReplyBody");
        byId("emailReply").hidden = !report?.reply_draft;
        draft.value = plan?.body ?? report?.reply_draft ?? "";
        draft.readOnly = Boolean(plan) || !delivery.direct_ready;
        byId("emailEnvelope").hidden = !plan || sample;
        byId("sampleReplySubject").hidden = !sample;
        byId("sampleReplySubject").textContent = sample ? plan.subject : "";
        byId("emailFrom").textContent = plan?.parent?.mailbox ?? "";
        byId("emailTo").textContent = plan?.parent?.sender ?? "";
        byId("emailSubject").textContent = plan?.subject ?? "";
        byId("prepareEmail").hidden = Boolean(plan) || !delivery.direct_ready;
        approveSend.hidden = !(direct && delivery.direct_ready && ["PENDING_APPROVAL", "APPROVED"].includes(delivery.status));
        approveChat.hidden = review.saved_chatgpt || !review.chat_handoff_ready || !chat || !study ||
            delivery.status !== "PENDING_APPROVAL";
        approveSample.hidden = !sample || delivery.status !== "PENDING_APPROVAL";
        byId("reconcileEmail").hidden = !(direct && delivery.direct_ready &&
            ["SENDING", "RECONCILIATION_REQUIRED"].includes(delivery.status));
        const help = byId("emailDeliveryHelp");
        if (review.saved_chatgpt) {
            help.textContent = "Saved ChatGPT output from the original procurement test.";
        } else if (sample) {
            help.textContent = "This sample reply has no email recipient. Approval records your review on this page.";
        } else if (chat && !study && delivery.status === "PENDING_APPROVAL") {
            help.textContent = "Waiting for ChatGPT to review the penalty and backup evidence before you approve this reply.";
        } else if (chat) {
            help.textContent = "Review the complete message and verified recipient. Your approval authorizes ChatGPT to send this exact reply.";
        } else if (review.chat_handoff_ready && !delivery.direct_ready) {
            help.textContent = "ChatGPT will prepare the reply here after it verifies the original Gmail message.";
        } else if (!delivery.direct_ready) {
            help.textContent = "The company Gmail account needs a direct delivery connection before the website can send.";
        } else {
            help.textContent = plan ? "Review the complete message and verified recipient before approving the send."
                : "Edit the draft in your own words, then verify the original Gmail thread to see the exact message for approval.";
        }
        byId("emailDeliveryReceipt").textContent = delivery.status === "SENT"
            ? `Gmail confirmed the reply in the original thread. Message ID ${delivery.sent_message_id}.`
            : delivery.status === "SAMPLE_APPROVED" ? "Sample reply approved. No email was sent."
            : chat && delivery.status === "APPROVED"
                ? "Approved. ChatGPT can now send this reply through its Gmail connection."
            : ["SENDING", "RECONCILIATION_REQUIRED"].includes(delivery.status)
                ? "Waiting for a Gmail receipt. Check Gmail Sent if delivery remains unconfirmed." : "";
        const receiptLink = byId("emailReceiptLink");
        receiptLink.hidden = delivery.status !== "SENT" || !delivery.sent_message_id || !plan?.parent?.mailbox;
        if (receiptLink.hidden) {
            receiptLink.removeAttribute("href");
        } else {
            const gmail = new URL("https://mail.google.com/mail/u/");
            gmail.searchParams.set("authuser", plan.parent.mailbox);
            gmail.hash = `all/${encodeURIComponent(delivery.sent_message_id)}`;
            receiptLink.href = gmail.href;
        }
        watchHandoff();
    }

    function setBusy(value) {
        busy = value;
        for (const id of ["openEmailApproval", "emailQueue", "emailDecision", "emailReply"]) {
            byId(id).querySelectorAll("button").forEach((button) => { button.disabled = value; });
        }
    }

    byId("openEmailApproval").addEventListener("submit", async (event) => {
        event.preventDefault();
        if (busy) return;
        const key = keyField.value;
        lock();
        const currentGeneration = generation;
        setBusy(true);
        queueStatus.textContent = "Loading pending replies…";
        try {
            const result = await call(path("queue"), key);
            if (currentGeneration !== generation) return;
            reviewKey = key;
            keyField.required = false;
            byId("emailUnlockField").hidden = true;
            byId("unlockEmailQueue").hidden = true;
            byId("lockEmailApproval").hidden = false;
            byId("refreshEmailQueue").hidden = false;
            byId("emailQueue").hidden = false;
            renderQueue(result.replies, result.warning);
        } catch (error) {
            if (currentGeneration === generation) queueStatus.textContent = error.message;
        } finally {
            setBusy(false);
        }
        if (currentGeneration === generation && reviewKey && initialPreview) {
            const target = initialPreview;
            initialPreview = "";
            void openPreview(target);
        }
    });
    byId("refreshEmailQueue").addEventListener("click", () => { if (reviewKey && !busy) void refreshQueue(); });
    byId("openEmailRun").addEventListener("click", () => {
        const runId = runField.value.trim();
        if (runId) void openPreview(runId);
    });
    byId("openSavedEmail").addEventListener("click", () => { void openPreview("saved-chatgpt"); });

    async function submit(action, body) {
        if (!review || busy) return;
        const runId = review.workflow.run_id;
        const currentGeneration = ++generation;
        clearTimeout(refreshTimer);
        setBusy(true);
        emailStatus.textContent = action === "send" ? "Sending the approved reply…" : "Saving approval…";
        try {
            const changed = await call(path(runId, action), reviewKey, body);
            if (currentGeneration !== generation) return;
            if (action === "review") review.workflow = changed;
            else review.delivery = {...changed, direct_ready: review.delivery.direct_ready};
            render();
            emailStatus.textContent = action === "prepare" ? "Preview prepared. Review the exact reply before sending." : "";
            void refreshQueue();
        } catch (error) {
            if (currentGeneration === generation) {
                emailStatus.textContent = error.message;
                watchHandoff();
            }
        } finally {
            setBusy(false);
        }
    }

    actionField.addEventListener("change", toggleEvidence);
    byId("emailReviewClaim").addEventListener("change", toggleEvidence);
    for (const id of [...arrivalFields, "emailReviewComplete"]) byId(id).addEventListener("input", toggleEvidence);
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
    approveChat.addEventListener("click", () => { void submit("approve-chat", {plan_hash: review.delivery.plan_hash}); });
    approveSample.addEventListener("click", () => { void submit("approve-sample", {plan_hash: review.delivery.plan_hash}); });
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
        if (saved.report.purchase_order) {
            review.options = [];
            incidentSubmit.textContent = "Approve incident";
            incidentSubmit.disabled = saved.report.review?.reasons?.includes("INCOMPLETE_FINANCIAL_EVIDENCE") ?? false;
            backupSummary.textContent = incidentSubmit.disabled
                ? "Complete the delivery evidence before approving this assessment." : "";
            byId("incidentApprovalKey").focus();
            return;
        }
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
            if (report.final_mitigation) {
                showPage("incidents");
                viewIncident(report.incident_id);
                toast("Review approved. Email draft saved and unsent.");
            } else toast("Approved plan saved to the incident.");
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
    let initialPreview = "";
    if (linkedRun === "saved" || (linkedRun && /^[a-fA-F0-9-]{36}$/.test(linkedRun))) {
        initialPreview = linkedRun === "saved" ? "saved-chatgpt" : linkedRun;
        runField.value = linkedRun === "saved" ? "" : linkedRun;
        showPage("approvals");
    } else if (query.get("page") === "approvals") {
        showPage("approvals");
    }
})();
