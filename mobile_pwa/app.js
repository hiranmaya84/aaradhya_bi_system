(() => {
  const DB_NAME = "aaradhya_mobile_v1";
  const DB_VERSION = 1;

  const state = {
    token: null,
    user: null,
    pack: null,
    etag: null,
    outbox: [],
    filterMode: "all",
    ledgerFilterMode: "all",
    expiryFilterMode: "all",
    selectedLedgerCode: null,
    selectedStatusPartyCode: null,
    selectedCampaignPartyCode: null,
    selectedOrderPartyCode: null,
    selectedReceiptPartyCode: null,
    orderCartLines: [],
    orderCatalogSearch: "",
    orderClearanceOnly: false,
    selectedScheduledVisitId: null,
    selectedVisitTicketId: null,
    chemistSortMode: "priority",
    showAllChemists: false,
    showAllLedgers: false,
    beatFilterMode: "all",
    activeCheckinCode: null,
    activeCheckinAt: null,
    activeCheckinGps: null,
    rapidFilterMode: "all",
    rapidSearch: "",
    rapidCart: {},
    payCollectCode: null,
    paySelectedBills: {},
    payMode: "UPI QR",
    reviewSlot: "Tomorrow Morning (10:00 AM)",
    reviewNotes: ""
  };

  function calcSchemeFreeQty(qty, dealQty, freeQty, halfScheme) {
    const q = Number(qty || 0);
    const d = Number(dealQty || 0);
    const f = Number(freeQty || 0);
    if (q <= 0 || d <= 0 || f <= 0) return 0;
    const full = Math.floor(q / d) * f;
    let half = 0;
    if (halfScheme && (q % d) >= d / 2) {
      half = f / 2;
    }
    return Math.round((full + half) * 100) / 100;
  }

  function getOptionalGps() {
    return new Promise((resolve) => {
      if (!navigator.geolocation) return resolve({});
      try {
        navigator.geolocation.getCurrentPosition(
          (pos) => resolve({
            checkin_lat: Number(pos.coords.latitude.toFixed(6)),
            checkin_lng: Number(pos.coords.longitude.toFixed(6)),
            checkin_accuracy_m: Math.round(Number(pos.coords.accuracy || 0))
          }),
          () => resolve({}),
          { enableHighAccuracy: true, timeout: 4000, maximumAge: 60000 }
        );
      } catch (_e) {
        resolve({});
      }
    });
  }

  function compressImageToB64(file) {
    return new Promise((resolve) => {
      if (!file) return resolve("");
      const reader = new FileReader();
      reader.onload = () => {
        const img = new Image();
        img.onload = () => {
          const maxDim = 960;
          let w = img.width;
          let h = img.height;
          if (w > maxDim || h > maxDim) {
            if (w >= h) { h = Math.round((h * maxDim) / w); w = maxDim; }
            else { w = Math.round((w * maxDim) / h); h = maxDim; }
          }
          const canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          canvas.getContext("2d").drawImage(img, 0, 0, w, h);
          resolve(canvas.toDataURL("image/jpeg", 0.72));
        };
        img.onerror = () => resolve("");
        img.src = String(reader.result || "");
      };
      reader.onerror = () => resolve("");
      reader.readAsDataURL(file);
    });
  }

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

  async function clearOutboxStore() {
    const db = await openDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("outbox", "readwrite");
      tx.objectStore("outbox").clear();
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  }

  async function queuePendingRevocation(token) {
    if (!token) return;
    const list = (await kvGet("pending_revocations")) || [];
    if (!list.includes(token)) {
      list.push(token);
      await kvSet("pending_revocations", list);
    }
  }

  async function flushPendingRevocations() {
    if (!navigator.onLine) return;
    const list = (await kvGet("pending_revocations")) || [];
    if (!list.length) return;
    const remaining = [];
    for (const tok of list) {
      try {
        await fetch("/api/mobile/logout", {
          method: "POST",
          headers: { Authorization: `Bearer ${tok}` }
        });
      } catch (_e) {
        remaining.push(tok);
      }
    }
    if (remaining.length) {
      await kvSet("pending_revocations", remaining);
    } else {
      await kvDelete("pending_revocations");
    }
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

  function renderVisitContext() {
    const box = document.getElementById("visit-context-box");
    const sel = document.getElementById("v-customer");
    if (!box || !sel) return;
    const cust = ((state.pack && state.pack.customers) || []).find((c) => c.code === sel.value);
    if (!cust) {
      box.classList.add("hidden");
      return;
    }
    const dues = cust.reconciliation_status === "Reconciled"
      ? fmtInr(cust.verified_overdue)
      : `Disabled (${cust.reconciliation_status})`;
    const skus = (cust.top_skus || []).slice(0, 4);
    const urgentExp = ((state.pack && state.pack.priority_expiry_batches) || [])
      .filter((b) => b.expiry_bucket === "0-30 days")
      .slice(0, 3)
      .map((b) => `${b.product_name} (${b.days_to_expiry ?? "-"}d)`);
    box.classList.remove("hidden");
    box.innerHTML = `
      <strong>${esc(cust.customer_name)}</strong> (${esc(cust.area || cust.city || "-")})<br/>
      Last Order: <strong>${esc(cust.days_since)}d ago</strong> &bull; Verified Dues: <strong>${dues}</strong> &bull; Status: <strong>${esc(cust.assignment_status || "Pending")}</strong>
      ${skus.length ? `<br/>Top SKUs bought: ${esc(skus.join(", "))}` : ""}
      ${urgentExp.length ? `<br/>Urgent 0-30d pitch: ${esc(urgentExp.join(", "))}` : ""}
    `;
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
    renderVisitContext();
  }

  function renderPartyStatusModal(custs) {
    const box = document.getElementById("party-status-modal");
    if (!box) return;
    const chosen = state.selectedStatusPartyCode
      ? custs.find((c) => c.code === state.selectedStatusPartyCode)
      : null;
    if (!chosen) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }
    const opts = (state.pack && state.pack.party_status_options) || [
      "Pending",
      "In Progress",
      "Contacted",
      "Order Received",
      "Payment Promised",
      "Completed",
      "Deferred"
    ];
    const curSt = chosen.assignment_status || "Pending";
    box.classList.remove("hidden");
    box.innerHTML = `<div class="sheet-card">
      <div class="between">
        <div>
          <strong>Update Assigned Party Status</strong>
          <div class="muted">${esc(chosen.customer_name)} (${esc(chosen.code)}) &bull; Rep: ${esc(chosen.assigned_rep)}</div>
        </div>
        <button type="button" class="btn-secondary btn-sm" id="btn-close-pstatus">Close</button>
      </div>
      <form id="party-status-form" style="margin-top:8px;">
        <label for="ps-select">Status</label>
        <select id="ps-select">
          ${opts.map((s) => `<option value="${esc(s)}" ${s === curSt ? "selected" : ""}>${esc(s)}</option>`).join("")}
        </select>
        <label for="ps-notes">Executive Remark / Outcome</label>
        <textarea id="ps-notes" placeholder="Customer spoken to, order expected, payment follow-up...">${esc(chosen.assignment_notes || "")}</textarea>
        <button type="submit" class="btn-ok btn-block">Save Party Status</button>
      </form>
    </div>`;
    box.onclick = (e) => { if (e.target === box) { state.selectedStatusPartyCode = null; renderChemists(); } };
    document.getElementById("btn-close-pstatus").addEventListener("click", () => {
      state.selectedStatusPartyCode = null;
      renderChemists();
    });
    document.getElementById("party-status-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const newStatus = document.getElementById("ps-select").value;
      const newNotes = document.getElementById("ps-notes").value.trim();
      await queueOperation("party_status", {
        customer_code: chosen.code,
        status: newStatus,
        notes: newNotes
      });
      chosen.assignment_status = newStatus;
      chosen.assignment_notes = newNotes;
      chosen.status_updated_at = new Date().toISOString().slice(0, 19);
      await kvSet("pack", state.pack);
      state.selectedStatusPartyCode = null;
      renderChemists();
      showBanner(`Party status for ${chosen.customer_name} updated to ${newStatus}.`, "");
      if (navigator.onLine) await syncOutbox();
    });
  }

  function renderWhatsappCampaignModal(custs) {
    const box = document.getElementById("whatsapp-campaign-modal");
    if (!box) return;
    const chosen = state.selectedCampaignPartyCode
      ? custs.find((c) => c.code === state.selectedCampaignPartyCode)
      : null;
    if (!chosen) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }
    const tpls = (state.pack && state.pack.message_templates) || [];
    const renderBody = (tpl) => {
      const ov = chosen.verified_overdue != null ? fmtInr(chosen.verified_overdue) : "N/A";
      const led = ((state.pack && state.pack.party_ledgers) || []).find(
        (l) => l.account_code.toUpperCase() === chosen.code.toUpperCase()
      );
      const cb = led ? fmtInr(led.ledger_closing) : ov;
      const body = (tpl && tpl.message_body) || "Namaste {customer_name}, reminder from AAradhya Pharmaceuticals. Next visit: {next_visit_date}. Balance: {closing_balance}.";
      return body
        .replace(/\{customer_name\}/g, chosen.customer_name || "")
        .replace(/\{customer_code\}/g, chosen.code || "")
        .replace(/\{segment\}/g, chosen.segment || "Regular")
        .replace(/\{closing_balance\}/g, cb)
        .replace(/\{overdue_amount\}/g, ov)
        .replace(/\{last_order_date\}/g, chosen.last_purchase || "N/A")
        .replace(/\{next_visit_date\}/g, chosen.next_visit_date || "upcoming beat")
        .replace(/\{rep_name\}/g, chosen.assigned_rep || "our representative")
        .replace(/\{top_skus\}/g, (chosen.top_skus || []).join(", ") || "regular items")
        .replace(/\{offer_skus\}/g, (chosen.top_skus || []).slice(0, 3).join(", ") || "seasonal packs")
        .replace(/\{scheme_details\}/g, "10+2 Free Scheme + Cash Discount");
    };
    const defaultTpl = tpls[0] || { name: "Quick WhatsApp", campaign_type: "Offer Scheme", message_body: "" };
    box.classList.remove("hidden");
    box.innerHTML = `<div class="sheet-card">
      <div class="between">
        <div>
          <strong>Send Segment WhatsApp Message</strong>
          <div class="muted">${esc(chosen.customer_name)} &bull; ${esc(chosen.segment || "Regular")} ${chosen.whatsapp_number ? `&bull; ${esc(chosen.whatsapp_number)}` : "(pick contact in WhatsApp)"}</div>
        </div>
        <button type="button" class="btn-secondary btn-sm" id="btn-close-wa">Close</button>
      </div>
      <label for="wa-tpl-sel">Campaign / Segment Template</label>
      <select id="wa-tpl-sel">
        ${tpls.length ? tpls.map((t, idx) => `<option value="${idx}">${esc(t.campaign_type)} · ${esc(t.name)} (${esc(t.target_segment)})</option>`).join("") : `<option value="0">Standard Reminder</option>`}
      </select>
      <label for="wa-phone-in">WhatsApp Number</label>
      <input id="wa-phone-in" value="${esc(chosen.whatsapp_number || "")}" placeholder="10-digit mobile (e.g. 9876543210)" />
      <label for="wa-msg-text">Customized Message</label>
      <textarea id="wa-msg-text" rows="5">${esc(renderBody(defaultTpl))}</textarea>
      <div class="row" style="margin-top:10px;">
        <button type="button" class="btn-ok btn-sm" id="btn-wa-send">Open WhatsApp &amp; Log Offline/Sync</button>
      </div>
    </div>`;
    box.onclick = (e) => { if (e.target === box) { state.selectedCampaignPartyCode = null; renderChemists(); } };
    document.getElementById("btn-close-wa").addEventListener("click", () => {
      state.selectedCampaignPartyCode = null;
      renderChemists();
    });
    document.getElementById("wa-tpl-sel").addEventListener("change", (e) => {
      const idx = Number(e.target.value || 0);
      document.getElementById("wa-msg-text").value = renderBody(tpls[idx] || defaultTpl);
    });
    document.getElementById("btn-wa-send").addEventListener("click", async () => {
      const idx = Number(document.getElementById("wa-tpl-sel").value || 0);
      const tpl = tpls[idx] || defaultTpl;
      const digits = (document.getElementById("wa-phone-in").value || "").replace(/\D+/g, "");
      const normPhone = digits.length === 10 ? "91" + digits : digits;
      const text = document.getElementById("wa-msg-text").value.trim();
      if (!text) return;
      const waUrl = normPhone
        ? `https://wa.me/${normPhone}?text=${encodeURIComponent(text)}`
        : `https://wa.me/?text=${encodeURIComponent(text)}`;
      window.open(waUrl, "_blank", "noopener");
      await queueOperation("message_log", {
        customer_code: chosen.code,
        customer_name: chosen.customer_name,
        recipient_phone: normPhone,
        segment: chosen.segment || "",
        campaign_type: tpl.campaign_type || "Offer Scheme",
        template_name: tpl.name || "",
        message_text: text,
        channel: "WhatsApp Mobile PWA",
        status: "Sent"
      });
      state.selectedCampaignPartyCode = null;
      renderChemists();
      showBanner(`WhatsApp message queued & logged for ${chosen.customer_name}.`, "");
      if (navigator.onLine) await syncOutbox();
    });
  }

  function renderOrderCartModal(custs) {
    const modal = document.getElementById("order-cart-modal");
    if (!modal) return;
    const code = state.selectedOrderPartyCode;
    if (!code) { modal.classList.add("hidden"); modal.innerHTML = ""; return; }
    const chosen = custs.find((c) => c.code === code);
    if (!chosen) { modal.classList.add("hidden"); modal.innerHTML = ""; return; }

    const cg = chosen.credit_guard || { warning_level: "none", reason: "" };
    const cgBanner = cg.warning_level && cg.warning_level !== "none" && cg.reason
      ? `<div class="banner ${cg.warning_level === "critical" ? "err" : "warn"}">${esc(cg.reason)}</div>`
      : "";
    const catalog = (state.pack && state.pack.catalog) || [];
    const q = (state.orderCatalogSearch || "").trim().toLowerCase();
    const matches = catalog.filter((s) => {
      const mQ = !q || s.product_name.toLowerCase().includes(q) || s.product_code.toLowerCase().includes(q);
      const mClr = !state.orderClearanceOnly || Number(s.recommended_discount_pct || 0) > 0 || Boolean(s.near_expiry_flag);
      return mQ && mClr;
    }).slice(0, 25);

    let netTotal = 0;
    const cartRowsHtml = state.orderCartLines.map((ln, idx) => {
      const freeQ = calcSchemeFreeQty(ln.qty, ln.deal_qty, ln.free_qty, ln.half_scheme);
      const discPct = Number(ln.discount_pct || 0);
      const lineTot = Math.round(Number(ln.qty) * Number(ln.rate_ptr) * (1 - discPct / 100.0) * 100) / 100;
      netTotal += lineTot;
      return `
        <tr>
          <td><strong>${esc(ln.product_name)}</strong>${discPct > 0 ? ` <span class="badge bad">${discPct}% OFF</span>` : ""}<br><span class="muted">${esc(ln.product_code)}</span></td>
          <td class="num"><input type="number" min="1" step="1" data-cart-qty="${idx}" value="${esc(ln.qty)}" style="width:70px;padding:4px;" /></td>
          <td class="num">${freeQ > 0 ? `+${freeQ} FREE` : "-"}</td>
          <td class="num">${fmtInr(lineTot)}</td>
          <td><button type="button" class="btn-secondary btn-sm" data-cart-del="${idx}">X</button></td>
        </tr>`;
    }).join("");

    modal.classList.remove("hidden");
    modal.innerHTML = `<div class="sheet-card">
      <div class="between">
        <h3>SKU Order Cart &bull; ${esc(chosen.customer_name)}</h3>
        <button type="button" class="btn-secondary btn-sm" id="btn-close-order-modal">Close</button>
      </div>
      ${cgBanner}
      <div class="row" style="margin:6px 0;">
        <button type="button" id="btn-cart-clearance" class="btn-sm ${state.orderClearanceOnly ? "btn-primary" : "btn-secondary"}">Clearance / Near-Expiry (5–10% OFF)</button>
      </div>
      <label for="ord-cat-search">Search Marg SKU Catalog (${catalog.length} active SKUs)</label>
      <input id="ord-cat-search" value="${esc(state.orderCatalogSearch)}" placeholder="Type brand name or SKU code..." />
      <div class="table-wrap" style="max-height:210px;overflow-y:auto;">
        <table class="data-table">
          <thead><tr><th>SKU</th><th class="num">PTR</th><th class="num">Scheme</th><th class="num">Stock</th><th>Add</th></tr></thead>
          <tbody id="ord-cat-tbody">
            ${matches.map((s) => `
              <tr>
                <td><strong>${esc(s.product_name)}</strong>${Number(s.recommended_discount_pct || 0) > 0 ? ` <span class="badge bad">${esc(s.recommended_discount_pct)}% OFF</span>` : ""}${s.near_expiry_flag ? ` <span class="badge warn">${esc(s.near_expiry_flag)}</span>` : ""}</td>
                <td class="num">${fmtInr(s.rate_ptr)}</td>
                <td class="num">${s.deal_qty > 0 ? `${s.deal_qty}+${s.free_qty}` : "-"}</td>
                <td class="num">${esc(s.balance_qty)}</td>
                <td><button type="button" class="btn-primary btn-sm" data-add-sku="${esc(s.product_code)}">+ Add</button></td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
      <h4>Selected Order Lines (${state.orderCartLines.length} SKUs) &bull; Net: ${fmtInr(netTotal)}</h4>
      ${state.orderCartLines.length ? `
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>Item</th><th class="num">Qty</th><th class="num">Free</th><th class="num">Total</th><th></th></tr></thead>
          <tbody>${cartRowsHtml}</tbody>
        </table>
      </div>
      <label for="ord-notes">Order remarks / delivery note</label>
      <input id="ord-notes" placeholder="Urgent evening dispatch, cold chain, etc." />
      <div class="row" style="margin-top:10px;">
        <button type="button" class="btn-ok" id="btn-save-order">Save Order (${fmtInr(netTotal)})</button>
        <button type="button" class="btn-secondary" id="btn-wa-order">Share WhatsApp Slip</button>
      </div>` : `<div class="muted">Tap + Add on any SKU above to build an order cart.</div>`}
    </div>`;
    modal.onclick = (e) => { if (e.target === modal) { state.selectedOrderPartyCode = null; renderChemists(); } };

    document.getElementById("btn-close-order-modal").addEventListener("click", () => {
      state.selectedOrderPartyCode = null;
      renderChemists();
    });
    const clrBtn = document.getElementById("btn-cart-clearance");
    if (clrBtn) {
      clrBtn.addEventListener("click", () => {
        state.orderClearanceOnly = !state.orderClearanceOnly;
        renderOrderCartModal(custs);
      });
    }
    const srch = document.getElementById("ord-cat-search");
    if (srch) {
      srch.addEventListener("input", () => {
        state.orderCatalogSearch = srch.value;
        const lq = (srch.value || "").trim().toLowerCase();
        const subM = catalog.filter((s) => {
          const mQ = !lq || s.product_name.toLowerCase().includes(lq) || s.product_code.toLowerCase().includes(lq);
          const mClr = !state.orderClearanceOnly || Number(s.recommended_discount_pct || 0) > 0 || Boolean(s.near_expiry_flag);
          return mQ && mClr;
        }).slice(0, 25);
        const tbody = document.getElementById("ord-cat-tbody");
        if (tbody) {
          tbody.innerHTML = subM.map((s) => `
            <tr>
              <td><strong>${esc(s.product_name)}</strong>${Number(s.recommended_discount_pct || 0) > 0 ? ` <span class="badge bad">${esc(s.recommended_discount_pct)}% OFF</span>` : ""}${s.near_expiry_flag ? ` <span class="badge warn">${esc(s.near_expiry_flag)}</span>` : ""}</td>
              <td class="num">${fmtInr(s.rate_ptr)}</td>
              <td class="num">${s.deal_qty > 0 ? `${s.deal_qty}+${s.free_qty}` : "-"}</td>
              <td class="num">${esc(s.balance_qty)}</td>
              <td><button type="button" class="btn-primary btn-sm" data-add-sku="${esc(s.product_code)}">+ Add</button></td>
            </tr>`).join("");
          tbody.querySelectorAll("[data-add-sku]").forEach((btn) => {
            btn.addEventListener("click", () => {
              const sku = catalog.find((x) => x.product_code === btn.dataset.addSku);
              if (!sku) return;
              const ex = state.orderCartLines.find((x) => x.product_code === sku.product_code);
              if (ex) ex.qty = Number(ex.qty) + (sku.deal_qty > 0 ? Number(sku.deal_qty) : 1);
              else state.orderCartLines.push({
                product_code: sku.product_code, product_name: sku.product_name,
                qty: sku.deal_qty > 0 ? Number(sku.deal_qty) : 10,
                rate_ptr: Number(sku.rate_ptr || 0), deal_qty: Number(sku.deal_qty || 0),
                free_qty: Number(sku.free_qty || 0), half_scheme: Number(sku.half_scheme || 0),
                discount_pct: Number(sku.recommended_discount_pct || 0)
              });
              renderOrderCartModal(custs);
            });
          });
        }
      });
    }
    modal.querySelectorAll("[data-add-sku]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const sku = catalog.find((x) => x.product_code === btn.dataset.addSku);
        if (!sku) return;
        const ex = state.orderCartLines.find((x) => x.product_code === sku.product_code);
        if (ex) ex.qty = Number(ex.qty) + (sku.deal_qty > 0 ? Number(sku.deal_qty) : 1);
        else state.orderCartLines.push({
          product_code: sku.product_code,
          product_name: sku.product_name,
          qty: sku.deal_qty > 0 ? Number(sku.deal_qty) : 10,
          rate_ptr: Number(sku.rate_ptr || 0),
          deal_qty: Number(sku.deal_qty || 0),
          free_qty: Number(sku.free_qty || 0),
          half_scheme: Number(sku.half_scheme || 0),
          discount_pct: Number(sku.recommended_discount_pct || 0)
        });
        renderOrderCartModal(custs);
      });
    });
    modal.querySelectorAll("[data-cart-qty]").forEach((inp) => {
      inp.addEventListener("change", () => {
        const idx = Number(inp.dataset.cartQty);
        if (state.orderCartLines[idx]) {
          state.orderCartLines[idx].qty = Math.max(1, Number(inp.value || 1));
          renderOrderCartModal(custs);
        }
      });
    });
    modal.querySelectorAll("[data-cart-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.orderCartLines.splice(Number(btn.dataset.cartDel), 1);
        renderOrderCartModal(custs);
      });
    });

    const saveBtn = document.getElementById("btn-save-order");
    if (saveBtn) {
      saveBtn.addEventListener("click", async () => {
        const notes = (document.getElementById("ord-notes").value || "").trim();
        const linesPayload = state.orderCartLines.map((ln) => {
          const freeQ = calcSchemeFreeQty(ln.qty, ln.deal_qty, ln.free_qty, ln.half_scheme);
          return {
            product_code: ln.product_code,
            product_name: ln.product_name,
            qty: Number(ln.qty),
            free_qty: freeQ,
            scheme_label: ln.deal_qty > 0 ? `${ln.deal_qty}+${ln.free_qty}` : "",
            rate_ptr: Number(ln.rate_ptr)
          };
        });
        await queueOperation("order_create", {
          order_date: todayIso(),
          customer_code: chosen.code,
          customer_name: chosen.customer_name,
          lines: linesPayload,
          notes
        });
        state.orderCartLines = [];
        state.selectedOrderPartyCode = null;
        renderChemists();
        showBanner(`Order for ${chosen.customer_name} (${fmtInr(netTotal)}) saved offline!`, "");
        if (navigator.onLine) await syncOutbox();
      });
    }
    const waBtn = document.getElementById("btn-wa-order");
    if (waBtn) {
      waBtn.addEventListener("click", () => {
        const linesTxt = state.orderCartLines.map((ln) => {
          const fq = calcSchemeFreeQty(ln.qty, ln.deal_qty, ln.free_qty, ln.half_scheme);
          return `- ${ln.product_name}: ${ln.qty}${fq > 0 ? ` + ${fq} FREE` : ""} @ ${fmtInr(ln.rate_ptr)}`;
        }).join("\n");
        const msg = `*Order Confirmation - Aaradhya Pharmaceuticals*\nParty: ${chosen.customer_name}\nDate: ${todayIso()}\n${linesTxt}\n*Est. Net Value:* ${fmtInr(netTotal)}`;
        const digits = String(chosen.whatsapp_number || "").replace(/\D/g, "");
        const url = digits ? `https://wa.me/${digits}?text=${encodeURIComponent(msg)}` : `https://wa.me/?text=${encodeURIComponent(msg)}`;
        window.open(url, "_blank");
      });
    }
  }

  function renderReceiptClaimModal(custs) {
    const modal = document.getElementById("receipt-claim-modal");
    if (!modal) return;
    const code = state.selectedReceiptPartyCode;
    if (!code) { modal.classList.add("hidden"); modal.innerHTML = ""; return; }
    const chosen = custs.find((c) => c.code === code);
    if (!chosen) { modal.classList.add("hidden"); modal.innerHTML = ""; return; }

    const ledObj = ((state.pack && state.pack.party_ledgers) || []).find(
      (l) => String(l.account_code || "").toUpperCase() === chosen.code.toUpperCase()
    );
    const openBills = (ledObj && ledObj.open_bills) ? ledObj.open_bills.slice(0, 8) : [];
    const billsPickHtml = openBills.length
      ? `<div style="margin:6px 0 8px;padding:8px;border:1px dashed var(--border);border-radius:8px;">
          <div class="lbl" style="font-size:0.78rem;font-weight:600;margin-bottom:4px;">Select Pending Bills Being Paid (Optional Auto-Sum)</div>
          ${openBills.map((b, bi) => `
            <label style="display:flex;align-items:center;gap:8px;margin:3px 0;font-weight:400;font-size:0.84rem;">
              <input type="checkbox" class="rc-bill-chk" data-bill-amt="${Number(b.outstanding_balance || 0)}" data-bill-ref="${esc(b.vcn || b.voucher)}" style="width:auto;" />
              <span><strong>${esc(b.vcn || b.voucher)}</strong> &bull; Due ${esc(b.due_date || "-")} (${esc(b.overdue_days)}d) &bull; <strong>${fmtInr(b.outstanding_balance)}</strong></span>
            </label>`).join("")}
        </div>`
      : "";

    modal.classList.remove("hidden");
    modal.innerHTML = `<div class="sheet-card">
      <div class="between">
        <h3>Payment Receipt &amp; Return Claim &bull; ${esc(chosen.customer_name)}</h3>
        <button type="button" class="btn-secondary btn-sm" id="btn-close-rc-modal">Close</button>
      </div>
      <form id="rc-receipt-form" style="margin-top:8px;padding-bottom:12px;border-bottom:1px solid var(--border);">
        <h4>1. Record Collection Receipt</h4>
        ${billsPickHtml}
        <label>Payment Mode</label>
        <select name="payment_mode"><option>UPI</option><option>Cash</option><option>Cheque</option><option>NEFT</option></select>
        <label>Amount Collected (INR)</label>
        <input name="amount" id="rc-amt-input" type="number" min="1" step="10" required />
        <label>UTR / Cheque Reference No</label>
        <input name="reference_no" id="rc-ref-input" placeholder="UPI UTR or Cheque No" />
        <label>Photo Proof (Optional, auto-compressed)</label>
        <input type="file" name="proof_file" accept="image/*" capture="environment" />
        <label>Remarks</label>
        <input name="notes" placeholder="Collected at counter..." />
        <button type="submit" class="btn-ok btn-block">Save Payment Receipt (Offline)</button>
      </form>
      <form id="rc-claim-form" style="margin-top:12px;">
        <h4>2. Log Expiry / Breakage Return Claim</h4>
        <label>Product Code or Name</label>
        <input name="product_code" required placeholder="e.g. SKU code or name" />
        <label>Batch No &amp; Expiry</label>
        <div class="row">
          <input name="batch_number" placeholder="Batch" style="flex:1;" />
          <input name="expiry_date" placeholder="YYYY-MM or YYYY-MM-DD" style="flex:1;" />
        </div>
        <label>Qty &amp; Reason</label>
        <div class="row">
          <input name="qty" type="number" min="1" step="1" value="1" style="flex:1;" required />
          <select name="reason" style="flex:1;"><option>Expired</option><option>Near Expiry</option><option>Breakage</option><option>Damaged</option></select>
        </div>
        <label>Photo Proof (Optional)</label>
        <input type="file" name="claim_file" accept="image/*" capture="environment" />
        <button type="submit" class="btn-primary btn-block">Save Return Claim (Offline)</button>
      </form>
    </div>`;
    modal.onclick = (e) => { if (e.target === modal) { state.selectedReceiptPartyCode = null; renderChemists(); } };
    modal.querySelectorAll(".rc-bill-chk").forEach((chk) => {
      chk.addEventListener("change", () => {
        const checked = Array.from(modal.querySelectorAll(".rc-bill-chk:checked"));
        const tot = checked.reduce((s, el) => s + Number(el.dataset.billAmt || 0), 0);
        const refs = checked.map((el) => el.dataset.billRef).filter(Boolean);
        const amtInp = document.getElementById("rc-amt-input");
        const refInp = document.getElementById("rc-ref-input");
        if (amtInp && tot > 0) amtInp.value = Math.round(tot);
        if (refInp && refs.length) refInp.value = `Bills: ${refs.join(", ")}`;
      });
    });
    document.getElementById("btn-close-rc-modal").addEventListener("click", () => {
      state.selectedReceiptPartyCode = null;
      renderChemists();
    });
    document.getElementById("rc-receipt-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const file = fd.get("proof_file");
      const b64 = (file && file.size > 0) ? await compressImageToB64(file) : "";
      await queueOperation("receipt_capture", {
        customer_code: chosen.code,
        customer_name: chosen.customer_name,
        collected_date: todayIso(),
        payment_mode: String(fd.get("payment_mode") || "UPI"),
        amount: Number(fd.get("amount") || 0),
        reference_no: String(fd.get("reference_no") || "").trim(),
        attachment_b64: b64,
        notes: String(fd.get("notes") || "").trim()
      });
      state.selectedReceiptPartyCode = null;
      renderChemists();
      showBanner(`Payment receipt for ${chosen.customer_name} saved offline!`, "");
      if (navigator.onLine) await syncOutbox();
    });
    document.getElementById("rc-claim-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const file = fd.get("claim_file");
      const b64 = (file && file.size > 0) ? await compressImageToB64(file) : "";
      const pcode = String(fd.get("product_code") || "").trim();
      await queueOperation("return_claim", {
        customer_code: chosen.code,
        customer_name: chosen.customer_name,
        claim_date: todayIso(),
        product_code: pcode,
        product_name: pcode,
        batch_number: String(fd.get("batch_number") || "").trim(),
        expiry_date: String(fd.get("expiry_date") || "").trim(),
        qty: Number(fd.get("qty") || 1),
        reason: String(fd.get("reason") || "Expired"),
        attachment_b64: b64
      });
      state.selectedReceiptPartyCode = null;
      renderChemists();
      showBanner(`Return claim for ${chosen.customer_name} saved offline!`, "");
      if (navigator.onLine) await syncOutbox();
    });
  }

  function renderChemists() {
    const q = (document.getElementById("chemist-search").value || "").trim().toLowerCase();
    const custs = (state.pack && state.pack.customers) || [];
    renderPartyStatusModal(custs);
    renderWhatsappCampaignModal(custs);
    renderOrderCartModal(custs);
    renderReceiptClaimModal(custs);
    const today = todayIso();
    const filtered = custs.filter((c) => {
      const pStatus = c.assignment_status || "Pending";
      const isAssigned = Boolean(c.assigned_rep && c.assigned_rep !== "Unassigned");
      const matchesMode =
        state.filterMode === "all" ||
        (state.filterMode === "beat_due" && Boolean(c.next_visit_date) && c.next_visit_date <= today) ||
        (state.filterMode === "pending_status" && isAssigned && pStatus !== "Completed") ||
        (state.filterMode === "dues" && c.reconciliation_status === "Reconciled" && Number(c.verified_overdue || 0) > 0) ||
        (state.filterMode === "quiet" && Number(c.days_since || 0) >= 60);
      if (!matchesMode) return false;
      if (!q) return true;
      return (
        c.customer_name.toLowerCase().includes(q) ||
        c.code.toLowerCase().includes(q) ||
        (c.city || "").toLowerCase().includes(q) ||
        (c.area || "").toLowerCase().includes(q) ||
        pStatus.toLowerCase().includes(q)
      );
    });

    filtered.sort((a, b) => {
      if (state.chemistSortMode === "overdue") {
        return Number(b.verified_overdue || 0) - Number(a.verified_overdue || 0);
      }
      if (state.chemistSortMode === "dormant") {
        return Number(b.days_since || 0) - Number(a.days_since || 0);
      }
      if (state.chemistSortMode === "area") {
        const aa = `${a.area || a.city || ""} ${a.customer_name}`.toLowerCase();
        const bb = `${b.area || b.city || ""} ${b.customer_name}`.toLowerCase();
        return aa.localeCompare(bb);
      }
      const aPend = a.assigned_rep && a.assigned_rep !== "Unassigned" && (a.assignment_status || "Pending") === "Pending" ? 0 : 1;
      const bPend = b.assigned_rep && b.assigned_rep !== "Unassigned" && (b.assignment_status || "Pending") === "Pending" ? 0 : 1;
      if (aPend !== bPend) return aPend - bPend;
      const dDiff = Number(b.verified_overdue || 0) - Number(a.verified_overdue || 0);
      if (dDiff !== 0) return dDiff;
      return Number(b.days_since || 0) - Number(a.days_since || 0);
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
        const isAssigned = Boolean(c.assigned_rep && c.assigned_rep !== "Unassigned");
        const pStatus = c.assignment_status || (isAssigned ? "Pending" : "Unassigned");
        const pBadgeCls = pStatus === "Completed" || pStatus === "Order Received"
          ? "ok"
          : (pStatus === "Deferred" ? "bad" : "warn");
        const hasGps = c.store_lat != null && c.store_lng != null;
        const rw = c.reward || {};
        const rwCnt = Number(rw.unlocked_gifts_count || 0);
        const rwTxt = rwCnt >= 20
          ? `20/20 Gifts Unlocked (Max ₹20L)`
          : (rwCnt > 0
            ? `${rwCnt}/20 Gifts (₹${rwCnt}L) · ${fmtInr(rw.amount_to_next_reward || 0)} to ₹${rw.next_reward_lacs}L`
            : `0/20 Gifts · ${fmtInr(rw.amount_to_next_reward || 100000)} to ₹1L Gift`);
        return `
          <div class="card">
            <div class="between">
              <strong style="font-size:1.03rem;">${esc(c.customer_name)}</strong>
              <span class="badge ${riskClass}">${esc(c.segment || c.financial_risk_band)}</span>
            </div>
            <div class="muted" style="margin:4px 0;">
              ${esc(c.code)} &bull; ${esc(c.city || "-")} / ${esc(c.area || "-")} &bull; Rep: ${esc(c.assigned_rep)}
            </div>
            <div class="row" style="margin:6px 0 4px;">
              ${isAssigned ? `<span class="badge ${pBadgeCls}">Party Status: ${esc(pStatus)}</span>` : ""}
              ${isAssigned && c.next_visit_date ? `<span class="badge">Next Visit: ${esc(c.next_visit_date)}${Number(c.visit_gap_days || 0) > 0 ? ` (Every ${c.visit_gap_days}d)` : ""}</span>` : ""}
              <span class="badge ${hasGps ? "ok" : ""}">${hasGps ? `GPS Pinned (${esc(c.geofence_radius_m || 150)}m)` : "No Store GPS"}</span>
              <span class="badge ${rwCnt > 0 ? "ok" : ""}">&#127873; ${esc(rwTxt)}</span>
              ${isAssigned && c.assignment_notes ? `<span class="muted">${esc(c.assignment_notes)}</span>` : ""}
            </div>
            <div class="metric-pair">
              <div class="tile"><div class="lbl">Last Order</div><div class="val">${esc(c.days_since)}d ago</div></div>
              <div class="tile"><div class="lbl">Verified Overdue</div><div class="val ${riskClass}">${overdueTxt}</div></div>
            </div>
            <div class="between" style="margin-top:10px;gap:6px;">
              <button type="button" class="btn-primary btn-sm" style="flex:1;" data-take-order="${esc(c.code)}">Take Order</button>
              <button type="button" class="btn-secondary btn-sm" data-log-visit="${esc(c.code)}">Log Visit</button>
              <button type="button" class="btn-secondary btn-sm" data-toggle-actions="${esc(c.code)}">More &#9662;</button>
            </div>
            <div class="row hidden" data-extra-actions="${esc(c.code)}" style="margin-top:8px;padding-top:8px;border-top:1px dashed var(--border);">
              ${isAssigned ? `<button type="button" class="btn-ok btn-sm" data-update-status="${esc(c.code)}">Update Status</button>` : ""}
              <button type="button" class="btn-secondary btn-sm" data-log-receipt="${esc(c.code)}">Receipt / Return</button>
              <button type="button" class="btn-secondary btn-sm" data-wa-campaign="${esc(c.code)}">WhatsApp</button>
              <button type="button" class="btn-secondary btn-sm" data-view-ledger="${esc(c.code)}">Ledger</button>
              <button type="button" class="btn-secondary btn-sm" data-log-comm="${esc(c.code)}">Promise Dues</button>
              <button type="button" class="btn-secondary btn-sm" data-pin-gps="${esc(c.code)}">${hasGps ? "Update Store GPS" : "Pin Store GPS"}</button>
              <button type="button" class="btn-secondary btn-sm" data-nav-gps="${esc(c.code)}">Navigate</button>
              ${rwCnt > Number(rw.delivered_count || 0) ? `<button type="button" class="btn-ok btn-sm" data-deliver-gift="${esc(c.code)}">Mark Gift Delivered</button>` : ""}
            </div>
          </div>
        `;
      })
      .join("");

    if (!state.showAllChemists && filtered.length > 50) {
      html += `<button type="button" id="btn-show-more-chemists" class="btn-secondary btn-block">Show all ${filtered.length} chemists</button>`;
    }
    box.innerHTML = html;

    box.querySelectorAll("[data-toggle-actions]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const drawer = box.querySelector(`[data-extra-actions="${CSS.escape(btn.dataset.toggleActions)}"]`);
        if (drawer) drawer.classList.toggle("hidden");
      });
    });

    const moreBtn = document.getElementById("btn-show-more-chemists");
    if (moreBtn) {
      moreBtn.addEventListener("click", () => {
        state.showAllChemists = true;
        renderChemists();
      });
    }

    box.querySelectorAll("[data-update-status]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedStatusPartyCode = btn.dataset.updateStatus;
        renderChemists();
      });
    });

    box.querySelectorAll("[data-wa-campaign]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedCampaignPartyCode = btn.dataset.waCampaign;
        renderChemists();
      });
    });

    box.querySelectorAll("[data-take-order]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedOrderPartyCode = btn.dataset.takeOrder;
        state.orderCartLines = [];
        state.orderCatalogSearch = "";
        renderChemists();
      });
    });

    box.querySelectorAll("[data-log-receipt]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedReceiptPartyCode = btn.dataset.logReceipt;
        renderChemists();
      });
    });

    box.querySelectorAll("[data-log-visit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.getElementById("v-customer").value = btn.dataset.logVisit;
        renderVisitContext();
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
    box.querySelectorAll("[data-pin-gps]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const code = btn.dataset.pinGps;
        const ch = (state.pack.customers || []).find((x) => x.code === code);
        if (!ch) return;
        const gps = await captureOptionalGps();
        if (gps.checkin_lat == null || gps.checkin_lng == null) {
          showBanner("Location permission unavailable or GPS timed out. Enable location and try again.", "warn");
          return;
        }
        ch.store_lat = gps.checkin_lat;
        ch.store_lng = gps.checkin_lng;
        ch.geofence_radius_m = ch.geofence_radius_m || 150;
        await queueOperation("store_gps", {
          customer_code: ch.code,
          store_lat: gps.checkin_lat,
          store_lng: gps.checkin_lng,
          geofence_radius_m: ch.geofence_radius_m,
        });
        await kvSet("pack", state.pack);
        renderChemists();
        showBanner(`Pinned GPS (${gps.checkin_lat.toFixed(5)}, ${gps.checkin_lng.toFixed(5)}) for ${ch.customer_name}.`, "");
        if (navigator.onLine) await syncOutbox();
      });
    });
    box.querySelectorAll("[data-nav-gps]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const code = btn.dataset.navGps;
        const ch = (state.pack.customers || []).find((x) => x.code === code);
        if (!ch) return;
        const url = ch.store_lat != null && ch.store_lng != null
          ? `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(`${ch.store_lat},${ch.store_lng}`)}`
          : `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(`${ch.customer_name} ${ch.city || ""} ${ch.area || ""}`.trim())}`;
        window.open(url, "_blank", "noopener");
      });
    });
    box.querySelectorAll("[data-deliver-gift]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const code = btn.dataset.deliverGift;
        const ch = (state.pack.customers || []).find((x) => x.code === code);
        if (!ch || !ch.reward) return;
        const rw = ch.reward;
        const deliv = new Set((rw.delivered_tiers || []).map(Number));
        let nextTier = null;
        for (let t = 1; t <= Number(rw.unlocked_gifts_count || 0); t += 1) {
          if (!deliv.has(t)) { nextTier = t; break; }
        }
        if (!nextTier) { showBanner("All unlocked gifts already marked delivered.", ""); return; }
        await queueOperation("reward_deliver", {
          customer_code: ch.code,
          customer_name: ch.customer_name,
          tier_lacs: nextTier,
          gift_label: `Tier ${nextTier} (₹${nextTier}L) Gift`,
          notes: "Delivered via Mobile Companion"
        });
        rw.delivered_tiers = [...deliv, nextTier].sort((a, b) => a - b);
        rw.delivered_count = rw.delivered_tiers.length;
        await kvSet("pack", state.pack);
        renderChemists();
        showBanner(`Marked Tier ${nextTier} (₹${nextTier}L) Gift delivered for ${ch.customer_name}.`, "");
        if (navigator.onLine) await syncOutbox();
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
      const bucketRows = [
        ["Not Due", Number(bk.not_due || 0)],
        ["Current", Number(bk.current || 0)],
        ["1–30 Days", Number(bk.d1_30 || 0)],
        ["31–60 Days", Number(bk.d31_60 || 0)],
        ["61–90 Days", Number(bk.d61_90 || 0)],
        ["90+ Days", Number(bk.d90_plus || 0)]
      ];
      const bucketTotal = bucketRows.reduce((acc, r) => acc + Math.max(0, r[1]), 0);
      const ageingTableHtml = `
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Ageing Bucket</th><th class="num">Amount (INR)</th><th class="num">Share</th></tr></thead>
            <tbody>
              ${bucketRows.map(([lbl, amt]) => {
        const pct = bucketTotal > 0 ? `${((amt * 100) / bucketTotal).toFixed(1)}%` : "-";
        const cls = lbl === "90+ Days" && amt > 0 ? "urg" : "";
        return `<tr><td class="${cls}">${esc(lbl)}</td><td class="num ${cls}">${fmtInr(amt)}</td><td class="num ${cls}">${pct}</td></tr>`;
      }).join("")}
            </tbody>
          </table>
        </div>`;

      const billsHtml = (chosen.open_bills || []).length
        ? `<div class="table-wrap">
             <table class="data-table">
               <thead><tr><th>Bill / VCN</th><th>Inv Date</th><th>Due Date</th><th class="num">Days</th><th class="num">Orig</th><th class="num">Bal Due</th></tr></thead>
               <tbody>
                 ${chosen.open_bills.map((b) => {
          const urg = Number(b.overdue_days || 0) >= 90 ? "urg" : "";
          return `<tr>
                     <td><strong>${esc(b.vcn || b.voucher)}</strong></td>
                     <td>${esc(b.invoice_date || "-")}</td>
                     <td>${esc(b.due_date || "-")}</td>
                     <td class="num ${urg}">${esc(b.overdue_days)}d</td>
                     <td class="num">${fmtInr(b.original_amount)}</td>
                     <td class="num ${urg}"><strong>${fmtInr(b.outstanding_balance)}</strong></td>
                   </tr>`;
        }).join("")}
               </tbody>
             </table>
           </div>`
        : `<div class="muted">No pending bills recorded.</div>`;

      const adjs = chosen.adjustments || [];
      const adjHtml = adjs.length
        ? `<h3 style="margin-top:10px;">Unallocated Receipts &amp; Adjustments (${adjs.length})</h3>
           <div class="table-wrap">
             <table class="data-table">
               <thead><tr><th>Voucher</th><th>Date</th><th>Book</th><th>Classification</th><th class="num">Unalloc</th></tr></thead>
               <tbody>
                 ${adjs.map((a) => `<tr>
                   <td><strong>${esc(a.voucher)}</strong></td>
                   <td>${esc(a.tx_date)}</td>
                   <td>${esc(a.book_code)}</td>
                   <td>${esc(a.classification)}</td>
                   <td class="num"><strong>${fmtInr(a.unallocated_amount)}</strong></td>
                 </tr>`).join("")}
               </tbody>
             </table>
           </div>`
        : "";

      detailBox.classList.remove("hidden");
      detailBox.innerHTML = `<div class="sheet-card">
        <div class="between">
          <div>
            <strong>${esc(chosen.account_name)} (${esc(chosen.account_code)})</strong>
            <div class="muted">${esc(chosen.reconciliation_status)} &bull; As of ${esc(chosen.reporting_date)}</div>
          </div>
          <div class="row">
            <button type="button" class="btn-ok btn-sm" id="btn-share-ledger">Share Statement</button>
            <button type="button" class="btn-secondary btn-sm" id="btn-close-ledger">Close</button>
          </div>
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
        <h3 style="margin-top:8px;">Ageing Breakdown</h3>
        ${ageingTableHtml}
        <h3 style="margin-top:8px;">Pending Bills (${(chosen.open_bills || []).length}${Number(chosen.total_open_bills || 0) > (chosen.open_bills || []).length ? ` of ${chosen.total_open_bills}` : ""})</h3>
        ${Number(chosen.total_open_bills || 0) > (chosen.open_bills || []).length ? `<button type="button" class="btn-secondary btn-sm" id="btn-load-all-bills" style="margin-bottom:6px;">Load all ${esc(chosen.total_open_bills)} pending bills</button>` : ""}
        ${billsHtml}
        ${adjHtml}
      </div>`;
      detailBox.onclick = (e) => { if (e.target === detailBox) { state.selectedLedgerCode = null; renderLedgers(); } };
      document.getElementById("btn-share-ledger").addEventListener("click", async () => {
        const rs = (v) => Math.round(Number(v || 0)).toLocaleString("en-IN");
        const padR = (s, w) => String(s ?? "").slice(0, w).padEnd(w, " ");
        const padL = (s, w) => {
          const t = String(s ?? "");
          return t.length >= w ? t : t.padStart(w, " ");
        };
        const lp = chosen.last_payment;
        const lo = chosen.last_order;
        const sumBox = [
          "```",
          "┌──────────────┬─────────────────┐",
          `│ ${padR("Opening Bal", 12)} │ ${padL(rs(chosen.ledger_opening), 15)} │`,
          `│ ${padR("Total Debits", 12)} │ ${padL(rs(chosen.ledger_debits), 15)} │`,
          `│ ${padR("Total Credit", 12)} │ ${padL(rs(chosen.ledger_credits), 15)} │`,
          "├──────────────┼─────────────────┤",
          `│ ${padR("CLOSING BAL", 12)} │ ${padL("Rs " + rs(chosen.ledger_closing), 15)} │`,
          "└──────────────┴─────────────────┘",
          "```"
        ].join("\n");
        const actLines = [
          "```",
          "┌────────────────────────────────┐",
          lp ? `│ ${padR("Last Pay: Rs " + rs(lp.amount), 30)} │` : `│ ${padR("Last Pay: None", 30)} │`,
          ...(lp ? [`│ ${padR(`  ${lp.date} (${lp.days ?? "-"}d) ${lp.bill_no}`, 30)} │`] : []),
          lo ? `│ ${padR("Last Ord: Rs " + rs(lo.amount), 30)} │` : `│ ${padR("Last Ord: None", 30)} │`,
          ...(lo ? [`│ ${padR(`  ${lo.date} (${lo.days ?? "-"}d) ${lo.bill_no}`, 30)} │`] : []),
          "└────────────────────────────────┘",
          "```"
        ].join("\n");
        const ageBox = [
          "```",
          "┌──────────────┬─────────────────┐",
          `│ ${padR("Ageing", 12)} │ ${padL("Amount (INR)", 15)} │`,
          "├──────────────┼─────────────────┤",
          ...bucketRows.map(([lbl, amt]) => `│ ${padR(lbl.replace("–", "-"), 12)} │ ${padL(rs(amt), 15)} │`),
          "└──────────────┴─────────────────┘",
          "```"
        ].join("\n");
        const bills = (chosen.open_bills || []).slice(0, 8);
        const billsBox = bills.length
          ? [
            "```",
            "┌─────────┬──────────┬───────────┐",
            `│ ${padR("Bill No", 7)} │ ${padR("Due  Dy", 8)} │ ${padL("Bal (INR)", 9)} │`,
            "├─────────┼──────────┼───────────┤",
            ...bills.map((b) => {
              const rawRef = b.vcn || b.voucher || "";
              const ref = rawRef.length > 7 ? rawRef.slice(-7) : rawRef;
              const dd = (b.due_date || "").length >= 10 ? b.due_date.slice(5, 10).replace("-", "/") : (b.due_date || "-");
              const dueCol = `${dd} ${b.overdue_days}`.slice(0, 8);
              return `│ ${padR(ref, 7)} │ ${padR(dueCol, 8)} │ ${padL(rs(b.outstanding_balance), 9)} │`;
            }),
            "└─────────┴──────────┴───────────┘",
            "```"
          ].join("\n")
          : "_No pending open bills._";
        const msg = [
          "*AARADHYA PHARMACEUTICALS*",
          "_Party Ledger Statement_",
          `*${chosen.account_name}* (${chosen.account_code})`,
          `As of: ${chosen.reporting_date} • ${chosen.reconciliation_status}`,
          "",
          "*ACCOUNT SUMMARY (INR)*",
          sumBox,
          "",
          "*LAST PAYMENT & ORDER*",
          actLines,
          "",
          "*AGEING BREAKDOWN*",
          ageBox,
          "",
          `*PENDING BILLS (${(chosen.open_bills || []).length})*`,
          billsBox
        ].join("\n");
        if (navigator.share) {
          try {
            await navigator.share({ title: `${chosen.account_name} Ledger`, text: msg });
            return;
          } catch (_) { }
        }
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(msg);
          showBanner("Boxed ledger statement copied — ready to paste in WhatsApp.", "");
        }
      });
      const allBillsBtn = document.getElementById("btn-load-all-bills");
      if (allBillsBtn) {
        allBillsBtn.addEventListener("click", async () => {
          if (!navigator.onLine || !state.token) return;
          allBillsBtn.disabled = true;
          allBillsBtn.textContent = "Loading...";
          try {
            const resp = await fetch(`/api/mobile/ledger/${encodeURIComponent(chosen.account_code)}`, {
              headers: { Authorization: `Bearer ${state.token}` }
            });
            if (resp.ok) {
              const full = await resp.json();
              chosen.open_bills = full.open_bills || chosen.open_bills;
              chosen.total_open_bills = full.total_open_bills || chosen.open_bills.length;
              await kvSet("pack", state.pack);
              renderLedgers();
            }
          } finally {
            allBillsBtn.disabled = false;
          }
        });
      }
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
    const lLimit = state.showAllLedgers ? filtered.length : 60;
    let lHtml = filtered.slice(0, lLimit).map((l) => {
      const bk = l.buckets || {};
      const isRec = l.reconciliation_status === "Reconciled";
      const d90 = Number(bk.d90_plus || 0);
      const badgeCls = !isRec ? "warn" : (d90 > 0 ? "bad" : "ok");
      const shownBills = (l.open_bills || []).length;
      const totBills = Number(l.total_open_bills ?? shownBills);
      const billLbl = totBills > shownBills ? `${shownBills}/${totBills} open bills` : `${shownBills} open bills`;
      return `
        <div class="card">
          <div class="between">
            <strong style="font-size:1.03rem;">${esc(l.account_name)}</strong>
            <span class="badge ${badgeCls}">${esc(l.reconciliation_status)}</span>
          </div>
          <div class="muted" style="margin:4px 0;">
            ${esc(l.account_code)} &bull; Rep: ${esc(l.assigned_rep)} &bull; ${esc(billLbl)}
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
            <button type="button" class="btn-secondary btn-sm" data-ledger-receipt="${esc(l.account_code)}">Receipt</button>
            <button type="button" class="btn-secondary btn-sm" data-ledger-promise="${esc(l.account_code)}">Promise Dues</button>
          </div>
        </div>
      `;
    }).join("");
    if (!state.showAllLedgers && filtered.length > 60) {
      lHtml += `<button type="button" id="btn-show-more-ledgers" class="btn-secondary btn-block">Show all ${filtered.length} party ledgers</button>`;
    }
    box.innerHTML = lHtml;

    const moreLBtn = document.getElementById("btn-show-more-ledgers");
    if (moreLBtn) {
      moreLBtn.addEventListener("click", () => {
        state.showAllLedgers = true;
        renderLedgers();
      });
    }

    box.querySelectorAll("[data-open-ledger]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedLedgerCode = btn.dataset.openLedger;
        renderLedgers();
      });
    });
    box.querySelectorAll("[data-ledger-receipt]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedReceiptPartyCode = btn.dataset.ledgerReceipt;
        renderChemists();
        switchTab("tab-chemists");
      });
    });
    box.querySelectorAll("[data-ledger-promise]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.getElementById("c-customer").value = btn.dataset.ledgerPromise;
        switchTab("tab-followups");
      });
    });
  }

  function renderFollowupsAndCommitments() {
    const acts = (state.pack && state.pack.assigned_actions) || [];
    const actBox = document.getElementById("action-list");
    if (actBox) {
      if (!acts.length) {
        actBox.innerHTML = `<div class="muted">No open assigned party actions.</div>`;
      } else {
        const closureOpts = (state.pack && state.pack.task_closure_outcomes) || [
          "Customer Not Available",
          "Order Promise",
          "Order Given",
          "Payment Promise",
          "No business discussion",
          "Missed visit"
        ];
        actBox.innerHTML = acts
          .map((a) => {
            const isClosing = Number(state.selectedActionId) === Number(a.action_id);
            return `
            <div class="card" style="margin-bottom:8px;">
              <div class="between">
                <strong>${esc(a.customer_name)}</strong>
                <span class="badge ${a.priority === "Critical" || a.priority === "High" ? "bad" : "warn"}">${esc(a.priority)} &bull; ${esc(a.status)}</span>
              </div>
              <div class="muted">${esc(a.action_category)} &bull; Assignee: ${esc(a.assigned_to || "-")} &bull; Due: ${esc(a.due_date || "-")}</div>
              <div class="muted">${esc(a.suggested_action || "")} ${a.notes ? `&bull; ${esc(a.notes)}` : ""}</div>
              ${isClosing ? `
              <form class="action-close-form" data-action-id="${a.action_id}" style="margin-top:8px;border-top:1px dashed var(--border);padding-top:8px;">
                <label>Closure Outcome</label>
                <select name="outcome">${closureOpts.map((o) => `<option>${esc(o)}</option>`).join("")}</select>
                <label>Promise / Next Due Date (Required for Payment Promise / Missed visit)</label>
                <input name="next_due_date" type="date" />
                <label>Remarks</label>
                <input name="notes" placeholder="Closure remark..." />
                <div class="row" style="margin-top:8px;">
                  <button type="submit" class="btn-ok btn-sm">Complete Task (Offline)</button>
                  <button type="button" class="btn-secondary btn-sm" data-act-cancel="${a.action_id}">Cancel</button>
                </div>
              </form>` : `
              <div class="row" style="margin-top:8px;">
                <button type="button" class="btn-secondary btn-sm" data-act-progress="${a.action_id}">In Progress</button>
                <button type="button" class="btn-ok btn-sm" data-act-complete="${a.action_id}">Close Task</button>
              </div>`}
            </div>`;
          })
          .join("");

        actBox.querySelectorAll("[data-act-progress]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const aid = Number(btn.dataset.actProgress);
            await queueOperation("action_update", {
              action_id: aid,
              status: "In Progress",
              notes: "Started in mobile companion"
            });
            const tgt = acts.find((x) => x.action_id === aid);
            if (tgt) tgt.status = "In Progress";
            await kvSet("pack", state.pack);
            renderFollowupsAndCommitments();
            showBanner(`Action #${aid} marked In Progress.`, "");
            if (navigator.onLine) syncOutbox();
          });
        });

        actBox.querySelectorAll("[data-act-complete]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.selectedActionId = Number(btn.dataset.actComplete);
            renderFollowupsAndCommitments();
          });
        });
        actBox.querySelectorAll("[data-act-cancel]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.selectedActionId = null;
            renderFollowupsAndCommitments();
          });
        });
        actBox.querySelectorAll(".action-close-form").forEach((form) => {
          form.addEventListener("submit", async (e) => {
            e.preventDefault();
            const aid = Number(form.dataset.actionId);
            const fd = new FormData(form);
            const out = String(fd.get("outcome") || "Order Given");
            const nextDue = String(fd.get("next_due_date") || "").trim();
            const notes = String(fd.get("notes") || "").trim();
            if ((out === "Payment Promise" || out === "Missed visit") && !nextDue) {
              showBanner(`Please enter Promise / Next Due Date for "${out}".`, "warn");
              return;
            }
            await queueOperation("action_update", {
              action_id: aid,
              status: "Completed",
              outcome: out,
              next_due_date: nextDue || null,
              notes: notes || out
            });
            state.selectedActionId = null;
            state.pack.assigned_actions = acts.filter((x) => x.action_id !== aid);
            await kvSet("pack", state.pack);
            renderFollowupsAndCommitments();
            const msg = nextDue
              ? `Task #${aid} closed (${out}); Pending follow-up reassigned for ${nextDue} on sync.`
              : `Task #${aid} closed (${out}).`;
            showBanner(msg, "");
            if (navigator.onLine) syncOutbox();
          });
        });
      }
    }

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
            <div class="muted">Due: ${esc(f.followup_date)} &bull; Assigned: ${esc(f.assigned_to)} &bull; Status: ${esc(f.status)}</div>
            <div class="muted">${esc(f.notes || "No remarks")}</div>
            <div class="row" style="margin-top:8px;">
              <button type="button" class="btn-secondary btn-sm" data-progress-fup="${f.followup_id}">In Progress</button>
              <button type="button" class="btn-secondary btn-sm" data-resched-fup="${f.followup_id}">+7d Reschedule</button>
              <button type="button" class="btn-ok btn-sm" data-complete-fup="${f.followup_id}">Mark Completed</button>
            </div>
          </div>`
        )
        .join("");

      fBox.querySelectorAll("[data-progress-fup]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const fid = Number(btn.dataset.progressFup);
          await queueOperation("followup_update", {
            followup_id: fid,
            status: "In Progress",
            notes: "Marked In Progress from mobile companion"
          });
          const fItem = (state.pack.open_followups || []).find((x) => x.followup_id === fid);
          if (fItem) fItem.status = "In Progress";
          await kvSet("pack", state.pack);
          renderFollowupsAndCommitments();
          showBanner(`Follow-up #${fid} queued as In Progress.`, "");
          if (navigator.onLine) syncOutbox();
        });
      });

      fBox.querySelectorAll("[data-resched-fup]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const fid = Number(btn.dataset.reschedFup);
          const nextD = new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 10);
          await queueOperation("followup_update", {
            followup_id: fid,
            status: "Pending",
            followup_date: nextD,
            notes: `Rescheduled to ${nextD} via mobile`
          });
          const fItem = (state.pack.open_followups || []).find((x) => x.followup_id === fid);
          if (fItem) fItem.followup_date = nextD;
          await kvSet("pack", state.pack);
          renderFollowupsAndCommitments();
          showBanner(`Follow-up #${fid} rescheduled to ${nextD}.`, "");
          if (navigator.onLine) syncOutbox();
        });
      });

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
          <div style="padding:8px 0;border-bottom:1px solid var(--border);">
            <strong>${esc(c.account_name)}</strong> (${esc(c.account_code)})<br/>
            <span class="muted">Promised ${esc(c.promised_date)} &bull; ${fmtInr(c.promised_amount)}</span>
            <div class="row" style="margin-top:6px;">
              <button type="button" class="btn-ok btn-sm" data-comm-status="Fulfilled" data-comm-id="${c.commitment_id}" data-comm-amt="${c.promised_amount}">Fulfilled</button>
              <button type="button" class="btn-secondary btn-sm" data-comm-status="Rescheduled" data-comm-id="${c.commitment_id}" data-comm-amt="0">Reschedule</button>
              <button type="button" class="btn-secondary btn-sm" style="color:var(--bad);" data-comm-status="Broken" data-comm-id="${c.commitment_id}" data-comm-amt="0">Broken</button>
            </div>
          </div>`
        )
        .join("");

      cBox.querySelectorAll("[data-comm-id]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const cid = Number(btn.dataset.commId);
          const st = btn.dataset.commStatus;
          const amt = Number(btn.dataset.commAmt || 0);
          await queueOperation("commitment_update", {
            commitment_id: cid,
            status: st,
            actual_received_amount: amt,
            notes: `Marked ${st} in mobile companion`
          });
          state.pack.open_commitments = (state.pack.open_commitments || []).filter((x) => x.commitment_id !== cid);
          await kvSet("pack", state.pack);
          renderFollowupsAndCommitments();
          showBanner(`Commitment #${cid} queued as ${st}.`, "");
          if (navigator.onLine) syncOutbox();
        });
      });
    }
  }

  function renderRecentVisits() {
    const assocBody = document.getElementById("associate-daily-body");
    if (assocBody) {
      const sum = state.pack && state.pack.associate_summary;
      if (!sum) {
        assocBody.innerHTML = `<div class="muted">Sync pack to view today's assigned visits and target progress.</div>`;
      } else {
        const ms = sum.milestones || {};
        const renderMsTile = (title, lbl, ach, tgt, pctVal) => {
          const tStr = tgt != null ? fmtInr(tgt) : "Not Set";
          const aStr = fmtInr(ach || 0);
          const pNum = pctVal != null ? Number(pctVal) : null;
          const barW = pNum != null ? Math.max(0, Math.min(100, pNum)) : 0;
          return `
            <div class="tile" style="margin-top:6px;">
              <div class="between">
                <span class="lbl">${esc(title)} (${esc(lbl || "-")})</span>
                <span class="badge ${pNum != null && pNum >= 100 ? "ok" : "warn"}">${pNum != null ? `${pNum}%` : "N/A"}</span>
              </div>
              <div class="val" style="font-size:0.92rem;margin-top:2px;">${aStr} / ${tStr}</div>
              ${pNum != null ? `<div style="height:6px;background:var(--border);border-radius:999px;margin-top:4px;overflow:hidden;"><div style="width:${barW}%;height:100%;background:var(--ok);"></div></div>` : ""}
            </div>`;
        };
        const items = sum.today_visit_items || [];
        const itemsHtml = items.length
          ? `<div style="margin-top:8px;border-top:1px dashed var(--border);padding-top:6px;">
              ${items.slice(0, 6).map((it) => `<div style="padding:5px 0;border-bottom:1px solid var(--border);font-size:0.84rem;">
                <div class="between">
                  <span><strong>${esc(it.customer_name)}</strong> (${esc(it.customer_code)})</span>
                  <span class="badge ${it.scheduled_date < (sum.today_date || "") ? "bad" : "warn"}">${esc(it.scheduled_date)} &bull; ${esc(it.status)}</span>
                </div>
                <div class="row" style="margin-top:4px;gap:6px;">
                  <button type="button" class="btn-primary btn-sm" data-myday-order="${esc(it.customer_code)}">Order</button>
                  <button type="button" class="btn-secondary btn-sm" data-myday-receipt="${esc(it.customer_code)}">Collect</button>
                  <button type="button" class="btn-secondary btn-sm" data-myday-visit="${esc(it.customer_code)}">Log Visit</button>
                </div>
              </div>`).join("")}
            </div>`
          : `<div class="muted" style="margin-top:6px;">No visits due today (${esc(sum.today_date)}).</div>`;
        assocBody.innerHTML = `
          <div class="between" style="margin-bottom:8px;">
            <div>
              <strong>${esc(sum.associate_name || (state.user && state.user.display_name) || "Associate")} &bull; ${esc(ms.scope_mode || "Beat Hub")}</strong>
              <div class="muted" style="font-size:0.76rem;">${esc(sum.today_date)}</div>
            </div>
            <div class="ring-wrap" title="Call Coverage">
              ${(() => {
                const tot = Math.max(1, Number(sum.today_assigned_total || ((state.pack && state.pack.customers) || []).length || 1));
                const done = Math.min(tot, Number(sum.visits_completed_till_today || 0));
                const covPct = Math.round((done / tot) * 100);
                const r = 24;
                const circ = 2 * Math.PI * r;
                const offset = circ - (covPct / 100) * circ;
                return `<svg viewBox="0 0 58 58"><circle cx="29" cy="29" r="${r}" fill="none" stroke="#e2e8f0" stroke-width="5"/><circle cx="29" cy="29" r="${r}" fill="none" stroke="#0f766e" stroke-width="5" stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}" stroke-linecap="round"/></svg><div class="ring-pct">${covPct}%</div>`;
              })()}
            </div>
          </div>
          <div class="kpi-grid">
            <div class="kpi">
              <div class="lbl">Today's Assigned Visits</div>
              <div class="val">${esc(sum.today_assigned_total ?? 0)} <span class="muted" style="font-size:0.75rem;">on ${esc(sum.today_date)}</span></div>
            </div>
            <div class="kpi">
              <div class="lbl">Visit Status (Till Today)</div>
              <div class="val" style="font-size:0.92rem;"><span style="color:var(--ok);">${esc(sum.visits_completed_till_today ?? 0)} Done</span> vs <span style="color:var(--bad);">${esc(sum.visits_due_not_completed ?? 0)} Due</span></div>
            </div>
            <div class="kpi">
              <div class="lbl">Visit Success %</div>
              <div class="val">${esc(sum.visit_success_pct ?? 0)}% <span class="muted" style="font-size:0.74rem;">(${esc(sum.productive_visits_count ?? 0)} orders)</span></div>
            </div>
          </div>
          <div style="margin-top:8px;">
            ${renderMsTile("Monthly Target", ms.month_label || "-", ms.monthly_achieved ?? sum.sales_target_achieved, ms.monthly_target ?? sum.sales_target_assigned, ms.monthly_pct ?? sum.target_achievement_pct)}
            ${renderMsTile("Quarterly Milestone", ms.quarter_label || "-", ms.quarterly_achieved, ms.quarterly_target, ms.quarterly_pct)}
            ${renderMsTile("FY Annual Milestone", ms.fy_label || "FY2627", ms.fy_achieved, ms.fy_target, ms.fy_pct)}
          </div>
          ${itemsHtml}
        `;
        assocBody.querySelectorAll("[data-myday-order]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.selectedOrderPartyCode = btn.dataset.mydayOrder;
            state.orderCartLines = [];
            state.orderCatalogSearch = "";
            renderChemists();
            switchTab("tab-chemists");
          });
        });
        assocBody.querySelectorAll("[data-myday-receipt]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.selectedReceiptPartyCode = btn.dataset.mydayReceipt;
            renderChemists();
            switchTab("tab-chemists");
          });
        });
        assocBody.querySelectorAll("[data-myday-visit]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const sel = document.getElementById("v-customer");
            if (sel) sel.value = btn.dataset.mydayVisit;
            renderVisitContext();
            document.getElementById("visit-form")?.scrollIntoView({ behavior: "smooth" });
          });
        });
      }
    }

    const fmBox = document.getElementById("fast-moving-list");
    if (fmBox) {
      const fms = (state.pack && state.pack.fast_moving_items) || [];
      if (!fms.length) {
        fmBox.innerHTML = `<div class="muted">No fast-moving SKUs synced yet (sync Inventory Intelligence once).</div>`;
      } else {
        fmBox.innerHTML = fms
          .slice(0, 15)
          .map(
            (it) => `
            <div style="padding:7px 0;border-bottom:1px solid var(--border);font-size:0.86rem;">
              <div class="between">
                <strong>${esc(it.product_name)}</strong>
                <span class="badge ok">${esc(it.sales_days_90d)}d active</span>
              </div>
              <div class="muted">${esc(it.product_code)} &bull; Sold 90d: <strong>${esc(it.sales_qty_90d)} ${esc(it.unit || "")}</strong> &bull; Stock: <strong>${esc(it.closing_qty)}</strong>${it.stock_coverage_days != null ? ` &bull; Cov: ${esc(it.stock_coverage_days)}d` : ""}</div>
            </div>`
          )
          .join("");
      }
    }

    const tkBox = document.getElementById("visit-tickets-list");
    if (tkBox) {
      const tks = (state.pack && state.pack.visit_tickets) || [];
      if (!tks.length) {
        tkBox.innerHTML = `<div class="muted">No open visit tickets assigned right now.</div>`;
      } else {
        tkBox.innerHTML = tks
          .map((t) => {
            const isEd = Number(state.selectedVisitTicketId) === Number(t.ticket_id);
            return `
            <div style="padding:10px 0;border-bottom:1px solid var(--border);">
              <div class="between">
                <strong>Ticket #${esc(t.ticket_id)} &bull; ${esc(t.customer_name)}</strong>
                <span class="badge warn">${esc(t.scheduled_date)} &bull; Gap ${esc(t.gap_days)}d</span>
              </div>
              <div class="muted">Associate: ${esc(t.associate_name)} &bull; Status: ${esc(t.status)}</div>
              ${isEd ? `
              <form class="ticket-update-form" data-ticket-id="${t.ticket_id}" style="margin-top:8px;">
                <label>Ticket Status</label>
                <select name="status">
                  <option selected>Completed</option>
                  <option>In Progress</option>
                  <option>Missed</option>
                  <option>Rescheduled</option>
                </select>
                <label>Visit Outcome</label>
                <select name="outcome">
                  <option>Order received</option>
                  <option>Payment promised</option>
                  <option>Follow-up required</option>
                  <option>Owner unavailable</option>
                  <option>No order</option>
                </select>
                <label>Order value (INR)</label>
                <input name="order_value" type="number" min="0" step="100" value="${Number(t.order_value || 0)}" />
                <label>Outcome Remarks</label>
                <input name="notes" value="${esc(t.notes || "")}" placeholder="Order details or visit remark" />
                <div class="row" style="margin-top:8px;">
                  <button type="submit" class="btn-ok btn-sm">Update Ticket (Offline)</button>
                  <button type="button" class="btn-secondary btn-sm" data-cancel-tk="${t.ticket_id}">Cancel</button>
                </div>
              </form>` : `
              <div class="row" style="margin-top:6px;">
                <button type="button" class="btn-primary btn-sm" data-edit-tk="${t.ticket_id}">Update Visit Outcome</button>
              </div>`}
            </div>`;
          })
          .join("");

        tkBox.querySelectorAll("[data-edit-tk]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.selectedVisitTicketId = Number(btn.dataset.editTk);
            renderRecentVisits();
          });
        });
        tkBox.querySelectorAll("[data-cancel-tk]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.selectedVisitTicketId = null;
            renderRecentVisits();
          });
        });
        tkBox.querySelectorAll(".ticket-update-form").forEach((form) => {
          form.addEventListener("submit", async (e) => {
            e.preventDefault();
            const tid = Number(form.dataset.ticketId);
            const fd = new FormData(form);
            const st = String(fd.get("status") || "Completed");
            const out = String(fd.get("outcome") || "Order received");
            const val = Number(fd.get("order_value") || 0);
            const notes = String(fd.get("notes") || "").trim();
            const gps = await getOptionalGps();
            await queueOperation("ticket_update", {
              ticket_id: tid,
              status: st,
              visit_outcome: out,
              order_value: val,
              notes,
              ...gps
            });
            if (st === "Completed" || st === "Missed" || st === "Cancelled") {
              state.pack.visit_tickets = (state.pack.visit_tickets || []).filter((x) => Number(x.ticket_id) !== tid);
            } else {
              const target = (state.pack.visit_tickets || []).find((x) => Number(x.ticket_id) === tid);
              if (target) {
                target.status = st;
                target.visit_outcome = out;
                target.order_value = val;
                target.notes = notes;
              }
            }
            state.selectedVisitTicketId = null;
            await kvSet("pack", state.pack);
            renderRecentVisits();
            showBanner(`Ticket #${tid} saved offline; next beat ticket spawns automatically on sync.`, "");
            if (navigator.onLine) await syncOutbox();
          });
        });
      }
    }

    const schedBox = document.getElementById("scheduled-visits-list");
    if (schedBox) {
      const sched = (state.pack && state.pack.scheduled_visits) || [];
      if (!sched.length) {
        schedBox.innerHTML = `<div class="muted">No scheduled store visits queued in your beat pack.</div>`;
      } else {
        schedBox.innerHTML = sched
          .map((v) => {
            const isEditing = Number(state.selectedScheduledVisitId) === Number(v.visit_id);
            return `
            <div style="padding:10px 0;border-bottom:1px solid var(--border);">
              <div class="between">
                <strong>${esc(v.customer_name)}</strong>
                <span class="badge warn">${esc(v.visit_date)} &bull; ${esc(v.status)}</span>
              </div>
              <div class="muted">${esc(v.purpose)} &bull; ${esc(v.schedule_source || "Manual")} &bull; Rep: ${esc(v.representative)}</div>
              ${isEditing ? `
              <form class="sched-update-form" data-visit-id="${v.visit_id}" style="margin-top:8px;">
                <label>Status</label>
                <select name="status">
                  <option selected>Completed</option>
                  <option>Attempted</option>
                  <option>Cancelled</option>
                  <option>No-show</option>
                </select>
                <label>Outcome</label>
                <select name="outcome">
                  <option>Order received</option>
                  <option>Payment promised</option>
                  <option>Follow-up required</option>
                  <option>Owner unavailable</option>
                  <option>No order</option>
                </select>
                <label>Order value (INR)</label>
                <input name="order_value" type="number" min="0" step="100" value="${Number(v.order_value || 0)}" />
                <label>Notes</label>
                <input name="notes" value="${esc(v.notes || "")}" placeholder="Order / collection outcome note" />
                <div class="row" style="margin-top:8px;">
                  <button type="submit" class="btn-ok btn-sm">Save Outcome (Offline)</button>
                  <button type="button" class="btn-secondary btn-sm" data-cancel-sv="${v.visit_id}">Cancel</button>
                </div>
              </form>` : `
              <div class="row" style="margin-top:6px;">
                <button type="button" class="btn-primary btn-sm" data-edit-sv="${v.visit_id}">Update Outcome</button>
              </div>`}
            </div>`;
          })
          .join("");

        schedBox.querySelectorAll("[data-edit-sv]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.selectedScheduledVisitId = Number(btn.dataset.editSv);
            renderRecentVisits();
          });
        });
        schedBox.querySelectorAll("[data-cancel-sv]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.selectedScheduledVisitId = null;
            renderRecentVisits();
          });
        });
        schedBox.querySelectorAll(".sched-update-form").forEach((form) => {
          form.addEventListener("submit", async (e) => {
            e.preventDefault();
            const vid = Number(form.dataset.visitId);
            const fd = new FormData(form);
            const st = String(fd.get("status") || "Completed");
            const out = String(fd.get("outcome") || "Order received");
            const val = Number(fd.get("order_value") || 0);
            const notes = String(fd.get("notes") || "").trim();
            await queueOperation("visit_update", {
              visit_id: vid,
              status: st,
              outcome: out,
              order_value: val,
              notes
            });
            if (st === "Completed" || st === "Cancelled") {
              state.pack.scheduled_visits = (state.pack.scheduled_visits || []).filter((x) => Number(x.visit_id) !== vid);
            } else {
              const target = (state.pack.scheduled_visits || []).find((x) => Number(x.visit_id) === vid);
              if (target) {
                target.status = st;
                target.outcome = out;
                target.order_value = val;
                target.notes = notes;
              }
            }
            state.selectedScheduledVisitId = null;
            await kvSet("pack", state.pack);
            renderRecentVisits();
            showBanner(`Visit #${vid} outcome (${out}) saved offline & queued to sync.`, "");
            if (navigator.onLine) await syncOutbox();
          });
        });
      }
    }

    const box = document.getElementById("recent-visits-list");
    if (!box) return;
    const vis = (state.pack && state.pack.recent_visits) || [];
    if (!vis.length) {
      box.innerHTML = `<div class="muted">No recent visits recorded yet.</div>`;
      return;
    }
    box.innerHTML = vis.slice(0, 15).map((v) => `
      <div style="padding:7px 0;border-bottom:1px solid var(--border);">
        <strong>${esc(v.customer_name)}</strong> &bull; <span class="badge">${esc(v.outcome)}</span><br/>
        <span class="muted">${esc(v.visit_date)} &bull; ${esc(v.status)} &bull; ${esc(v.purpose)} &bull; ${fmtInr(v.order_value)}</span>
      </div>
    `).join("");
  }

  function renderSyncAndScorecard() {
    const actBox = document.getElementById("my-activity-list");
    if (actBox) {
      const ords = (state.pack && state.pack.recent_orders) || [];
      const rcpts = (state.pack && state.pack.recent_receipts) || [];
      const clms = (state.pack && state.pack.recent_claims) || [];
      if (!ords.length && !rcpts.length && !clms.length) {
        actBox.innerHTML = `<div class="muted">No orders, payment receipts, or return claims submitted yet.</div>`;
      } else {
        const ordHtml = ords.slice(0, 8).map((o) => `
          <div style="padding:7px 0;border-bottom:1px solid var(--border);">
            <div class="between">
              <strong>Order #${esc(o.order_id)} &bull; ${esc(o.customer_name)}</strong>
              <span class="badge ${o.status === "Exported to Marg" ? "ok" : "warn"}">${esc(o.status)}</span>
            </div>
            <div class="muted">${esc(o.order_date)} &bull; Net ${fmtInr(o.estimated_net)}${Number(o.total_free_qty || 0) > 0 ? ` (+${o.total_free_qty} free)` : ""}</div>
          </div>`).join("");
        const rcHtml = rcpts.slice(0, 8).map((r) => `
          <div style="padding:7px 0;border-bottom:1px solid var(--border);">
            <div class="between">
              <strong>Receipt #${esc(r.receipt_id)} &bull; ${esc(r.customer_name)}</strong>
              <span class="badge ${r.verification_status === "Verified" ? "ok" : (r.verification_status === "Rejected" ? "bad" : "warn")}">${esc(r.verification_status)}</span>
            </div>
            <div class="muted">${esc(r.collected_date)} &bull; ${esc(r.payment_mode)} ${fmtInr(r.amount)} ${r.reference_no ? `(${esc(r.reference_no)})` : ""}</div>
          </div>`).join("");
        const clHtml = clms.slice(0, 6).map((c) => `
          <div style="padding:7px 0;border-bottom:1px solid var(--border);">
            <div class="between">
              <strong>Claim #${esc(c.claim_id)} &bull; ${esc(c.product_name)}</strong>
              <span class="badge ${c.status === "Approved" || c.status === "Settled" ? "ok" : "warn"}">${esc(c.status)}</span>
            </div>
            <div class="muted">${esc(c.customer_name)} &bull; Qty ${esc(c.qty)} (${esc(c.reason)})</div>
          </div>`).join("");
        actBox.innerHTML = ordHtml + rcHtml + clHtml;
      }
    }

    const outBox = document.getElementById("outbox-list");
    if (!state.outbox.length) {
      outBox.innerHTML = `<div class="muted">Outbox is clear — all actions synced.</div>`;
    } else {
      outBox.innerHTML = state.outbox
        .map(
          (item) => `
          <div style="padding:8px 0;border-bottom:1px solid var(--border);">
            <div class="between">
              <span><strong>${esc(item.entity_type)}</strong> &bull; <span class="badge ${item.last_error ? "bad" : "warn"}">${item.last_error ? "Rejected" : "Queued"}</span></span>
              <div class="row">
                <button type="button" class="btn-primary btn-sm" data-retry-outbox="${esc(item.client_uuid)}">Retry</button>
                <button type="button" class="btn-secondary btn-sm" data-discard-outbox="${esc(item.client_uuid)}">Discard</button>
              </div>
            </div>
            ${item.last_error ? `<div style="color:var(--bad);font-size:0.82rem;margin-top:4px;">${esc(item.last_error)}</div>` : ""}
            <div class="muted">${esc(JSON.stringify(item.payload).slice(0, 120))}</div>
          </div>`
        )
        .join("");

      outBox.querySelectorAll("[data-retry-outbox]").forEach((btn) => {
        btn.addEventListener("click", () => syncOutbox());
      });
      outBox.querySelectorAll("[data-discard-outbox]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await removeOutboxItem(btn.dataset.discardOutbox);
          state.outbox = await getOutbox();
          renderAll();
          showBanner("Discarded queued outbox item.", "");
        });
      });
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
            <div class="kpi"><div class="lbl">Target Assigned vs Achieved</div><div class="val" style="font-size:0.92rem;">${r.sales_target != null ? fmtInr(r.sales_target) : "Not Set"} / ${fmtInr(r.validated_sales ?? r.net_sales ?? 0)}</div></div>
            <div class="kpi"><div class="lbl">Target Achievement</div><div class="val">${esc(r.target_achievement_pct ?? "N/A")}%</div></div>
            <div class="kpi"><div class="lbl">Logged Visits</div><div class="val">${esc(r.total_visits ?? r.visits_logged ?? 0)}${r.visit_target != null ? ` / ${esc(r.visit_target)}` : ""}</div></div>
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
              <span class="badge ${b.expiry_bucket === "0-30 days" ? "bad" : "warn"}">${esc(b.expiry_bucket)} (${esc(b.days_to_expiry ?? "-")}d)${Number(b.recommended_discount_pct || 0) > 0 ? ` &bull; ${esc(b.recommended_discount_pct)}% OFF` : ""}</span>
            </div>
            ${b.clearance_rule ? `<div class="muted" style="font-size:0.78rem;margin-top:2px;">Policy: ${esc(b.clearance_rule)}</div>` : ""}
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
      closeAllSalesSubviews();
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
    const isAdminUser = state.user.role === "Administrator" || state.user.role === "Super Admin";
    const showImpCard = Boolean(impBy) || (isAdminUser && impList.length > 0);
    impCard.classList.toggle("hidden", !showImpCard);
    document.getElementById("btn-imp-stop-card").classList.toggle("hidden", !impBy);
    if (showImpCard) {
      document.getElementById("imp-user-select").innerHTML = impList
        .map((u) => `<option value="${esc(u.username)}">${esc(u.display_name)} (${esc(u.username)} · ${esc(u.role)})</option>`)
        .join("");
    }
    renderAdminForecast(isAdminUser);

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
    renderRecentVisits();
    renderBeatHub();
    renderFollowupsAndCommitments();
    renderSyncAndScorecard();
    renderDataIntelligence();
  }

  function renderDataIntelligence() {
    const kpiEl = document.getElementById("bi-kpi-grid");
    const boxEl = document.getElementById("bi-charts-container");
    const metaEl = document.getElementById("bi-offline-meta");
    const badgeEl = document.getElementById("bi-mode-badge");
    if (!kpiEl || !boxEl) return;

    const snap = state.pack && state.pack.snapshot;
    if (metaEl) {
      metaEl.textContent = snap
        ? `Cutoff ${snap.cutoff_date} • ${navigator.onLine ? "Online" : "Offline (Cached in Device)"}`
        : "Sync once to cache analytics offline";
    }
    if (badgeEl) {
      badgeEl.textContent = navigator.onLine ? "Live / Cached" : "Offline Ready";
      badgeEl.className = navigator.onLine ? "badge ok" : "badge warn";
    }

    const di = state.pack && state.pack.data_intelligence;
    if (!di) {
      kpiEl.innerHTML = "";
      boxEl.innerHTML = `<div class="card muted">Sync pack once while online to unlock offline Data Intelligence charts.</div>`;
      return;
    }

    const ks = di.kpi_summary || {};
    kpiEl.innerHTML = `
      <div class="kpi"><div class="lbl">Snapshot Sales</div><div class="val">${fmtInr(ks.total_sales || 0)}</div></div>
      <div class="kpi"><div class="lbl">Active Chemists</div><div class="val">${esc(ks.total_customers || 0)}</div></div>
      <div class="kpi"><div class="lbl">Near-Expiry (&le;90d)</div><div class="val" style="color:var(--warn);">${fmtInr(ks.near_expiry_value || 0)}</div></div>
      <div class="kpi"><div class="lbl">Next 6m Forecast</div><div class="val" style="color:var(--ok);">${fmtInr(ks.forecast_next_6m || 0)}</div></div>`;

    const buildAreaChartSvg = (series) => {
      if (!series || !series.length) return `<div class="muted">No monthly trend data.</div>`;
      const W = 320, H = 135, PL = 12, PR = 12, PT = 14, PB = 24;
      const vals = series.map((d) => Number(d.sales || 0));
      const maxV = Math.max(...vals, 1);
      const minV = Math.min(...vals, 0);
      const span = Math.max(maxV - minV, 1);
      const pts = series.map((d, i) => {
        const x = series.length === 1 ? W / 2 : PL + (i / (series.length - 1)) * (W - PL - PR);
        const y = PT + (1 - (Number(d.sales || 0) - minV) / span) * (H - PT - PB);
        return { x, y, lbl: String(d.month || "").slice(2), val: Number(d.sales || 0) };
      });
      const lineD = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
      const areaD = `${lineD} L${pts[pts.length - 1].x.toFixed(1)},${H - PB} L${pts[0].x.toFixed(1)},${H - PB} Z`;
      const xLabels = pts.filter((_, i) => i === 0 || i === pts.length - 1 || i === Math.floor(pts.length / 2))
        .map((p) => `<text x="${p.x.toFixed(1)}" y="${H - 6}" text-anchor="middle" font-size="9" fill="#64748b">${esc(p.lbl)}</text>`).join("");
      return `
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;">
          <defs>
            <linearGradient id="biRevGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#2563eb" stop-opacity="0.28"/>
              <stop offset="100%" stop-color="#2563eb" stop-opacity="0.02"/>
            </linearGradient>
          </defs>
          <path d="${areaD}" fill="url(#biRevGrad)"/>
          <path d="${lineD}" fill="none" stroke="#2563eb" stroke-width="2.4" stroke-linecap="round"/>
          ${pts.map((p) => `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3" fill="#fff" stroke="#2563eb" stroke-width="1.8"/>`).join("")}
          ${xLabels}
        </svg>
        <div class="between muted" style="font-size:0.74rem;margin-top:4px;">
          <span>Low: ${fmtInr(minV)}</span>
          <span>Peak: ${fmtInr(maxV)}</span>
        </div>`;
    };

    const buildBarChartSvg = (items, labelKey, valKey, colorHex) => {
      if (!items || !items.length) return `<div class="muted">No data available.</div>`;
      const slice = items.slice(-6);
      const W = 320, H = 135, PL = 10, PR = 10, PT = 16, PB = 26;
      const maxV = Math.max(...slice.map((d) => Number(d[valKey] || 0)), 1);
      const bw = (W - PL - PR) / slice.length;
      return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;">
        ${slice.map((d, i) => {
          const v = Number(d[valKey] || 0);
          const bh = Math.max(4, (v / maxV) * (H - PT - PB));
          const x = PL + i * bw + bw * 0.18;
          const w = bw * 0.64;
          const y = H - PB - bh;
          const lbl = String(d[labelKey] || "").replace(/^FY\d+-\d+\s*/, "");
          return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${w.toFixed(1)}" height="${bh.toFixed(1)}" rx="4" fill="${colorHex}"/>
                  <text x="${(x + w / 2).toFixed(1)}" y="${H - 7}" text-anchor="middle" font-size="9" fill="#64748b">${esc(lbl)}</text>`;
        }).join("")}
      </svg>`;
    };

    const buildDonutSvg = (segs) => {
      if (!segs || !segs.length) return `<div class="muted">No segment breakdown available.</div>`;
      const palette = ["#2563eb", "#7c3aed", "#16a34a", "#f59e0b", "#0ea5e9", "#64748b"];
      const top = segs.slice(0, 5);
      const tot = top.reduce((s, d) => s + Number(d.sales || 0), 0) || 1;
      const R = 36, C = 2 * Math.PI * R;
      let offset = 0;
      const circles = top.map((d, idx) => {
        const pct = Number(d.sales || 0) / tot;
        const dash = pct * C;
        const el = `<circle cx="50" cy="50" r="${R}" fill="none" stroke="${palette[idx % palette.length]}" stroke-width="14" stroke-dasharray="${dash.toFixed(2)} ${C.toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}"/>`;
        offset += dash;
        return el;
      }).join("");
      const legend = top.map((d, idx) => `
        <div class="between" style="font-size:0.78rem;padding:2px 0;">
          <span><span style="display:inline-block;width:9px;height:9px;border-radius:99px;background:${palette[idx % palette.length]};margin-right:6px;"></span>${esc(d.segment)} (${esc(d.count)})</span>
          <strong>${Math.round(Number(d.sales || 0) / tot * 100)}%</strong>
        </div>`).join("");
      return `<div class="row" style="gap:14px;align-items:center;">
        <svg viewBox="0 0 100 100" width="96" height="96" style="flex-shrink:0;transform:rotate(-90deg);">
          ${circles}
        </svg>
        <div style="flex:1;min-width:140px;">${legend}</div>
      </div>`;
    };

    const buildHBarList = (items, nameKey, valKey, subFn, colorHex) => {
      if (!items || !items.length) return `<div class="muted">No records available.</div>`;
      const maxV = Math.max(...items.map((d) => Number(d[valKey] || 0)), 1);
      return items.slice(0, 8).map((d) => {
        const v = Number(d[valKey] || 0);
        const w = Math.max(4, Math.round((v / maxV) * 100));
        return `<div style="margin-bottom:8px;">
          <div class="between" style="font-size:0.8rem;">
            <strong>${esc(d[nameKey])}</strong>
            <span>${fmtInr(v)}</span>
          </div>
          <div class="prog-track" style="height:6px;margin:3px 0;"><div class="prog-fill" style="width:${w}%;background:${colorHex};"></div></div>
          ${subFn ? `<div class="muted" style="font-size:0.72rem;">${subFn(d)}</div>` : ""}
        </div>`;
      }).join("");
    };

    const qTrend = di.quarterly_trend || [];
    const compList = di.company_sales || [];
    const prodList = di.top_products_demand || [];
    const expList = di.expiry_summary || [];

    boxEl.innerHTML = `
      <div class="card">
        <h3>Monthly Revenue Trend (Offline Cached)</h3>
        ${buildAreaChartSvg(di.monthly_trend || [])}
      </div>
      <div class="card">
        <h3>Quarterly Sales Progression</h3>
        ${buildBarChartSvg(qTrend, "fy_quarter", "sales", "#0f766e")}
        ${qTrend.length ? `<div class="row" style="margin-top:6px;">${qTrend.slice(-4).map((q) => `<span class="badge">${esc(q.fy_quarter)}: ${fmtInr(q.sales || 0)}${q.qoq_growth_pct ? ` (${Number(q.qoq_growth_pct) >= 0 ? "+" : ""}${Number(q.qoq_growth_pct).toFixed(1)}%)` : ""}</span>`).join("")}</div>` : ""}
      </div>
      <div class="card">
        <h3>Sales by Customer Segment</h3>
        ${buildDonutSvg(di.segment_breakdown || [])}
      </div>
      <div class="card">
        <h3>Company-Wise Sales &amp; 6m Forecast</h3>
        ${buildHBarList(compList, "company_name", "total_sales", (c) => `Next 6m Pred: ${fmtInr(c.predicted_next_sales || 0)}${c.yoy_run_rate_pct ? ` • YoY: ${Number(c.yoy_run_rate_pct).toFixed(1)}%` : ""}`, "#2563eb")}
      </div>
      <div class="card">
        <h3>Quarterly Product Demand (Top SKUs)</h3>
        ${buildHBarList(prodList, "product_name", "latest_q_sales", (p) => `${esc(p.company_name || "")} • Peak: ${esc(p.peak_quarter || "-")}`, "#7c3aed")}
      </div>
      <div class="card">
        <h3>Expiry Risk Breakdown (&le;90d)</h3>
        ${buildHBarList(expList, "bucket", "value", (b) => `${esc(b.batches)} batches at risk`, "#d97706")}
      </div>`;
  }

  function renderAdminForecast(isAdminUser) {
    const card = document.getElementById("admin-forecast-card");
    if (!card) return;
    const af = state.pack && state.pack.admin_forecast;
    if (!isAdminUser || !af) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    const mode = state.adminForecastTab || "company";
    const fyList = af.fy_summary || [];
    const fcList = af.company_forecast || [];
    const custList = af.top_customers || [];
    const prodList = af.top_products || [];

    let bodyHtml = "";
    if (mode === "company") {
      bodyHtml = `
        <div class="kpi-grid" style="margin:8px 0;">
          <div class="kpi"><div class="lbl">${esc(af.current_fy || "Current FY")} YTD</div><div class="val">${fmtInr(af.current_fy_ytd_sales || 0)}</div></div>
          <div class="kpi"><div class="lbl">Projected FY Total</div><div class="val" style="color:var(--ok);">${fmtInr(af.projected_current_fy_sales || 0)}</div></div>
        </div>
        ${fyList.length ? `<div class="table-wrap"><table class="data-table">
          <thead><tr><th>FY</th><th class="num">Months</th><th class="num">Sales</th><th class="num">YoY %</th></tr></thead>
          <tbody>${fyList.map((f) => `<tr><td><strong>${esc(f.financial_year)}</strong></td><td class="num">${esc(f.months_covered)}</td><td class="num">${fmtInr(f.total_sales || 0)}</td><td class="num">${f.yoy_growth_pct ? `${Number(f.yoy_growth_pct).toFixed(1)}%` : "-"}</td></tr>`).join("")}</tbody>
        </table></div>` : ""}
        ${fcList.length ? `<div style="font-weight:700;font-size:0.84rem;margin:8px 0 4px;">Next 6-Month Prediction</div>
        <div class="table-wrap"><table class="data-table">
          <thead><tr><th>Month</th><th class="num">Predicted</th><th class="num">80% Band</th></tr></thead>
          <tbody>${fcList.map((r) => `<tr><td>${esc(r.month)}</td><td class="num"><strong>${fmtInr(r.predicted_sales || 0)}</strong></td><td class="num muted">${fmtInr(r.lower_bound || 0)}–${fmtInr(r.upper_bound || 0)}</td></tr>`).join("")}</tbody>
        </table></div>` : ""}`;
    } else if (mode === "customers") {
      bodyHtml = custList.length ? `<div class="table-wrap" style="margin-top:8px;"><table class="data-table">
        <thead><tr><th>Customer</th><th class="num">YoY %</th><th class="num">6m Pred</th></tr></thead>
        <tbody>${custList.slice(0, 15).map((c) => `<tr><td><strong>${esc(c.customer_name || c.customer_code)}</strong><div class="muted" style="font-size:0.72rem;">${esc(c.customer_code)}</div></td><td class="num">${c.yoy_run_rate_pct ? `${Number(c.yoy_run_rate_pct).toFixed(1)}%` : "-"}</td><td class="num"><strong>${fmtInr(c.predicted_next_sales || 0)}</strong></td></tr>`).join("")}</tbody>
      </table></div>` : `<div class="muted" style="margin-top:8px;">No multi-FY customer prediction data.</div>`;
    } else {
      bodyHtml = prodList.length ? `<div class="table-wrap" style="margin-top:8px;"><table class="data-table">
        <thead><tr><th>Product</th><th class="num">YoY %</th><th class="num">6m Pred</th></tr></thead>
        <tbody>${prodList.slice(0, 15).map((p) => `<tr><td><strong>${esc(p.product_name || p.product_code)}</strong><div class="muted" style="font-size:0.72rem;">${esc(p.product_code)}</div></td><td class="num">${p.yoy_run_rate_pct ? `${Number(p.yoy_run_rate_pct).toFixed(1)}%` : "-"}</td><td class="num"><strong>${fmtInr(p.predicted_next_sales || 0)}</strong></td></tr>`).join("")}</tbody>
      </table></div>` : `<div class="muted" style="margin-top:8px;">No multi-FY product prediction data.</div>`;
    }

    card.innerHTML = `
      <div class="between">
        <div>
          <h3 style="margin:0;color:var(--primary);">Admin: Multi-FY Growth &amp; Forecast</h3>
          <div class="muted" style="font-size:0.76rem;">6-month seasonal revenue predictions</div>
        </div>
      </div>
      <div class="mode-pills" style="margin-top:8px;">
        <button type="button" class="mode-pill ${mode === "company" ? "active" : ""}" data-af-tab="company">Company</button>
        <button type="button" class="mode-pill ${mode === "customers" ? "active" : ""}" data-af-tab="customers">Customers</button>
        <button type="button" class="mode-pill ${mode === "products" ? "active" : ""}" data-af-tab="products">Products</button>
      </div>
      ${bodyHtml}`;

    card.querySelectorAll("[data-af-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.adminForecastTab = btn.dataset.afTab;
        renderAdminForecast(isAdminUser);
      });
    });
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

  async function refreshBootstrap(force = false) {
    if (!state.token || !navigator.onLine) return;
    const hdrs = { Authorization: `Bearer ${state.token}` };
    if (!force && state.etag && state.pack) {
      hdrs["If-None-Match"] = state.etag;
    }
    const resp = await fetch("/api/mobile/bootstrap", { headers: hdrs });
    if (resp.status === 304) {
      const et = resp.headers.get("ETag");
      if (et) {
        state.etag = et;
        await kvSet("etag", et);
      }
      return "unchanged";
    }
    if (resp.status === 401) {
      showBanner("Session expired or revoked. Please sign in again.", "err");
      await doLogout(false);
      return "unauthorized";
    }
    const data = await resp.json();
    if (!resp.ok) {
      showBanner(data.error || "Failed to refresh Field Pack", "err");
      return "error";
    }
    const et = resp.headers.get("ETag");
    state.etag = et || null;
    if (et) await kvSet("etag", et);
    state.pack = data;
    await kvSet("pack", data);
    renderAll();
    return "updated";
  }

  async function syncOutbox() {
    state.outbox = await getOutbox();
    if (!state.token || !navigator.onLine) {
      updateNetworkUi();
      return;
    }
    if (!state.outbox.length) {
      const rState = await refreshBootstrap();
      if (rState === "unchanged") {
        showBanner("Field Pack is already up to date.", "");
      } else if (rState === "updated") {
        showBanner("Field Pack refreshed from server.", "");
      }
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
      } else if (r.status === "rejected" && r.client_uuid) {
        const failed = state.outbox.find((x) => x.client_uuid === r.client_uuid);
        if (failed) {
          failed.last_error = r.error || "Rejected by server";
          await addOutboxItem(failed);
        }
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
    if (callServer && state.token) {
      if (navigator.onLine) {
        try {
          const r = await fetch("/api/mobile/logout", {
            method: "POST",
            headers: { Authorization: `Bearer ${state.token}` }
          });
          if (!r.ok && r.status >= 500) await queuePendingRevocation(state.token);
        } catch (_e) {
          await queuePendingRevocation(state.token);
        }
      } else {
        await queuePendingRevocation(state.token);
      }
    }
    state.token = null;
    state.user = null;
    state.pack = null;
    state.etag = null;
    state.outbox = [];
    await kvDelete("auth");
    await kvDelete("pack");
    await kvDelete("etag");
    await clearOutboxStore();
    renderAll();
  }

  async function init() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/mobile/sw.js").catch(() => { });
    }
    document.getElementById("v-date").value = todayIso();
    document.getElementById("c-date").value = todayIso();

    const auth = await kvGet("auth");
    if (auth && auth.token) {
      state.token = auth.token;
      state.user = auth.user;
    }
    state.pack = await kvGet("pack");
    state.etag = await kvGet("etag");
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
    document.getElementById("chemist-sort").addEventListener("change", (e) => {
      state.chemistSortMode = e.target.value || "priority";
      renderChemists();
    });
    document.getElementById("v-customer").addEventListener("change", () => renderVisitContext());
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

    const beatSearchEl = document.getElementById("beat-search");
    if (beatSearchEl) {
      beatSearchEl.addEventListener("input", () => renderBeatHub());
    }
    document.querySelectorAll("#beat-chips button").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.beatFilterMode = btn.dataset.bfilter || "all";
        document.querySelectorAll("#beat-chips button").forEach((b) => {
          b.className = (b === btn ? "btn-primary btn-sm" : "btn-secondary btn-sm");
        });
        renderBeatHub();
      });
    });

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
      const exitBtn = document.getElementById("btn-imp-exit");
      const stopCardBtn = document.getElementById("btn-imp-stop-card");
      if (exitBtn) exitBtn.disabled = true;
      if (stopCardBtn) stopCardBtn.disabled = true;
      try {
        const resp = await fetch("/api/mobile/stop_impersonate", {
          method: "POST",
          headers: { Authorization: `Bearer ${state.token}` }
        });
        const data = await resp.json();
        if (!resp.ok) {
          if (resp.status === 400 && state.user && state.user.impersonated_by_username) {
            await refreshBootstrap();
            showBanner("Session already returned to Administrator.", "");
            return;
          }
          showBanner(data.error || "Could not exit impersonation", "err");
          return;
        }
        state.token = data.token;
        state.user = data.user;
        await kvSet("auth", { token: data.token, user: data.user });
        renderAll();
        await refreshBootstrap();
        showBanner("Restored Administrator session.", "");
      } finally {
        if (exitBtn) exitBtn.disabled = false;
        if (stopCardBtn) stopCardBtn.disabled = false;
      }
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
        const prevUsername = state.user ? state.user.username : null;
        if (prevUsername && data.user && prevUsername !== data.user.username) {
          state.pack = null;
          state.etag = null;
          state.outbox = [];
          await kvDelete("pack");
          await kvDelete("etag");
          await clearOutboxStore();
        }
        state.token = data.token;
        state.user = data.user;
        await kvSet("auth", { token: data.token, user: data.user });
        await flushPendingRevocations();
        await refreshBootstrap(true);
        showBanner("Signed in and Field Pack downloaded for offline use.", "");
      } catch (err) {
        showBanner("Network unreachable. Connect to LAN / Tailscale to sign in.", "err");
      }
    });

    document.getElementById("visit-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const ccode = document.getElementById("v-customer").value;
      const cust = ((state.pack && state.pack.customers) || []).find((c) => c.code === ccode);
      const gps = await getOptionalGps();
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
        territory: cust ? cust.territory : "",
        ...gps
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

    const fgToggle = document.getElementById("btn-forgot-toggle");
    const fgBox = document.getElementById("forgot-pw-box");
    if (fgToggle && fgBox) {
      fgToggle.addEventListener("click", () => fgBox.classList.toggle("hidden"));
    }
    const fpReq = document.getElementById("fp-req-form");
    if (fpReq) {
      fpReq.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const resp = await fetch("/api/mobile/forgot_password/request", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              username: document.getElementById("fp-req-user").value.trim(),
              note: document.getElementById("fp-req-note").value.trim()
            })
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || "Request failed");
          showBanner(data.message || "Reset request submitted.", "");
          fpReq.reset();
        } catch (err) {
          showBanner(err.message || "Failed to submit reset request.", "err");
        }
      });
    }
    const fpRed = document.getElementById("fp-redeem-form");
    if (fpRed) {
      fpRed.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const resp = await fetch("/api/mobile/forgot_password/redeem", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              username: document.getElementById("fp-red-user").value.trim(),
              reset_code: document.getElementById("fp-red-code").value.trim(),
              new_password: document.getElementById("fp-red-pw").value,
              password_confirmation: document.getElementById("fp-red-pw2").value
            })
          });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || "Reset failed");
          showBanner(data.message || "Password updated! Sign in above.", "");
          fpRed.reset();
          if (fgBox) fgBox.classList.add("hidden");
        } catch (err) {
          showBanner(err.message || "Failed to reset password.", "err");
        }
      });
    }
  }

  function closeAllSalesSubviews() {
    ["store-360-view", "rapid-order-view", "payment-collect-view", "order-review-view"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.classList.add("hidden");
    });
  }

  function findCustomerByCode(code) {
    return ((state.pack && state.pack.customers) || []).find((c) => c.code === code) || null;
  }

  function findLedgerByCode(code) {
    return ((state.pack && state.pack.party_ledgers) || []).find((l) => l.account_code === code) || null;
  }

  function renderBeatHub() {
    const listEl = document.getElementById("beat-store-list");
    const countEl = document.getElementById("beat-hub-count");
    if (!listEl) return;
    const customers = (state.pack && state.pack.customers) || [];
    const q = (document.getElementById("beat-search")?.value || "").trim().toLowerCase();
    const filtered = customers.filter((c) => {
      const hay = `${c.customer_name || ""} ${c.code || ""} ${c.city || ""} ${c.area_beat || ""}`.toLowerCase();
      if (q && !hay.includes(q)) return false;
      const overdue = Number(c.reconciled_overdue_balance ?? c.overdue_balance ?? 0);
      if (state.beatFilterMode === "overdue") return overdue > 0;
      if (state.beatFilterMode === "pending") {
        return !c.today_visit_done && (Number(c.days_since_last_visit ?? 99) > 0);
      }
      return true;
    });
    if (countEl) countEl.textContent = `${filtered.length} stores`;
    if (!filtered.length) {
      listEl.innerHTML = `<div class="muted">No stores match your filter.</div>`;
      return;
    }
    const recentOrds = (state.pack && state.pack.recent_orders) || [];
    listEl.innerHTML = filtered.slice(0, 30).map((c) => {
      const overdue = Number(c.reconciled_overdue_balance ?? c.overdue_balance ?? 0);
      const cg = c.credit_guard || {};
      const avail = cg.credit_available != null ? fmtInr(cg.credit_available) : (c.credit_limit ? fmtInr(Math.max(0, Number(c.credit_limit) - Number(c.outstanding_balance || 0))) : "N/A");
      const todayOrd = recentOrds.find((o) => o.customer_code === c.code && o.order_date === todayIso());
      let statusBadge = `<span class="badge warn">Pending Visit</span>`;
      if (overdue > 0) statusBadge = `<span class="badge bad">${fmtInr(overdue)} Overdue</span>`;
      else if (todayOrd) statusBadge = `<span class="badge ok">Order Booked: ${fmtInr(todayOrd.estimated_net || 0)}</span>`;
      return `
        <div class="tile" style="margin-bottom:8px;padding:10px 12px;">
          <div class="between">
            <div>
              <strong style="font-size:0.95rem;">${esc(c.customer_name)}</strong>
              <div class="muted" style="font-size:0.76rem;">${esc(c.area_beat || c.city || c.code)} &bull; Credit Avail: ${esc(avail)}</div>
            </div>
            <button type="button" class="btn-primary btn-sm" data-checkin-code="${esc(c.code)}">Check-In</button>
          </div>
          <div class="row" style="margin-top:6px;">
            ${statusBadge}
            <span class="muted" style="font-size:0.75rem;">Last Visit: ${c.days_since_last_visit != null ? `${esc(c.days_since_last_visit)}d ago` : "N/A"}</span>
          </div>
        </div>`;
    }).join("");
    listEl.querySelectorAll("[data-checkin-code]").forEach((btn) => {
      btn.addEventListener("click", () => openStore360(btn.dataset.checkinCode));
    });
  }

  async function openStore360(code) {
    const c = findCustomerByCode(code);
    if (!c) return;
    state.activeCheckinCode = code;
    state.activeCheckinAt = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    state.activeCheckinGps = await getOptionalGps();

    const el = document.getElementById("store-360-view");
    if (!el) return;
    closeAllSalesSubviews();
    el.classList.remove("hidden");

    const cg = c.credit_guard || {};
    const limit = Number(cg.credit_limit ?? c.credit_limit ?? 0);
    const used = Number(cg.current_outstanding ?? c.reconciled_outstanding ?? c.outstanding_balance ?? 0);
    const avail = Math.max(0, Number(cg.credit_available ?? (limit > 0 ? limit - used : 0)));
    const overdue = Number(c.reconciled_overdue_balance ?? c.overdue_balance ?? 0);
    const usedPct = limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;

    const lastOrd = ((state.pack && state.pack.recent_orders) || []).find((o) => o.customer_code === code);
    const fastSkus = ((state.pack && state.pack.fast_moving_skus) || []).slice(0, 3);
    const fallbackSkus = fastSkus.length ? fastSkus : (((state.pack && state.pack.catalog) || []).slice(0, 3));

    el.innerHTML = `
      <div class="subview-hdr">
        <button type="button" class="btn-secondary btn-sm" id="s360-back">&larr; Back</button>
        <h2>${esc(c.customer_name)}</h2>
        <span class="badge ok">Active</span>
      </div>
      <div class="container">
        <div class="muted" style="font-size:0.78rem;margin-bottom:8px;">
          Code: ${esc(c.code)} &bull; ${esc(c.area_beat || c.city || "")}${c.gstin ? ` &bull; GSTIN: ${esc(c.gstin)}` : ""}
        </div>
        <div class="card">
          <div class="between">
            <span class="lbl">CREDIT LIMIT: ${limit > 0 ? fmtInr(limit) : "Not Set"}</span>
            <span class="muted" style="font-size:0.78rem;">${usedPct}% Used</span>
          </div>
          <div style="font-size:0.9rem;font-weight:700;margin-top:4px;">
            ${fmtInr(used)} Used / <span style="color:var(--ok);">${limit > 0 ? fmtInr(avail) : "Open"} Available</span>
          </div>
          <div class="prog-track"><div class="prog-fill" style="width:${usedPct}%;background:${usedPct > 85 ? "var(--bad)" : "var(--primary)"};"></div></div>
          ${overdue > 0 ? `<div style="color:var(--bad);font-size:0.82rem;font-weight:700;margin-top:4px;">&#9888; ${fmtInr(overdue)} Overdue</div>` : ""}
        </div>

        <div class="action-grid-2x2">
          <button type="button" class="action-tile" id="s360-new-order">
            <span class="ico">+</span>
            <span class="ttl">New Order</span>
            <span class="sub">Book fresh items</span>
          </button>
          <button type="button" class="action-tile" id="s360-collect">
            <span class="ico">&#8377;</span>
            <span class="ttl">Collect Dues</span>
            <span class="sub">Invoices &amp; UPI QR</span>
          </button>
          <button type="button" class="action-tile" id="s360-repeat">
            <span class="ico">&#8635;</span>
            <span class="ttl">Repeat Last</span>
            <span class="sub">${lastOrd ? `${fmtInr(lastOrd.estimated_net || 0)} (${esc(lastOrd.order_date)})` : "Use top SKUs"}</span>
          </button>
          <button type="button" class="action-tile" id="s360-returns">
            <span class="ico">&#8617;</span>
            <span class="ttl">Log Returns</span>
            <span class="sub">Expiry / Damaged</span>
          </button>
        </div>

        <div class="card">
          <h3>Smart Pitch (Zero-Billed / Top SKUs)</h3>
          ${fallbackSkus.length ? fallbackSkus.map((s) => `
            <div class="between" style="padding:7px 0;border-bottom:1px solid var(--border);">
              <div>
                <strong style="font-size:0.88rem;">${esc(s.product_name)}</strong>
                <div class="muted" style="font-size:0.75rem;">PTR: ${fmtInr(s.ptr ?? s.sale_rate ?? 0)} &bull; Stock: ${esc(s.stock_qty ?? s.available_qty ?? "-")}</div>
              </div>
              <button type="button" class="btn-secondary btn-sm" data-pitch-sku="${esc(s.product_code)}">+ Pitch</button>
            </div>`).join("") : `<div class="muted">Sync catalog to view smart pitch SKUs.</div>`}
        </div>

        <div class="muted" style="text-align:center;font-size:0.78rem;margin-top:8px;">
          Check-In Time: ${esc(state.activeCheckinAt)} &bull; Active${state.activeCheckinGps && state.activeCheckinGps.checkin_lat ? ` (${state.activeCheckinGps.checkin_lat}, ${state.activeCheckinGps.checkin_lng})` : ""}
        </div>
      </div>`;

    document.getElementById("s360-back").addEventListener("click", () => closeAllSalesSubviews());
    document.getElementById("s360-new-order").addEventListener("click", () => openRapidOrderPad(code, {}));
    document.getElementById("s360-collect").addEventListener("click", () => openPaymentCollection(code));
    document.getElementById("s360-repeat").addEventListener("click", () => {
      const prefill = {};
      if (lastOrd && Array.isArray(lastOrd.lines)) {
        lastOrd.lines.forEach((ln) => {
          if (ln.product_code && Number(ln.qty || 0) > 0) prefill[ln.product_code] = Number(ln.qty);
        });
      } else if (fallbackSkus[0]) {
        prefill[fallbackSkus[0].product_code] = 10;
      }
      openRapidOrderPad(code, prefill);
    });
    document.getElementById("s360-returns").addEventListener("click", () => {
      closeAllSalesSubviews();
      state.selectedReceiptPartyCode = code;
      switchTab("tab-chemists");
      renderChemists();
    });
    el.querySelectorAll("[data-pitch-sku]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const scode = btn.dataset.pitchSku;
        openRapidOrderPad(code, { [scode]: 10 });
      });
    });
  }

  function openRapidOrderPad(code, prefillQtyMap) {
    const c = findCustomerByCode(code);
    if (!c) return;
    if (prefillQtyMap) {
      state.rapidCart = { ...prefillQtyMap };
    }
    state.rapidFilterMode = "all";
    state.rapidSearch = "";
    renderRapidOrderPad(code);
  }

  function renderRapidOrderPad(code) {
    const c = findCustomerByCode(code);
    const el = document.getElementById("rapid-order-view");
    if (!c || !el) return;
    closeAllSalesSubviews();
    el.classList.remove("hidden");

    const catalog = (state.pack && state.pack.catalog) || [];
    const q = (state.rapidSearch || "").trim().toLowerCase();
    const filtered = catalog.filter((s) => {
      const hay = `${s.product_name || ""} ${s.product_code || ""} ${s.company || ""} ${s.salt || ""}`.toLowerCase();
      if (q && !hay.includes(q)) return false;
      if (state.rapidFilterMode === "schemes") return Number(s.scheme_deal_qty || 0) > 0 && Number(s.scheme_free_qty || 0) > 0;
      if (state.rapidFilterMode === "clearance") return Boolean(s.near_expiry_flag) || Number(s.recommended_discount_pct || 0) > 0;
      if (state.rapidFilterMode === "top") return Number(s.velocity_rank || 999) <= 25 || Boolean(s.fast_moving);
      return true;
    }).slice(0, 40);

    let totalItems = 0;
    let totalUnits = 0;
    let netTotal = 0;
    Object.entries(state.rapidCart).forEach(([pcode, qty]) => {
      const qn = Number(qty || 0);
      if (qn <= 0) return;
      const sku = catalog.find((s) => s.product_code === pcode);
      if (!sku) return;
      const free = calcSchemeFreeQty(qn, sku.scheme_deal_qty, sku.scheme_free_qty, sku.scheme_half_allowed);
      const ptr = Number(sku.ptr ?? sku.sale_rate ?? 0);
      totalItems += 1;
      totalUnits += qn + free;
      netTotal += qn * ptr;
    });

    el.innerHTML = `
      <div class="subview-hdr">
        <button type="button" class="btn-secondary btn-sm" id="ro-back">&larr; Back</button>
        <h2>${esc(c.customer_name)}</h2>
      </div>
      <div class="container">
        <input id="ro-search" value="${esc(state.rapidSearch)}" placeholder="Search Brand, Salt, Molecule..." />
        <div class="row" id="ro-chips" style="margin:8px 0 12px;">
          <button type="button" class="${state.rapidFilterMode === "all" ? "btn-primary" : "btn-secondary"} btn-sm" data-rfilter="all">All</button>
          <button type="button" class="${state.rapidFilterMode === "schemes" ? "btn-primary" : "btn-secondary"} btn-sm" data-rfilter="schemes">&#9733; Schemes</button>
          <button type="button" class="${state.rapidFilterMode === "clearance" ? "btn-primary" : "btn-secondary"} btn-sm" data-rfilter="clearance">&#10052; Clearance</button>
          <button type="button" class="${state.rapidFilterMode === "top" ? "btn-primary" : "btn-secondary"} btn-sm" data-rfilter="top">Top Moving</button>
        </div>
        <div id="ro-list">
          ${filtered.length ? filtered.map((s) => {
            const qty = Number(state.rapidCart[s.product_code] || 0);
            const ptr = Number(s.ptr ?? s.sale_rate ?? 0);
            const mrp = Number(s.mrp ?? ptr * 1.25);
            const free = calcSchemeFreeQty(qty, s.scheme_deal_qty, s.scheme_free_qty, s.scheme_half_allowed);
            const hasScheme = Number(s.scheme_deal_qty || 0) > 0 && Number(s.scheme_free_qty || 0) > 0;
            return `
              <div class="card" style="padding:12px;margin-bottom:8px;">
                <div class="between" style="align-items:flex-start;">
                  <div style="flex:1;padding-right:8px;">
                    <strong style="font-size:0.93rem;">${esc(s.product_name)}</strong>
                    <div class="muted" style="font-size:0.76rem;margin-top:2px;">
                      PTR: ${fmtInr(ptr)} &bull; MRP: ${fmtInr(mrp)}${s.expiry_date ? ` &bull; Exp: ${esc(s.expiry_date)}` : ""}
                    </div>
                    <div class="muted" style="font-size:0.75rem;">Stock: ${esc(s.stock_qty ?? s.available_qty ?? "-")} ${esc(s.unit || "Units")}</div>
                    ${hasScheme ? `<span class="badge warn" style="margin-top:4px;">Scheme: ${esc(s.scheme_deal_qty)} + ${esc(s.scheme_free_qty)} Free</span>` : ""}
                  </div>
                  <div style="text-align:right;">
                    ${qty > 0
                      ? `<div class="stepper">
                           <button type="button" data-ro-dec="${esc(s.product_code)}">-</button>
                           <span>${qty}</span>
                           <button type="button" data-ro-inc="${esc(s.product_code)}">+</button>
                         </div>
                         ${free > 0 ? `<div style="font-size:0.72rem;color:var(--ok);font-weight:700;margin-top:3px;">+${free} Free = ${qty + free}</div>` : ""}`
                      : `<button type="button" class="btn-secondary btn-sm" data-ro-add="${esc(s.product_code)}">+ ADD</button>`}
                  </div>
                </div>
              </div>`;
          }).join("") : `<div class="card muted">No matching catalog items found.</div>`}
        </div>
      </div>
      <div class="sticky-checkout">
        <div>
          <div style="font-size:0.86rem;font-weight:700;">${totalItems} Items (${totalUnits} Units)</div>
          <div style="font-size:0.78rem;opacity:0.9;">Net: ${fmtInr(netTotal)}</div>
        </div>
        <button type="button" class="btn-ok btn-sm" id="ro-review" ${totalItems === 0 ? "disabled" : ""}>Review Order &gt;</button>
      </div>`;

    document.getElementById("ro-back").addEventListener("click", () => openStore360(code));
    document.getElementById("ro-search").addEventListener("input", (e) => {
      state.rapidSearch = e.target.value;
      renderRapidOrderPad(code);
      const inp = document.getElementById("ro-search");
      if (inp) { inp.focus(); inp.setSelectionRange(inp.value.length, inp.value.length); }
    });
    el.querySelectorAll("#ro-chips button").forEach((b) => {
      b.addEventListener("click", () => {
        state.rapidFilterMode = b.dataset.rfilter || "all";
        renderRapidOrderPad(code);
      });
    });
    el.querySelectorAll("[data-ro-add]").forEach((b) => {
      b.addEventListener("click", () => {
        state.rapidCart[b.dataset.roAdd] = 10;
        renderRapidOrderPad(code);
      });
    });
    el.querySelectorAll("[data-ro-inc]").forEach((b) => {
      b.addEventListener("click", () => {
        const k = b.dataset.roInc;
        state.rapidCart[k] = Number(state.rapidCart[k] || 0) + 1;
        renderRapidOrderPad(code);
      });
    });
    el.querySelectorAll("[data-ro-dec]").forEach((b) => {
      b.addEventListener("click", () => {
        const k = b.dataset.roDec;
        const next = Number(state.rapidCart[k] || 0) - 1;
        if (next <= 0) delete state.rapidCart[k];
        else state.rapidCart[k] = next;
        renderRapidOrderPad(code);
      });
    });
    document.getElementById("ro-review").addEventListener("click", () => openOrderReview(code));
  }

  function openOrderReview(code) {
    const c = findCustomerByCode(code);
    const el = document.getElementById("order-review-view");
    if (!c || !el) return;
    closeAllSalesSubviews();
    el.classList.remove("hidden");

    const catalog = (state.pack && state.pack.catalog) || [];
    const lines = [];
    let subTotal = 0;
    let mrpTotal = 0;

    Object.entries(state.rapidCart).forEach(([pcode, qty]) => {
      const qn = Number(qty || 0);
      if (qn <= 0) return;
      const sku = catalog.find((s) => s.product_code === pcode);
      if (!sku) return;
      const free = calcSchemeFreeQty(qn, sku.scheme_deal_qty, sku.scheme_free_qty, sku.scheme_half_allowed);
      const ptr = Number(sku.ptr ?? sku.sale_rate ?? 0);
      const mrp = Number(sku.mrp ?? ptr * 1.25);
      const lineNet = qn * ptr;
      const lineMrp = (qn + free) * mrp;
      subTotal += lineNet;
      mrpTotal += lineMrp;
      lines.push({
        product_code: pcode,
        product_name: sku.product_name,
        qty: qn,
        free_qty: free,
        rate: ptr,
        line_net: lineNet
      });
    });

    const gstEst = Math.round(subTotal * 0.12 * 100) / 100;
    const netPayable = Math.round((subTotal + gstEst) * 100) / 100;
    const retailerProfit = Math.max(0, Math.round((mrpTotal - netPayable) * 100) / 100);
    const marginPct = mrpTotal > 0 ? ((retailerProfit / mrpTotal) * 100).toFixed(1) : "0.0";

    el.innerHTML = `
      <div class="subview-hdr">
        <button type="button" class="btn-secondary btn-sm" id="rev-back">&larr; Back</button>
        <h2>Review Order &bull; ${esc(c.customer_name)}</h2>
      </div>
      <div class="container">
        <div class="card">
          ${lines.map((ln) => `
            <div class="between" style="padding:6px 0;border-bottom:1px solid var(--border);font-size:0.88rem;">
              <span>${esc(ln.product_name)} (${ln.qty}${ln.free_qty > 0 ? `+${ln.free_qty} Free` : ""})</span>
              <strong>${fmtInr(ln.line_net)}</strong>
            </div>`).join("")}
          <div class="between" style="padding:8px 0 4px;font-size:0.86rem;">
            <span class="muted">GST &amp; Taxes (Est. 12%)</span>
            <span>${fmtInr(gstEst)}</span>
          </div>
          <div class="between" style="padding-top:6px;border-top:2px solid var(--border);font-size:1rem;">
            <strong>Net Payable</strong>
            <strong style="color:var(--primary);">${fmtInr(netPayable)}</strong>
          </div>
        </div>

        <div class="margin-card">
          <div style="font-size:0.98rem;font-weight:800;">&#9733; Retailer Margin: ${marginPct}% (${fmtInr(retailerProfit)} Profit)</div>
          <div class="muted" style="font-size:0.78rem;margin-top:4px;">Includes PTR-to-MRP spread &amp; scheme free-qty value</div>
        </div>

        <div class="card">
          <label for="rev-slot">Delivery Slot</label>
          <select id="rev-slot">
            <option ${state.reviewSlot === "Tomorrow Morning (10:00 AM)" ? "selected" : ""}>Tomorrow Morning (10:00 AM)</option>
            <option ${state.reviewSlot === "Today Evening (5:00 PM)" ? "selected" : ""}>Today Evening (5:00 PM)</option>
            <option ${state.reviewSlot === "Next Beat Day" ? "selected" : ""}>Next Beat Day</option>
          </select>
          <label for="rev-notes">Notes</label>
          <textarea id="rev-notes" placeholder="Deliver cold-chain items in ice box...">${esc(state.reviewNotes)}</textarea>
          <button type="button" class="btn-primary btn-block" id="rev-submit">Submit Order &amp; Share PDF</button>
        </div>
      </div>`;

    document.getElementById("rev-back").addEventListener("click", () => {
      closeAllSalesSubviews();
      const rv = document.getElementById("rapid-order-view");
      if (rv) rv.classList.remove("hidden");
      renderRapidOrderPad(code);
    });
    document.getElementById("rev-submit").addEventListener("click", async () => {
      state.reviewSlot = document.getElementById("rev-slot").value;
      state.reviewNotes = document.getElementById("rev-notes").value.trim();
      await queueOperation("order_create", {
        order_date: todayIso(),
        customer_code: c.code,
        customer_name: c.customer_name,
        lines: lines.map((l) => ({ product_code: l.product_code, product_name: l.product_name, qty: l.qty })),
        notes: `[Slot: ${state.reviewSlot}] ${state.reviewNotes}`.trim()
      });
      state.rapidCart = {};
      closeAllSalesSubviews();
      if (navigator.onLine) await syncOutbox();
      showBanner(`Order for ${c.customer_name} (${fmtInr(netPayable)}) queued & ready!`, "");
      if (typeof window.print === "function") {
        setTimeout(() => { try { window.print(); } catch (_e) {} }, 250);
      }
    });
  }

  function openPaymentCollection(code) {
    const c = findCustomerByCode(code);
    const l = findLedgerByCode(code);
    const el = document.getElementById("payment-collect-view");
    if (!c || !el) return;
    closeAllSalesSubviews();
    el.classList.remove("hidden");

    const openBills = (l && Array.isArray(l.open_bills) ? l.open_bills : []);
    const totalOut = Number(c.reconciled_outstanding ?? c.outstanding_balance ?? 0);
    const overdue = Number(c.reconciled_overdue_balance ?? c.overdue_balance ?? 0);
    state.paySelectedBills = {};
    let defaultAmt = 0;
    openBills.forEach((b, idx) => {
      if (idx === 0 || Number(b.days_overdue || 0) > 0) {
        state.paySelectedBills[b.bill_no || String(idx)] = Number(b.balance || b.amount || 0);
        defaultAmt += Number(b.balance || b.amount || 0);
      }
    });
    if (defaultAmt === 0 && overdue > 0) defaultAmt = overdue;

    const renderPay = (amtVal) => {
      const upiBlock = state.payMode === "UPI QR"
        ? `<div style="text-align:center;padding:12px;background:var(--tile);border-radius:10px;margin-top:8px;">
             <svg width="112" height="112" viewBox="0 0 28 28" style="background:#fff;padding:6px;border:1px solid var(--border);border-radius:8px;">
               <rect x="2" y="2" width="7" height="7" fill="#0f172a"/><rect x="3" y="3" width="5" height="5" fill="#fff"/><rect x="4" y="4" width="3" height="3" fill="#0f172a"/>
               <rect x="19" y="2" width="7" height="7" fill="#0f172a"/><rect x="20" y="3" width="5" height="5" fill="#fff"/><rect x="21" y="4" width="3" height="3" fill="#0f172a"/>
               <rect x="2" y="19" width="7" height="7" fill="#0f172a"/><rect x="3" y="20" width="5" height="5" fill="#fff"/><rect x="4" y="21" width="3" height="3" fill="#0f172a"/>
               <rect x="12" y="11" width="4" height="4" fill="#0f766e"/><rect x="17" y="15" width="3" height="3" fill="#0f172a"/><rect x="11" y="18" width="5" height="3" fill="#0f172a"/>
             </svg>
             <div class="muted" style="font-size:0.78rem;margin-top:4px;">Scan to Pay ${fmtInr(amtVal)}</div>
           </div>` : "";

      el.innerHTML = `
        <div class="subview-hdr">
          <button type="button" class="btn-secondary btn-sm" id="pay-back">&larr; Back</button>
          <h2>Collect Payment: ${esc(c.customer_name)}</h2>
        </div>
        <div class="container">
          <div class="card">
            <div class="lbl">Total Outstanding</div>
            <div class="val" style="font-size:1.2rem;">${fmtInr(totalOut)}</div>
            ${overdue > 0 ? `<div style="color:var(--bad);font-size:0.84rem;font-weight:700;">Overdue: ${fmtInr(overdue)}</div>` : ""}
          </div>
          ${openBills.length ? `<div class="card">
            <h3 style="margin-bottom:6px;">Open Invoices</h3>
            ${openBills.slice(0, 8).map((b, idx) => {
              const key = b.bill_no || String(idx);
              const bal = Number(b.balance || b.amount || 0);
              const checked = state.paySelectedBills[key] != null;
              return `<label class="between" style="padding:7px 0;border-bottom:1px solid var(--border);margin:0;cursor:pointer;">
                <span class="row" style="gap:8px;">
                  <input type="checkbox" style="width:auto;" data-bill-chk="${esc(key)}" data-bill-amt="${bal}" ${checked ? "checked" : ""} />
                  <span><strong>${esc(b.bill_no || "INV")}</strong> (${esc(b.bill_date || "-")})</span>
                </span>
                <span><strong>${fmtInr(bal)}</strong> ${Number(b.days_overdue || 0) > 0 ? `<span class="badge bad">OVERDUE</span>` : ""}</span>
              </label>`;
            }).join("")}
          </div>` : ""}
          <div class="card">
            <label for="pay-amt">Amount Collected (INR)</label>
            <input id="pay-amt" type="number" min="1" step="100" value="${Math.round(amtVal || 0)}" />
            <label>Payment Mode</label>
            <div class="mode-pills">
              ${["UPI QR", "Cheque", "Cash"].map((m) => `<button type="button" class="mode-pill ${state.payMode === m ? "active" : ""}" data-pmode="${m}">${m}</button>`).join("")}
            </div>
            ${upiBlock}
            <label for="pay-ref">UTR / Cheque / Reference No.</label>
            <input id="pay-ref" placeholder="Optional reference number..." />
            <button type="button" class="btn-primary btn-block" id="pay-submit">Generate &amp; WhatsApp Receipt</button>
          </div>
        </div>`;

      document.getElementById("pay-back").addEventListener("click", () => openStore360(code));
      el.querySelectorAll("[data-bill-chk]").forEach((chk) => {
        chk.addEventListener("change", () => {
          const k = chk.dataset.billChk;
          const a = Number(chk.dataset.billAmt || 0);
          if (chk.checked) state.paySelectedBills[k] = a;
          else delete state.paySelectedBills[k];
          const sum = Object.values(state.paySelectedBills).reduce((s, v) => s + Number(v || 0), 0);
          renderPay(sum);
        });
      });
      el.querySelectorAll("[data-pmode]").forEach((b) => {
        b.addEventListener("click", () => {
          state.payMode = b.dataset.pmode;
          const curAmt = Number(document.getElementById("pay-amt").value || 0);
          renderPay(curAmt);
        });
      });
      document.getElementById("pay-submit").addEventListener("click", async () => {
        const amt = Number(document.getElementById("pay-amt").value || 0);
        if (amt <= 0) {
          showBanner("Enter a valid collected amount.", "err");
          return;
        }
        const ref = document.getElementById("pay-ref").value.trim();
        const invList = Object.keys(state.paySelectedBills).join(", ");
        await queueOperation("receipt_capture", {
          customer_code: c.code,
          customer_name: c.customer_name,
          collected_date: todayIso(),
          payment_mode: state.payMode === "UPI QR" ? "UPI" : state.payMode,
          amount: amt,
          reference_no: ref,
          attachment_b64: "",
          notes: invList ? `Invoices: ${invList}` : ""
        });
        closeAllSalesSubviews();
        if (navigator.onLine) await syncOutbox();
        showBanner(`Receipt ${fmtInr(amt)} (${state.payMode}) queued for ${c.customer_name}.`, "");
        const phone = String(c.whatsapp_number || "").replace(/\D/g, "");
        if (phone) {
          const msg = encodeURIComponent(`Aaradhya Pharmaceuticals Receipt\nParty: ${c.customer_name}\nAmount: ${fmtInr(amt)}\nMode: ${state.payMode}${ref ? `\nRef: ${ref}` : ""}${invList ? `\nInvoices: ${invList}` : ""}`);
          window.open(`https://wa.me/${phone}?text=${msg}`, "_blank");
        }
      });
    };
    renderPay(defaultAmt);
  }

  init();
})();
