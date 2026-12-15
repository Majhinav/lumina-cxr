(() => {
  const state = {
    csrfToken: "",
    user: null,
    scans: [],
    selectedFile: null,
    previewUrl: null,
    cameraStream: null,
    verificationRequestId: null,
    verificationScanId: null,
    toastTimer: null,
  };

  const byId = (id) => document.getElementById(id);
  const authShell = byId("auth-shell");
  const appShell = byId("app-shell");
  const authForm = byId("auth-form");
  const authError = byId("auth-error");
  const imageInput = byId("xray-file");
  const imagePreview = byId("image-preview");
  const analysisResult = byId("analysis-result");
  const views = ["overview", "analysis", "reports", "compare", "verification", "assistant"];

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (character) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    })[character]);
  }

  function displayDate(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
      return "Date not available";
    }
    return new Intl.DateTimeFormat(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(date);
  }

  function scoreValue(value) {
    const numeric = Number(value);
    return Number.isFinite(numeric) ? Math.min(1, Math.max(0, numeric)) : 0;
  }

  function scoreMarkup(name, value) {
    const score = scoreValue(value);
    const percent = (score * 100).toFixed(1);
    const alertClass = /pneumonia/i.test(name) ? " alert" : "";
    return `<div class="score-row">
      <span>${escapeHtml(name)}</span>
      <span class="score-track" role="meter" aria-label="${escapeHtml(name)} uncalibrated model score" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${percent}">
        <span class="score-fill${alertClass}" style="display:block;width:${percent}%"></span>
      </span>
      <strong>${percent}%</strong>
    </div>`;
  }

  function badgeMarkup(label) {
    const normalized = String(label || "").toLowerCase();
    const kind = normalized === "normal"
      ? "badge-normal"
      : /pneumonia/.test(normalized)
        ? "badge-pneumonia"
        : "badge-neutral";
    return `<span class="badge ${kind}">${escapeHtml(label || "Not available")}</span>`;
  }

  function verificationBadge(status) {
    const allowed = new Set([
      "not_requested",
      "pending",
      "in_review",
      "verified_confirmed",
      "verified_overridden",
    ]);
    const safeStatus = allowed.has(status) ? status : "not_requested";
    const labels = {
      not_requested: "Not requested",
      pending: "Pending",
      in_review: "In review",
      verified_confirmed: "Clinician confirmed",
      verified_overridden: "Clinician override",
    };
    const label = labels[safeStatus];
    const kind = safeStatus !== "not_requested" ? `badge-${safeStatus}` : "badge-neutral";
    return `<span class="badge ${kind}">${escapeHtml(label)}</span>`;
  }

  function showToast(message) {
    const toast = byId("toast");
    toast.textContent = message;
    toast.classList.add("visible");
    window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => toast.classList.remove("visible"), 3200);
  }

  async function request(path, options = {}) {
    const headers = new Headers(options.headers || {});
    const method = (options.method || "GET").toUpperCase();
    if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
      headers.set("X-CSRF-Token", state.csrfToken);
      if (options.body && !(options.body instanceof FormData)) {
        headers.set("Content-Type", "application/json");
      }
    }
    const response = await fetch(path, {
      ...options,
      method,
      headers,
      credentials: "same-origin",
    });
    if (!response.ok) {
      let detail = `Request failed (${response.status}).`;
      try {
        const payload = await response.json();
        if (typeof payload.detail === "string") {
          detail = payload.detail;
        } else if (Array.isArray(payload.detail)) {
          detail = payload.detail.map((item) => item.msg).join(" ");
        }
      } catch {
        // Keep the HTTP status message when the response is not JSON.
      }
      throw new Error(detail);
    }
    if (response.status === 204) {
      return null;
    }
    return response.headers.get("content-type")?.includes("application/json")
      ? response.json()
      : response;
  }

  function setAuthMode(mode) {
    const registering = mode === "register";
    byId("auth-title").textContent = registering ? "Create your account" : "Welcome back";
    byId("name-field").hidden = !registering;
    byId("auth-name").required = registering;
    byId("auth-password").minLength = registering ? 12 : 1;
    byId("auth-password").autocomplete = registering ? "new-password" : "current-password";
    byId("auth-submit").textContent = registering ? "Create account" : "Sign in";
    byId("auth-switch-label").textContent = registering ? "Already have an account?" : "New to Lumina?";
    byId("auth-switch").textContent = registering ? "Sign in" : "Create an account";
    authForm.dataset.mode = mode;
    authError.textContent = "";
  }

  function showWorkspace(user) {
    state.user = user;
    authShell.hidden = true;
    appShell.hidden = false;
    const name = user.name || user.email || "Your account";
    byId("user-name").textContent = name;
    byId("user-avatar").textContent = name.trim().charAt(0).toUpperCase() || "U";
    byId("welcome-title").textContent = `Welcome, ${name.split(/\s+/)[0]}`;
    void refreshScans();
    const requestedView = new URLSearchParams(window.location.search).get("view");
    showView(views.includes(requestedView) ? requestedView : "overview");
  }

  async function initialize() {
    try {
      const csrf = await fetch("/api/auth/csrf", { credentials: "same-origin" });
      if (!csrf.ok) {
        throw new Error(`Could not initialize secure session (${csrf.status}).`);
      }
      state.csrfToken = (await csrf.json()).csrf_token;
      const response = await fetch("/api/auth/me", { credentials: "same-origin" });
      if (response.ok) {
        showWorkspace(await response.json());
      } else {
        setAuthMode("login");
        authShell.hidden = false;
      }
    } catch (error) {
      authShell.hidden = false;
      authError.textContent = error.message || "Could not connect to the app.";
    }
  }

  authForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    authError.textContent = "";
    const registering = authForm.dataset.mode === "register";
    const payload = {
      email: byId("auth-email").value.trim(),
      password: byId("auth-password").value,
    };
    if (registering) {
      payload.name = byId("auth-name").value.trim();
    }
    byId("auth-submit").disabled = true;
    try {
      const result = await request(
        registering ? "/api/auth/register" : "/api/auth/login",
        { method: "POST", body: JSON.stringify(payload) },
      );
      state.csrfToken = result.csrf_token;
      showWorkspace(result.user);
    } catch (error) {
      authError.textContent = error.message;
    } finally {
      byId("auth-submit").disabled = false;
    }
  });

  byId("auth-switch").addEventListener("click", () => {
    setAuthMode(authForm.dataset.mode === "register" ? "login" : "register");
  });

  byId("logout-button").addEventListener("click", async () => {
    try {
      await request("/api/auth/logout", { method: "POST" });
      window.location.reload();
    } catch (error) {
      showToast(error.message);
    }
  });

  function closeSidebar() {
    byId("sidebar").classList.remove("open");
    byId("sidebar-scrim").classList.remove("visible");
  }

  byId("menu-button").addEventListener("click", () => {
    byId("sidebar").classList.add("open");
    byId("sidebar-scrim").classList.add("visible");
  });
  byId("sidebar-close").addEventListener("click", closeSidebar);
  byId("sidebar-scrim").addEventListener("click", closeSidebar);

  function showView(name) {
    if (!views.includes(name)) {
      return;
    }
    for (const view of views) {
      byId(`view-${view}`).hidden = view !== name;
    }
    document.querySelectorAll(".sidebar-nav [data-view]").forEach((button) => {
      button.classList.toggle("active", button.dataset.view === name);
    });
    const pageNames = {
      overview: "Overview",
      analysis: "New X-ray Analysis",
      reports: "My Reports",
      compare: "Compare Scans",
      verification: "Get Instant Verification",
      assistant: "Chest Health Assistant",
    };
    byId("page-title").textContent = pageNames[name];
    closeSidebar();
    if (name === "reports") {
      renderReports();
    } else if (name === "compare") {
      renderCompare();
    } else if (name === "verification") {
      renderVerification();
    }
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  document.querySelectorAll("[data-view]").forEach((button) => {
    button.addEventListener("click", () => showView(button.dataset.view));
  });
  document.querySelectorAll("[data-open-view]").forEach((button) => {
    button.addEventListener("click", () => showView(button.dataset.openView));
  });

  async function refreshScans() {
    try {
      state.scans = await request("/api/scans");
      updateOverview();
      renderReports();
      renderCompare();
      renderVerification();
    } catch (error) {
      showToast(error.message);
    }
  }

  function updateOverview() {
    byId("total-scans").textContent = String(state.scans.length);
    byId("pending-reviews").textContent = String(
      state.scans.filter((scan) => ["pending", "in_review"].includes(scan.verification_status)).length,
    );
    const latest = state.scans[0];
    if (!latest) {
      byId("latest-label").textContent = "No scans yet";
      byId("latest-date").textContent = "Upload an X-ray to get started.";
      byId("latest-badge").className = "badge badge-neutral";
      byId("latest-badge").textContent = "-";
      byId("latest-verification").textContent = "";
      return;
    }
    byId("latest-label").textContent = latest.prediction;
    byId("latest-date").textContent = displayDate(latest.created_at);
    byId("latest-badge").outerHTML = badgeMarkup(latest.prediction);
    byId("latest-verification").innerHTML =
      `Review: ${verificationBadge(latest.verification_status)}`;
  }

  function currentCity() {
    return byId("scan-city").value === "Other"
      ? byId("other-city").value.trim()
      : byId("scan-city").value;
  }

  byId("scan-city").addEventListener("change", () => {
    byId("other-city-field").hidden = byId("scan-city").value !== "Other";
  });

  function setSelectedFile(file) {
    if (!file) {
      return;
    }
    if (state.previewUrl) {
      URL.revokeObjectURL(state.previewUrl);
    }
    state.selectedFile = file;
    state.previewUrl = URL.createObjectURL(file);
    imagePreview.src = state.previewUrl;
    imagePreview.hidden = false;
    byId("preview-empty").hidden = true;
    byId("selected-file-name").textContent = `${file.name} | ${(file.size / (1024 * 1024)).toFixed(2)} MiB`;
    byId("analyze-button").disabled = false;
    byId("analysis-error").textContent = "";
    analysisResult.hidden = true;
  }

  imageInput.addEventListener("change", () => setSelectedFile(imageInput.files?.[0]));
  const dropZone = byId("drop-zone");
  dropZone.addEventListener("dragover", (event) => {
    event.preventDefault();
    dropZone.classList.add("dragging");
  });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragging"));
  dropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropZone.classList.remove("dragging");
    setSelectedFile(event.dataTransfer?.files?.[0]);
  });

  async function stopCamera() {
    if (state.cameraStream) {
      state.cameraStream.getTracks().forEach((track) => track.stop());
      state.cameraStream = null;
    }
    byId("camera-video").srcObject = null;
    byId("camera-capture").disabled = true;
  }

  byId("camera-open").addEventListener("click", async () => {
    byId("camera-error").textContent = "";
    if (!navigator.mediaDevices?.getUserMedia) {
      byId("camera-error").textContent = "Camera access is not available in this browser or connection.";
      return;
    }
    try {
      state.cameraStream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: "environment" } },
      });
      byId("camera-video").srcObject = state.cameraStream;
      byId("camera-dialog").showModal();
      byId("camera-capture").disabled = false;
    } catch (error) {
      byId("camera-error").textContent = error.name === "NotAllowedError"
        ? "Camera permission was denied. You can upload an image instead."
        : "Could not start the camera. You can upload an image instead.";
    }
  });

  async function closeCamera() {
    await stopCamera();
    if (byId("camera-dialog").open) {
      byId("camera-dialog").close();
    }
  }

  byId("camera-close").addEventListener("click", closeCamera);
  byId("camera-cancel").addEventListener("click", closeCamera);
  byId("camera-dialog").addEventListener("close", stopCamera);
  byId("camera-capture").addEventListener("click", () => {
    const video = byId("camera-video");
    const canvas = byId("camera-canvas");
    if (!video.videoWidth || !video.videoHeight) {
      byId("camera-error").textContent = "The camera image is not ready yet.";
      return;
    }
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0);
    canvas.toBlob(async (blob) => {
      if (!blob) {
        byId("camera-error").textContent = "Could not capture the image.";
        return;
      }
      setSelectedFile(new File([blob], "camera-xray.png", { type: "image/png" }));
      await closeCamera();
      showView("analysis");
    }, "image/png");
  });

  async function analyzeImage() {
    if (!state.selectedFile) {
      return;
    }
    byId("analysis-error").textContent = "";
    byId("analyze-button").disabled = true;
    byId("analysis-loading").hidden = false;
    analysisResult.hidden = true;
    const formData = new FormData();
    formData.append("file", state.selectedFile, state.selectedFile.name);
    formData.append("user_city", currentCity());
    try {
      const scan = await request("/api/scans", { method: "POST", body: formData });
      renderAnalysisResult(scan);
      analysisResult.hidden = false;
      await refreshScans();
    } catch (error) {
      byId("analysis-error").textContent = error.message;
    } finally {
      byId("analysis-loading").hidden = true;
      byId("analyze-button").disabled = false;
    }
  }
  byId("analyze-button").addEventListener("click", analyzeImage);

  function renderDoctors(doctors) {
    if (!Array.isArray(doctors) || doctors.length === 0) {
      return `<p class="muted small">No matching project directory entries. You can search nearby care centers.</p>`;
    }
    return `<div class="specialist-mini-list">${doctors.map((doctor) => `
      <div class="specialist-mini">
        <strong>${escapeHtml(doctor.name)}</strong>
        <p class="muted small">${escapeHtml(doctor.specialty)} | ${escapeHtml(doctor.hospital)}, ${escapeHtml(doctor.locality)}</p>
        <p class="muted small">Project-supplied, unverified listing. Confirm provider details and availability.</p>
        <a href="${escapeHtml(doctor.booking_url)}" target="_blank" rel="noopener noreferrer">Open Practo (general site)</a>
      </div>`).join("")}</div>`;
  }

  function renderAnalysisResult(scan) {
    const scores = scan.scores || {};
    const condition = scan.findings?.condition || {};
    const emergency = scan.findings?.emergency_guidance || {};
    const pneumoniaGuidance = scan.findings?.pneumonia_guidance || {};
    const doctors = pneumoniaGuidance.doctors || [];
    const warnings = Array.isArray(scan.warnings) ? scan.warnings : [];
    const sourceUrl = condition.source_url || "https://www.cdc.gov/pneumonia/about/index.html";
    const showSpecialistActions = Boolean(pneumoniaGuidance.urgent);
    const actionNoticeClass = condition.show_specialist_directory ||
      condition.show_verification_option ? "notice-amber" : "";
    const resultActions = `
      ${showSpecialistActions
        ? `<a class="button button-primary" href="/consult?focus=respiratory">Consult Nearby Chest Hospital</a>`
        : `<a class="button button-secondary" href="/consult?focus=respiratory">Consult nearby specialist</a>`}
      <a class="button button-secondary" href="/api/scans/${escapeHtml(scan.id)}/report.pdf">Download PDF report</a>
      ${condition.show_verification_option
        ? `<a class="button button-secondary" href="/api/scans/${escapeHtml(scan.id)}/verification-packet.pdf">Download Clinical Verification Packet</a>`
        : ""}
      <button class="button button-secondary" data-result-verify="${escapeHtml(scan.id)}" type="button">Get Instant Verification</button>
      <button class="button button-primary" data-result-assistant type="button">Ask Health Assistant</button>`;
    analysisResult.innerHTML = `
      <article class="card result-card">
        <div class="result-overview">
          <div>
            <p class="eyebrow">SCREENING RESULT</p>
            <h2>${escapeHtml(scan.prediction)} model class</h2>
            <p class="muted small">Examination time: ${escapeHtml(displayDate(scan.created_at))}</p>
          </div>
          ${badgeMarkup(scan.prediction)}
        </div>
        <div class="score-list">
          ${Object.entries(scores).map(([name, value]) => scoreMarkup(name, value)).join("")}
        </div>
        <p class="result-disclaimer">Scores are uncalibrated AI screening indicators, not confirmed probabilities, a diagnosis, or a replacement for clinician review.</p>
        ${warnings.map((warning) => `<p class="muted small">${escapeHtml(warning)}</p>`).join("")}
      </article>
      <article class="card result-card">
        <p class="eyebrow">PATIENT GUIDANCE</p>
        <h2>${escapeHtml(condition.result_message || "Screening context")}</h2>
        <div class="notice ${actionNoticeClass}">
          <strong>${escapeHtml(condition.action_title || "Routine follow-up")}</strong>
          <p>Top-class score tier: ${escapeHtml(condition.score_tier || "Not available")}.</p>
          <p>${escapeHtml(condition.action_guidance || "Discuss symptoms or concerns with a qualified clinician.")}</p>
        </div>
        <div class="guidance-grid">
          <div class="guidance-block"><strong>What this means</strong><p class="muted small">${escapeHtml(condition.plain_language_meaning)}</p></div>
          <div class="guidance-block"><strong>Symptoms to discuss</strong><p class="muted small">${escapeHtml(condition.common_symptoms)}</p></div>
          <div class="guidance-block"><strong>When to seek care</strong><p class="muted small">${escapeHtml(condition.when_to_seek_care)}</p></div>
          <div class="guidance-block"><strong>Clinical review</strong><p class="muted small">${escapeHtml(condition.specialist_type)} <a href="${escapeHtml(sourceUrl)}" target="_blank" rel="noopener noreferrer">Source</a></p></div>
        </div>
        <div class="notice notice-red"><strong>${escapeHtml(emergency.title || "Emergency warning signs")}.</strong> ${escapeHtml(emergency.message || "Seek emergency care for severe symptoms.")} <a href="tel:112">Call 112 in India</a> or your local emergency number.</div>
        ${showSpecialistActions ? `<h3>Project directory matches</h3>${renderDoctors(doctors)}` : ""}
        <div class="action-row">${resultActions}</div>
      </article>`;
    analysisResult.querySelector("[data-result-verify]")?.addEventListener("click", (event) => {
      showView("verification");
      byId("verification-scan").value = event.currentTarget.dataset.resultVerify;
      renderVerification();
    });
    analysisResult.querySelector("[data-result-assistant]")?.addEventListener("click", () => {
      showView("assistant");
      showAssistantAnswer("score");
    });
  }

  function filteredScans() {
    const query = byId("report-search").value.trim().toLowerCase();
    const from = byId("date-from").value;
    const to = byId("date-to").value;
    return state.scans.filter((scan) => {
      const date = new Date(scan.created_at);
      const dateOnly = Number.isNaN(date.getTime()) ? "" : date.toISOString().slice(0, 10);
      const matchesText = !query ||
        scan.prediction?.toLowerCase().includes(query) ||
        scan.original_filename?.toLowerCase().includes(query);
      return matchesText && (!from || dateOnly >= from) && (!to || dateOnly <= to);
    });
  }

  function renderReports() {
    const container = byId("reports-list");
    const scans = filteredScans();
    container.innerHTML = scans.map((scan) => `
      <article class="card report-card">
        <div class="report-thumb"><img loading="lazy" src="${escapeHtml(scan.image_url)}" alt="Saved X-ray thumbnail"></div>
        <div class="report-card-body">
          <div class="card-heading"><h3>${escapeHtml(scan.prediction)} model class</h3>${badgeMarkup(scan.prediction)}</div>
          <p class="muted small">${escapeHtml(displayDate(scan.created_at))}</p>
          <p class="muted small">${escapeHtml(scan.original_filename)}</p>
          <p>${verificationBadge(scan.verification_status)}</p>
          <div class="action-row">
            <a class="button button-secondary button-small" href="${escapeHtml(scan.image_url)}" target="_blank" rel="noopener">View image</a>
            <a class="button button-secondary button-small" href="/api/scans/${escapeHtml(scan.id)}/report.pdf">PDF report</a>
            <button class="button button-secondary button-small" data-verify-scan="${escapeHtml(scan.id)}" type="button">Verification</button>
            <button class="button button-secondary button-small" data-delete-scan="${escapeHtml(scan.id)}" type="button">Delete</button>
          </div>
        </div>
      </article>`).join("");
    byId("reports-empty").hidden = scans.length !== 0;
    container.querySelectorAll("[data-delete-scan]").forEach((button) => {
      button.addEventListener("click", () => deleteScan(button.dataset.deleteScan));
    });
    container.querySelectorAll("[data-verify-scan]").forEach((button) => {
      button.addEventListener("click", () => {
        showView("verification");
        byId("verification-scan").value = button.dataset.verifyScan;
        renderVerification();
      });
    });
  }

  async function deleteScan(scanId) {
    if (!window.confirm("Delete this scan and its locally stored image? This cannot be undone.")) {
      return;
    }
    try {
      await request(`/api/scans/${encodeURIComponent(scanId)}`, { method: "DELETE" });
      state.scans = state.scans.filter((scan) => scan.id !== scanId);
      updateOverview();
      renderReports();
      renderCompare();
      renderVerification();
      showToast("Scan deleted.");
    } catch (error) {
      showToast(error.message);
    }
  }

  function renderCompare() {
    const first = byId("compare-first");
    const second = byId("compare-second");
    const priorFirst = first.value;
    const priorSecond = second.value;
    const options = state.scans.map((scan) =>
      `<option value="${escapeHtml(scan.id)}">${escapeHtml(scan.prediction)} | ${escapeHtml(displayDate(scan.created_at))}</option>`,
    ).join("");
    first.innerHTML = options;
    second.innerHTML = options;
    if (state.scans.some((scan) => scan.id === priorFirst)) first.value = priorFirst;
    if (state.scans.some((scan) => scan.id === priorSecond)) second.value = priorSecond;
    if (!second.value && state.scans.length > 1) second.value = state.scans[1].id;
    byId("compare-empty").hidden = state.scans.length >= 2;
    const scans = [state.scans.find((scan) => scan.id === first.value), state.scans.find((scan) => scan.id === second.value)];
    byId("compare-results").innerHTML = state.scans.length < 2 ? "" : scans.map((scan) => {
      if (!scan) return "";
      const condition = scan.findings?.condition || {};
      return `<article class="card compare-card">
        <div class="card-heading"><h2>${escapeHtml(scan.prediction)} model class</h2>${badgeMarkup(scan.prediction)}</div>
        <p class="muted small">${escapeHtml(displayDate(scan.created_at))}</p>
        <img src="${escapeHtml(scan.image_url)}" alt="X-ray from ${escapeHtml(displayDate(scan.created_at))}">
        ${Object.entries(scan.scores || {}).map(([name, value]) => scoreMarkup(name, value)).join("")}
        <p class="muted small">${escapeHtml(condition.plain_language_meaning)}</p>
      </article>`;
    }).join("");
  }
  byId("compare-first").addEventListener("change", renderCompare);
  byId("compare-second").addEventListener("change", renderCompare);

  async function loadVerificationRecord(scanId) {
    state.verificationRequestId = null;
    state.verificationScanId = scanId;
    if (!scanId) return;
    try {
      const records = await request(`/api/scans/${encodeURIComponent(scanId)}/verification-requests`);
      const latest = records[0];
      if (latest) {
        state.verificationRequestId = latest.id;
        if (latest.external_report) {
          byId("verification-note").value = latest.external_report;
        }
      }
    } catch (error) {
      showToast(error.message);
    }
  }

  function renderVerification() {
    const select = byId("verification-scan");
    const previous = select.value;
    select.innerHTML = state.scans.map((scan) =>
      `<option value="${escapeHtml(scan.id)}">${escapeHtml(scan.prediction)} | ${escapeHtml(displayDate(scan.created_at))}</option>`,
    ).join("");
    if (state.scans.some((scan) => scan.id === previous)) select.value = previous;
    const scan = state.scans.find((item) => item.id === select.value);
    const preview = byId("verification-preview");
    if (!scan) {
      state.verificationRequestId = null;
      state.verificationScanId = null;
      preview.innerHTML = `<p class="muted">Analyze an X-ray to prepare a verification packet.</p>`;
      byId("verification-tracker").hidden = true;
      byId("verification-pdf").disabled = true;
      byId("verification-request").disabled = true;
      byId("verification-note-field").hidden = true;
      byId("verification-note-submit").hidden = true;
      return;
    }
    byId("verification-pdf").disabled = false;
    byId("verification-request").disabled = false;
    const condition = scan.findings?.condition || {};
    preview.innerHTML = `<img src="${escapeHtml(scan.image_url)}" alt="Selected X-ray for clinical review">
      <div><p class="eyebrow">SELECTED SCAN</p><h2>${escapeHtml(scan.prediction)} model class</h2>
      <p class="muted small">${escapeHtml(displayDate(scan.created_at))}</p>
      <p class="muted small">${escapeHtml(condition.plain_language_meaning)}</p>
      <p>${verificationBadge(scan.verification_status)}</p>
      <p class="muted small">The packet includes the original image, model class, scores, and clinical disclaimer.</p></div>`;
    const status = scan.verification_status || "not_requested";
    const tracker = byId("verification-tracker");
    tracker.hidden = status === "not_requested";
    tracker.innerHTML = `<strong>Review status</strong><p>${verificationBadge(status)}</p>
      ${state.verificationScanId === scan.id && state.verificationRequestId ? `<p class="muted small">Request ID: <code>${escapeHtml(state.verificationRequestId)}</code></p>` : ""}
      <p class="muted small">Verified badges can only be set by the configured reviewer workflow. This app cannot independently verify reviewer qualifications or provide clinical review.</p>`;
    const canSubmitNote = state.verificationScanId === scan.id &&
      state.verificationRequestId &&
      ["pending", "in_review"].includes(status);
    byId("verification-note-field").hidden = !canSubmitNote;
    byId("verification-note-submit").hidden = !canSubmitNote;
    if (state.verificationScanId !== scan.id) {
      void loadVerificationRecord(scan.id).then(renderVerification);
    }
  }

  byId("verification-scan").addEventListener("change", () => {
    byId("verification-note").value = "";
    state.verificationRequestId = null;
    state.verificationScanId = null;
    renderVerification();
  });
  byId("verification-pdf").addEventListener("click", () => {
    const scan = state.scans.find((item) => item.id === byId("verification-scan").value);
    if (scan) window.location.assign(`/api/scans/${encodeURIComponent(scan.id)}/verification-packet.pdf`);
  });
  byId("verification-request").addEventListener("click", async () => {
    const scanId = byId("verification-scan").value;
    if (!scanId) return;
    try {
      const response = await request(`/api/scans/${encodeURIComponent(scanId)}/verification-requests`, { method: "POST" });
      state.verificationRequestId = response.id;
      state.verificationScanId = scanId;
      const scan = state.scans.find((item) => item.id === scanId);
      if (scan) scan.verification_status = response.status;
      updateOverview();
      renderVerification();
      showToast(response.status === "pending"
        ? "Review request logged as pending. The app does not provide clinician review."
        : `Existing review request is ${response.status.replace("_", " ")}.`);
    } catch (error) {
      showToast(error.message);
    }
  });
  byId("verification-note-submit").addEventListener("click", async () => {
    const note = byId("verification-note").value.trim();
    if (!state.verificationRequestId || note.length < 10) {
      showToast("Enter at least 10 characters from an external clinician note.");
      return;
    }
    try {
      const result = await request(
        `/api/verification-requests/${encodeURIComponent(state.verificationRequestId)}/notes`,
        { method: "POST", body: JSON.stringify({ external_report: note }) },
      );
      const scan = state.scans.find((item) => item.id === byId("verification-scan").value);
      if (scan) scan.verification_status = result.status;
      updateOverview();
      renderVerification();
      showToast("Note saved as user-submitted; it has not been independently verified.");
    } catch (error) {
      showToast(error.message);
    }
  });

  const assistantAnswers = {
    score: `<p>These are model scores, not calibrated probabilities or a diagnosis. A lower score does not rule out disease. Ask a qualified clinician to interpret the original image with symptoms and medical history.</p><a href="https://www.radiologyinfo.org/en/info/chestrad" target="_blank" rel="noopener noreferrer">Learn about chest X-rays</a>`,
    symptoms: `<p>Symptoms to discuss can include cough, fever or chills, shortness of breath, chest pain when breathing or coughing, and fatigue. Symptoms vary. A clinician can advise what matters for your situation.</p><a href="https://www.cdc.gov/pneumonia/about/index.html" target="_blank" rel="noopener noreferrer">CDC: About pneumonia</a>`,
    xray: `<p>Bring the original image and any radiology report. Note symptoms, when they began, relevant medical history, medicines, and allergies. The clinician can explain appropriate follow-up.</p>`,
    emergency: `<p>Seek emergency help immediately for severe difficulty breathing, bluish lips or skin, sudden confusion, or chest pain. Do not use this app to assess an emergency.</p><a href="tel:112">Call 112 in India</a> or your local emergency number.`,
  };
  function showAssistantAnswer(question) {
    byId("assistant-answer").innerHTML = assistantAnswers[question] || "";
  }
  document.querySelectorAll("[data-question]").forEach((button) => {
    button.addEventListener("click", () => showAssistantAnswer(button.dataset.question));
  });

  for (const id of ["report-search", "date-from", "date-to"]) {
    byId(id).addEventListener("input", renderReports);
    byId(id).addEventListener("change", renderReports);
  }
  setAuthMode("login");
  void initialize();
})();
