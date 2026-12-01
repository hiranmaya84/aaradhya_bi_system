(() => {
  const DB_NAME = "aaradhya_mobile_v1";
  const DB_VERSION = 1;

  const state = {
    token: null,
    user: null,
    pack: null,
    outbox: [],
    filterMode: "all",
    ledgerFilterMode: "all",
    expiryFilterMode: "all",
    selectedLedgerCode: null,
    showAllChemists: false
  };

  function makeUuid() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
    return "mob-" + Date.now() + "-" + Math.random().toString(16).slice(2, 10);
  }

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function todayIso() {
    return new Date().toISOString().slice(0, 10);
  }

  function fmtInr(n) {
    if (n === null || n === undefined || Number.isNaN(Number(n))) return "N/A";
    return "INR " + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 2 });
  }

  function openDb() {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains("kv")) db.createObjectStore("kv");
        if (!db.objectStoreNames.contains("outbox")) {
          db.createObjectStore("outbox", { keyPath: "client_uuid" });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }

  async function kvGet(key) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("kv", "readonly");
      const req = tx.objectStore("kv").get(key);
      req.onsuccess = () => resolve(req.result ?? null);
      req.onerror = () => reject(req.error);
    });
  }

  async function kvSet(key, value) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("kv", "readwrite");
      tx.objectStore("kv").put(value, key);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  }

  async function kvDelete(key) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("kv", "readwrite");
      tx.objectStore("kv").delete(key);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  }

  async function getOutbox() {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("outbox", "readonly");
      const req = tx.objectStore("outbox").getAll();
      req.onsuccess = () => resolve(req.result || []);
      req.onerror = () => reject(req.error);
    });
  }

  async function addOutboxItem(item) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("outbox", "readwrite");
      tx.objectStore("outbox").put(item);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  }

  async function removeOutboxItem(clientUuid) {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("outbox", "readwrite");
      tx.objectStore("outbox").delete(clientUuid);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  }

  function showBanner(msg, kind = "") {
    const el = document.getElementById("status-banner");
    if (!msg) {
      el.classList.add("hidden");
      el.textContent = "";
      return;
    }
    el.textContent = msg;
    el.className = "banner" + (kind ? " " + kind : "");
    el.classList.remove("hidden");
  }

  function updateNetworkUi() {
    const pill = document.getElementById("net-pill");
    const online = navigator.onLine;
    pill.textContent = online ? "Online" : "Offline";
    pill.className = "pill " + (online ? "online" : "offline");
    document.getElementById("queue-pill").textContent = `${state.outbox.length} queued`;
  }

  function switchTab(tabId) {
    document.querySelectorAll(".tab-pane").forEach((el) => {
      el.classList.toggle("active", el.id === tabId);
    });
    document.querySelectorAll("#bottom-nav button").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tabId);
    });
  }

  function populateCustomerSelects() {
    const custs = (state.pack && state.pack.customers) || [];
    const options = custs
      .map((c) => `<option value="${esc(c.code)}">${esc(c.customer_name)} (${esc(c.code)})</option>`)
      .join("");
    ["v-customer", "c-customer"].forEach((id) => {
      const sel = document.getElementById(id);
      if (sel) sel.innerHTML = options || `<option value="">No assigned chemists in pack</option>`;
    });
  }

  function renderChemists() {
    const q = (document.getElementById("chemist-search").value || "").trim().toLowerCase();
    const custs = (state.pack && state.pack.customers) || [];
    const filtered = custs.filter((c) => {
      const matchesMode =
        state.filterMode === "all" ||
        (state.filterMode === "dues" && c.reconciliation_status === "Reconciled" && Number(c.verified_overdue || 0) > 0) ||
        (state.filterMode === "quiet" && Number(c.days_since || 0) >= 60);
      if (!matchesMode) return false;
      if (!q) return true;
      return (
        c.customer_name.toLowerCase().includes(q) ||
        c.code.toLowerCase().includes(q) ||
        (c.city || "").toLowerCase().includes(q) ||
        (c.area || "").toLowerCase().includes(q)
      );
    });

    const box = document.getElementById("chemist-list");
    if (!filtered.length) {
      box.innerHTML = `<div class="card muted">No matching chemists found in your beat pack.</div>`;
      return;
    }

    const limit = state.showAllChemists ? filtered.length : 50;
    const visible = filtered.slice(0, limit);
    let html = visible
      .map((c) => {
        const reconciled = c.reconciliation_status === "Reconciled";
        const overdueTxt = reconciled
          ? fmtInr(c.verified_overdue)
          : `Disabled (${esc(c.reconciliation_status)})`;
        const riskClass = !reconciled ? "warn" : (c.verified_overdue > 0 ? "bad" : "ok");
        return `
          <div class="card">
            <div class="between">
              <strong style="font-size:1.03rem;">${esc(c.customer_name)}</strong>
              <span class="badge ${riskClass}">${esc(c.segment || c.financial_risk_band)}</span>
            </div>
            <div class="muted" style="margin:4px 0;">
              ${esc(c.code)} &bull; ${esc(c.city || "-")} / ${esc(c.area || "-")} &bull; Rep: ${esc(c.assigned_rep)}
            </div>
            <div class="metric-pair">
              <div class="tile"><div class="lbl">Last Order</div><div class="val">${esc(c.days_since)}d ago</div></div>
              <div class="tile"><div class="lbl">Verified Overdue</div><div class="val ${riskClass}">${overdueTxt}</div></div>
            </div>
            <div class="row" style="margin-top:10px;">
              <button type="button" class="btn-primary btn-sm" data-log-visit="${esc(c.code)}">Log Visit</button>
              <button type="button" class="btn-secondary btn-sm" data-view-ledger="${esc(c.code)}">Ledger</button>
              <button type="button" class="btn-secondary btn-sm" data-log-comm="${esc(c.code)}">Promise Dues</button>
            </div>
          </div>
        `;
      })
      .join("");

    if (!state.showAllChemists && filtered.length > 50) {
      html += `<button type="button" id="btn-show-more-chemists" class="btn-secondary btn-block">Show all ${filtered.length} chemists</button>`;
    }
    box.innerHTML = html;

    const moreBtn = document.getElementById("btn-show-more-chemists");
    if (moreBtn) {
      moreBtn.addEventListener("click", () => {
        state.showAllChemists = true;
        renderChemists();
      });
    }

    box.querySelectorAll("[data-log-visit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.getElementById("v-customer").value = btn.dataset.logVisit;
        switchTab("tab-visit");
      });
    });
    box.querySelectorAll("[data-log-comm]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.getElementById("c-customer").value = btn.dataset.logComm;
        switchTab("tab-followups");
      });
    });
    box.querySelectorAll("[data-view-ledger]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedLedgerCode = btn.dataset.viewLedger;
        renderLedgers();
        switchTab("tab-ledger");
      });
    });
  }

  function renderLedgers() {
    const q = (document.getElementById("ledger-search").value || "").trim().toLowerCase();
    const ledgers = (state.pack && state.pack.party_ledgers) || [];
    const totalClosing = ledgers.reduce((s, l) => s + Number(l.ledger_closing || 0), 0);
    const total90 = ledgers.reduce((s, l) => s + Number((l.buckets && l.buckets.d90_plus) || 0), 0);
    document.getElementById("ledger-kpi").textContent =
      `${ledgers.length} parties • Closing ${fmtInr(totalClosing)} • 90+d ${fmtInr(total90)}`;

    const detailBox = document.getElementById("ledger-detail-modal");
    const chosen = state.selectedLedgerCode
      ? ledgers.find((l) => l.account_code.toUpperCase() === state.selectedLedgerCode.toUpperCase())
      : null;

    if (!chosen) {
      detailBox.classList.add("hidden");
      detailBox.innerHTML = "";
    } else {
      const bk = chosen.buckets || {};
      const billsHtml = (chosen.open_bills || []).length
        ? chosen.open_bills.map((b) =>
            `<div style="padding:5px 0;border-bottom:1px solid var(--border);">
               <strong>${esc(b.vcn || b.voucher)}</strong> &bull; ${esc(b.ageing_bucket)} (${esc(b.overdue_days)}d)<br/>
               <span class="muted">Inv ${esc(b.invoice_date)} &rarr; Due ${esc(b.due_date || "-")} &bull; Bal <strong>${fmtInr(b.outstanding_balance)}</strong> / Orig ${fmtInr(b.original_amount)}</span>
             </div>`
          ).join("")
        : `<div class="muted">No pending bills recorded.</div>`;

      detailBox.classList.remove("hidden");
      detailBox.innerHTML = `
        <div class="between">
          <div>
            <strong>${esc(chosen.account_name)} (${esc(chosen.account_code)})</strong>
            <div class="muted">${esc(chosen.reconciliation_status)} &bull; As of ${esc(chosen.reporting_date)}</div>
          </div>
          <button type="button" class="btn-secondary btn-sm" id="btn-close-ledger">Close</button>
        </div>
        <div class="kpi-grid" style="margin-top:10px;">
          <div class="kpi"><div class="lbl">Opening</div><div class="val">${fmtInr(chosen.ledger_opening)}</div></div>
          <div class="kpi"><div class="lbl">Closing</div><div class="val">${fmtInr(chosen.ledger_closing)}</div></div>
          <div class="kpi"><div class="lbl">Debits / Credits</div><div class="val" style="font-size:0.9rem;">${fmtInr(chosen.ledger_debits)} / ${fmtInr(chosen.ledger_credits)}</div></div>
          <div class="kpi"><div class="lbl">Open Bills</div><div class="val">${fmtInr(chosen.open_bill_outstanding)}</div></div>
        </div>
        <div class="metric-pair" style="margin-bottom:10px;">
          <div class="tile">
            <div class="lbl" style="color:var(--ok);">Last Payment Received</div>
            <div class="val ok">${chosen.last_payment ? fmtInr(chosen.last_payment.amount) : "None"}</div>
            <div class="muted">${chosen.last_payment ? `${esc(chosen.last_payment.date)} (${esc(chosen.last_payment.days ?? "-")}d) &bull; Bill ${esc(chosen.last_payment.bill_no)}` : "No payment recorded"}</div>
          </div>
          <div class="tile">
            <div class="lbl" style="color:var(--primary);">Last Order</div>
            <div class="val pri">${chosen.last_order ? fmtInr(chosen.last_order.amount) : "None"}</div>
            <div class="muted">${chosen.last_order ? `${esc(chosen.last_order.date)} (${esc(chosen.last_order.days ?? "-")}d) &bull; Bill ${esc(chosen.last_order.bill_no)}` : "No order recorded"}</div>
          </div>
        </div>
        <div class="muted" style="margin-bottom:8px;">
          Ageing: Not Due ${fmtInr(bk.not_due)} &bull; Curr ${fmtInr(bk.current)} &bull; 1-30d ${fmtInr(bk.d1_30)} &bull; 31-60d ${fmtInr(bk.d31_60)} &bull; 61-90d ${fmtInr(bk.d61_90)} &bull; 90+d <strong>${fmtInr(bk.d90_plus)}</strong>
        </div>
        <h3 style="margin-top:8px;">Pending Bills (${(chosen.open_bills || []).length})</h3>
        ${billsHtml}
      `;
      document.getElementById("btn-close-ledger").addEventListener("click", () => {
        state.selectedLedgerCode = null;
        renderLedgers();
      });
    }

    const filtered = ledgers.filter((l) => {
      const bk = l.buckets || {};
      const matchM =
        state.ledgerFilterMode === "all" ||
        (state.ledgerFilterMode === "due" && Number(l.ledger_closing || 0) > 0) ||
        (state.ledgerFilterMode === "90plus" && Number(bk.d90_plus || 0) > 0);
      if (!matchM) return false;
      if (!q) return true;
      return (
        l.account_name.toLowerCase().includes(q) ||
        l.account_code.toLowerCase().includes(q) ||
        (l.assigned_rep || "").toLowerCase().includes(q)
      );
    });

    const box = document.getElementById("ledger-list");
    if (!filtered.length) {
      box.innerHTML = `<div class="card muted">No party ledgers matching filter.</div>`;
      return;
    }
    box.innerHTML = filtered.slice(0, 60).map((l) => {
      const bk = l.buckets || {};
      const isRec = l.reconciliation_status === "Reconciled";
      const d90 = Number(bk.d90_plus || 0);
      const badgeCls = !isRec ? "warn" : (d90 > 0 ? "bad" : "ok");
      return `
        <div class="card">
          <div class="between">
            <strong style="font-size:1.03rem;">${esc(l.account_name)}</strong>
            <span class="badge ${badgeCls}">${esc(l.reconciliation_status)}</span>
          </div>
          <div class="muted" style="margin:4px 0;">
            ${esc(l.account_code)} &bull; Rep: ${esc(l.assigned_rep)} &bull; ${(l.open_bills || []).length} open bills
          </div>
          <div class="metric-pair">
            <div class="tile"><div class="lbl">Closing Balance</div><div class="val pri">${fmtInr(l.ledger_closing)}</div></div>
            <div class="tile"><div class="lbl">90+ Days Due</div><div class="val ${d90 > 0 ? "bad" : "ok"}">${fmtInr(d90)}</div></div>
          </div>
          <div class="metric-pair">
            <div class="tile"><div class="lbl">Last Payment</div><div class="val" style="font-size:0.86rem;">${l.last_payment ? `${fmtInr(l.last_payment.amount)} &bull; ${esc(l.last_payment.date)} (${esc(l.last_payment.days ?? "-")}d) &bull; ${esc(l.last_payment.bill_no)}` : "None"}</div></div>
            <div class="tile"><div class="lbl">Last Order</div><div class="val" style="font-size:0.86rem;">${l.last_order ? `${fmtInr(l.last_order.amount)} &bull; ${esc(l.last_order.date)} (${esc(l.last_order.days ?? "-")}d) &bull; ${esc(l.last_order.bill_no)}` : "None"}</div></div>
          </div>
          <div class="row" style="margin-top:10px;">
            <button type="button" class="btn-primary btn-sm" data-open-ledger="${esc(l.account_code)}">Open Full Ledger</button>
          </div>
        </div>
      `;
    }).join("");

    box.querySelectorAll("[data-open-ledger]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedLedgerCode = btn.dataset.openLedger;
        renderLedgers();
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
    });
  }

  function renderFollowupsAndCommitments() {
    const fups = (state.pack && state.pack.open_followups) || [];
    const fBox = document.getElementById("followup-list");
    if (!fups.length) {
      fBox.innerHTML = `<div class="muted">No pending follow-ups in your current pack.</div>`;
    } else {
      fBox.innerHTML = fups
        .map(
          (f) => `
          <div class="card" style="margin-bottom:8px;">
            <div class="between">
              <strong>${esc(f.customer_name)}</strong>
              <span class="badge ${f.priority === "High" ? "bad" : "warn"}">${esc(f.priority)}</span>
            </div>
            <div class="muted">Due: ${esc(f.followup_date)} &bull; Assigned: ${esc(f.assigned_to)}</div>
            <div class="muted">${esc(f.notes || "No remarks")}</div>
            <div class="row" style="margin-top:8px;">
              <button type="button" class="btn-ok btn-sm" data-complete-fup="${f.followup_id}">Mark Completed</button>
            </div>
          </div>`
        )
        .join("");

      fBox.querySelectorAll("[data-complete-fup]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const fid = Number(btn.dataset.completeFup);
          await queueOperation("followup_update", {
            followup_id: fid,
            status: "Completed",
            notes: "Completed from mobile companion"
          });
          showBanner(`Follow-up #${fid} queued as Completed.`, "");
          if (state.pack && state.pack.open_followups) {
            state.pack.open_followups = state.pack.open_followups.filter((x) => x.followup_id !== fid);
            await kvSet("pack", state.pack);
            renderFollowupsAndCommitments();
          }
          if (navigator.onLine) syncOutbox();
        });
      });
    }

    const comms = (state.pack && state.pack.open_commitments) || [];
    const cBox = document.getElementById("commitment-list");
    if (!comms.length) {
      cBox.innerHTML = `<div class="muted">No open collection commitments.</div>`;
    } else {
      cBox.innerHTML = comms
        .map(
          (c) => `
          <div style="padding:6px 0;border-bottom:1px solid var(--border);">
            <strong>${esc(c.account_name)}</strong> (${esc(c.account_code)})<br/>
            <span class="muted">Promised ${esc(c.promised_date)} &bull; ${fmtInr(c.promised_amount)}</span>
          </div>`
        )
        .join("");
    }
  }

  function renderSyncAndScorecard() {
    const outBox = document.getElementById("outbox-list");
    if (!state.outbox.length) {
      outBox.innerHTML = `<div class="muted">Outbox is clear — all actions synced.</div>`;
    } else {
      outBox.innerHTML = state.outbox
        .map(
          (item) => `
          <div style="padding:6px 0;border-bottom:1px solid var(--border);">
            <strong>${esc(item.entity_type)}</strong> &bull;
            <span class="badge warn">Queued</span><br/>
            <span class="muted">${esc(JSON.stringify(item.payload).slice(0, 120))}</span>
          </div>`
        )
        .join("");
    }

    const scBox = document.getElementById("scorecard-box");
    const reps = (state.pack && state.pack.rep_scorecard) || [];
    if (!reps.length) {
      scBox.innerHTML = `<div class="muted">No scorecard rows assigned for this user in current snapshot.</div>`;
    } else {
      scBox.innerHTML = reps
        .map(
          (r) => `
          <div class="kpi-grid">
            <div class="kpi"><div class="lbl">Salesperson</div><div class="val">${esc(r.salesman_code)}</div></div>
            <div class="kpi"><div class="lbl">Target Achievement</div><div class="val">${esc(r.target_achievement_pct ?? "N/A")}%</div></div>
            <div class="kpi"><div class="lbl">Net Sales</div><div class="val">${fmtInr(r.net_sales)}</div></div>
            <div class="kpi"><div class="lbl">Logged Visits</div><div class="val">${esc(r.visits_logged ?? 0)}</div></div>
          </div>`
        )
        .join("");
    }

    renderExpiryList();
  }

  function renderExpiryList() {
    const exBox = document.getElementById("expiry-list");
    const exHdr = document.getElementById("expiry-hdr");
    const exps = (state.pack && state.pack.priority_expiry_batches) || [];
    const q = (document.getElementById("expiry-search").value || "").trim().toLowerCase();
    const filtered = exps.filter((b) => {
      const mBucket = state.expiryFilterMode === "all" || b.expiry_bucket === state.expiryFilterMode;
      const mQ =
        !q ||
        b.product_name.toLowerCase().includes(q) ||
        b.product_code.toLowerCase().includes(q) ||
        b.batch_number.toLowerCase().includes(q);
      return mBucket && mQ;
    });
    if (exHdr) exHdr.textContent = `Priority Near-Expiry Stock (${filtered.length} batches)`;
    if (!filtered.length) {
      exBox.innerHTML = `<div class="muted">No 0-90 day near-expiry batches matching filter.</div>`;
    } else {
      exBox.innerHTML = filtered
        .slice(0, 80)
        .map(
          (b) => `
          <div class="card" style="padding:11px;margin-bottom:8px;">
            <div class="between">
              <strong>${esc(b.product_name)}</strong>
              <span class="badge ${b.expiry_bucket === "0-30 days" ? "bad" : "warn"}">${esc(b.expiry_bucket)} (${esc(b.days_to_expiry ?? "-")}d)</span>
            </div>
            <div class="metric-pair">
              <div class="tile"><div class="lbl">Available Stock</div><div class="val pri">${esc(b.quantity)} ${esc(b.unit)}</div></div>
              <div class="tile"><div class="lbl">Batch &amp; Expiry</div><div class="val" style="font-size:0.86rem;">${esc(b.batch_number)} &bull; ${esc(b.expiry_date)}</div></div>
            </div>
          </div>`
        )
        .join("");
    }
  }

  function renderAll() {
    updateNetworkUi();
    const signedIn = Boolean(state.token && state.user);
    document.getElementById("login-view").classList.toggle("hidden", signedIn);
    document.getElementById("app-view").classList.toggle("hidden", !signedIn);
    document.getElementById("bottom-nav").classList.toggle("hidden", !signedIn);

    if (!signedIn) {
      document.getElementById("hdr-user").textContent = "Sign in to download Field Pack";
      document.getElementById("imp-banner").classList.add("hidden");
      return;
    }

    const impBy = state.user.impersonated_by_username;
    const impBanner = document.getElementById("imp-banner");
    if (impBy) {
      impBanner.classList.remove("hidden");
      document.getElementById("imp-banner-text").textContent =
        `Impersonating ${state.user.display_name} (${state.user.role}) • Admin: ${impBy}`;
    } else {
      impBanner.classList.add("hidden");
    }

    const impList = ((state.pack && state.pack.impersonatable_users) || []).filter(
      (u) => u.username !== state.user.username
    );
    const impCard = document.getElementById("admin-imp-card");
    const showImpCard = Boolean(impBy) || (state.user.role === "Administrator" && impList.length > 0);
    impCard.classList.toggle("hidden", !showImpCard);
    document.getElementById("btn-imp-stop-card").classList.toggle("hidden", !impBy);
    if (showImpCard) {
      document.getElementById("imp-user-select").innerHTML = impList
        .map((u) => `<option value="${esc(u.username)}">${esc(u.display_name)} (${esc(u.username)} · ${esc(u.role)})</option>`)
        .join("");
    }

    document.getElementById("hdr-user").textContent = `${state.user.display_name} (${state.user.role})`;
    if (state.pack && state.pack.snapshot) {
      document.getElementById("pack-meta").textContent =
        `Cutoff ${state.pack.snapshot.cutoff_date} • Synced ${state.pack.synced_at}`;
    } else {
      document.getElementById("pack-meta").textContent = "No pack downloaded yet";
    }

    populateCustomerSelects();
    renderChemists();
    renderLedgers();
    renderFollowupsAndCommitments();
    renderSyncAndScorecard();
  }

  async function queueOperation(entityType, payload) {
    const item = {
      client_uuid: makeUuid(),
      entity_type: entityType,
      payload,
      queued_at: new Date().toISOString()
    };
    await addOutboxItem(item);
    state.outbox = await getOutbox();
    renderAll();
  }

  async function refreshBootstrap() {
    if (!state.token || !navigator.onLine) return;
    const resp = await fetch("/api/mobile/bootstrap", {
      headers: { Authorization: `Bearer ${state.token}` }
    });
    if (resp.status === 401) {
      showBanner("Session expired or revoked. Please sign in again.", "err");
      await doLogout(false);
      return;
    }
    const data = await resp.json();
    if (!resp.ok) {
      showBanner(data.error || "Failed to refresh Field Pack", "err");
      return;
    }
    state.pack = data;
    await kvSet("pack", data);
    renderAll();
  }

  async function syncOutbox() {
    state.outbox = await getOutbox();
    if (!state.token || !navigator.onLine) {
      updateNetworkUi();
      return;
    }
    if (!state.outbox.length) {
      await refreshBootstrap();
      showBanner("Field Pack refreshed from server.", "");
      return;
    }
    const resp = await fetch("/api/mobile/sync", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${state.token}`
      },
      body: JSON.stringify({
        snapshot_key: state.pack && state.pack.snapshot ? state.pack.snapshot.snapshot_key : null,
        items: state.outbox
      })
    });
    if (resp.status === 401) {
      showBanner("Session expired or deactivated by admin.", "err");
      await doLogout(false);
      return;
    }
    const res = await resp.json();
    if (!resp.ok) {
      showBanner(res.error || "Sync failed", "err");
      return;
    }
    for (const r of res.results || []) {
      if (r.status === "synced" || r.status === "already_synced") {
        await removeOutboxItem(r.client_uuid);
      }
    }
    state.outbox = await getOutbox();
    await refreshBootstrap();
    showBanner(
      `Sync done: ${res.applied} applied, ${res.duplicates} already synced, ${res.rejected} rejected.`,
      res.rejected ? "warn" : ""
    );
  }

  async function doLogout(callServer = true) {
    if (callServer && state.token && navigator.onLine) {
      await fetch("/api/mobile/logout", {
        method: "POST",
        headers: { Authorization: `Bearer ${state.token}` }
      }).catch(() => {});
    }
    state.token = null;
    state.user = null;
    await kvDelete("auth");
    renderAll();
  }

  async function init() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/mobile/sw.js").catch(() => {});
    }
    document.getElementById("v-date").value = todayIso();
    document.getElementById("c-date").value = todayIso();

    const auth = await kvGet("auth");
    if (auth && auth.token) {
      state.token = auth.token;
      state.user = auth.user;
    }
    state.pack = await kvGet("pack");
    state.outbox = await getOutbox();
    renderAll();

    if (state.token && navigator.onLine) {
      syncOutbox();
    }

    document.querySelectorAll("#bottom-nav button").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    let searchTimer = null;
    document.getElementById("chemist-search").addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        state.showAllChemists = false;
        renderChemists();
      }, 80);
    });
    document.querySelectorAll("#chemist-chips button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.filterMode = btn.dataset.filter || "all";
        state.showAllChemists = false;
        document.querySelectorAll("#chemist-chips button").forEach((b) => {
          b.className = (b === btn ? "btn-primary btn-sm" : "btn-secondary btn-sm");
        });
        renderChemists();
      });
    });
    document.getElementById("ledger-search").addEventListener("input", () => renderLedgers());
    document.querySelectorAll("#ledger-chips button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.ledgerFilterMode = btn.dataset.lfilter || "all";
        document.querySelectorAll("#ledger-chips button").forEach((b) => {
          b.className = (b === btn ? "btn-primary btn-sm" : "btn-secondary btn-sm");
        });
        renderLedgers();
      });
    });
    document.getElementById("expiry-search").addEventListener("input", () => renderExpiryList());
    document.querySelectorAll("#expiry-chips button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.expiryFilterMode = btn.dataset.efilter || "all";
        document.querySelectorAll("#expiry-chips button").forEach((b) => {
          b.className = (b === btn ? "btn-primary btn-sm" : "btn-secondary btn-sm");
        });
        renderExpiryList();
      });
    });
    document.getElementById("btn-refresh-pack").addEventListener("click", () => refreshBootstrap());
    document.getElementById("btn-sync-now").addEventListener("click", () => syncOutbox());
    document.getElementById("btn-logout").addEventListener("click", () => doLogout(true));

    async function runImpersonate(targetUsername) {
      if (!state.token || !targetUsername) return;
      const resp = await fetch("/api/mobile/impersonate", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${state.token}` },
        body: JSON.stringify({ target_username: targetUsername })
      });
      const data = await resp.json();
      if (!resp.ok) {
        showBanner(data.error || "Impersonation failed", "err");
        return;
      }
      state.token = data.token;
      state.user = data.user;
      await kvSet("auth", { token: data.token, user: data.user });
      await refreshBootstrap();
      showBanner(`Switched view to ${data.user.display_name} (${data.user.role}).`, "warn");
    }

    async function exitImpersonate() {
      if (!state.token) return;
      const resp = await fetch("/api/mobile/stop_impersonate", {
        method: "POST",
        headers: { Authorization: `Bearer ${state.token}` }
      });
      const data = await resp.json();
      if (!resp.ok) {
        showBanner(data.error || "Could not exit impersonation", "err");
        return;
      }
      state.token = data.token;
      state.user = data.user;
      await kvSet("auth", { token: data.token, user: data.user });
      await refreshBootstrap();
      showBanner("Restored Administrator session.", "");
    }

    document.getElementById("btn-imp-start").addEventListener("click", () => {
      const sel = document.getElementById("imp-user-select").value;
      runImpersonate(sel);
    });
    document.getElementById("btn-imp-exit").addEventListener("click", () => exitImpersonate());
    document.getElementById("btn-imp-stop-card").addEventListener("click", () => exitImpersonate());

    window.addEventListener("online", () => {
      updateNetworkUi();
      showBanner("Back online — syncing queued updates...", "");
      syncOutbox();
    });
    window.addEventListener("offline", () => {
      updateNetworkUi();
      showBanner("Offline mode active — saved updates will stay in local outbox.", "warn");
    });

    document.getElementById("login-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      showBanner("");
      const username = document.getElementById("login-username").value.trim();
      const password = document.getElementById("login-password").value;
      const device_label = document.getElementById("login-device").value.trim() || "Field Mobile PWA";
      try {
        const resp = await fetch("/api/mobile/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username, password, device_label })
        });
        const data = await resp.json();
        if (!resp.ok) {
          showBanner(data.error || "Invalid credentials", "err");
          return;
        }
        state.token = data.token;
        state.user = data.user;
        await kvSet("auth", { token: data.token, user: data.user });
        await refreshBootstrap();
        showBanner("Signed in and Field Pack downloaded for offline use.", "");
      } catch (err) {
        showBanner("Network unreachable. Connect to LAN / Tailscale to sign in.", "err");
      }
    });

    document.getElementById("visit-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const ccode = document.getElementById("v-customer").value;
      const cust = ((state.pack && state.pack.customers) || []).find((c) => c.code === ccode);
      await queueOperation("visit", {
        visit_date: document.getElementById("v-date").value || todayIso(),
        customer_code: ccode,
        customer_name: cust ? cust.customer_name : ccode,
        purpose: document.getElementById("v-purpose").value,
        status: document.getElementById("v-status").value,
        outcome: document.getElementById("v-outcome").value,
        order_value: Number(document.getElementById("v-order-value").value || 0),
        next_followup: document.getElementById("v-next-followup").value || null,
        priority: document.getElementById("v-priority").value,
        notes: document.getElementById("v-notes").value.trim(),
        territory: cust ? cust.territory : ""
      });
      document.getElementById("v-notes").value = "";
      document.getElementById("v-order-value").value = "0";
      showBanner("Visit saved to device outbox.", "");
      if (navigator.onLine) await syncOutbox();
    });

    document.getElementById("commitment-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const ccode = document.getElementById("c-customer").value;
      const cust = ((state.pack && state.pack.customers) || []).find((c) => c.code === ccode);
      await queueOperation("commitment", {
        account_code: ccode,
        account_name: cust ? cust.customer_name : ccode,
        promised_date: document.getElementById("c-date").value || todayIso(),
        promised_amount: Number(document.getElementById("c-amount").value || 0),
        notes: document.getElementById("c-notes").value.trim()
      });
      document.getElementById("c-notes").value = "";
      showBanner("Collection commitment queued.", "");
      if (navigator.onLine) await syncOutbox();
    });
  }

  init();
})();
