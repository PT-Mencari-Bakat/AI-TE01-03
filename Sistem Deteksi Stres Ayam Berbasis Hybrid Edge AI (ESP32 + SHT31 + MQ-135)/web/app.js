import { initializeApp, getApps, deleteApp } from "https://www.gstatic.com/firebasejs/10.12.5/firebase-app.js";
import {
  getDatabase,
  ref,
  onValue,
  set,
  query,
  limitToLast
} from "https://www.gstatic.com/firebasejs/10.12.5/firebase-database.js";

const STORAGE_KEY = "smartcoop_firebase_config_v1";
const MAX_POINTS = 30;

// ======================= TINYML DECISION TREE (DEMO MIRROR) ==================
function computeThi(t, rh) {
  return t - ((0.31 - 0.31 * (rh / 100.0)) * (t - 14.4));
}

function predictStressId(temp_c, humidity_pct, ammonia_ppm) {
  if (temp_c <= 29.235001) {
    if (ammonia_ppm <= 19.96) {
      if (temp_c <= 22.349999) {
        if (temp_c <= 22.150001) {
          if (temp_c <= 22.05) return 0;
          return humidity_pct <= 52.9 ? 0 : 1;
        }
        return humidity_pct <= 50.65 ? 0 : 1;
      } else {
        if (temp_c <= 29.150001) {
          if (temp_c <= 29.05) return 1;
          return humidity_pct <= 53.599998 ? 1 : 3;
        }
        return humidity_pct <= 52.4 ? 1 : 3;
      }
    } else {
      return temp_c <= 28.255 ? 2 : 4;
    }
  } else {
    if (ammonia_ppm <= 18.820001) {
      if (temp_c <= 29.45) {
        if (humidity_pct <= 50.15) {
          if (ammonia_ppm <= 5.15) return humidity_pct <= 48.800001 ? 1 : 3;
          return 1;
        }
        return 3;
      } else {
        if (humidity_pct <= 45.950001) return temp_c <= 29.55 ? 1 : 3;
        return 3;
      }
    }
    return 4;
  }
}

const STATUS_META = {
  "Dingin": {
    emoji: "❄️",
    textClass: "text-sky-400",
    borderClass: "border-sky-500/40",
    badgeClass: "bg-sky-500/15 text-sky-300",
    desc: "Suhu kandang terlalu dingin. Lampu penghangat aktif otomatis."
  },
  "Normal": {
    emoji: "✅",
    textClass: "text-emerald-400",
    borderClass: "border-emerald-500/30",
    badgeClass: "bg-emerald-500/15 text-emerald-300",
    desc: "Mikroklimat kandang dalam zona nyaman ayam."
  },
  "Stres Amonia": {
    emoji: "⚠️",
    textClass: "text-amber-400",
    borderClass: "border-amber-500/40",
    badgeClass: "bg-amber-500/15 text-amber-300",
    desc: "Kadar gas NH₃ tinggi (>20 ppm). Exhaust & Air Intake aktif."
  },
  "Heat Stress": {
    emoji: "🔥",
    textClass: "text-orange-400",
    borderClass: "border-orange-500/40",
    badgeClass: "bg-orange-500/15 text-orange-300",
    desc: "Suhu & kelembapan (THI) tinggi. Cross-ventilation penuh aktif."
  },
  "Bahaya": {
    emoji: "🚨",
    textClass: "text-rose-400",
    borderClass: "border-rose-500/60",
    badgeClass: "bg-rose-500/20 text-rose-300",
    desc: "Panas ekstrem + Amonia tinggi! Ventilasi maksimal + Alert."
  }
};

// ======================= APP STATE ===========================================
let isLiveFirebase = false;
let db = null;
let demoTimer = null;
let demoScenario = "auto";
let demoStep = 0;

let controlState = {
  mode: "AUTO",
  manual_exhaust: false,
  manual_intake: false,
  manual_lampu: false
};

let historyLog = [];

// ======================= DOM REFS ============================================
const el = {
  connectionBadge: document.getElementById("connectionBadge"),
  connectionDot: document.getElementById("connectionDot"),
  connectionText: document.getElementById("connectionText"),
  demoBanner: document.getElementById("demoBanner"),
  emergencyBanner: document.getElementById("emergencyBanner"),

  statusCard: document.getElementById("statusCard"),
  statusEmoji: document.getElementById("statusEmoji"),
  statusLabel: document.getElementById("statusLabel"),
  statusDesc: document.getElementById("statusDesc"),
  thiValue: document.getElementById("thiValue"),
  lastUpdateText: document.getElementById("lastUpdateText"),

  tempValue: document.getElementById("tempValue"),
  tempBar: document.getElementById("tempBar"),
  tempTag: document.getElementById("tempTag"),

  humValue: document.getElementById("humValue"),
  humBar: document.getElementById("humBar"),
  humTag: document.getElementById("humTag"),

  nh3Value: document.getElementById("nh3Value"),
  nh3Bar: document.getElementById("nh3Bar"),
  nh3Tag: document.getElementById("nh3Tag"),
  mqStatusBadge: document.getElementById("mqStatusBadge"),

  btnModeAuto: document.getElementById("btnModeAuto"),
  btnModeManual: document.getElementById("btnModeManual"),
  modeHint: document.getElementById("modeHint"),

  toggleExhaust: document.getElementById("toggleExhaust"),
  toggleIntake: document.getElementById("toggleIntake"),
  toggleLamp: document.getElementById("toggleLamp"),

  badgeExhaust: document.getElementById("badgeExhaust"),
  badgeIntake: document.getElementById("badgeIntake"),
  badgeLamp: document.getElementById("badgeLamp"),

  iconExhaust: document.getElementById("iconExhaust"),
  iconIntake: document.getElementById("iconIntake"),
  iconLamp: document.getElementById("iconLamp"),

  deviceInfoBadge: document.getElementById("deviceInfoBadge"),
  logTableBody: document.getElementById("logTableBody"),
  exportCsvBtn: document.getElementById("exportCsvBtn"),

  settingsModal: document.getElementById("settingsModal"),
  openSettingsBtn: document.getElementById("openSettingsBtn"),
  closeSettingsBtn: document.getElementById("closeSettingsBtn"),
  cancelSettingsBtn: document.getElementById("cancelSettingsBtn"),
  saveSettingsBtn: document.getElementById("saveSettingsBtn"),
  resetDemoBtn: document.getElementById("resetDemoBtn"),

  cfgDatabaseURL: document.getElementById("cfgDatabaseURL"),
  cfgApiKey: document.getElementById("cfgApiKey"),
  cfgProjectId: document.getElementById("cfgProjectId"),
  cfgAuthDomain: document.getElementById("cfgAuthDomain"),
  cfgAppId: document.getElementById("cfgAppId")
};

// ======================= CHART.JS SETUP ======================================
const ctx = document.getElementById("sensorChart").getContext("2d");
const sensorChart = new Chart(ctx, {
  type: "line",
  data: {
    labels: [],
    datasets: [
      {
        label: "Suhu (°C)",
        data: [],
        borderColor: "#f43f5e",
        backgroundColor: "rgba(244, 63, 94, 0.12)",
        tension: 0.35,
        fill: true,
        pointRadius: 2.5
      },
      {
        label: "Kelembapan (%)",
        data: [],
        borderColor: "#38bdf8",
        backgroundColor: "rgba(56, 189, 248, 0.08)",
        tension: 0.35,
        fill: false,
        pointRadius: 2.5
      },
      {
        label: "Amonia (ppm)",
        data: [],
        borderColor: "#f59e0b",
        backgroundColor: "rgba(245, 158, 11, 0.10)",
        tension: 0.35,
        fill: true,
        pointRadius: 2.5
      }
    ]
  },
  options: {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { mode: "index", intersect: false },
    plugins: {
      legend: { labels: { color: "#cbd5e1", font: { size: 12 } } }
    },
    scales: {
      x: { ticks: { color: "#64748b", maxTicksLimit: 8 }, grid: { color: "rgba(148,163,184,0.08)" } },
      y: { ticks: { color: "#94a3b8" }, grid: { color: "rgba(148,163,184,0.10)" }, suggestedMin: 0, suggestedMax: 90 }
    }
  }
});

// ======================= UI RENDERING ========================================
function formatTime(ts) {
  const d = ts ? new Date(ts) : new Date();
  return d.toLocaleTimeString("id-ID", { hour12: false });
}

function setActuatorBadge(badgeEl, iconEl, isOn, isFan) {
  badgeEl.textContent = isOn ? "ON" : "OFF";
  badgeEl.className = isOn
    ? "text-[11px] font-bold px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-500/30"
    : "text-[11px] font-bold px-2 py-0.5 rounded-full bg-slate-800 text-slate-400";

  if (isFan) {
    iconEl.classList.toggle("fan-spinning", isOn);
    iconEl.classList.toggle("bg-emerald-500/20", isOn);
    iconEl.classList.toggle("bg-slate-800", !isOn);
  } else {
    iconEl.classList.toggle("bg-amber-400/25", isOn);
    iconEl.classList.toggle("bg-slate-800", !isOn);
  }
}

function renderControlModeUI() {
  const isManual = controlState.mode === "MANUAL";

  el.btnModeAuto.className = !isManual
    ? "py-2 rounded-lg text-xs sm:text-sm font-bold transition cursor-pointer bg-emerald-500 text-slate-950 shadow"
    : "py-2 rounded-lg text-xs sm:text-sm font-bold transition cursor-pointer text-slate-400 hover:text-white";

  el.btnModeManual.className = isManual
    ? "py-2 rounded-lg text-xs sm:text-sm font-bold transition cursor-pointer bg-amber-500 text-slate-950 shadow"
    : "py-2 rounded-lg text-xs sm:text-sm font-bold transition cursor-pointer text-slate-400 hover:text-white";

  el.toggleExhaust.disabled = !isManual;
  el.toggleIntake.disabled = !isManual;
  el.toggleLamp.disabled = !isManual;

  if (isManual) {
    el.toggleExhaust.checked = Boolean(controlState.manual_exhaust);
    el.toggleIntake.checked = Boolean(controlState.manual_intake);
    el.toggleLamp.checked = Boolean(controlState.manual_lampu);
    el.modeHint.innerHTML =
      "🎛️ <b>Mode MANUAL Aktif:</b> Saklar di atas langsung mengendalikan Exhaust, Air Intake, dan Lampu (mengabaikan keputusan otomatis AI).";
  } else {
    el.modeHint.innerHTML =
      "ℹ️ Dalam mode <b>AUTO</b>, keputusan ON/OFF dikendalikan langsung oleh model <b>Decision Tree (model.h)</b> di ESP32-S3. Pindah ke <b>MANUAL</b> untuk mengendalikan aktuator dari Web GUI.";
  }
}

function renderTelemetry(data, appendToChart = true) {
  if (!data) return;

  const temp = Number(data.suhu ?? 0);
  const hum = Number(data.kelembapan ?? 0);
  const nh3 = Number(data.amonia_ppm ?? 0);
  const thi = Number(data.thi ?? computeThi(temp, hum));
  const label = data.kondisi_lingkungan || "Normal";
  const meta = STATUS_META[label] || STATUS_META["Normal"];

  // Status Card
  el.statusCard.className = `glass-card rounded-2xl p-5 flex flex-col justify-between ${meta.borderClass}`;
  el.statusEmoji.textContent = meta.emoji;
  el.statusLabel.textContent = label;
  el.statusLabel.className = `text-2xl font-extrabold ${meta.textClass}`;
  el.statusDesc.textContent = meta.desc;
  el.thiValue.textContent = thi.toFixed(2);
  el.lastUpdateText.textContent = formatTime(data.timestamp);

  // Emergency Alert
  const isEmergency = Boolean(data.emergency_alert) || label === "Bahaya";
  el.emergencyBanner.classList.toggle("hidden", !isEmergency);

  // Suhu
  el.tempValue.textContent = temp.toFixed(1);
  const tempPct = Math.max(0, Math.min(100, ((temp - 15) / 25) * 100));
  el.tempBar.style.width = `${tempPct}%`;
  if (temp < 22) {
    el.tempTag.textContent = "Dingin";
    el.tempTag.className = "text-sky-400 font-semibold";
  } else if (temp > 30) {
    el.tempTag.textContent = "Tinggi";
    el.tempTag.className = "text-rose-400 font-semibold";
  } else {
    el.tempTag.textContent = "Ideal";
    el.tempTag.className = "text-emerald-400 font-semibold";
  }

  // Kelembapan
  el.humValue.textContent = hum.toFixed(1);
  el.humBar.style.width = `${Math.max(0, Math.min(100, hum))}%`;
  if (hum > 75) {
    el.humTag.textContent = "Lembap Tinggi";
    el.humTag.className = "text-amber-400 font-semibold";
  } else if (hum < 45) {
    el.humTag.textContent = "Kering";
    el.humTag.className = "text-amber-300 font-semibold";
  } else {
    el.humTag.textContent = "Optimal (45–75%)";
    el.humTag.className = "text-sky-400 font-semibold";
  }

  // Amonia
  el.nh3Value.textContent = nh3.toFixed(1);
  el.nh3Bar.style.width = `${Math.max(0, Math.min(100, (nh3 / 60) * 100))}%`;
  if (nh3 >= 35) {
    el.nh3Tag.textContent = "Bahaya (>35 ppm)";
    el.nh3Tag.className = "text-rose-400 font-semibold";
  } else if (nh3 >= 20) {
    el.nh3Tag.textContent = "Waspada (>=20 ppm)";
    el.nh3Tag.className = "text-amber-400 font-semibold";
  } else {
    el.nh3Tag.textContent = "Aman (<20 ppm)";
    el.nh3Tag.className = "text-emerald-400 font-semibold";
  }

  if (data.mq135_ready === false) {
    el.mqStatusBadge.textContent = "Warm-up • GPIO 4";
    el.mqStatusBadge.className = "text-xs px-2 py-0.5 rounded-md bg-amber-500/20 text-amber-300 font-medium whitespace-nowrap";
  } else {
    el.mqStatusBadge.textContent = "Ready • GPIO 4";
    el.mqStatusBadge.className = "text-xs px-2 py-0.5 rounded-md bg-emerald-500/15 text-emerald-300 font-medium whitespace-nowrap";
  }

  // Actuators
  const exhOn = Boolean(data.exhaust);
  const intOn = Boolean(data.intake);
  const lmpOn = Boolean(data.lampu);

  setActuatorBadge(el.badgeExhaust, el.iconExhaust, exhOn, true);
  setActuatorBadge(el.badgeIntake, el.iconIntake, intOn, true);
  setActuatorBadge(el.badgeLamp, el.iconLamp, lmpOn, false);

  if (controlState.mode === "AUTO") {
    el.toggleExhaust.checked = exhOn;
    el.toggleIntake.checked = intOn;
    el.toggleLamp.checked = lmpOn;
  }

  el.deviceInfoBadge.textContent = `Device: ${data.device || "ESP32-S3"}`;

  if (appendToChart) {
    const entry = {
      time: formatTime(data.timestamp),
      suhu: temp,
      kelembapan: hum,
      amonia_ppm: nh3,
      thi,
      kondisi_lingkungan: label,
      mode: data.mode || controlState.mode,
      exhaust: exhOn,
      intake: intOn,
      lampu: lmpOn
    };
    historyLog.push(entry);
    if (historyLog.length > MAX_POINTS) historyLog.shift();
    refreshChartAndTable();
  }
}

function refreshChartAndTable() {
  sensorChart.data.labels = historyLog.map((d) => d.time);
  sensorChart.data.datasets[0].data = historyLog.map((d) => d.suhu);
  sensorChart.data.datasets[1].data = historyLog.map((d) => d.kelembapan);
  sensorChart.data.datasets[2].data = historyLog.map((d) => d.amonia_ppm);
  sensorChart.update("none");

  const recent = [...historyLog].reverse().slice(0, 10);
  el.logTableBody.innerHTML = recent
    .map((r) => {
      const m = STATUS_META[r.kondisi_lingkungan] || STATUS_META["Normal"];
      const pill = (on) =>
        on
          ? '<span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/20 text-emerald-300">ON</span>'
          : '<span class="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-slate-800 text-slate-500">OFF</span>';
      return `
        <tr class="hover:bg-slate-800/40">
          <td class="py-2 px-3 font-mono text-slate-400">${r.time}</td>
          <td class="py-2 px-3 font-semibold">${r.suhu.toFixed(1)}</td>
          <td class="py-2 px-3">${r.kelembapan.toFixed(1)}</td>
          <td class="py-2 px-3">${r.amonia_ppm.toFixed(1)}</td>
          <td class="py-2 px-3 text-slate-400">${r.thi.toFixed(2)}</td>
          <td class="py-2 px-3"><span class="px-2 py-0.5 rounded-full text-[11px] font-bold ${m.badgeClass}">${r.kondisi_lingkungan}</span></td>
          <td class="py-2 px-3 text-slate-400">${r.mode}</td>
          <td class="py-2 px-3">${pill(r.exhaust)}</td>
          <td class="py-2 px-3">${pill(r.intake)}</td>
          <td class="py-2 px-3">${pill(r.lampu)}</td>
        </tr>`;
    })
    .join("");
}

// ======================= FIREBASE CONNECTION =================================
function loadSavedConfig() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && parsed.databaseURL) return parsed;
    }
  } catch (_) {}
  const def = window.DEFAULT_FIREBASE_CONFIG || {};
  return def.databaseURL ? def : null;
}

async function connectFirebase(cfg) {
  stopDemoLoop();
  try {
    for (const existing of getApps()) {
      await deleteApp(existing);
    }
    const app = initializeApp(cfg);
    db = getDatabase(app);
    isLiveFirebase = true;

    el.demoBanner.classList.add("hidden");
    el.connectionBadge.className =
      "inline-flex items-center gap-2 px-3 py-1.5 rounded-full text-xs font-semibold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30";
    el.connectionDot.className = "w-2 h-2 rounded-full bg-emerald-400 animate-pulse";
    el.connectionText.textContent = "Live Firebase RTDB";

    historyLog = [];

    // Listen to latest sensor reading
    onValue(ref(db, "kandang/latest"), (snap) => {
      const val = snap.val();
      if (val) renderTelemetry(val, true);
    });

    // Listen to control state
    onValue(ref(db, "kandang/control"), (snap) => {
      const val = snap.val();
      if (val) {
        controlState = {
          mode: val.mode || "AUTO",
          manual_exhaust: Boolean(val.manual_exhaust),
          manual_intake: Boolean(val.manual_intake),
          manual_lampu: Boolean(val.manual_lampu)
        };
        renderControlModeUI();
      }
    });

    // Load initial history (last 30 entries)
    onValue(
      query(ref(db, "kandang/history"), limitToLast(MAX_POINTS)),
      (snap) => {
        const val = snap.val();
        if (!val) return;
        const rows = Object.values(val).map((d) => ({
          time: formatTime(d.timestamp),
          suhu: Number(d.suhu ?? 0),
          kelembapan: Number(d.kelembapan ?? 0),
          amonia_ppm: Number(d.amonia_ppm ?? 0),
          thi: Number(d.thi ?? 0),
          kondisi_lingkungan: d.kondisi_lingkungan || "Normal",
          mode: d.mode || "AUTO",
          exhaust: Boolean(d.exhaust),
          intake: Boolean(d.intake),
          lampu: Boolean(d.lampu)
        }));
        historyLog = rows.slice(-MAX_POINTS);
        refreshChartAndTable();
      },
      { onlyOnce: true }
    );
  } catch (err) {
    alert("Gagal menghubungkan ke Firebase: " + err.message);
    startDemoLoop();
  }
}

async function pushControlState() {
  renderControlModeUI();
  if (isLiveFirebase && db) {
    try {
      await set(ref(db, "kandang/control"), controlState);
    } catch (err) {
      console.error("Gagal update /kandang/control:", err);
    }
  } else {
    // Immediate feedback in Demo mode
    tickDemo(false);
  }
}

// ======================= DEMO SIMULATOR LOOP =================================
const DEMO_RANGES = {
  normal: [25.2, 27.6, 56, 68, 4.5, 11.5],
  dingin: [18.5, 21.0, 62, 76, 3.0, 9.5],
  amonia: [24.8, 27.2, 62, 75, 24.0, 42.0],
  heat: [31.2, 35.4, 65, 82, 6.0, 15.0],
  bahaya: [32.8, 36.5, 72, 88, 28.0, 52.0]
};
const DEMO_CYCLE = ["normal", "normal", "dingin", "amonia", "heat", "bahaya"];
const DEMO_ACTIONS = [
  { label: "Dingin", exhaust: false, intake: false, lampu: true, emergency: false },
  { label: "Normal", exhaust: false, intake: false, lampu: false, emergency: false },
  { label: "Stres Amonia", exhaust: true, intake: true, lampu: false, emergency: false },
  { label: "Heat Stress", exhaust: true, intake: true, lampu: false, emergency: false },
  { label: "Bahaya", exhaust: true, intake: true, lampu: false, emergency: true }
];

let lastDemoSample = { temp: 26.4, hum: 61.2, nh3: 8.4 };

function rand(min, max) {
  return min + Math.random() * (max - min);
}

function tickDemo(generateNew = true) {
  if (generateNew) {
    const key = demoScenario === "auto" ? DEMO_CYCLE[Math.floor(demoStep / 3) % DEMO_CYCLE.length] : demoScenario;
    const [t0, t1, h0, h1, a0, a1] = DEMO_RANGES[key];
    lastDemoSample = { temp: rand(t0, t1), hum: rand(h0, h1), nh3: rand(a0, a1) };
    demoStep++;
  }

  const { temp, hum, nh3 } = lastDemoSample;
  const thi = computeThi(temp, hum);
  const classId = predictStressId(temp, hum, nh3);
  const ai = DEMO_ACTIONS[classId];

  const isManual = controlState.mode === "MANUAL";
  renderTelemetry(
    {
      suhu: temp,
      kelembapan: hum,
      amonia_ppm: nh3,
      thi,
      status_id: classId,
      kondisi_lingkungan: ai.label,
      emergency_alert: ai.emergency,
      mode: controlState.mode,
      exhaust: isManual ? controlState.manual_exhaust : ai.exhaust,
      intake: isManual ? controlState.manual_intake : ai.intake,
      lampu: isManual ? controlState.manual_lampu : ai.lampu,
      mq135_ready: true,
      timestamp: Date.now(),
      device: "ESP32-S3-DEMO"
    },
    generateNew
  );
}

function startDemoLoop() {
  stopDemoLoop();
  isLiveFirebase = false;
  el.demoBanner.classList.remove("hidden");
  el.connectionBadge.className =
    "inline-flex items-center gap-2 px-3 py-1.5 rounded-full text-xs font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/30";
  el.connectionDot.className = "w-2 h-2 rounded-full bg-amber-400 animate-pulse";
  el.connectionText.textContent = "Mode Simulasi Lokal";

  historyLog = [];
  for (let i = 0; i < 6; i++) tickDemo(true);
  demoTimer = setInterval(() => tickDemo(true), 2500);
}

function stopDemoLoop() {
  if (demoTimer) {
    clearInterval(demoTimer);
    demoTimer = null;
  }
}

// ======================= EVENT LISTENERS =====================================
el.btnModeAuto.addEventListener("click", () => {
  controlState.mode = "AUTO";
  pushControlState();
});

el.btnModeManual.addEventListener("click", () => {
  controlState.mode = "MANUAL";
  controlState.manual_exhaust = el.toggleExhaust.checked;
  controlState.manual_intake = el.toggleIntake.checked;
  controlState.manual_lampu = el.toggleLamp.checked;
  pushControlState();
});

el.toggleExhaust.addEventListener("change", () => {
  controlState.manual_exhaust = el.toggleExhaust.checked;
  pushControlState();
});

el.toggleIntake.addEventListener("change", () => {
  controlState.manual_intake = el.toggleIntake.checked;
  pushControlState();
});

el.toggleLamp.addEventListener("change", () => {
  controlState.manual_lampu = el.toggleLamp.checked;
  pushControlState();
});

document.querySelectorAll(".demo-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    demoScenario = btn.dataset.scenario;
    document.querySelectorAll(".demo-btn").forEach((b) => {
      b.classList.remove("bg-emerald-600", "text-white");
      if (b.dataset.scenario !== "bahaya") b.classList.add("bg-slate-800", "text-slate-200");
    });
    btn.classList.remove("bg-slate-800", "text-slate-200");
    btn.classList.add("bg-emerald-600", "text-white");
    tickDemo(true);
  });
});

// Export CSV
el.exportCsvBtn.addEventListener("click", () => {
  const header = "Waktu,Suhu_C,Kelembapan_pct,Amonia_ppm,THI,Kondisi_AI,Mode,Exhaust,Intake,Lampu\n";
  const body = historyLog
    .map(
      (r) =>
        `${r.time},${r.suhu.toFixed(2)},${r.kelembapan.toFixed(2)},${r.amonia_ppm.toFixed(2)},${r.thi.toFixed(2)},"${r.kondisi_lingkungan}",${r.mode},${r.exhaust ? 1 : 0},${r.intake ? 1 : 0},${r.lampu ? 1 : 0}`
    )
    .join("\n");
  const blob = new Blob([header + body], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `smartcoop_log_${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
});

// Settings Modal
function openModal() {
  const cfg = loadSavedConfig() || {};
  el.cfgDatabaseURL.value = cfg.databaseURL || "";
  el.cfgApiKey.value = cfg.apiKey || "";
  el.cfgProjectId.value = cfg.projectId || "";
  el.cfgAuthDomain.value = cfg.authDomain || "";
  el.cfgAppId.value = cfg.appId || "";
  el.settingsModal.classList.remove("hidden");
}

function closeModal() {
  el.settingsModal.classList.add("hidden");
}

el.openSettingsBtn.addEventListener("click", openModal);
el.closeSettingsBtn.addEventListener("click", closeModal);
el.cancelSettingsBtn.addEventListener("click", closeModal);

el.saveSettingsBtn.addEventListener("click", () => {
  const databaseURL = el.cfgDatabaseURL.value.trim().replace(/\/+$/, "");
  if (!databaseURL) {
    alert("Database URL wajib diisi!");
    return;
  }
  const cfg = {
    databaseURL,
    apiKey: el.cfgApiKey.value.trim(),
    projectId: el.cfgProjectId.value.trim(),
    authDomain: el.cfgAuthDomain.value.trim(),
    appId: el.cfgAppId.value.trim()
  };
  localStorage.setItem(STORAGE_KEY, JSON.stringify(cfg));
  closeModal();
  connectFirebase(cfg);
});

el.resetDemoBtn.addEventListener("click", () => {
  localStorage.removeItem(STORAGE_KEY);
  closeModal();
  startDemoLoop();
});

// ======================= BOOT ================================================
renderControlModeUI();
const savedCfg = loadSavedConfig();
if (savedCfg && savedCfg.databaseURL) {
  connectFirebase(savedCfg);
} else {
  startDemoLoop();
}
