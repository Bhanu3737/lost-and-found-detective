"use strict";

const CAMPUS_LOCATIONS = [
  "Library", "Main Canteen", "Admin Block", "CS Building", "Sports Complex",
  "Hostel A", "Hostel B", "Parking Lot", "Auditorium", "Bus Stop",
];

const CATEGORY_ICONS = {
  "Electronics": "\uD83D\uDCBB",
  "Bags & Wallets": "\uD83D\uDC5C",
  "Keys & Cards": "\uD83D\uDD11",
  "Drinkware": "\uD83E\uDDF4",
  "Books & Stationery": "\uD83D\uDCDA",
  "Clothing & Accessories": "\uD83E\uDDE5",
  "Jewelry & Watches": "\u231A",
  "Other": "\uD83D\uDCE6",
};

const state = {
  activeTab: "items",
  itemTypeFilter: "",
  categoryFilter: "",
  statusFilter: "",
  parsedFilters: {},
  agentFilter: "",
  demoMode: false,
  lastFocused: null,
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function getCategoryIcon(category) {
  return CATEGORY_ICONS[category] || CATEGORY_ICONS.Other;
}

function formatDate(iso) {
  if (!iso) return "";
  const d = new Date(iso.endsWith("Z") ? iso : iso + "Z");
  return isNaN(d.getTime()) ? String(iso) : d.toLocaleString();
}

function showToast(message) {
  const region = document.getElementById("toast-region");
  const toast = el("div", "toast", message);
  region.appendChild(toast);
  setTimeout(() => toast.remove(), 4000);
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, options);
  const contentType = res.headers.get("content-type") || "";
  const payload = contentType.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) {
    const err = new Error((payload && payload.detail) || `Request failed (${res.status})`);
    err.status = res.status;
    err.payload = payload;
    throw err;
  }
  return payload;
}

function populateLocationDropdowns() {
  for (const id of ["lost-location", "found-location"]) {
    const sel = document.getElementById(id);
    sel.innerHTML = "";
    for (const loc of CAMPUS_LOCATIONS) {
      const opt = el("option", "", loc);
      opt.value = loc;
      sel.appendChild(opt);
    }
  }
  const nowLocal = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  document.getElementById("lost-time").max = nowLocal;
  document.getElementById("found-time").max = nowLocal;
  document.getElementById("lost-time").value = nowLocal;
  document.getElementById("found-time").value = nowLocal;
}

function switchTab(tabName) {
  state.activeTab = tabName;
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabName}`);
  });
  if (tabName === "items") loadItems();
  if (tabName === "matches") loadMatches();
  if (tabName === "insights") loadInsights();
  if (tabName === "outbox") loadOutbox();
  if (tabName === "activity") loadActivityLog();
}

async function loadHealth() {
  try {
    const data = await apiFetch("/api/health");
    const badge = document.getElementById("mode-badge");
    badge.textContent = data.mode === "gemini" ? "GEMINI" : "MOCK AI";
    badge.className = `mode-badge ${data.mode === "gemini" ? "mode-gemini" : "mode-mock"}`;
    const params = new URLSearchParams(window.location.search);
    if (params.get("demo") === "1" && data.demo_mode) {
      document.getElementById("demo-reset-btn").classList.remove("hidden");
    }
  } catch (e) {
    showToast("Failed to reach health endpoint.");
  }
}

async function loadStats() {
  try {
    const s = await apiFetch("/api/stats");
    document.getElementById("stat-lost").textContent = s.total_lost;
    document.getElementById("stat-found").textContent = s.total_found;
    document.getElementById("stat-matches").textContent = s.total_matches;
    document.getElementById("stat-recovered").textContent = s.recovered_count;
    document.getElementById("stat-confidence").textContent = `${s.avg_match_confidence}%`;
    document.getElementById("stat-rate").textContent = `${s.recovery_rate}%`;
  } catch (e) {
    /* ignore transient stats poll error */
  }
}

function renderFilterChips() {
  const wrap = document.getElementById("parsed-chips");
  wrap.innerHTML = "";
  const entries = Object.entries(state.parsedFilters).filter(([, v]) => {
    if (Array.isArray(v)) return v.length > 0;
    return v !== null && v !== undefined && v !== "";
  });
  for (const [key, val] of entries) {
    const label = Array.isArray(val) ? `${key}: ${val.join(", ")}` : `${key}: ${val}`;
    const chip = el("span", "filter-chip");
    chip.appendChild(el("span", "", label));
    const xBtn = el("button", "", "\u00d7");
    xBtn.type = "button";
    xBtn.setAttribute("aria-label", `Remove ${key} filter`);
    xBtn.addEventListener("click", () => {
      delete state.parsedFilters[key];
      renderFilterChips();
      loadItems();
    });
    chip.appendChild(xBtn);
    wrap.appendChild(chip);
  }
}

async function loadItems() {
  const grid = document.getElementById("items-grid");
  grid.innerHTML = '<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>';

  const params = new URLSearchParams();
  const typeVal = state.parsedFilters.type || state.itemTypeFilter;
  const catVal = state.parsedFilters.category || state.categoryFilter;
  if (typeVal) params.set("type", typeVal);
  if (catVal) params.set("category", catVal);
  if (state.statusFilter) params.set("status", state.statusFilter);
  if (state.parsedFilters.location) params.set("location", state.parsedFilters.location);
  if (state.parsedFilters.color) params.set("color", state.parsedFilters.color);
  if (state.parsedFilters.brand) params.set("brand", state.parsedFilters.brand);
  if (state.parsedFilters.time_from) params.set("time_from", state.parsedFilters.time_from);
  if (state.parsedFilters.time_to) params.set("time_to", state.parsedFilters.time_to);
  if (state.parsedFilters.keywords && state.parsedFilters.keywords.length) {
    params.set("q", state.parsedFilters.keywords.join(" "));
  }

  try {
    const items = await apiFetch(`/api/items?${params.toString()}`);
    grid.innerHTML = "";
    if (!items.length) {
      grid.appendChild(el("div", "empty-state", "No items match your current filters. Try clearing filters or reporting a new item."));
      return;
    }
    for (const item of items) {
      const card = el("article", "card item-card");
      const imgSrc = item.item_type === "found" ? item.blurred_thumbnail_url : item.image_url;
      if (imgSrc) {
        const img = el("img", "item-img");
        img.src = imgSrc;
        img.loading = "lazy";
        img.alt = item.item_type === "found" ? "Blurred found item preview" : `${item.category} photo`;
        card.appendChild(img);
      }
      const meta = el("div", "item-meta");
      meta.appendChild(el("span", "chip agent-intake", item.item_type.toUpperCase()));
      meta.appendChild(el("span", `chip status-chip status-${item.status.toLowerCase().replace(/\s+/g, "-")}`, item.status));
      card.appendChild(meta);

      const heading = el("h3", "cat-heading");
      const iconSpan = el("span", "cat-icon", getCategoryIcon(item.category));
      iconSpan.setAttribute("aria-hidden", "true");
      heading.append(iconSpan, el("span", "", item.category));
      card.appendChild(heading);

      if (item.item_type === "found") {
        card.appendChild(el("p", "muted", `Zone: ${item.location_zone}`));
        card.appendChild(el("p", "muted", "Private details hidden until ownership verification."));
      } else {
        card.appendChild(el("p", "", item.description));
        card.appendChild(el("p", "muted", `Location: ${item.location} (${item.location_zone})`));
      }
      card.appendChild(el("small", "muted", formatDate(item.event_time)));
      grid.appendChild(card);
    }
  } catch (err) {
    grid.innerHTML = "";
    grid.appendChild(el("div", "empty-state", err.message));
  }
}

function buildConfidenceRing(score) {
  const pct = Math.max(0, Math.min(100, Math.round(score)));
  const r = 32;
  const c = 2 * Math.PI * r;
  const offset = c * (1 - pct / 100);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 82 82");
  svg.setAttribute("class", "conf-ring");
  svg.setAttribute("aria-label", `Confidence ${pct}%`);

  const bg = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  bg.setAttribute("cx", "41"); bg.setAttribute("cy", "41"); bg.setAttribute("r", String(r));
  bg.setAttribute("fill", "none"); bg.setAttribute("stroke", "var(--border)"); bg.setAttribute("stroke-width", "7");

  const fg = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  fg.setAttribute("class", "conf-ring-fg");
  fg.setAttribute("cx", "41"); fg.setAttribute("cy", "41"); fg.setAttribute("r", String(r));
  fg.setAttribute("fill", "none");
  fg.setAttribute("stroke", pct >= 75 ? "#15803d" : (pct >= 60 ? "#1d4ed8" : "#d97706"));
  fg.setAttribute("stroke-width", "7");
  fg.setAttribute("stroke-linecap", "round");
  fg.setAttribute("stroke-dasharray", String(c));
  fg.setAttribute("stroke-dashoffset", String(c));
  fg.setAttribute("transform", "rotate(-90 41 41)");
  requestAnimationFrame(() => fg.setAttribute("stroke-dashoffset", String(offset)));

  const txt = document.createElementNS("http://www.w3.org/2000/svg", "text");
  txt.setAttribute("x", "41"); txt.setAttribute("y", "46");
  txt.setAttribute("text-anchor", "middle");
  txt.textContent = `${pct}%`;

  svg.append(bg, fg, txt);
  return svg;
}

function buildStepper(status) {
  const steps = ["Reported", "Matched", "Verified", "Handover Scheduled", "Recovered"];
  const wrap = el("div", "stepper");
  const idx = steps.indexOf(status);
  for (let i = 0; i < steps.length; i++) {
    const cls = i < idx ? "step-node done" : (i === idx ? "step-node current" : "step-node");
    wrap.appendChild(el("span", cls, steps[i]));
  }
  if (status === "Rejected" || status === "Locked") {
    wrap.appendChild(el("span", `chip status-${status.toLowerCase()}`, status));
  }
  return wrap;
}

function renderDetectiveReport(container, report, matchStatus) {
  container.innerHTML = "";
  if (!report) {
    container.classList.add("hidden");
    return;
  }
  container.classList.remove("hidden");

  const header = el("div", "item-meta");
  header.appendChild(el("strong", "", "\uD83D\uDD75\uFE0F Detective Report"));
  const badges = el("div", "header-actions");
  const verdictLabels = { same: "SAME OBJECT", likely_same: "LIKELY SAME", different: "DIFFERENT" };
  badges.appendChild(el("span", `chip verdict-${report.verdict}`, verdictLabels[report.verdict] || report.verdict.toUpperCase()));
  badges.appendChild(el("span", "chip status-chip", report.mode.toUpperCase()));
  header.appendChild(badges);
  container.appendChild(header);

  const barWrap = el("div", "signal-item");
  const lbl = el("label");
  lbl.append(el("span", "", "Detective Visual Confidence"), el("strong", "", `${Math.round(report.confidence)}%`));
  const track = el("div", "bar-track");
  const fill = el("div", "bar-fill");
  fill.style.width = `${Math.round(report.confidence)}%`;
  track.appendChild(fill);
  barWrap.append(lbl, track);
  container.appendChild(barWrap);

  const isUnlocked = ["Verified", "Handover Scheduled", "Recovered"].includes(matchStatus);
  if (isUnlocked) {
    if (report.reasoning) {
      container.appendChild(el("p", "", report.reasoning));
    }
    if (report.matching_features && report.matching_features.length) {
      container.appendChild(el("small", "", `Matching features: ${report.matching_features.join("; ")}`));
    }
    if (report.differing_features && report.differing_features.length) {
      container.appendChild(el("small", "", `Differing features: ${report.differing_features.join("; ")}`));
    }
  } else {
    container.appendChild(el("p", "muted", "Detailed visual features & reasoning unlock after ownership verification."));
  }
}

async function renderTimelineInto(container, matchId) {
  container.innerHTML = '<span class="muted">Loading timeline...</span>';
  try {
    const events = await apiFetch(`/api/matches/${matchId}/timeline`);
    container.innerHTML = "";
    const list = el("div", "timeline");
    events.forEach((ev, i) => {
      const isLast = i === events.length - 1;
      const item = el("div", `tl-item ${isLast ? "current" : "done"}`);
      item.appendChild(el("span", "tl-dot"));
      const head = el("div", "", `${ev.actor} \u2014 ${ev.description}`);
      const ts = el("small", "muted", formatDate(ev.timestamp));
      item.append(head, ts);
      list.appendChild(item);
    });
    container.appendChild(list);
  } catch (e) {
    container.textContent = "Timeline unavailable.";
  }
}

async function loadMatches() {
  const list = document.getElementById("matches-list");
  list.innerHTML = '<div class="skeleton"></div><div class="skeleton"></div>';
  try {
    const matches = await apiFetch("/api/matches");
    list.innerHTML = "";
    if (!matches.length) {
      list.appendChild(el("div", "empty-state", "No candidate matches generated yet. Submit a Lost or Found report to begin matching."));
      return;
    }

    for (const m of matches) {
      const card = el("article", "card match-card");

      const top = el("div", "match-top");
      top.appendChild(buildConfidenceRing(m.scores.total));

      const topInfo = el("div");
      const titleRow = el("div", "item-meta");
      const titleHead = el("h3", "cat-heading");
      titleHead.append(el("span", "cat-icon", getCategoryIcon(m.lost_item.category)), el("span", "", `Match ${m.id} \u2014 ${m.lost_item.category}`));
      titleRow.appendChild(titleHead);
      titleRow.appendChild(el("span", `chip status-chip status-${m.status.toLowerCase().replace(/\s+/g, "-")}`, m.status));
      if (m.manual_review_required) {
        titleRow.appendChild(el("span", "chip status-locked", "Manual Security Review"));
      }
      topInfo.appendChild(titleRow);
      topInfo.appendChild(el("p", "", m.explanation));
      topInfo.appendChild(buildStepper(m.status));
      top.appendChild(topInfo);
      card.appendChild(top);

      // Signal Breakdown Bars
      const bars = el("div", "signal-bars");
      for (const [label, val] of [
        ["Text (40%)", m.scores.text],
        ["Image (25%)", m.scores.image],
        ["Time (20%)", m.scores.time],
        ["Location (15%)", m.scores.location],
      ]) {
        const sItem = el("div", "signal-item");
        const lbl = el("label");
        lbl.append(el("span", "", label), el("strong", "", `${Math.round(val * 100)}%`));
        const track = el("div", "bar-track");
        const fill = el("div", "bar-fill");
        fill.style.width = `${Math.round(val * 100)}%`;
        track.appendChild(fill);
        sItem.append(lbl, track);
        bars.appendChild(sItem);
      }
      card.appendChild(bars);

      // ImageComparator summary
      if (m.image_compare) {
        const cmp = el("div", "mini-box");
        cmp.appendChild(el("strong", "", `ImageComparator: ${m.image_compare.same_object.toUpperCase()} (${Math.round(m.image_compare.confidence * 100)}%)`));
        cmp.appendChild(el("p", "muted", m.image_compare.reasoning));
        if (m.image_compare.matching_features.length) {
          cmp.appendChild(el("small", "", `Matching: ${m.image_compare.matching_features.join("; ")}`));
        }
        if (m.image_compare.differing_features.length) {
          cmp.appendChild(el("small", "", `Differences: ${m.image_compare.differing_features.join("; ")}`));
        }
        card.appendChild(cmp);
      }

      // Lost vs Found side-by-side
      const pair = el("div", "match-items-compare");
      const lostBox = el("div", "mini-box");
      lostBox.appendChild(el("strong", "", "Lost Item (Owner Report)"));
      if (m.lost_item.image_url) {
        const img = el("img"); img.src = m.lost_item.image_url; img.loading = "lazy"; img.alt = "Lost item";
        lostBox.appendChild(img);
      }
      lostBox.appendChild(el("p", "", m.lost_item.description));
      lostBox.appendChild(el("small", "muted", `${m.lost_item.location} \u2022 ${formatDate(m.lost_item.event_time)}`));

      const foundBox = el("div", "mini-box");
      foundBox.appendChild(el("strong", "", "Found Item"));
      const fImgUrl = m.found_item.image_url || m.found_item.blurred_thumbnail_url;
      if (fImgUrl) {
        const img = el("img");
        img.src = fImgUrl;
        img.loading = "lazy";
        img.alt = m.found_item.image_url ? "Unlocked found item" : "Blurred found item preview";
        foundBox.appendChild(img);
      }
      if (m.found_item.description) {
        foundBox.appendChild(el("p", "", m.found_item.description));
        foundBox.appendChild(el("small", "muted", `Held at: ${m.found_item.held_at || "N/A"} \u2022 ${m.found_item.location}`));
      } else {
        foundBox.appendChild(el("p", "muted", `Zone: ${m.found_item.location_zone} (exact details locked until verified)`));
      }
      foundBox.appendChild(el("small", "muted", formatDate(m.found_item.event_time)));
      pair.append(lostBox, foundBox);
      card.appendChild(pair);

      // Unlocked Handover card
      if (m.handover) {
        const hBox = el("div", "mini-box");
        hBox.appendChild(el("strong", "", `Handover Scheduled: ${m.handover.handover_place} (${formatDate(m.handover.handover_time)})`));
        hBox.appendChild(el("p", "", `6-Digit Owner Handover Code: ${m.handover.handover_code}`));
        const hActions = el("div", "header-actions");
        const receiptLink = el("a", "btn btn-ghost btn-sm", "Print Handover Receipt");
        receiptLink.href = `/api/matches/${m.id}/receipt`;
        receiptLink.target = "_blank";
        receiptLink.rel = "noopener";
        hActions.appendChild(receiptLink);

        if (m.status !== "Recovered") {
          const codeInput = el("input");
          codeInput.type = "text";
          codeInput.placeholder = "Enter 6-digit code";
          codeInput.maxLength = 6;
          codeInput.style.minHeight = "44px";
          codeInput.style.padding = "0.45rem 0.75rem";
          codeInput.style.borderRadius = "8px";
          codeInput.style.border = "1px solid var(--border)";
          codeInput.setAttribute("aria-label", "Finder handover confirmation code");
          const confirmBtn = el("button", "btn btn-primary btn-sm", "Confirm Recovery");
          confirmBtn.type = "button";
          confirmBtn.addEventListener("click", async () => {
            try {
              await apiFetch(`/api/matches/${m.id}/confirm-recovery`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ handover_code: codeInput.value.trim() }),
              });
              showToast("Recovery confirmed!");
              loadMatches();
              loadStats();
            } catch (err) {
              showToast(err.message);
            }
          });
          hActions.append(codeInput, confirmBtn);
        }
        hBox.appendChild(hActions);
        card.appendChild(hBox);
      }

      // Action buttons, Detective Report & Timeline toggle
      const detectivePanel = el("div", "detective-panel hidden");
      detectivePanel.setAttribute("aria-live", "polite");
      if (m.detective_report) {
        renderDetectiveReport(detectivePanel, m.detective_report, m.status);
      }

      const actions = el("div", "header-actions");
      const visionBtn = el("button", "btn btn-ghost btn-sm", "Run AI Vision Check");
      visionBtn.type = "button";
      visionBtn.setAttribute("aria-label", `Run AI Vision Check for match ${m.id}`);
      visionBtn.addEventListener("click", async () => {
        const origLabel = visionBtn.textContent;
        visionBtn.disabled = true;
        visionBtn.textContent = "Running Vision Check...";
        try {
          const report = await apiFetch(`/api/matches/${m.id}/vision-check`, { method: "POST" });
          renderDetectiveReport(detectivePanel, report, m.status);
          showToast(`Detective report ready: ${report.verdict.replace("_", " ")} (${Math.round(report.confidence)}%)`);
          if (state.activeTab === "activity") loadActivityLog();
        } catch (err) {
          showToast(err.message);
        } finally {
          visionBtn.disabled = false;
          visionBtn.textContent = origLabel;
        }
      });
      actions.appendChild(visionBtn);

      if (m.status === "Matched") {
        const vBtn = el("button", "btn btn-primary btn-sm", `Verify ownership (${m.attempts_remaining} left)`);
        vBtn.type = "button";
        vBtn.addEventListener("click", () => openVerifyModal(m.id));
        const rBtn = el("button", "btn btn-danger btn-sm", "Not mine");
        rBtn.type = "button";
        rBtn.addEventListener("click", async () => {
          try {
            await apiFetch(`/api/matches/${m.id}/reject`, { method: "POST" });
            showToast("Match marked as Rejected.");
            loadMatches();
            loadStats();
          } catch (err) {
            showToast(err.message);
          }
        });
        actions.append(vBtn, rBtn);
      }
      const tlBtn = el("button", "btn btn-ghost btn-sm", "Show Timeline");
      tlBtn.type = "button";
      const tlContainer = el("div", "hidden");
      tlBtn.addEventListener("click", async () => {
        const hidden = tlContainer.classList.toggle("hidden");
        tlBtn.textContent = hidden ? "Show Timeline" : "Hide Timeline";
        if (!hidden) await renderTimelineInto(tlContainer, m.id);
      });
      actions.appendChild(tlBtn);
      card.append(actions, detectivePanel, tlContainer);

      list.appendChild(card);
    }
  } catch (err) {
    list.innerHTML = "";
    list.appendChild(el("div", "empty-state", err.message));
  }
}

async function openVerifyModal(matchId) {
  state.lastFocused = document.activeElement;
  const modal = document.getElementById("verify-modal");
  const body = document.getElementById("verify-modal-body");
  body.innerHTML = '<div class="skeleton"></div>';
  modal.classList.remove("hidden");

  try {
    const qData = await apiFetch(`/api/matches/${matchId}/questions`);
    body.innerHTML = "";
    body.appendChild(el("p", "muted", `Attempts remaining: ${qData.attempts_remaining} of 3`));

    const form = el("form", "form-card");
    for (const q of qData.questions) {
      const field = el("div", "field");
      const lbl = el("label", "", q.prompt);
      lbl.htmlFor = `q-${q.id}`;
      field.appendChild(lbl);

      if (q.question_type === "mcq" && Array.isArray(q.options)) {
        const sel = el("select");
        sel.id = `q-${q.id}`;
        sel.name = q.id;
        sel.required = true;
        const placeholder = el("option", "", "Select an answer...");
        placeholder.value = "";
        sel.appendChild(placeholder);
        for (const opt of q.options) {
          const o = el("option", "", opt);
          o.value = opt;
          sel.appendChild(o);
        }
        field.appendChild(sel);
      } else {
        const inp = el("input");
        inp.type = "text";
        inp.id = `q-${q.id}`;
        inp.name = q.id;
        inp.required = true;
        field.appendChild(inp);
      }
      form.appendChild(field);
    }

    const submitBtn = el("button", "btn btn-primary", "Submit Answers");
    submitBtn.type = "submit";
    const feedbackEl = el("div", "form-error");
    form.append(feedbackEl, submitBtn);

    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      feedbackEl.textContent = "";
      const answers = qData.questions.map((q) => ({
        question_id: q.id,
        answer: form.querySelector(`[name="${q.id}"]`).value.trim(),
      }));
      try {
        const res = await apiFetch(`/api/matches/${matchId}/verify`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ answers }),
        });
        if (res.passed) {
          showToast("Ownership verified! Handover scheduled.");
          body.innerHTML = "";
          body.appendChild(el("div", "insight-banner", res.feedback));
          if (res.match && res.match.handover) {
            body.appendChild(el("p", "", `Handover Place: ${res.match.handover.handover_place}`));
            body.appendChild(el("p", "", `Handover Time: ${formatDate(res.match.handover.handover_time)}`));
            body.appendChild(el("h3", "", `6-Digit Code: ${res.match.handover.handover_code}`));
          }
          loadMatches();
          loadStats();
        } else {
          feedbackEl.textContent = `${res.feedback} (${res.attempts_remaining} attempts remaining)`;
          if (res.status === "Locked") {
            loadMatches();
          }
        }
      } catch (err) {
        feedbackEl.textContent = err.message;
      }
    });

    body.appendChild(form);
    document.getElementById("close-modal-btn").focus();
  } catch (err) {
    body.innerHTML = "";
    body.appendChild(el("p", "form-error", err.message));
  }
}

function closeModal() {
  document.getElementById("verify-modal").classList.add("hidden");
  if (state.lastFocused && typeof state.lastFocused.focus === "function") {
    state.lastFocused.focus();
  }
}

async function loadInsights() {
  try {
    const data = await apiFetch("/api/stats/hotspots");
    document.getElementById("insight-banner").textContent = data.ai_insight;

    const grid = document.getElementById("hotspot-grid");
    grid.innerHTML = "";
    const maxLost = Math.max(1, ...data.locations.map((l) => l.lost_count));
    for (const loc of data.locations) {
      const ratio = loc.lost_count / maxLost;
      const tier = loc.lost_count === 0 ? 0 : (ratio > 0.66 ? 3 : (ratio > 0.33 ? 2 : 1));
      const tile = el("button", `hotspot-tile heat-${tier}`);
      tile.type = "button";
      tile.appendChild(el("strong", "", loc.location));
      tile.appendChild(el("small", "", loc.zone));
      tile.appendChild(el("span", "", `Lost: ${loc.lost_count} \u2022 Found: ${loc.found_count}`));
      tile.appendChild(el("small", "", `Recovered: ${loc.recovered_count} (${loc.recovery_rate}%)`));
      if (loc.peak_hour !== null) {
        tile.appendChild(el("small", "", `Peak hour: ${String(loc.peak_hour).padStart(2, "0")}:00`));
      }
      tile.addEventListener("click", () => {
        state.parsedFilters = { location: loc.location };
        renderFilterChips();
        switchTab("items");
      });
      grid.appendChild(tile);
    }

    const catChart = document.getElementById("top-categories-chart");
    catChart.innerHTML = "";
    const maxCat = Math.max(1, ...data.top_categories.map((c) => c.count));
    for (const c of data.top_categories) {
      const row = el("div", "signal-item");
      const lbl = el("label");
      lbl.append(el("span", "", `${getCategoryIcon(c.category)} ${c.category}`), el("strong", "", String(c.count)));
      const track = el("div", "bar-track");
      const fill = el("div", "bar-fill");
      fill.style.width = `${Math.round((c.count / maxCat) * 100)}%`;
      track.appendChild(fill);
      row.append(lbl, track);
      catChart.appendChild(row);
    }

    const hourChart = document.getElementById("peak-hours-chart");
    hourChart.innerHTML = "";
    const maxHr = Math.max(1, ...data.hourly_distribution.map((h) => h.count));
    for (const h of data.hourly_distribution) {
      const wrap = el("div", "hour-bar-wrap");
      const bar = el("div", "hour-bar");
      bar.style.height = `${Math.max(4, Math.round((h.count / maxHr) * 115))}px`;
      bar.title = `${String(h.hour).padStart(2, "0")}:00 \u2014 ${h.count} lost`;
      const lbl = el("span", "hour-label", h.hour % 3 === 0 ? String(h.hour) : "");
      wrap.append(bar, lbl);
      hourChart.appendChild(wrap);
    }
  } catch (err) {
    showToast("Failed to load hotspot insights.");
  }
}

async function loadOutbox() {
  const list = document.getElementById("outbox-list");
  list.innerHTML = '<div class="skeleton"></div>';
  try {
    const rows = await apiFetch("/api/notifications");
    list.innerHTML = "";
    if (!rows.length) {
      list.appendChild(el("div", "empty-state", "No notifications yet. Outbox updates appear when matches and handovers occur."));
      return;
    }
    for (const n of rows) {
      const card = el("div", "log-row");
      const top = el("div", "log-top");
      top.appendChild(el("strong", "", n.subject));
      top.appendChild(el("span", "chip agent-coordinator", n.recipient_label));
      card.append(top, el("p", "", n.body), el("small", "muted", `${n.channel} \u2022 ${formatDate(n.created_at)}`));
      list.appendChild(card);
    }
  } catch (err) {
    list.innerHTML = "";
    list.appendChild(el("div", "empty-state", err.message));
  }
}

async function loadActivityLog() {
  const list = document.getElementById("activity-list");
  const params = new URLSearchParams();
  if (state.agentFilter) params.set("agent", state.agentFilter);
  try {
    const rows = await apiFetch(`/api/activity-log?${params.toString()}`);
    list.innerHTML = "";
    if (!rows.length) {
      list.appendChild(el("div", "empty-state", "No activity log entries yet."));
      return;
    }
    for (const r of rows) {
      const row = el("div", "log-row");
      const top = el("div", "log-top");
      const agentCls = `agent-pill agent-${r.agent_name.replace("Agent", "").toLowerCase()}`;
      const left = el("div", "header-actions");
      left.appendChild(el("span", agentCls, r.agent_name));
      left.appendChild(el("strong", "", r.action));
      left.appendChild(el("span", "chip status-chip", r.ai_mode.toUpperCase()));
      top.appendChild(left);
      top.appendChild(el("small", "muted", formatDate(r.timestamp)));
      row.append(top, el("p", "muted", r.reasoning));
      list.appendChild(row);
    }
  } catch (err) {
    /* keep existing log during transient poll */
  }
}

let previewTimer = null;
function schedulePreviewMatches() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(runPreviewMatches, 600);
}

async function runPreviewMatches() {
  const desc = document.getElementById("lost-desc").value.trim();
  const list = document.getElementById("preview-matches-list");
  if (desc.length < 5) {
    list.innerHTML = '<div class="empty-state">Start typing a description to check found items...</div>';
    return;
  }
  const location = document.getElementById("lost-location").value;
  const rawTime = document.getElementById("lost-time").value;
  const parsedTime = rawTime ? new Date(rawTime) : new Date();
  const datetime = isNaN(parsedTime.getTime()) ? new Date().toISOString() : parsedTime.toISOString();

  try {
    const data = await apiFetch("/api/items/preview-matches", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ description: desc, location, datetime }),
    });
    list.innerHTML = "";
    if (!data.candidates.length) {
      list.appendChild(el("div", "empty-state", "No close found candidates yet."));
      return;
    }
    for (const cand of data.candidates) {
      const box = el("div", "preview-card");
      const top = el("div", "item-meta");
      top.appendChild(el("strong", "", `${getCategoryIcon(cand.found_item.category)} ${cand.found_item.category}`));
      top.appendChild(el("span", "chip status-matched", cand.confidence_band));
      box.appendChild(top);
      if (cand.found_item.blurred_thumbnail_url) {
        const img = el("img", "item-img");
        img.src = cand.found_item.blurred_thumbnail_url;
        img.loading = "lazy";
        img.alt = "Blurred candidate preview";
        box.appendChild(img);
      }
      box.appendChild(el("small", "muted", `Zone: ${cand.found_item.location_zone} \u2022 ${formatDate(cand.found_item.event_time)}`));
      const btn = el("button", "btn btn-primary btn-sm", "Start verification");
      btn.type = "button";
      btn.addEventListener("click", () => startVerificationFromPreview());
      box.appendChild(btn);
      list.appendChild(box);
    }
  } catch (e) {
    /* ignore preview error while typing */
  }
}

async function startVerificationFromPreview() {
  const form = document.getElementById("lost-form");
  if (!form.reportValidity()) {
    showToast("Please complete your contact details before starting verification.");
    return;
  }
  await submitItemForm(form, "lost", document.getElementById("lost-form-error"), true);
}

function validateItemForm(form, itemType) {
  const desc = form.querySelector('[name="description"]').value.trim();
  if (desc.length < 10 || desc.length > 1000) {
    return "Description must be between 10 and 1000 characters.";
  }
  const timeVal = form.querySelector('[name="event_time"]').value;
  if (!timeVal) {
    return "Please select a valid date and time.";
  }
  const dt = new Date(timeVal);
  if (isNaN(dt.getTime())) {
    return "Invalid date and time format.";
  }
  if (dt.getTime() > Date.now() + 120000) {
    return "Event date and time cannot be in the future.";
  }
  const loc = form.querySelector('[name="location"]').value;
  if (!CAMPUS_LOCATIONS.includes(loc)) {
    return "Please choose a valid campus location.";
  }
  const name = form.querySelector('[name="contact_name"]').value.trim();
  if (name.length < 2) {
    return "Contact name must be at least 2 characters.";
  }
  const email = form.querySelector('[name="contact_email"]').value.trim();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return "Please enter a valid contact email address.";
  }
  if (itemType === "found") {
    const heldAt = form.querySelector('[name="held_at"]').value;
    if (!heldAt) {
      return "Please select where the found item is currently held.";
    }
  }
  const fileInput = form.querySelector('input[type="file"]');
  if (fileInput && fileInput.files && fileInput.files[0]) {
    const file = fileInput.files[0];
    if (file.size > 5 * 1024 * 1024) {
      return "Photo must be 5 MB or smaller.";
    }
    if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
      return "Photo must be a JPG, PNG, or WEBP image.";
    }
  }
  return "";
}

async function submitItemForm(form, itemType, errorEl, jumpToVerify = false, confirmDuplicate = false) {
  errorEl.textContent = "";
  const validationError = validateItemForm(form, itemType);
  if (validationError) {
    errorEl.textContent = validationError;
    return;
  }

  const fd = new FormData(form);
  fd.set("item_type", itemType);
  const rawTime = fd.get("event_time");
  if (rawTime) {
    fd.set("event_time", new Date(String(rawTime)).toISOString());
  }
  if (confirmDuplicate) fd.set("confirm_duplicate", "true");

  const progress = document.getElementById("pipeline-progress");
  progress.textContent = "Submitting report and running Intake -> Matcher -> Verification pipeline...";
  progress.classList.remove("hidden");

  try {
    const created = await apiFetch("/api/items", { method: "POST", body: fd });
    showToast(`${itemType.toUpperCase()} report ${created.id} submitted!`);
    form.reset();
    populateLocationDropdowns();
    document.getElementById(`${itemType}-photo-preview`).classList.add("hidden");
    if (itemType === "lost") {
      document.getElementById("preview-matches-list").innerHTML = '<div class="empty-state">Start typing a description to check found items...</div>';
    }

    setTimeout(async () => {
      progress.textContent = "Pipeline completed. Refreshing Items, Matches, and stats...";
      await Promise.all([loadStats(), loadItems(), loadMatches()]);
      if (jumpToVerify) {
        const matches = await apiFetch(`/api/matches?item_id=${created.id}`);
        switchTab("matches");
        if (matches.length) openVerifyModal(matches[0].id);
      } else {
        switchTab("matches");
      }
      setTimeout(() => progress.classList.add("hidden"), 2500);
    }, 650);
  } catch (err) {
    progress.classList.add("hidden");
    if (err.status === 409 && err.payload && err.payload.duplicate_of) {
      errorEl.textContent = err.message;
      const dupBtn = el("button", "btn btn-warning btn-sm", "Submit anyway (not a duplicate)");
      dupBtn.type = "button";
      dupBtn.addEventListener("click", () => submitItemForm(form, itemType, errorEl, jumpToVerify, true));
      errorEl.appendChild(document.createElement("br"));
      errorEl.appendChild(dupBtn);
    } else {
      errorEl.textContent = err.message;
    }
  }
}

function wireDropzone(inputId, previewId) {
  const input = document.getElementById(inputId);
  const preview = document.getElementById(previewId);
  const zone = input.closest(".dropzone");

  const showPreview = (file) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      preview.src = reader.result;
      preview.classList.remove("hidden");
    };
    reader.readAsDataURL(file);
  };

  input.addEventListener("change", () => showPreview(input.files[0]));
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("dragover"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("dragover"));
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("dragover");
    if (e.dataTransfer.files.length) {
      input.files = e.dataTransfer.files;
      showPreview(e.dataTransfer.files[0]);
    }
  });
}

function init() {
  populateLocationDropdowns();
  loadHealth();
  loadStats();
  loadItems();

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.getElementById("theme-toggle-btn").addEventListener("click", (e) => {
    const html = document.documentElement;
    const next = html.getAttribute("data-theme") === "dark" ? "light" : "dark";
    html.setAttribute("data-theme", next);
    e.target.textContent = next === "dark" ? "Light Mode" : "Dark Mode";
  });

  document.getElementById("toggle-pipeline-btn").addEventListener("click", (e) => {
    const diag = document.getElementById("pipeline-diagram");
    const hidden = diag.classList.toggle("hidden");
    e.target.textContent = hidden ? "Show" : "Hide";
    e.target.setAttribute("aria-expanded", String(!hidden));
  });

  document.getElementById("demo-reset-btn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/demo/reset", { method: "POST" });
      showToast("Demo database reset and reseeded!");
      await loadStats();
      switchTab(state.activeTab);
    } catch (err) {
      showToast(err.message);
    }
  });

  // Search & Item Filters
  document.getElementById("nl-search-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = document.getElementById("nl-search-input").value.trim();
    if (!q) return;
    try {
      state.parsedFilters = await apiFetch("/api/search/parse", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: q }),
      });
      renderFilterChips();
      loadItems();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("clear-search-btn").addEventListener("click", () => {
    document.getElementById("nl-search-input").value = "";
    state.parsedFilters = {};
    renderFilterChips();
    loadItems();
  });

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.itemTypeFilter = btn.dataset.type || "";
      loadItems();
    });
  });

  document.getElementById("filter-category").addEventListener("change", (e) => {
    state.categoryFilter = e.target.value;
    loadItems();
  });
  document.getElementById("filter-status").addEventListener("change", (e) => {
    state.statusFilter = e.target.value;
    loadItems();
  });

  // Security review drawer toggle
  document.getElementById("security-view-btn").addEventListener("click", async () => {
    const drawer = document.getElementById("security-drawer");
    const hidden = drawer.classList.toggle("hidden");
    if (!hidden) {
      try {
        const reviews = await apiFetch("/api/security/reviews");
        drawer.innerHTML = "";
        if (!reviews.length) {
          drawer.appendChild(el("div", "empty-state", "No flagged matches requiring Security review."));
          return;
        }
        for (const r of reviews) {
          const box = el("div", "card");
          box.appendChild(el("strong", "", `Match ${r.match_id} \u2014 Risk: ${r.risk_level.toUpperCase()} (${r.status})`));
          box.appendChild(el("p", "muted", r.red_flags.length ? r.red_flags.join("; ") : "Repeated failed attempts / suspicious activity"));
          drawer.appendChild(box);
        }
      } catch (err) {
        showToast(err.message);
      }
    }
  });

  // Report Forms & Header CTAs
  function showReportForm(kind) {
    switchTab("report");
    if (kind === "found") {
      document.getElementById("show-found-form-btn").className = "btn btn-primary";
      document.getElementById("show-lost-form-btn").className = "btn btn-ghost";
      document.getElementById("found-report-wrap").classList.remove("hidden");
      document.getElementById("lost-report-wrap").classList.add("hidden");
    } else {
      document.getElementById("show-lost-form-btn").className = "btn btn-primary";
      document.getElementById("show-found-form-btn").className = "btn btn-ghost";
      document.getElementById("lost-report-wrap").classList.remove("hidden");
      document.getElementById("found-report-wrap").classList.add("hidden");
    }
  }

  document.getElementById("header-report-lost-btn").addEventListener("click", () => showReportForm("lost"));
  document.getElementById("header-report-found-btn").addEventListener("click", () => showReportForm("found"));
  document.getElementById("show-lost-form-btn").addEventListener("click", () => showReportForm("lost"));
  document.getElementById("show-found-form-btn").addEventListener("click", () => showReportForm("found"));

  document.getElementById("lost-desc").addEventListener("input", schedulePreviewMatches);
  document.getElementById("lost-location").addEventListener("change", schedulePreviewMatches);
  document.getElementById("lost-time").addEventListener("change", schedulePreviewMatches);

  document.getElementById("lost-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submitItemForm(e.target, "lost", document.getElementById("lost-form-error"));
  });
  document.getElementById("found-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submitItemForm(e.target, "found", document.getElementById("found-form-error"));
  });

  wireDropzone("lost-photo", "lost-photo-preview");
  wireDropzone("found-photo", "found-photo-preview");

  // Modal & Activity Log
  document.getElementById("close-modal-btn").addEventListener("click", closeModal);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeModal();
  });

  document.getElementById("agent-filter").addEventListener("change", (e) => {
    state.agentFilter = e.target.value;
    loadActivityLog();
  });

  setInterval(() => {
    loadStats();
    if (state.activeTab === "activity") loadActivityLog();
  }, 3000);
}

document.addEventListener("DOMContentLoaded", init);
