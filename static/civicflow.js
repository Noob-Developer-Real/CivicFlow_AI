function readCookie(name) {
  return document.cookie.split("; ").find((item) => item.startsWith(`${name}=`))?.split("=")[1] || "";
}
const csrfToken = document.querySelector('[name="csrfmiddlewaretoken"]')?.value || decodeURIComponent(readCookie("csrftoken"));

let toastTimer;
function notify(text) {
  const toast = document.getElementById("toast");
  if (!toast) return;
  toast.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.textContent = ""; }, 6000);
}

async function whileBusy(button, task) {
  if (button) { button.disabled = true; button.setAttribute("aria-busy", "true"); }
  try { return await task(); }
  finally { if (button) { button.disabled = false; button.removeAttribute("aria-busy"); } }
}

const navToggle = document.querySelector("[data-nav-toggle]");
navToggle?.addEventListener("click", () => {
  const nav = document.getElementById("site-nav");
  const open = nav.classList.toggle("is-open");
  navToggle.setAttribute("aria-expanded", String(open));
  navToggle.textContent = open ? "Close" : "Menu";
});

let reportMap;
let reportMarker;
window.refreshReportMap = (latitude, longitude) => {
  if (!window.L) return;
  const mapElement = document.getElementById("report-map");
  if (!mapElement) return;
  if (!reportMap) {
    reportMap = window.L.map(mapElement).setView([latitude, longitude], 14);
    window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; <a href=\"https://www.openstreetmap.org/copyright\">OpenStreetMap</a> contributors",
      maxZoom: 20,
      minZoom: 2,
    }).addTo(reportMap);
    reportMap.on("click", (event) => setReportLocation(event.latlng.lat, event.latlng.lng, true));
  } else {
    reportMap.setView([latitude, longitude], 14);
  }
  if (reportMarker) reportMarker.remove();
  reportMarker = window.L.marker([latitude, longitude]).addTo(reportMap);
};

async function setReportLocation(latitude, longitude, lookupAddress = false) {
  const latitudeInput = document.querySelector('[name="latitude"]');
  const longitudeInput = document.querySelector('[name="longitude"]');
  const message = document.querySelector("[data-location-message]");
  if (!latitudeInput || !longitudeInput) return;
  latitudeInput.value = Number(latitude).toFixed(6);
  longitudeInput.value = Number(longitude).toFixed(6);
  window.refreshReportMap(latitude, longitude);
  if (!lookupAddress) return;
  if (message) message.textContent = "Pin updated. Looking up the area…";
  try {
    const response = await fetch(`/api/routing-preview/?latitude=${encodeURIComponent(latitude)}&longitude=${encodeURIComponent(longitude)}`, { credentials: "same-origin" });
    const location = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(location.error || "Address lookup is unavailable.");
    document.querySelector('[name="location"]').value = location.location || document.querySelector('[name="location"]').value;
    document.querySelector('[name="city"]').value = location.city || document.querySelector('[name="city"]').value;
    document.querySelector('[name="state"]').value = location.state || document.querySelector('[name="state"]').value;
    document.querySelector('[name="country"]').value = location.country || document.querySelector('[name="country"]').value;
    if (message) message.textContent = "Location details updated. Please confirm them before submitting.";
    updateDepartmentOptions();
    updateLiveRoute();
  } catch (error) {
    // Reverse geocoding can be rate-limited or denied by the upstream provider.
    // Keep the Leaflet pin usable and let the reporter enter the address.
    if (message) message.textContent = "Pin saved. Address lookup is unavailable; enter the place details manually.";
  }
}

const reportMapElement = document.getElementById("report-map");
if (reportMapElement) {
  window.addEventListener("load", () => {
    const latitude = Number(document.querySelector('[name="latitude"]')?.value || 0);
    const longitude = Number(document.querySelector('[name="longitude"]')?.value || 0);
    window.refreshReportMap(latitude || 28.6139, longitude || 77.2090);
  });
}

const complaintMapElement = document.getElementById("complaint-map");
if (complaintMapElement) {
  window.addEventListener("load", () => {
    if (!window.L) return;
    const latitude = Number(complaintMapElement.dataset.latitude);
    const longitude = Number(complaintMapElement.dataset.longitude);
    if (!Number.isFinite(latitude) || !Number.isFinite(longitude) || (latitude === 0 && longitude === 0)) return;
    const map = window.L.map(complaintMapElement).setView([latitude, longitude], 15);
    window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; <a href=\"https://www.openstreetmap.org/copyright\">OpenStreetMap</a> contributors",
      maxZoom: 20,
      minZoom: 2,
    }).addTo(map);
    const popup = document.createElement("span");
    popup.textContent = complaintMapElement.dataset.location || "Reported location";
    window.L.marker([latitude, longitude]).addTo(map).bindPopup(popup);
  });
}

document.querySelector("[data-start-conversation]")?.addEventListener("click", async (event) => {
  const button = event.currentTarget;
  try {
    await whileBusy(button, async () => {
      const response = await fetch(`/api/issues/${button.dataset.issue}/start-conversation/`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
        body: JSON.stringify({}),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || "Could not start the conversation.");
      window.location.assign(`/conversations/${data.conversation_id}/`);
    });
  } catch (error) {
    notify(error.message);
  }
});

async function postJson(url, payload) {
  const response = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": csrfToken,
    },
    body: JSON.stringify(payload),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = Array.isArray(data.error) ? data.error.join(" ") : data.error;
    throw new Error(message || "The request could not be completed.");
  }
  return data;
}

function showError(element, error) {
  if (element) element.textContent = error.message;
}

const imageInput = document.querySelector('[name="image"]');
imageInput?.addEventListener("change", () => {
  const preview = document.querySelector("[data-image-preview]");
  const file = imageInput.files?.[0];
  if (!file || !preview) return;
  if (preview.src.startsWith("blob:")) URL.revokeObjectURL(preview.src);
  preview.src = URL.createObjectURL(file);
  preview.hidden = false;
});

const reportForm = document.querySelector("[data-report-form]");
reportForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const message = form.querySelector("[data-form-message]");
  const values = new FormData(form);
  try {
    await whileBusy(form.querySelector('[type="submit"]'), async () => {
      const response = await fetch("/api/complaints/", {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken },
        body: values,
      });
      const report = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(Array.isArray(report.error) ? report.error.join(" ") : report.error || "The report could not be submitted.");
      }
      window.location.assign(`/reports/${report.id}/`);
    });
  } catch (error) {
    showError(message, error);
  }
});

document.querySelector("[data-geolocate]")?.addEventListener("click", () => {
  const message = document.querySelector("[data-location-message]");
  if (!navigator.geolocation) {
    message.textContent = "Location is not available in this browser.";
    return;
  }
  navigator.geolocation.getCurrentPosition(
    ({ coords }) => { setReportLocation(coords.latitude, coords.longitude, true); },
    () => { message.textContent = "Location permission was not granted. You can enter coordinates instead."; },
    { timeout: 8000, maximumAge: 60000 },
  );
});

const routePreview = document.querySelector("[data-live-route]");
const issueDescription = document.querySelector('[name="description"]');
const issueCategory = document.querySelector('[name="category"]');
const reportLocation = document.querySelector('[name="location"]');
const reportCity = document.querySelector('[name="city"]');
const reportState = document.querySelector('[name="state"]');
const reportCountry = document.querySelector('[name="country"]');
let routeTimer;
function setRoute(title, detail) {
  if (!routePreview) return;
  routePreview.replaceChildren();
  const strong = document.createElement("strong");
  strong.textContent = title;
  routePreview.append(strong);
  if (detail) {
    routePreview.append(document.createElement("br"), document.createTextNode(detail));
  }
}
async function updateDepartmentOptions() {
  const select = document.querySelector('[name="department_id"]');
  const message = document.querySelector("[data-department-message]");
  if (!select) return;
  const params = new URLSearchParams({
    category: document.querySelector('[name="category"]')?.value || "",
    city: document.querySelector('[name="city"]')?.value || "",
    state: document.querySelector('[name="state"]')?.value || "",
    country: document.querySelector('[name="country"]')?.value || "",
  });
  try {
    const response = await fetch(`/api/departments/available/?${params}`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Department lookup unavailable");
    select.innerHTML = '<option value="">Use location-aware recommendation</option>';
    for (const department of data.departments) {
      const option = document.createElement("option");
      option.value = department.id;
      option.textContent = `${department.name}${department.city ? ` · ${department.city}` : ''}`;
      select.append(option);
    }
    if (message) message.textContent = data.departments.length ? `${data.departments.length} matching authority option(s).` : "No matching authority is registered for this location yet.";
  } catch (error) {
    if (message) message.textContent = error.message;
  }
}

async function updateLiveRoute() {
  if (!routePreview || !issueDescription) return;
  const description = issueDescription.value.trim();
  if (description.length < 8) {
    if (!reportLocation?.value.trim() && !reportCity?.value.trim()) {
      setRoute("Add a location or description", "We will suggest the responsible authority for review.");
      return;
    }
  }
  setRoute("Finding the responsible department…");
  try {
    const response = await fetch("/api/routing-preview/", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
      body: JSON.stringify({
        description,
        category: issueCategory?.value || "other",
        location_label: document.querySelector('[name="location"]')?.value || "",
        city: document.querySelector('[name="city"]')?.value || "",
        state: document.querySelector('[name="state"]')?.value || "",
        country: document.querySelector('[name="country"]')?.value || "",
      }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Routing unavailable");
    if (result.department) {
      const reason = result.reason || `${Math.round(result.confidence)}% routing confidence`;
      setRoute(result.department, `${reason}${result.issue_type ? ` · ${result.issue_type.replace("_", " ")}` : ""}`);
    } else {
      setRoute("No department match yet", "Add more detail to the issue description.");
    }
  } catch (error) {
    setRoute("Routing unavailable", error.message);
  }
}
issueDescription?.addEventListener("input", () => {
  clearTimeout(routeTimer);
  routeTimer = setTimeout(updateLiveRoute, 550);
});
issueCategory?.addEventListener("change", () => { updateLiveRoute(); updateDepartmentOptions(); });
[reportLocation, reportCity, reportState, reportCountry].forEach((field) => field?.addEventListener("input", () => {
  clearTimeout(routeTimer);
  routeTimer = setTimeout(() => { updateLiveRoute(); updateDepartmentOptions(); }, 350);
}));

document.querySelector("[data-status-form]")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const message = form.querySelector("[data-form-message]");
  try {
    await whileBusy(form.querySelector('[type="submit"]'), async () => {
      const response = await fetch(form.action, {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken },
        body: new FormData(form),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.error || "The status update could not be saved.");
      window.location.reload();
    });
  } catch (error) {
    showError(message, error);
  }
});

const statusSelect = document.querySelector("[data-status-form] [name=status]");
const resolutionEvidence = document.querySelector("[data-resolution-evidence]");
function toggleResolutionEvidence() {
  if (!resolutionEvidence || !statusSelect) return;
  const required = statusSelect.value === "RESOLVED";
  resolutionEvidence.hidden = !required;
  resolutionEvidence.querySelector("input")?.toggleAttribute("required", required);
}
statusSelect?.addEventListener("change", toggleResolutionEvidence);
toggleResolutionEvidence();

document.querySelectorAll("[data-confirm-resolution]").forEach((button) => {
  button.addEventListener("click", async () => {
    const message = document.querySelector("[data-confirm-message]");
    try {
      await whileBusy(button, async () => {
        await postJson(button.dataset.url, {
          is_fixed: button.dataset.confirmResolution === "yes",
          feedback: document.querySelector("[name=confirmation-feedback]")?.value || "",
        });
        window.location.reload();
      });
    } catch (error) {
      showError(message, error);
    }
  });
});

document.querySelector("[data-comment-form]")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const message = form.querySelector("[data-form-message]");
  try {
    await whileBusy(form.querySelector('[type="submit"]'), async () => {
      await postJson(form.action, { message: new FormData(form).get("message") });
      window.location.reload();
    });
  } catch (error) {
    showError(message, error);
  }
});

document.querySelectorAll("[data-vote]").forEach((button) => {
  button.addEventListener("click", async () => {
    try {
      await whileBusy(button, async () => {
        await postJson(button.dataset.url, { vote_type: button.dataset.vote });
        window.location.reload();
      });
    } catch (error) {
      notify(error.message);
    }
  });
});

document.querySelectorAll("[data-resolution-reaction]").forEach((button) => {
  button.addEventListener("click", async () => {
    try {
      await whileBusy(button, async () => {
        await postJson(button.dataset.url, { reaction: button.dataset.resolutionReaction });
        window.location.reload();
      });
    } catch (error) {
      notify(error.message);
    }
  });
});

document.querySelectorAll("[data-modal-open]").forEach((button) => {
  button.addEventListener("click", () => document.getElementById(button.dataset.modalOpen)?.showModal());
});
document.querySelectorAll("dialog").forEach((dialog) => {
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
});
document.querySelectorAll("[data-modal-close]").forEach((button) => {
  button.addEventListener("click", () => button.closest("dialog")?.close());
});

const suggestions = document.querySelector("[data-suggestions]");
if (suggestions) {
  fetch(suggestions.dataset.url)
    .then((response) => response.json())
    .then(({ suggestions: matches }) => {
      if (!matches.length) {
        suggestions.innerHTML = '<p class="field-help">No nearby reports look similar.</p>';
        return;
      }
      for (const match of matches) {
        const row = document.createElement("div");
        row.className = "suggestion";
        const details = document.createElement("span");
        details.textContent = `${match.title} · ${match.distance_meters} m away · ${match.text_similarity}% similar`;
        row.append(details);
        if (suggestions.dataset.canLink === "true") {
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = "Link report";
          button.addEventListener("click", async () => {
            try {
              await whileBusy(button, async () => {
                await postJson(suggestions.dataset.linkUrl, { duplicate_of: match.id });
                window.location.reload();
              });
            } catch (error) {
              showError(document.querySelector("[data-suggestion-error]"), error);
            }
          });
          row.append(button);
        }
        suggestions.append(row);
      }
    })
    .catch(() => { suggestions.textContent = "Suggestions are currently unavailable."; });
}