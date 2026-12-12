const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const vm = require("node:vm");

test("the latest Scenario Results filter wins even when the old reply arrives last", async () => {
    const html = readFileSync("frontend/railway/index.html", "utf8");
    const code = html.slice(html.indexOf("let evalOffset="), html.indexOf("function renderSuppliers"));
    const ids = new Map();
    const element = id => {
        if (!ids.has(id)) ids.set(id, {});
        return ids.get(id);
    };
    element("evalSearch").value = "";
    const requests = [];
    const scripts = vm.createContext({
        $: element,
        fetch: url => new Promise(resolve => requests.push({url, resolve})),
    });
    vm.runInContext(code, scripts);
    element("evalStatus").value = "SINGLE_SUPPLIER";
    const earlier = scripts.loadEvaluationRows();
    element("evalStatus").value = "NO_ON_TIME_PLAN";
    const later = scripts.loadEvaluationRows();
    assert.match(requests[1].url, /NO_ON_TIME_PLAN/);
    requests[1].resolve({ok: true, json: async () => ({
        total: 577, items: [{po_id: "PO-NEW", actual_status: "NO_ON_TIME_PLAN"}],
    })});
    await later;
    requests[0].resolve({ok: true, json: async () => ({
        total: 325, items: [{po_id: "PO-OLD", actual_status: "SINGLE_SUPPLIER"}],
    })});
    await earlier;
    assert.match(element("evalRows").innerHTML, /PO-NEW/);
    assert.doesNotMatch(element("evalRows").innerHTML, /PO-OLD/);
    assert.match(element("evalPageInfo").textContent, /of 577/);
});
