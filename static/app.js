const state = {
  status: null,
  products: [],
  filter: "all",
  search: "",
  selectedProduct: null,
  loadedVersion: null,
  platformCaptions: {},
  activePlatform: "instagram",
};

const $ = (id) => document.getElementById(id);

function showToast(msg, type = "info") {
  const el = $("toast");
  el.textContent = msg;
  el.className = `toast ${type}`;
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => el.classList.add("hidden"), 4000);
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function api(url, options = {}) {
  const resp = await fetch(url, options);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || `Request failed (${resp.status})`);
  }
  return data;
}

async function loadTikTokStatus() {
  try {
    const tt = await api("/api/tiktok/status");
    const btn = $("btnTikTokModal");
    const creatorCard = $("ttCreatorCard");
    if (tt.access_token_configured) {
      btn.textContent = "TikTok: Connected";
      btn.className = "btn btn-success btn-sm";
      $("ttStatusSummary").textContent = `Connected (default privacy: ${tt.privacy_level}).`;
      try {
        const ci = await api("/api/tiktok/creator-info");
        const c = ci.creator || {};
        if (c.creator_nickname || c.creator_username) {
          $("ttCreatorName").textContent = c.creator_nickname || c.creator_username;
          $("ttCreatorMeta").textContent = `@${c.creator_username || ""} · Privacy options: ${(c.privacy_level_options || []).join(", ")}`;
          if (c.creator_avatar_url) {
            $("ttCreatorAvatar").src = c.creator_avatar_url;
            $("ttCreatorAvatar").classList.remove("hidden");
          } else {
            $("ttCreatorAvatar").classList.add("hidden");
          }
          creatorCard.classList.remove("hidden");
          btn.textContent = `TikTok: @${c.creator_username || "Connected"}`;
        }
      } catch (_) {
        creatorCard.classList.add("hidden");
      }
    } else if (tt.client_key_configured && tt.client_secret_configured) {
      btn.textContent = "TikTok: Authorize";
      btn.className = "btn btn-outline btn-sm";
      creatorCard.classList.add("hidden");
      $("ttStatusSummary").textContent = "Client Key & Secret configured. Click below to authorize your TikTok account.";
    } else {
      btn.textContent = "TikTok: Setup";
      creatorCard.classList.add("hidden");
      $("ttStatusSummary").textContent = "Add TT_CLIENT_KEY and TT_CLIENT_SECRET to environment variables first.";
    }
    const autoRedir = window.location.protocol === "https:"
      ? `${window.location.origin}/api/tiktok/callback`
      : (tt.default_redirect_uri || tt.redirect_uri || "");
    if (autoRedir && !$("ttRedirectUri").value) {
      $("ttRedirectUri").value = autoRedir;
    }
  } catch (_) {}
}

async function loadInstagramStatus() {
  try {
    const ig = await api("/api/instagram/status?verify=false");
    const badge = $("igStatusBadge");
    if (ig.configured) {
      badge.textContent = "IG: API Ready";
      badge.className = "pill pill-green";
      badge.title = "Instagram API credentials are configured. Single-image publishing uses the Graph API; Reels and multi-image carousels still use the instagrapi session.";
    } else if (ig.session_found) {
      badge.textContent = "IG: Unverified Session";
      badge.className = "pill pill-amber";
      badge.title = `Session settings found at ${ig.session_path}; live account status has not been checked.`;
    } else {
      badge.textContent = "IG: Not Configured";
      badge.className = "pill pill-amber";
      badge.title = "Set INSTAGRAM_ACCOUNT_ID and INSTAGRAM_ACCESS_TOKEN for API readiness, or configure an instagrapi session for Instagram publishing.";
    }
  } catch (_) {}
}

async function loadMetaStatus() {
  try {
    const meta = await api("/api/meta/status");
    const facebook = meta.facebook || {};
    const threads = meta.threads || {};
    const fbBadge = $("facebookStatusBadge");
    fbBadge.textContent = facebook.configured ? "FB: API Ready" : "FB: Not Configured";
    fbBadge.className = `pill ${facebook.configured ? "pill-green" : "pill-amber"}`;
    fbBadge.title = facebook.configured
      ? "Facebook Page ID and access token configured"
      : "Set FB_PAGE_ID and FB_PAGE_ACCESS_TOKEN to enable publishing";

    const threadsBadge = $("threadsStatusBadge");
    threadsBadge.textContent = threads.configured ? "Threads: API Ready" : "Threads: Not Configured";
    threadsBadge.className = `pill ${threads.configured ? "pill-green" : "pill-amber"}`;
    threadsBadge.title = threads.configured
      ? "Threads user ID and access token configured"
      : "Set THREADS_USER_ID and THREADS_ACCESS_TOKEN to enable publishing";
    $("btnPostFacebook").disabled = !facebook.configured;
    $("btnPostThreads").disabled = !threads.configured;
  } catch (_) {}
}

async function loadYouTubeStatus() {
  try {
    const youtube = await api("/api/youtube/status");
    const badge = $("youtubeStatusBadge");
    const connect = $("btnYouTubeConnect");
    if (youtube.configured) {
      badge.textContent = "YouTube: Ready";
      badge.className = "pill pill-green";
      badge.title = `YouTube uploads configured (${youtube.default_privacy})`;
      connect.textContent = "YouTube: Connected";
      connect.className = "btn btn-success btn-sm";
      connect.disabled = true;
    } else if (youtube.can_authorize) {
      badge.textContent = "YouTube: Authorize";
      badge.className = "pill pill-amber";
      badge.title = "OAuth client configured; connect the channel and then add its refresh token to Render";
      connect.textContent = "Connect YouTube";
      connect.className = "btn btn-outline btn-sm";
      connect.disabled = false;
    } else {
      badge.textContent = "YouTube: Setup";
      badge.className = "pill pill-amber";
      badge.title = "Configure YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, and YOUTUBE_REDIRECT_URI";
      connect.textContent = "YouTube: Setup";
      connect.className = "btn btn-outline btn-sm";
      connect.disabled = true;
    }
    $("btnPostYouTube").disabled = !youtube.configured;
  } catch (_) {}
}

async function loadStatus() {
  const data = await api("/api/status");
  state.status = data;
  const badge = $("providerBadge");
  const active = data.ai_provider_active;
  badge.textContent = `AI: ${active.toUpperCase()}`;
  badge.className = `pill ${active === "mock" ? "pill-amber" : "pill-green"}`;
  renderPlatformTabs();
  await Promise.all([loadTikTokStatus(), loadInstagramStatus(), loadMetaStatus(), loadYouTubeStatus()]);
}

async function loadProducts() {
  const data = await api(`/api/products?filter=${encodeURIComponent(state.filter)}`);
  state.products = data.products || [];
  renderProductList();
}

function renderProductList() {
  const list = $("productList");
  const q = state.search.trim().toLowerCase();
  const filtered = state.products.filter((p) => {
    if (!q) return true;
    return [p.post_id, p.original_title, p.active_title, p.platform]
      .join(" ")
      .toLowerCase()
      .includes(q);
  });

  if (!filtered.length) {
    list.innerHTML = `<p class="muted" style="padding:12px;">No matching products.</p>`;
    return;
  }

  list.innerHTML = filtered
    .map((p) => {
      const isSelected = state.selectedProduct && state.selectedProduct.id === p.id;
      const displayTitle = p.active_title || p.original_title || "(Missing title — generate from image)";
      const isMissing = !p.original_title && !p.original_description;
      const sourceLabel =
        p.active_source === "ai_improved"
          ? "AI Approved"
          : p.active_source === "user_edited"
          ? "Edited Approved"
          : "Original";
      const sourceClass = p.active_source === "original" ? "pill-neutral" : "pill-green";
      return `
        <div class="product-item ${isSelected ? "active" : ""}" data-id="${p.id}">
          <div class="pi-top">
            <span class="pi-id">${escapeHtml(p.post_id)}</span>
            <span class="pill pill-blue">${escapeHtml(p.platform || "multi")}</span>
          </div>
          <div class="pi-title ${isMissing ? "missing" : ""}">${escapeHtml(displayTitle)}</div>
          <div class="pi-badges">
            <span class="pill ${sourceClass}">${sourceLabel}</span>
            ${p.version_count ? `<span class="pill pill-neutral">${p.version_count} ver</span>` : ""}
            ${p.latest_has_discrepancy ? `<span class="pill pill-amber">Flagged</span>` : ""}
            ${isMissing ? `<span class="pill pill-red">Missing Info</span>` : ""}
          </div>
        </div>
      `;
    })
    .join("");

  list.querySelectorAll(".product-item").forEach((el) => {
    el.addEventListener("click", () => selectProduct(Number(el.dataset.id)));
  });
}

async function selectProduct(productId, versionIdToLoad = null) {
  const data = await api(`/api/products/${productId}`);
  state.selectedProduct = data.product;
  const p = state.selectedProduct;

  $("emptyState").classList.add("hidden");
  $("editorPane").classList.remove("hidden");

  // Decide which version to display in the right-hand editor
  let ver = null;
  if (versionIdToLoad) {
    ver = (p.versions || []).find((v) => v.id === versionIdToLoad) || null;
  } else {
    ver = p.latest_version || p.active_version || null;
  }
  state.loadedVersion = ver;
  state.platformCaptions = ver ? { ...(ver.platform_captions || {}) } : {};

  if (p.platform && state.status?.platforms?.some((x) => x.key === p.platform.toLowerCase())) {
    state.activePlatform = p.platform.toLowerCase();
  }

  renderEditor();
  renderProductList();
}

function renderEditor() {
  const p = state.selectedProduct;
  if (!p) return;
  const ver = state.loadedVersion;

  // Image preview (supports local upload, cached/proxied Google Drive URL, and direct URL)
  const img = $("productImgPreview");
  const placeholder = $("productImgPlaceholder");
  const driveLink = $("driveLinkBtn");
  if (p.media_drive_url) {
    driveLink.href = p.media_drive_url;
    driveLink.classList.remove("hidden");
  } else {
    driveLink.classList.add("hidden");
  }

  if (p.local_image_path || p.media_drive_url || p.media_direct_url) {
    img.onerror = () => {
      img.classList.add("hidden");
      placeholder.innerHTML = p.media_drive_url
        ? "Drive file<br/>unavailable"
        : "Image failed<br/>to load";
      placeholder.classList.remove("hidden");
    };
    img.onload = () => {
      img.classList.remove("hidden");
      placeholder.classList.add("hidden");
    };
    placeholder.innerHTML = "Loading<br/>image...";
    placeholder.classList.remove("hidden");
    img.classList.add("hidden");
    img.src = `/api/products/${p.id}/image?t=${Date.now()}`;
  } else {
    img.onerror = null;
    img.onload = null;
    img.classList.add("hidden");
    placeholder.innerHTML = "No image<br/>attached";
    placeholder.classList.remove("hidden");
  }

  $("metaPostId").textContent = p.post_id;
  $("metaPlatform").textContent = p.platform || "multi-platform";
  $("metaFormat").textContent = p.format || "Post";
  $("metaScheduled").textContent = p.scheduled_time || "Unscheduled";
  $("metaSheetStatus").textContent = p.sheet_status || "PENDING";

  const srcBadge = $("metaActiveSource");
  if (p.active_source === "ai_improved") {
    srcBadge.textContent = "Publishing: AI Improved (Approved)";
    srcBadge.className = "pill pill-green";
  } else if (p.active_source === "user_edited") {
    srcBadge.textContent = "Publishing: Edited Version (Approved)";
    srcBadge.className = "pill pill-green";
  } else {
    srcBadge.textContent = "Publishing: Original Sheet Content";
    srcBadge.className = "pill pill-neutral";
  }

  const hasDisc = Boolean(ver && ver.has_discrepancy);
  $("metaDiscrepancy").classList.toggle("hidden", !hasDisc);

  // Original (read-only)
  $("origTitle").textContent = p.original_title || "(empty)";
  $("origDesc").textContent = p.original_description || "(empty)";
  $("origHashtags").textContent = p.original_hashtags || "(empty)";
  $("origCaptionLong").textContent = p.original_caption_long || "(empty)";
  $("origTitleCount").textContent = `${(p.original_title || "").length} chars`;
  $("origDescCount").textContent = `${(p.original_description || "").length} chars`;

  // Editable right panel
  if (ver) {
    $("editTitle").value = ver.title || "";
    $("editDesc").value = ver.description || "";
    $("editHashtags").value = ver.hashtags || "";
    $("editCaptionLong").value = ver.caption_long || "";
    $("versionBadge").textContent = `v#${ver.id} · ${ver.mode.replaceAll("_", " ")} · ${ver.provider}${ver.is_approved ? " · APPROVED" : " · DRAFT"}`;
    $("changeSummaryBar").textContent = ver.change_summary || "";
  } else {
    $("editTitle").value = p.original_title || "";
    $("editDesc").value = p.original_description || "";
    $("editHashtags").value = p.original_hashtags || "";
    $("editCaptionLong").value = p.original_caption_long || "";
    $("versionBadge").textContent = "No AI version generated yet";
    $("changeSummaryBar").textContent = "";
  }
  updateEditCounts();

  // Discrepancy Banner
  const discBanner = $("discrepancyBanner");
  const discs = ver?.discrepancies || [];
  if (discs.length) {
    discBanner.classList.remove("hidden");
    $("discrepancyList").innerHTML = discs
      .map(
        (d) => `
        <div class="disc-item ${escapeHtml(d.severity)}">
          <strong>[${escapeHtml((d.severity || "medium").toUpperCase())}] Field: ${escapeHtml(d.field)}</strong><br/>
          Original: <em>${escapeHtml(d.original_value)}</em> · Image: <em>${escapeHtml(d.image_observation)}</em><br/>
          ${escapeHtml(d.explanation)}<br/>
          <span class="muted">Recommendation: ${escapeHtml(d.recommendation)}</span>
        </div>`
      )
      .join("");
  } else {
    discBanner.classList.add("hidden");
  }

  // Guardrail Notes
  const gBanner = $("guardrailBanner");
  const notes = ver?.guardrail_notes || [];
  if (notes.length) {
    gBanner.classList.remove("hidden");
    $("guardrailList").innerHTML = notes
      .map(
        (n) =>
          `<div class="disc-item ${escapeHtml(n.severity)}"><strong>${escapeHtml(n.type.replaceAll("_", " ").toUpperCase())}:</strong> ${escapeHtml(n.message)}</div>`
      )
      .join("");
  } else {
    gBanner.classList.add("hidden");
  }

  renderPlatformTabs();
  renderPlatformEditor();
  renderImageAnalysis(ver?.image_analysis || null);
  renderVersionHistory(p.versions || [], ver?.id, p.active_version_id);
}

function updateEditCounts() {
  $("editTitleCount").textContent = `${$("editTitle").value.length} chars`;
  $("editDescCount").textContent = `${$("editDesc").value.length} chars`;
}

function renderPlatformTabs() {
  const tabs = $("platformTabs");
  const plats = state.status?.platforms || [];
  tabs.innerHTML = plats
    .map(
      (pl) =>
        `<button class="plat-tab ${pl.key === state.activePlatform ? "active" : ""}" data-plat="${pl.key}">${escapeHtml(pl.label)}</button>`
    )
    .join("");
  tabs.querySelectorAll(".plat-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      // Save current textarea edits before switching tab
      state.platformCaptions[state.activePlatform] = $("platformCaptionText").value;
      state.activePlatform = btn.dataset.plat;
      renderPlatformTabs();
      renderPlatformEditor();
    });
  });
}

function renderPlatformEditor() {
  const platObj = (state.status?.platforms || []).find((x) => x.key === state.activePlatform) || {
    label: state.activePlatform,
    max_chars: 2200,
  };
  const val = state.platformCaptions[state.activePlatform] || "";
  $("activePlatformLabel").textContent = platObj.label;
  $("platformCaptionText").value = val;
  updatePlatformCharCount();
}

function updatePlatformCharCount() {
  const platObj = (state.status?.platforms || []).find((x) => x.key === state.activePlatform) || { max_chars: 2200 };
  const len = $("platformCaptionText").value.length;
  const el = $("activePlatformLimit");
  el.textContent = `${len} / ${platObj.max_chars} chars`;
  el.classList.toggle("over", len > platObj.max_chars);
}

function renderImageAnalysis(analysis) {
  const box = $("imageAnalysisBox");
  if (!analysis || !Object.keys(analysis).length) {
    box.innerHTML = `<p class="muted">Run any AI mode to inspect visible product attributes and compare them against your original data.</p>`;
    return;
  }
  const rows = [
    ["Subject", analysis.subject],
    ["Dominant Colors", (analysis.dominant_colors || []).join(", ") || "—"],
    ["Visible Text / Brand", analysis.visible_text_or_brand || "None clearly readable"],
    ["Visible Materials / Style", analysis.visible_materials_or_style || "—"],
    ["Visible Condition Cues", analysis.visible_condition_cues || "—"],
    ["Background Setting", analysis.background_setting || "—"],
    ["Uncertain / Unverified Attributes", (analysis.uncertain_attributes || []).join(" · ") || "None"],
    ["Image Source", analysis.image_source || "none"],
  ];
  box.innerHTML = rows
    .map(([k, v]) => `<div class="analysis-row"><strong>${escapeHtml(k)}</strong>${escapeHtml(v)}</div>`)
    .join("");
}

function renderVersionHistory(versions, loadedId, activeId) {
  const box = $("versionHistory");
  if (!versions.length) {
    box.innerHTML = `<p class="muted">No saved AI or edited versions yet. Original content stays preserved separately.</p>`;
    return;
  }
  box.innerHTML = versions
    .map(
      (v) => `
      <div class="version-item ${v.id === loadedId ? "selected" : ""}">
        <div class="version-item-info">
          <div class="version-item-title">v#${v.id} · ${escapeHtml(v.title || "(untitled)")}</div>
          <div class="version-item-sub">
            ${escapeHtml(v.mode.replaceAll("_", " "))} · ${escapeHtml(v.provider)} · ${escapeHtml(v.created_at.replace("T", " ").replace("Z", ""))}
          </div>
          <div class="pi-badges">
            ${v.id === activeId ? `<span class="pill pill-green">Active for Publishing</span>` : ""}
            ${v.has_discrepancy ? `<span class="pill pill-amber">Discrepancy</span>` : ""}
          </div>
        </div>
        <div style="display:flex; gap:6px;">
          <button class="btn btn-ghost btn-sm" data-load-ver="${v.id}">Load</button>
          ${v.id !== activeId ? `<button class="btn btn-outline btn-sm" data-approve-ver="${v.id}">Approve</button>` : ""}
        </div>
      </div>`
    )
    .join("");

  box.querySelectorAll("[data-load-ver]").forEach((b) => {
    b.addEventListener("click", () => {
      const id = Number(b.dataset.loadVer);
      const found = state.selectedProduct.versions.find((x) => x.id === id);
      if (found) {
        state.loadedVersion = found;
        state.platformCaptions = { ...(found.platform_captions || {}) };
        renderEditor();
      }
    });
  });

  box.querySelectorAll("[data-approve-ver]").forEach((b) => {
    b.addEventListener("click", async () => {
      const verId = Number(b.dataset.approveVer);
      try {
        await api(`/api/products/${state.selectedProduct.id}/versions/${verId}/approve`, { method: "POST" });
        showToast("Approved version set for automatic scheduled publishing.", "success");
        await loadProducts();
        await selectProduct(state.selectedProduct.id, verId);
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

async function runGeneration(mode) {
  if (!state.selectedProduct) return;
  const buttons = document.querySelectorAll(".btn-mode");
  buttons.forEach((b) => (b.disabled = true));
  $("generationSpinner").classList.remove("hidden");

  try {
    const provider = $("providerOverride").value || null;
    const data = await api(`/api/products/${state.selectedProduct.id}/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode, provider }),
    });
    state.selectedProduct = data.product;
    state.loadedVersion = data.version;
    state.platformCaptions = { ...(data.version.platform_captions || {}) };
    renderEditor();
    await loadProducts();

    if (data.fallback_error) {
      showToast(`Live AI error (${data.fallback_error}) — used local mock fallback. Check .env / billing.`, "error");
    } else if (data.version.has_discrepancy) {
      showToast("Draft created with flagged discrepancies — please review before approving!", "info");
    } else {
      showToast(`Generated new draft (${mode.replaceAll("_", " ")}) via ${data.version.provider}. Original preserved.`, "success");
    }
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    buttons.forEach((b) => (b.disabled = false));
    $("generationSpinner").classList.add("hidden");
  }
}

async function saveCurrentEdits(approveForPublishing) {
  if (!state.selectedProduct) return;
  state.platformCaptions[state.activePlatform] = $("platformCaptionText").value;
  try {
    const payload = {
      title: $("editTitle").value,
      description: $("editDesc").value,
      hashtags: $("editHashtags").value,
      caption_long: $("editCaptionLong").value,
      platform_captions: state.platformCaptions,
      image_analysis: state.loadedVersion?.image_analysis || {},
      discrepancies: state.loadedVersion?.discrepancies || [],
      change_summary: approveForPublishing
        ? "Saved and approved for automatic scheduled publishing."
        : "Saved as draft (active scheduled content unchanged).",
      approve_for_publishing: approveForPublishing,
    };
    const data = await api(`/api/products/${state.selectedProduct.id}/versions/save`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.selectedProduct = data.product;
    state.loadedVersion = data.version;
    renderEditor();
    await loadProducts();
    showToast(
      approveForPublishing
        ? "Saved & approved! Scheduled publisher will use this version automatically."
        : "Draft saved separately. Original & active publishing version untouched.",
      "success"
    );
  } catch (err) {
    showToast(err.message, "error");
  }
}

function wireEvents() {
  $("searchInput").addEventListener("input", (e) => {
    state.search = e.target.value;
    renderProductList();
  });

  $("filterChips").querySelectorAll(".chip").forEach((c) => {
    c.addEventListener("click", async () => {
      $("filterChips").querySelectorAll(".chip").forEach((x) => x.classList.remove("active"));
      c.classList.add("active");
      state.filter = c.dataset.filter;
      await loadProducts();
    });
  });

  document.querySelectorAll(".btn-mode").forEach((btn) => {
    btn.addEventListener("click", () => runGeneration(btn.dataset.mode));
  });

  $("editTitle").addEventListener("input", updateEditCounts);
  $("editDesc").addEventListener("input", updateEditCounts);
  $("platformCaptionText").addEventListener("input", () => {
    state.platformCaptions[state.activePlatform] = $("platformCaptionText").value;
    updatePlatformCharCount();
  });

  $("btnCopyPlatformCap").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("platformCaptionText").value || "");
    showToast("Caption copied to clipboard.", "success");
  });

  $("btnSaveDraft").addEventListener("click", () => saveCurrentEdits(false));
  $("btnSaveApprove").addEventListener("click", () => saveCurrentEdits(true));

  $("btnRevertOriginal").addEventListener("click", async () => {
    if (!state.selectedProduct) return;
    try {
      const data = await api(`/api/products/${state.selectedProduct.id}/revert-original`, { method: "POST" });
      state.selectedProduct = data.product;
      renderEditor();
      await loadProducts();
      showToast("Active scheduled publishing switched back to original Google Sheet content.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("imageUploadInput").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file || !state.selectedProduct) return;
    const form = new FormData();
    form.append("file", file);
    try {
      const data = await api(`/api/products/${state.selectedProduct.id}/image`, { method: "POST", body: form });
      state.selectedProduct = data.product;
      renderEditor();
      showToast("Product image uploaded and ready for visual analysis.", "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      e.target.value = "";
    }
  });

  $("btnSeedDemo").addEventListener("click", async () => {
    try {
      const data = await api("/api/demo/seed", { method: "POST" });
      showToast(`Loaded ${data.seeded} demo products (POST-101, POST-102, POST-103).`, "success");
      await loadProducts();
      const demoItem = (data.products || []).find((p) => p.post_id === "POST-101") || data.products?.[0];
      if (demoItem) {
        await selectProduct(demoItem.id);
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  $("btnSyncSheet").addEventListener("click", async () => {
    const tab = $("sheetTabSelect")?.value || "";
    const btn = $("btnSyncSheet");
    btn.disabled = true;
    btn.textContent = "Syncing...";
    try {
      const qs = tab ? `?tab=${encodeURIComponent(tab)}` : "";
      const data = await api(`/api/sheets/sync${qs}`, { method: "POST" });
      showToast(data.message, "success");
      await loadProducts();
      if (state.selectedProduct) {
        await selectProduct(state.selectedProduct.id);
      } else if (state.products.length) {
        await selectProduct(state.products[0].id);
      }
    } catch (err) {
      showToast(`Google Sheet sync failed: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Sync Google Sheet";
    }
  });

  // Add Product Modal
  $("btnAddProduct").addEventListener("click", () => $("addProductModal").classList.remove("hidden"));
  $("closeAddModal").addEventListener("click", () => $("addProductModal").classList.add("hidden"));
  $("cancelAddModal").addEventListener("click", () => $("addProductModal").classList.add("hidden"));
  $("addProductForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const formData = new FormData(e.target);
    const payload = Object.fromEntries(formData.entries());
    try {
      const data = await api("/api/products", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      $("addProductModal").classList.add("hidden");
      e.target.reset();
      await loadProducts();
      await selectProduct(data.product.id);
      showToast(`Saved ${data.product.post_id} as original source of truth.`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // TikTok Sandbox OAuth Modal
  $("btnYouTubeConnect").addEventListener("click", async () => {
    try {
      const data = await api("/api/youtube/auth-url", { method: "POST" });
      window.location.assign(data.auth_url);
    } catch (err) {
      showToast(`YouTube authorization could not start: ${err.message}`, "error");
    }
  });

  $("btnTikTokModal").addEventListener("click", async () => {
    await loadTikTokStatus();
    $("tiktokModal").classList.remove("hidden");
  });
  $("closeTikTokModal").addEventListener("click", () => $("tiktokModal").classList.add("hidden"));
  $("cancelTikTokModal").addEventListener("click", () => $("tiktokModal").classList.add("hidden"));
  $("btnGenTTAuthUrl").addEventListener("click", async () => {
    const redirect_uri = $("ttRedirectUri").value.trim();
    try {
      const data = await api("/api/tiktok/auth-url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ redirect_uri }),
      });
      $("ttAuthLink").href = data.auth_url;
      $("ttAuthLinkBox").classList.remove("hidden");
      showToast("TikTok login link ready — open it and authorize your Sandbox Target User.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });
  $("btnExchangeTTCode").addEventListener("click", async () => {
    const code_or_url = $("ttCodeOrUrl").value.trim();
    const redirect_uri = $("ttRedirectUri").value.trim();
    try {
      const data = await api("/api/tiktok/exchange", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code_or_url, redirect_uri }),
      });
      await loadTikTokStatus();
      showToast(data.message, "success");
      $("ttCodeOrUrl").value = "";
      $("tiktokModal").classList.add("hidden");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Post current product to TikTok (Inbox Draft for public accounts OR Direct Post SELF_ONLY)
  $("btnPostTikTok").addEventListener("click", async () => {
    if (!state.selectedProduct) return;
    const mode = $("tiktokPostMode")?.value || "inbox_draft";
    const btn = $("btnPostTikTok");
    btn.disabled = true;
    btn.textContent = mode === "inbox_draft" ? "Sending Draft..." : "Posting...";
    try {
      const data = await api("/api/tiktok/publish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          product_id: state.selectedProduct.id,
          media_type: mode,
          privacy_level: "SELF_ONLY",
          duration_seconds: 5,
        }),
      });
      if (mode === "inbox_draft") {
        showToast(`Sent to TikTok Drafts/Inbox! Check TikTok notifications to post publicly. ID: ${data.publish_id}`, "success");
      } else {
        showToast(`Posted to TikTok (${data.privacy_level})! Publish ID: ${data.publish_id}`, "success");
      }
    } catch (err) {
      showToast(`TikTok publish failed: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Post to TikTok";
    }
  });

  // Instagram, Facebook, and Threads are published independently through their respective APIs.
  $("btnPostIG").addEventListener("click", async () => {
    if (!state.selectedProduct) return;
    const mode = $("igPostMode")?.value || "photo";
    const btn = $("btnPostIG");
    btn.disabled = true;
    btn.textContent = mode === "photo" ? "Uploading IG Photo..." : "Uploading IG Reel...";
    try {
      const data = await api("/api/instagram/publish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          product_id: state.selectedProduct.id,
          media_type: mode,
          duration_seconds: 5,
        }),
      });
      showToast(data.message || "Published to Instagram!", "success");
    } catch (err) {
      showToast(`Instagram publish failed: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Post to Instagram";
    }
  });

  const bindMetaPublishButton = (buttonId, platform, label) => {
    $(buttonId).addEventListener("click", async () => {
      if (!state.selectedProduct) return;
      const btn = $(buttonId);
      btn.disabled = true;
      btn.textContent = `Publishing to ${label}...`;
      try {
        const data = await api(`/api/${platform}/publish`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ product_id: state.selectedProduct.id }),
        });
        showToast(data.message || `Published to ${label}.`, "success");
      } catch (err) {
        showToast(`${label} publish failed: ${err.message}`, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = `Post to ${label === "Facebook Page" ? "Facebook Page" : "Threads"}`;
      }
    });
  };
  bindMetaPublishButton("btnPostFacebook", "facebook", "Facebook Page");
  bindMetaPublishButton("btnPostThreads", "threads", "Threads");

  $("btnPostYouTube").addEventListener("click", async () => {
    if (!state.selectedProduct) return;
    const btn = $("btnPostYouTube");
    btn.disabled = true;
    btn.textContent = "Uploading YouTube Video...";
    try {
      const data = await api("/api/youtube/publish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ product_id: state.selectedProduct.id }),
      });
      showToast(`Uploaded to YouTube: ${data.video_url}`, "success");
    } catch (err) {
      showToast(`YouTube upload failed: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Post to YouTube";
    }
  });

  // Push to Sheet Modal
  $("btnPushSheet").addEventListener("click", () => {
    if (!state.selectedProduct) return;
    $("chkOverwriteOriginal").checked = false;
    $("pushSheetModal").classList.remove("hidden");
  });
  $("closePushModal").addEventListener("click", () => $("pushSheetModal").classList.add("hidden"));
  $("cancelPushModal").addEventListener("click", () => $("pushSheetModal").classList.add("hidden"));
  $("confirmPushSheet").addEventListener("click", async () => {
    if (!state.selectedProduct) return;
    const overwrite = $("chkOverwriteOriginal").checked;
    try {
      const data = await api(`/api/products/${state.selectedProduct.id}/push-sheet`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ overwrite_original: overwrite }),
      });
      $("pushSheetModal").classList.add("hidden");
      showToast(data.message, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

(async function init() {
  wireEvents();
  const params = new URLSearchParams(window.location.search);
  if (params.get("tiktok") === "connected") {
    showToast("TikTok connected successfully! Creator profile loaded.", "success");
    window.history.replaceState({}, document.title, window.location.pathname);
  } else if (params.get("tiktok") === "error") {
    showToast(`TikTok authorization error: ${params.get("msg") || "unknown"}`, "error");
    window.history.replaceState({}, document.title, window.location.pathname);
  }
  await loadStatus();
  await loadProducts();
  if (state.products.length) {
    await selectProduct(state.products[0].id);
  }
})();
