/* global mqtt, L, Chart */
// Debug helper: badge shows "Starting..." once this file loads, and shows any error text
(function () {
  var badge = document.getElementById("connBadge");
  if (badge) badge.textContent = "Starting...";
  window.addEventListener("error", function (e) {
    var b = document.getElementById("connBadge");
    if (b) { b.className = "badge badge-offline"; b.textContent = "JS error: " + e.message; }
  });
})();
(() => {
  "use strict";

  // --------------------------------------------------------------------------
  // State & Configuration
  // --------------------------------------------------------------------------
  // CHANGE THIS: default bin coordinates (currently San Francisco). Put your campus/city here.
  const DEFAULT_COORDS = [
    [37.7749, -122.4194],
    [37.7768, -122.4162],
    [37.7731, -122.4225],
    [37.7782, -122.4201],
    [37.7715, -122.4150],
    [37.7755, -122.4258],
    [37.7795, -122.4138],
    [37.7702, -122.4199]
  ];

  const COLORS = [
    "#3b82f6", "#22c55e", "#eab308", "#ef4444",
    "#a855f7", "#ec4899", "#06b6d4", "#f97316"
  ];

  const ALERT_DEDUPE_MS = 15000; // ignore repeat alerts for the same bin within this window

  const bins = new Map(); // bin_id -> { data, online, history, lastSeen, coords, alerted }
  const cards = new Map(); // bin_id -> card DOM element (persistent, so CSS transitions work)
  const lastAlertAt = new Map(); // bin_id -> timestamp of last alert shown
  const markers = new Map();
  let mqttClient = null;
  let demoInterval = null;
  let demoActive = false;
  let soundEnabled = true;
  let map = null;
  let chart = null;

  // DOM Elements
  const wsUrlInput = document.getElementById("wsUrlInput");
  const connectBtn = document.getElementById("connectBtn");
  const connBadge = document.getElementById("connBadge");
  const demoBtn = document.getElementById("demoBtn");
  const soundBtn = document.getElementById("soundBtn");
  const themeBtn = document.getElementById("themeBtn");
  const binsGrid = document.getElementById("binsGrid");
  const alertList = document.getElementById("alertList");
  const clearAlertsBtn = document.getElementById("clearAlertsBtn");
  const chartBinFilter = document.getElementById("chartBinFilter");
  const toastContainer = document.getElementById("toastContainer");
  const statTotal = document.getElementById("statTotal");
  const statFull = document.getElementById("statFull");
  const statAvg = document.getElementById("statAvg");
  const statNextFull = document.getElementById("statNextFull");
  const lastGlobalUpdate = document.getElementById("lastGlobalUpdate");

  // --------------------------------------------------------------------------
  // Helpers
  // --------------------------------------------------------------------------
  // Escape anything that came from MQTT before it goes into HTML (XSS protection)
  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function show(value, suffix = "") {
    return value === null || value === undefined || value === "" ? "--" : `${value}${suffix}`;
  }

  function statusFromLevel(level) {
    if (level > 80) return "FULL";
    if (level >= 50) return "HALF";
    return "EMPTY";
  }

  // --------------------------------------------------------------------------
  // Map Initialization (Leaflet)
  // --------------------------------------------------------------------------
  function initMap() {
    map = L.map("map").setView(DEFAULT_COORDS[0], 14);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors"
    }).addTo(map);
  }

  function getLevelColor(level) {
    if (level > 80) return "#ef4444";
    if (level >= 50) return "#eab308";
    return "#22c55e";
  }

  function getFillClass(level) {
    if (level > 80) return "fill-red";
    if (level >= 50) return "fill-yellow";
    return "fill-green";
  }

  // --------------------------------------------------------------------------
  // Chart Initialization (Chart.js)
  // --------------------------------------------------------------------------
  function initChart() {
    const ctx = document.getElementById("historyChart").getContext("2d");
    chart = new Chart(ctx, {
      type: "line",
      data: { datasets: [] },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        scales: {
          y: { min: 0, max: 100, title: { display: true, text: "Fill %" } },
          x: { ticks: { maxTicksLimit: 8 } }
        },
        plugins: { legend: { position: "bottom" } }
      }
    });
  }

  function updateChart() {
    if (!chart) return;
    const filter = chartBinFilter.value;
    const labelsSet = new Set();
    const selectedBins = [];

    bins.forEach((entry, binId) => {
      if (filter === "ALL" || filter === binId) {
        selectedBins.push([binId, entry]);
        entry.history.forEach((pt) => labelsSet.add(pt.label));
      }
    });

    const labels = Array.from(labelsSet).slice(-25);
    const datasets = selectedBins.map(([binId, entry], idx) => {
      const color = COLORS[idx % COLORS.length];
      const byLabel = new Map(entry.history.map((h) => [h.label, h.level]));
      return {
        label: binId,
        data: labels.map((lbl) => (byLabel.has(lbl) ? byLabel.get(lbl) : null)),
        borderColor: color,
        backgroundColor: color,
        spanGaps: true,
        tension: 0.3,
        pointRadius: 2
      };
    });

    chart.data.labels = labels;
    chart.data.datasets = datasets;
    chart.update();
  }

  // --------------------------------------------------------------------------
  // Linear Regression Time-to-Full Estimator
  // --------------------------------------------------------------------------
  function estimateMinutesToFull(history) {
    if (history.length < 3) return null;
    const recent = history.slice(-15);
    const t0 = recent[0].tsMs;
    const xs = recent.map((p) => (p.tsMs - t0) / 60000); // minutes
    const ys = recent.map((p) => p.level);

    const n = xs.length;
    const sumX = xs.reduce((a, b) => a + b, 0);
    const sumY = ys.reduce((a, b) => a + b, 0);
    const sumXY = xs.reduce((acc, x, i) => acc + x * ys[i], 0);
    const sumXX = xs.reduce((acc, x) => acc + x * x, 0);

    const denom = n * sumXX - sumX * sumX;
    if (Math.abs(denom) < 1e-6) return null;

    const slope = (n * sumXY - sumX * sumY) / denom; // % per minute
    const currentLevel = ys[ys.length - 1];
    if (currentLevel >= 100) return 0;
    if (slope <= 0.01) return null; // not rising meaningfully

    return Math.max(0, (100 - currentLevel) / slope);
  }

  function formatEta(minutes) {
    if (minutes === null || !Number.isFinite(minutes)) return "Stable";
    if (minutes === 0) return "Full now";
    if (minutes < 60) return `${Math.round(minutes)}m`;
    const hrs = Math.floor(minutes / 60);
    const mins = Math.round(minutes % 60);
    return `${hrs}h ${mins}m`;
  }

  // --------------------------------------------------------------------------
  // Sound & Toast Notifications
  // --------------------------------------------------------------------------
  function playAlertBeep() {
    if (!soundEnabled) return;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(880, ctx.currentTime);
      gain.gain.setValueAtTime(0.12, ctx.currentTime);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.22);
    } catch (_) {
      // Ignore autoplay restrictions
    }
  }

  // De-duplicated alert: dashboard-side threshold alert and the ESP32 "alert" topic
  // can both fire for the same event, so only one alert per bin per window is shown.
  function pushAlert(binId, message) {
    const now = Date.now();
    if (now - (lastAlertAt.get(binId) || 0) < ALERT_DEDUPE_MS) return;
    lastAlertAt.set(binId, now);

    const emptyEl = alertList.querySelector(".alert-empty");
    if (emptyEl) emptyEl.remove();

    // Built with textContent (not innerHTML) so MQTT text can't inject HTML
    const li = document.createElement("li");
    li.className = "alert-item";
    const strong = document.createElement("strong");
    strong.textContent = binId;
    const text = document.createTextNode(`: ${message}`);
    const time = document.createElement("time");
    time.textContent = new Date().toLocaleTimeString();
    li.append(strong, text, time);
    alertList.prepend(li);

    while (alertList.children.length > 25) {
      alertList.lastElementChild.remove();
    }

    const toast = document.createElement("div");
    toast.className = "toast";
    toast.textContent = `⚠️ ${binId}: ${message}`;
    toastContainer.appendChild(toast);
    setTimeout(() => toast.remove(), 4500);

    playAlertBeep();
  }

  // --------------------------------------------------------------------------
  // Persistent Bin Cards (updated in place so the fill bar animates smoothly)
  // --------------------------------------------------------------------------
  function createCard(binId) {
    const card = document.createElement("article");
    card.className = "bin-card";
    card.dataset.bin = binId;
    card.innerHTML = `
      <div class="bin-card-header">
        <span class="bin-title" data-f="title"></span>
        <span class="pill" data-f="pill"></span>
      </div>
      <div class="progress-row">
        <div class="progress-track"><div class="progress-fill" data-f="fill"></div></div>
        <span class="level-pct" data-f="pct"></span>
      </div>
      <div class="metrics-grid">
        <div class="metric-box"><span>Status</span><strong data-f="status"></strong></div>
        <div class="metric-box"><span>Distance</span><strong data-f="distance"></strong></div>
        <div class="metric-box"><span>ETA Full</span><strong data-f="eta"></strong></div>
        <div class="metric-box"><span>Temp</span><strong data-f="temp"></strong></div>
        <div class="metric-box"><span>Humidity</span><strong data-f="hum"></strong></div>
        <div class="metric-box"><span>Gas (MQ)</span><strong data-f="gas"></strong></div>
      </div>
      <div class="bin-footer">
        <span data-f="power"></span>
        <span data-f="seen"></span>
      </div>
    `;
    card.querySelector('[data-f="title"]').textContent = binId;
    return card;
  }

  function setField(card, field, text) {
    card.querySelector(`[data-f="${field}"]`).textContent = text;
  }

  function updateCard(binId) {
    const entry = bins.get(binId);
    if (!entry) return;

    let card = cards.get(binId);
    if (!card) {
      card = createCard(binId);
      cards.set(binId, card);
      // keep cards sorted by bin id (re-appending existing nodes just moves them)
      Array.from(cards.keys())
        .sort((a, b) => a.localeCompare(b))
        .forEach((id) => binsGrid.appendChild(cards.get(id)));
    }

    const d = entry.data;
    const level = Number(d.level ?? 0);
    const status = d.status || statusFromLevel(level);
    const eta = estimateMinutesToFull(entry.history);

    card.className = `bin-card status-${status}`;

    const pill = card.querySelector('[data-f="pill"]');
    pill.className = `pill ${entry.online ? "pill-online" : "pill-offline"}`;
    pill.textContent = entry.online ? "Online" : "Offline";

    // Same element, new width -> CSS transition animates the bar
    const fill = card.querySelector('[data-f="fill"]');
    fill.className = `progress-fill ${getFillClass(level)}`;
    fill.style.width = `${Math.min(100, Math.max(0, level)).toFixed(1)}%`;

    setField(card, "pct", `${level.toFixed(0)}%`);
    setField(card, "status", show(status));
    setField(card, "distance", show(d.distance_cm, " cm"));
    setField(card, "eta", formatEta(eta));
    setField(card, "temp", show(d.temp, " °C"));
    setField(card, "hum", show(d.hum, " %"));
    setField(card, "gas", show(d.gas));
    setField(card, "power", `🔋 ${show(d.battery, "%")} | 📶 ${show(d.rssi, " dBm")}`);
    setField(card, "seen", `Seen: ${new Date(entry.lastSeen).toLocaleTimeString()}`);
  }

  // --------------------------------------------------------------------------
  // Telemetry Processing & Rendering
  // --------------------------------------------------------------------------
  function handleBinData(payload) {
    const binId = payload && payload.bin_id ? String(payload.bin_id) : "";
    if (!binId) return;

    const level = Number(payload.level);
    if (!Number.isFinite(level)) return; // ignore malformed readings
    payload.level = level;

    const now = Date.now();
    const label = new Date(now).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit"
    });

    if (!bins.has(binId)) {
      const idx = bins.size % DEFAULT_COORDS.length;
      bins.set(binId, {
        data: payload,
        online: true,
        history: [],
        lastSeen: now,
        coords: [
          typeof payload.lat === "number" ? payload.lat : DEFAULT_COORDS[idx][0],
          typeof payload.lon === "number" ? payload.lon : DEFAULT_COORDS[idx][1]
        ],
        alerted: false
      });

      const opt = document.createElement("option");
      opt.value = binId;
      opt.textContent = binId;
      chartBinFilter.appendChild(opt);
    }

    const entry = bins.get(binId);
    entry.data = payload;
    entry.online = true;
    entry.lastSeen = now;
    if (typeof payload.lat === "number" && typeof payload.lon === "number") {
      entry.coords = [payload.lat, payload.lon];
    }

    entry.history.push({ tsMs: now, label, level });
    if (entry.history.length > 60) entry.history.shift();

    // Threshold alert with hysteresis (re-arms below 75%)
    if (!entry.alerted && level > 80) {
      entry.alerted = true;
      pushAlert(binId, `Bin Full (${level.toFixed(1)}%) — Schedule pickup!`);
    } else if (entry.alerted && level < 75) {
      entry.alerted = false;
    }

    renderAll(binId);
  }

  function handleBinStatus(binId, statusText) {
    if (!bins.has(binId)) return;
    bins.get(binId).online = statusText.trim().toLowerCase() === "online";
    updateCard(binId);
  }

  function renderMap() {
    if (!map) return;
    bins.forEach((entry, binId) => {
      const level = Number(entry.data.level ?? 0);
      const color = getLevelColor(level);
      const popupHtml = `
        <strong>${escapeHtml(binId)}</strong><br/>
        Fill: <b>${level.toFixed(1)}%</b> (${escapeHtml(entry.data.status || statusFromLevel(level))})<br/>
        Temp: ${escapeHtml(show(entry.data.temp))} °C | Hum: ${escapeHtml(show(entry.data.hum))} %<br/>
        Battery: ${escapeHtml(show(entry.data.battery))}%
      `;

      if (markers.has(binId)) {
        const m = markers.get(binId);
        m.setLatLng(entry.coords);
        m.setStyle({ color, fillColor: color });
        m.setPopupContent(popupHtml);
      } else {
        const m = L.circleMarker(entry.coords, {
          radius: 10,
          color,
          fillColor: color,
          fillOpacity: 0.85,
          weight: 2
        })
          .addTo(map)
          .bindPopup(popupHtml);
        markers.set(binId, m);
      }
    });
  }

  function renderStats() {
    const entries = Array.from(bins.entries());
    const total = entries.length;
    const fullCount = entries.filter(([, e]) => e.data.level > 80).length;
    const avg =
      total > 0
        ? entries.reduce((acc, [, e]) => acc + Number(e.data.level || 0), 0) / total
        : 0;

    let soonestEta = Infinity;
    let soonestBin = "--";
    entries.forEach(([binId, entry]) => {
      const eta = estimateMinutesToFull(entry.history);
      if (eta !== null && eta < soonestEta) {
        soonestEta = eta;
        soonestBin = `${binId} (${formatEta(eta)})`;
      }
    });

    statTotal.textContent = String(total);
    statFull.textContent = String(fullCount);
    statAvg.textContent = `${avg.toFixed(1)}%`;
    statNextFull.textContent = soonestEta === Infinity ? "--" : soonestBin;
    lastGlobalUpdate.textContent = `Updated ${new Date().toLocaleTimeString()}`;
  }

  function renderAll(binId) {
    renderStats();
    if (binId) updateCard(binId);
    renderMap();
    updateChart();
  }

  // --------------------------------------------------------------------------
  // MQTT WebSocket Connection
  // --------------------------------------------------------------------------
  function setConnBadge(state, text) {
    connBadge.className = `badge badge-${state}`;
    connBadge.textContent = text;
  }

  function connectMqtt(url) {
    if (typeof mqtt === "undefined") {
      startDemoMode();
      return;
    }
    if (mqttClient) {
      mqttClient.end(true);
      mqttClient = null;
    }

    setConnBadge("offline", "Connecting...");
    mqttClient = mqtt.connect(url, {
      reconnectPeriod: 4000,
      connectTimeout: 5000
    });

    mqttClient.on("connect", () => {
      stopDemoMode();
      setConnBadge("online", "Connected");
      mqttClient.subscribe("smartbin/+/data");
      mqttClient.subscribe("smartbin/+/alert");
      mqttClient.subscribe("smartbin/+/status");
    });

    mqttClient.on("message", (topic, message) => {
      const parts = topic.split("/");
      const binId = parts[1];
      const kind = parts[2];
      const text = message.toString();

      if (kind === "data") {
        try {
          // Firmware printing NaN/inf (e.g. failed DHT read) is invalid JSON -> turn into null
          const clean = text.replace(/:\s*-?(nan|inf|infinity)\b/gi, ":null");
          handleBinData(JSON.parse(clean));
        } catch (err) {
          console.error("Invalid JSON:", err);
        }
      } else if (kind === "status") {
        handleBinStatus(binId, text);
      } else if (kind === "alert") {
        // pushAlert already de-duplicates against the dashboard's own threshold alert
        pushAlert(binId, text);
      }
    });

    mqttClient.on("error", () => {
      if (!demoActive) setConnBadge("offline", "Error");
    });

    mqttClient.on("close", () => {
      if (!demoActive) setConnBadge("offline", "Disconnected");
    });
  }

  // --------------------------------------------------------------------------
  // Built-in Demo Mode (when no MQTT broker is running)
  // --------------------------------------------------------------------------
  const demoBinsState = Array.from({ length: 8 }, (_, i) => ({
    bin_id: `BIN-0${i + 1}`,
    level: 15 + i * 9,
    rate: 1.5 + (i % 4) * 1.1,
    lat: DEFAULT_COORDS[i][0],
    lon: DEFAULT_COORDS[i][1],
    battery: 95 - i * 3
  }));

  function tickDemo() {
    demoBinsState.forEach((b) => {
      b.level += b.rate + Math.random() * 1.2;
      if (b.level >= 99) {
        // Simulate periodic collection reset
        if (Math.random() < 0.35) {
          b.level = 3 + Math.random() * 4;
        } else {
          b.level = 98;
        }
      }
      const level = Math.min(100, Math.max(0, b.level));
      const distanceCm = Number((30 * (1 - level / 100)).toFixed(2));

      handleBinData({
        bin_id: b.bin_id,
        level: Number(level.toFixed(1)),
        distance_cm: distanceCm,
        temp: Number((22 + Math.random() * 6).toFixed(1)),
        hum: Number((48 + Math.random() * 15).toFixed(1)),
        gas: Math.round(210 + level * 2.5 + Math.random() * 25),
        status: statusFromLevel(level),
        battery: b.battery,
        rssi: -58 - Math.round(Math.random() * 18),
        lat: b.lat,
        lon: b.lon,
        ts: Math.floor(Date.now() / 1000)
      });
    });
  }

  function startDemoMode() {
    if (demoActive) return;
    if (mqttClient) {
      mqttClient.end(true);
      mqttClient = null;
    }
    demoActive = true;
    demoBtn.classList.add("active");
    demoBtn.textContent = "Demo Mode: ON";
    setConnBadge("demo", "Demo Mode");
    tickDemo();
    demoInterval = setInterval(tickDemo, 2500);
  }

  function stopDemoMode() {
    if (!demoActive) return;
    demoActive = false;
    clearInterval(demoInterval);
    demoInterval = null;
    demoBtn.classList.remove("active");
    demoBtn.textContent = "Demo Mode: OFF";
  }

  // --------------------------------------------------------------------------
  // Event Listeners & Boot
  // --------------------------------------------------------------------------
  connectBtn.addEventListener("click", () => {
    stopDemoMode();
    connectMqtt(wsUrlInput.value.trim());
  });

  demoBtn.addEventListener("click", () => {
    if (demoActive) {
      stopDemoMode();
      setConnBadge("offline", "Disconnected");
    } else {
      startDemoMode();
    }
  });

  soundBtn.addEventListener("click", () => {
    soundEnabled = !soundEnabled;
    soundBtn.textContent = soundEnabled ? "🔔" : "🔕";
  });

  themeBtn.addEventListener("click", () => {
    const html = document.documentElement;
    const isDark = html.getAttribute("data-theme") === "dark";
    html.setAttribute("data-theme", isDark ? "light" : "dark");
    themeBtn.textContent = isDark ? "🌙" : "☀️";
  });

  clearAlertsBtn.addEventListener("click", () => {
    alertList.innerHTML = '<li class="alert-empty">No active alerts.</li>';
  });

  chartBinFilter.addEventListener("change", updateChart);

  try { initMap(); } catch (e) { console.error("Map library failed to load", e); }
  try { initChart(); } catch (e) { console.error("Chart library failed to load", e); }

  // On https pages (GitHub Pages) browsers block ws:// brokers, so start in Demo Mode
  if (location.protocol === "https:" && wsUrlInput.value.startsWith("ws://")) {
    startDemoMode();
  } else {
    connectMqtt(wsUrlInput.value.trim());
  }

  // Auto-enable Demo Mode if broker cannot be reached within 3.5s
  setTimeout(() => {
    if ((!mqttClient || !mqttClient.connected) && bins.size === 0 && !demoActive) {
      startDemoMode();
    }
  }, 3500);
})();
 
