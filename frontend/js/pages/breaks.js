/* 混凝土试块养护台 · 抗压破型 */
(function () {
  const api = "/api/breaks";
  const title = "抗压破型";
  async function refresh() {
    const rows = await CU.get(api);
    CU.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "break_no", "status", "complete_badge", "peak_kn", "complete_reject_reason", "note"]);
    const sum = await CU.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    const peaks = await CU.get(api + "/peaks");
    CU.renderTable(document.getElementById("peak-table"), peaks.items || [], ["id", "break_no", "break_id", "peak_kn", "actor"]);
    document.getElementById("peak-gap-box").textContent = JSON.stringify(peaks.reconcile || {}, null, 2);
    const gap = await CU.get("/api/gate/peak-gap");
    if (gap.items && gap.items.length) {
      document.getElementById("peak-gap-box").textContent = JSON.stringify(gap, null, 2);
    }
  }
  function bind() {
    CU.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => CU.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await CU.post(api, body);
        CU.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) { CU.flash(ex, true); }
    };
    document.getElementById("complete-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        const id = body.id;
        delete body.id;
        await CU.post(api + "/" + encodeURIComponent(id) + "/complete", body);
        CU.flash(title + "已完结（峰值边同事务落库）", false);
        e.target.reset();
        await refresh();
      } catch (ex) { CU.flash(ex, true); }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const ref = document.getElementById("cross-ref").value.trim();
        const out = await CU.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        CU.renderReadiness(document.getElementById("readiness-box"), out.readiness);
      } catch (ex) { CU.flash(ex, true); }
    };
  }
  function start() {
    bind();
    setTimeout(async () => {
      try { await CU.boot(title); await refresh(); }
      catch (e) { CU.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
