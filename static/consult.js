(() => {
  const statusElement = document.getElementById("consult-status");
  const mapElement = document.getElementById("map");
  const resultsElement = document.getElementById("facility-results");
  const locationInput = document.getElementById("location-query");
  const currentLocationButton = document.getElementById("current-location");
  const manualSearchButton = document.getElementById("manual-search");
  const state = {
    map: null,
    facilities: [],
    markers: [],
    centerMarker: null,
    center: null,
    busy: false,
    cache: new Map(),
    manualSearchTimer: null,
  };
  const CACHE_TTL = 5 * 60 * 1000;
  const SEARCH_RADIUS_METERS = 15000;

  function closeSidebar() {
    document.getElementById("consult-sidebar").classList.remove("open");
    document.getElementById("consult-sidebar-scrim").classList.remove("visible");
  }

  document.getElementById("consult-menu-button").addEventListener("click", () => {
    document.getElementById("consult-sidebar").classList.add("open");
    document.getElementById("consult-sidebar-scrim").classList.add("visible");
  });
  document.getElementById("consult-sidebar-close").addEventListener("click", closeSidebar);
  document.getElementById("consult-sidebar-scrim").addEventListener("click", closeSidebar);

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (character) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    })[character]);
  }

  function status(message) {
    statusElement.textContent = message;
  }

  function setBusy(busy) {
    state.busy = busy;
    currentLocationButton.disabled = busy;
    manualSearchButton.disabled = busy;
    locationInput.disabled = busy;
  }

  async function postJson(url, body) {
    const response = await fetch(url, {
      method: "POST",
      credentials: "omit",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await response.json();
    if (!response.ok) {
      throw new Error(payload.detail || `Search failed (${response.status}).`);
    }
    return payload;
  }

  function cacheGet(key) {
    const entry = state.cache.get(key);
    if (!entry || Date.now() - entry.savedAt > CACHE_TTL) {
      state.cache.delete(key);
      return null;
    }
    return entry.value;
  }

  function cacheSet(key, value) {
    if (state.cache.size >= 50) {
      state.cache.delete(state.cache.keys().next().value);
    }
    state.cache.set(key, { value, savedAt: Date.now() });
  }

  function distanceKm(from, to) {
    if (!from || !to) return null;
    const radians = (degrees) => degrees * Math.PI / 180;
    const dLat = radians(to.lat - from.lat);
    const dLon = radians(to.lon - from.lon);
    const a = Math.sin(dLat / 2) ** 2 +
      Math.cos(radians(from.lat)) * Math.cos(radians(to.lat)) *
      Math.sin(dLon / 2) ** 2;
    return 6371 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  }

  function safeHttpUrl(value) {
    if (!value || value === "Not available") return null;
    try {
      const url = new URL(value);
      return ["http:", "https:"].includes(url.protocol) ? url.href : null;
    } catch {
      return null;
    }
  }

  function directionsUrl(facility) {
    const params = new URLSearchParams({
      api: "1",
      destination: `${facility.lat},${facility.lon}`,
    });
    return `https://www.google.com/maps/dir/?${params.toString()}`;
  }

  function osmObjectUrl(facility) {
    return safeHttpUrl(facility.osm_url);
  }

  function sortFacilitiesByDistance(facilities) {
    return [...facilities].sort((a, b) => {
      const aDistance = distanceKm(state.center, a);
      const bDistance = distanceKm(state.center, b);
      const distanceOrder = (aDistance ?? Number.POSITIVE_INFINITY) -
        (bDistance ?? Number.POSITIVE_INFINITY);
      return distanceOrder || String(a.id).localeCompare(String(b.id));
    });
  }

  function isHospital(facility) {
    return ["hospital"].includes(String(facility.category || "").toLowerCase());
  }

  function getVisibleFacilities() {
    const sorted = sortFacilitiesByDistance(state.facilities);
    if (document.querySelector('input[name="facility-filter"]:checked')?.value === "all") {
      return { facilities: sorted, fallback: false, hospitalsOnly: false };
    }

    const specialtyFacilities = sorted.filter((facility) => facility.respiratory_match);
    if (specialtyFacilities.length > 0 || sorted.length === 0) {
      return { facilities: specialtyFacilities, fallback: false, hospitalsOnly: false };
    }

    const hospitals = sorted.filter(isHospital);
    return {
      facilities: hospitals.length > 0 ? hospitals : sorted,
      fallback: true,
      hospitalsOnly: hospitals.length > 0,
    };
  }

  function fallbackNotice(hospitalsOnly) {
    if (hospitalsOnly) {
      return `<div class="notice notice-amber">No facilities explicitly tagged as chest/pulmonary-only found within 15 km on OpenStreetMap—showing the nearest general hospitals below. OSM specialty and department details are shown only when the corresponding tags are present; call ahead to confirm services.</div>`;
    }
    return `<div class="notice notice-amber">No facilities explicitly tagged as chest/pulmonary-only or hospitals were found within 15 km on OpenStreetMap—showing the nearest listed clinics and doctors. OSM tags do not confirm services; call ahead.</div>`;
  }

  function clearFacilityMarkers() {
    for (const marker of state.markers) marker.remove();
    state.markers = [];
  }

  function renderFacilities() {
    clearFacilityMarkers();
    const visible = getVisibleFacilities();
    const facilities = visible.facilities;
    const notice = visible.fallback ? fallbackNotice(visible.hospitalsOnly) : "";
    if (facilities.length === 0) {
      resultsElement.innerHTML = `${notice}<p class="muted small">No OpenStreetMap hospital, clinic, or doctor listings were found within 15 km. Try a different city or location.</p>`;
      return;
    }

    resultsElement.innerHTML = `${notice}${facilities.map((facility, index) => {
      const distance = distanceKm(state.center, facility);
      const distanceLabel = distance === null
        ? "Not available"
        : `${distance.toFixed(2)} km (straight-line estimate)`;
      const phone = facility.phone || "Not available";
      const website = safeHttpUrl(facility.website);
      const osmUrl = osmObjectUrl(facility);
      return `<article class="facility-card" data-place-index="${index}" tabindex="0">
        <div class="card-heading">
          <h3>${escapeHtml(facility.name || "Not available")}</h3>
          <span class="badge badge-neutral">${escapeHtml(facility.category || "Not available")}</span>
        </div>
        ${facility.respiratory_match ? `<p><span class="badge badge-respiratory">OSM tags mention chest/respiratory care</span></p>` : ""}
        <p class="muted small">${escapeHtml(facility.address || "Not available")}</p>
        <p class="muted small"><strong>Distance:</strong> ${escapeHtml(distanceLabel)}</p>
        <p class="muted small"><strong>OSM healthcare:speciality:</strong> ${escapeHtml(facility.healthcare_speciality || "Not available")}</p>
        <p class="muted small"><strong>OSM department:</strong> ${escapeHtml(facility.department || "Not available")}</p>
        <p class="muted small"><strong>Phone:</strong> ${phone !== "Not available" ? `<a href="tel:${escapeHtml(phone)}">${escapeHtml(phone)}</a>` : "Not available"}</p>
        <p class="muted small"><strong>Website:</strong> ${website ? `<a href="${escapeHtml(website)}" target="_blank" rel="noopener noreferrer">${escapeHtml(website)}</a>` : "Not available"}</p>
        <div class="facility-actions">
          <a class="button button-secondary" href="${escapeHtml(directionsUrl(facility))}" target="_blank" rel="noopener noreferrer">Directions</a>
          ${osmUrl ? `<a class="button button-secondary" href="${escapeHtml(osmUrl)}" target="_blank" rel="noopener noreferrer">OpenStreetMap listing</a>` : ""}
          ${phone !== "Not available" ? `<a class="button button-secondary" href="tel:${escapeHtml(phone)}">Call</a>` : ""}
        </div>
      </article>`;
    }).join("")}`;

    facilities.forEach((facility, index) => {
      const distance = distanceKm(state.center, facility) ?? 0;
      const marker = L.marker([facility.lat, facility.lon], {
        zIndexOffset: Math.round(1000 - distance * 10),
      }).addTo(state.map);
      marker.bindPopup(
        `<strong>${escapeHtml(facility.name || "Not available")}</strong><br>${escapeHtml(facility.category || "Not available")}<br>OSM healthcare:speciality: ${escapeHtml(facility.healthcare_speciality || "Not available")}<br>${escapeHtml(facility.address || "Not available")}`,
      );
      marker.on("click", () => selectFacility(index));
      state.markers.push(marker);
    });

    resultsElement.querySelectorAll("[data-place-index]").forEach((card) => {
      card.addEventListener("click", (event) => {
        if (event.target.closest("a")) return;
        selectFacility(Number(card.dataset.placeIndex));
      });
      card.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          selectFacility(Number(card.dataset.placeIndex));
        }
      });
    });
  }

  function selectFacility(index) {
    const facility = getVisibleFacilities().facilities[index];
    if (!facility) return;
    state.map.panTo([facility.lat, facility.lon]);
    state.map.setZoom(Math.max(state.map.getZoom(), 15));
    resultsElement.querySelectorAll(".facility-card").forEach((card) => {
      card.classList.toggle("active", Number(card.dataset.placeIndex) === index);
    });
    state.markers[index]?.openPopup();
  }

  function setSearchCenter(center, title) {
    state.center = center;
    state.map.setView([center.lat, center.lon], 13);
    if (state.centerMarker) {
      state.centerMarker.setLatLng([center.lat, center.lon]);
      state.centerMarker.setPopupContent(escapeHtml(title));
    } else {
      state.centerMarker = L.circleMarker([center.lat, center.lon], {
        radius: 8,
        color: "#ffffff",
        weight: 2,
        fillColor: "#1d4ed8",
        fillOpacity: 1,
      }).addTo(state.map);
      state.centerMarker.bindPopup(escapeHtml(title));
    }
  }

  async function searchNearby(center) {
    if (state.busy) return;
    const cacheKey = `nearby:${center.lat.toFixed(4)}:${center.lon.toFixed(4)}:${SEARCH_RADIUS_METERS}`;
    setBusy(true);
    resultsElement.replaceChildren();
    status("Searching OpenStreetMap for nearby hospitals and respiratory care...");
    try {
      let payload = cacheGet(cacheKey);
      if (!payload) {
        payload = await postJson("/api/consult/nearby", {
          lat: center.lat,
          lon: center.lon,
          radius_m: SEARCH_RADIUS_METERS,
        });
        cacheSet(cacheKey, payload);
      }
      state.facilities = Array.isArray(payload.facilities) ? payload.facilities : [];
      renderFacilities();
      if (state.facilities.length === 0) {
        status("No facility listings were found within 15 km. Try a city or PIN search.");
      } else {
        const visible = getVisibleFacilities();
        status(
          visible.fallback
            ? `No explicit chest/respiratory specialty tags were found. Showing ${visible.facilities.length} nearest fallback listings within 15 km, sorted by straight-line distance.`
            : `Showing ${visible.facilities.length} of ${state.facilities.length} OpenStreetMap listings within 15 km, sorted by straight-line distance. Call ahead to confirm services.`,
        );
      }
    } catch (error) {
      state.facilities = [];
      renderFacilities();
      status(error.message || "OpenStreetMap facility search failed. Try again later.");
    } finally {
      setBusy(false);
    }
  }

  async function geocodeQuery(query) {
    const normalized = query.trim().replace(/\s+/g, " ").toLowerCase();
    const cacheKey = `geocode:${normalized}`;
    const cached = cacheGet(cacheKey);
    if (cached) return cached;
    const payload = await postJson("/api/consult/geocode", { query });
    cacheSet(cacheKey, payload);
    return payload;
  }

  async function searchManually() {
    const query = locationInput.value.trim();
    if (!query) {
      status("Enter a city or PIN code to search.");
      locationInput.focus();
      return;
    }
    if (state.busy) return;
    setBusy(true);
    resultsElement.replaceChildren();
    status("Finding that city or PIN with OpenStreetMap...");
    try {
      const payload = await geocodeQuery(query);
      if (!payload.location) {
        state.facilities = [];
        renderFacilities();
        status("OpenStreetMap could not find that city or PIN. Check the spelling and try again.");
        return;
      }
      const center = {
        lat: payload.location.lat,
        lon: payload.location.lon,
      };
      setSearchCenter(center, "Search area");
      setBusy(false);
      await searchNearby(center);
    } catch (error) {
      state.facilities = [];
      renderFacilities();
      status(error.message || "OpenStreetMap geocoding failed. Try again later.");
    } finally {
      setBusy(false);
    }
  }

  function debounceManualSearch() {
    clearTimeout(state.manualSearchTimer);
    state.manualSearchTimer = setTimeout(() => {
      state.manualSearchTimer = null;
      void searchManually();
    }, 300);
  }

  currentLocationButton.addEventListener("click", () => {
    if (state.busy) return;
    clearTimeout(state.manualSearchTimer);
    state.manualSearchTimer = null;
    if (!window.isSecureContext) {
      status("Location access requires the forwarded HTTPS Codespaces URL.");
      return;
    }
    if (!navigator.geolocation) {
      status("Browser location is unavailable. Enter a city or PIN code instead.");
      return;
    }
    setBusy(true);
    status("Waiting for your location permission...");
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        const center = { lat: coords.latitude, lon: coords.longitude };
        setSearchCenter(center, "Your current location (not saved)");
        setBusy(false);
        void searchNearby(center);
      },
      (error) => {
        setBusy(false);
        const messages = {
          1: "Location permission was denied. Allow location access in browser settings or search by city/PIN.",
          2: "Your device could not determine a location. Check device location services or search by city/PIN.",
          3: "The location request timed out. Try again or search by city/PIN.",
        };
        status(messages[error.code] || "Could not read your location. Search by city or PIN instead.");
      },
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 60000 },
    );
  });

  manualSearchButton.addEventListener("click", debounceManualSearch);
  locationInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      debounceManualSearch();
    }
  });
  document.querySelectorAll('input[name="facility-filter"]').forEach((input) => {
    input.addEventListener("change", () => {
      renderFacilities();
      const visible = getVisibleFacilities();
      status(
        visible.fallback
          ? `No explicit chest/respiratory specialty tags were found. Showing ${visible.facilities.length} nearest fallback listings within 15 km.`
          : `Showing ${visible.facilities.length} nearby listings, sorted by straight-line distance.`,
      );
    });
  });

  async function renderDirectory() {
    const container = document.getElementById("doctor-directory");
    try {
      const response = await fetch("/api/doctors", { credentials: "same-origin" });
      if (!response.ok) throw new Error(`Directory request failed (${response.status}).`);
      const doctors = await response.json();
      container.innerHTML = doctors.map((doctor) => `
        <article class="facility-card">
          <div class="card-heading"><h3>${escapeHtml(doctor.name)}</h3><span class="badge badge-neutral">${escapeHtml(doctor.specialty)}</span></div>
          <p class="muted small">${escapeHtml(doctor.qualification)} | ${escapeHtml(doctor.hospital)}</p>
          <p class="muted small">${escapeHtml(doctor.locality)}, ${escapeHtml(doctor.city)} | ${escapeHtml(doctor.experience_years)} years listed experience</p>
          <p class="muted small">Project-supplied, unverified entry; not confirmed as nearby or appropriate.</p>
          <a class="button button-secondary button-small" href="${escapeHtml(doctor.booking_url)}" target="_blank" rel="noopener noreferrer">Open Practo (general site)</a>
        </article>`).join("") || `<p class="muted small">No project directory entries are available.</p>`;
    } catch (error) {
      container.textContent = error.message || "Could not load project directory.";
    }
  }

  function initializeMap() {
    if (!window.L) {
      status("The OpenStreetMap viewer could not load. Check your internet connection and reload.");
      mapElement.textContent = "Map library unavailable.";
      return;
    }
    state.map = L.map(mapElement).setView([20, 0], 2);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
    }).addTo(state.map);
    status("Choose current location or search for a city or PIN to find nearby care.");
  }

  void renderDirectory();
  initializeMap();
})();
