(() => {
  "use strict";

  const SYSTEMS_META = {
    Engine: "#10b981",
    Gearbox: "#a855f7",
    Brakes: "#ef4444",
    Steering: "#22d3ee",
    Body: "#f59e0b",
    Climate: "#38bdf8",
    Unknown: "#94a3b8",
  };

  const ARC_LEN = 374; // matches stroke-dasharray in style.css

  const el = (id) => document.getElementById(id);

  const linkDot = el("link-dot");
  const linkLabel = el("link-label");
  const badgeMode = el("badge-mode");
  const badgeIface = el("badge-iface");
  const badgeCanState = el("badge-canstate");
  const badgeFrames = el("badge-frames");
  const badgeErr = el("badge-err");
  const sceneBadge = el("scene-badge");

  const spdArc = el("spd-arc");
  const spdNeedle = el("spd-needle");
  const spdVal = el("spd-val");
  const rpmArc = el("rpm-arc");
  const rpmNeedle = el("rpm-needle");
  const rpmVal = el("rpm-val");

  const steerSvg = el("steer-wheel-svg");
  const steerDeg = el("steer-deg");
  const steerRate = el("steer-rate");

  const brakeLamp = el("brake-lamp");
  const brakeBar = el("brake-bar");
  const brakePct = el("brake-pct");
  const brakeNewton = el("brake-newton");

  const systemsGrid = el("systems-grid");
  const snifferTbody = el("sniffer-tbody");

  const simBanner = el("sim-readonly-banner");
  const simControls = el("sim-controls");

  let simMode = false;
  let currentState = null;

  function buildGaugeTicks(groupEl, maxVal, majorStep, divLabel) {
    if (!groupEl) return;
    const cx = 110;
    const cy = 110;
    const rOuter = 74;
    const rInner = 66;
    const rText = 55;
    const startDeg = -130;
    const sweepDeg = 260;

    for (let v = 0; v <= maxVal; v += majorStep) {
      const frac = v / maxVal;
      const deg = startDeg + frac * sweepDeg;
      const rad = ((deg - 90) * Math.PI) / 180;
      const x1 = cx + Math.cos(rad) * rInner;
      const y1 = cy + Math.sin(rad) * rInner;
      const x2 = cx + Math.cos(rad) * rOuter;
      const y2 = cy + Math.sin(rad) * rOuter;

      const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("x1", x1.toFixed(1));
      line.setAttribute("y1", y1.toFixed(1));
      line.setAttribute("x2", x2.toFixed(1));
      line.setAttribute("y2", y2.toFixed(1));
      line.setAttribute("class", "tick-line");
      groupEl.appendChild(line);

      const tx = cx + Math.cos(rad) * rText;
      const ty = cy + Math.sin(rad) * rText + 3;
      const txt = document.createElementNS("http://www.w3.org/2000/svg", "text");
      txt.setAttribute("x", tx.toFixed(1));
      txt.setAttribute("y", ty.toFixed(1));
      txt.setAttribute("class", "tick-label");
      txt.textContent = String(divLabel ? v / divLabel : v);
      groupEl.appendChild(txt);
    }
  }

  function initSystemsCards() {
    systemsGrid.innerHTML = "";
    Object.entries(SYSTEMS_META).forEach(([name, color]) => {
      const card = document.createElement("div");
      card.className = "sys-card";
      card.id = `sys-card-${name}`;
      card.style.setProperty("--sys-color", color);
      card.innerHTML = `
        <div class="sys-head">
          <span>${name}</span>
          <span class="sys-dot"></span>
        </div>
        <div class="sys-hz" id="sys-hz-${name}">0.0 Hz</div>
        <div class="sys-count" id="sys-cnt-${name}">0 frames</div>
      `;
      systemsGrid.appendChild(card);
    });
  }

  function updateGauge(arcEl, needleEl, valEl, value, maxVal, decimals) {
    const clamped = Math.max(0, Math.min(maxVal, Number(value) || 0));
    const frac = clamped / maxVal;
    const deg = -130 + frac * 260;
    needleEl.setAttribute("transform", `rotate(${deg.toFixed(1)} 110 110)`);
    arcEl.style.strokeDashoffset = (ARC_LEN * (1 - frac)).toFixed(1);
    valEl.textContent = decimals > 0 ? clamped.toFixed(decimals) : String(Math.round(clamped));
  }

  function setLamp(node, isOn, onClass, onText, offText) {
    node.classList.remove("on-green", "on-amber", "on-red");
    if (isOn) {
      node.classList.add(onClass);
      if (onText !== undefined) node.textContent = onText;
    } else if (offText !== undefined) {
      node.textContent = offText;
    }
  }

  function formatSignals(signals, choices) {
    const keys = Object.keys(signals || {});
    if (keys.length === 0) return "unmapped raw CAN frame";
    return keys
      .map((k) => {
        const val = signals[k];
        const vStr = typeof val === "number" && !Number.isInteger(val) ? val.toFixed(2) : String(val);
        const ch = choices && choices[k] !== undefined ? ` (${choices[k]})` : "";
        return `${k}=${vStr}${ch}`;
      })
      .join(" | ");
  }

  function renderTelemetry(data) {
    currentState = data;
    simMode = Boolean(data.sim_mode);

    badgeMode.textContent = simMode ? "SIM MODE" : "LIVE CAN";
    badgeMode.className = `pill pill-mode ${simMode ? "sim" : "live"}`;
    badgeIface.textContent = `iface: ${data.iface || "--"}`;
    badgeCanState.textContent = `CAN: ${data.can_state || "--"}`;
    badgeFrames.textContent = `Frames: ${data.total_frames || 0}`;
    badgeErr.textContent = `CAN Err Ignored: ${data.error_frames_ignored || 0}`;
    sceneBadge.textContent = `SCENE: ${(data.scene || "--").toUpperCase()}`;

    // Where can0's data comes from: the real ESP32, feed.py's virtual cable, or no driver at all.
    const src = data.source || { kind: "unknown", label: "unknown", port: "" };
    const pathText = {
      esp32: `${src.port} → cartap.ko → can0`,
      virtual: `${src.port} → cartap.ko → can0`,
      sim: "cartap.ko not used",
    }[src.kind] || src.port;
    el("source-banner").className = `source-banner src-${src.kind}`;
    el("source-label").textContent = src.label;
    el("source-path").textContent = pathText || "";

    simBanner.classList.toggle("hidden", simMode);
    simControls.querySelectorAll("button, input").forEach((ctrl) => {
      ctrl.disabled = !simMode;
    });

    const v = data.vehicle || {};
    updateGauge(spdArc, spdNeedle, spdVal, v.speed_kph || 0, 220, 0);
    updateGauge(rpmArc, rpmNeedle, rpmVal, v.rpm || 0, 8000, 0);

    const wheels = v.wheel_speeds || {};
    el("ws-fl").textContent = Number(wheels.fl || 0).toFixed(1);
    el("ws-fr").textContent = Number(wheels.fr || 0).toFixed(1);
    el("ws-rl").textContent = Number(wheels.rl || 0).toFixed(1);
    el("ws-rr").textContent = Number(wheels.rr || 0).toFixed(1);

    const wf = v.wheel_faults || {};
    el("wf-fl").textContent = wf.fl ? "FLT" : "OK";
    el("wf-fr").textContent = wf.fr ? "FLT" : "OK";
    el("wf-rl").textContent = wf.rl ? "FLT" : "OK";
    el("wf-rr").textContent = wf.rr ? "FLT" : "OK";

    // Gear strip
    const gear = String(v.gear || "P");
    document.querySelectorAll("#gear-strip .gear-cell").forEach((cell) => {
      cell.classList.toggle("active", cell.dataset.gear === gear);
    });

    setLamp(el("tag-eng"), Boolean(v.engine_running), "on-green", "ENGINE RUN", "ENGINE OFF");
    setLamp(
      el("tag-sport"),
      Boolean(v.sport_on),
      "on-amber",
      v.sport_gear ? `SPORT S${v.sport_gear}` : "SPORT ON",
      v.econ_on ? "ECON" : "NORMAL"
    );
    el("tag-climate").textContent = `A/C ${v.ac_label || (v.ac_on ? `${v.climate_setpoint} C` : "OFF")}`;

    // Steering
    const ang = Number(v.steer_angle || 0);
    steerDeg.textContent = ang.toFixed(1);
    steerRate.textContent = Number(v.steer_rate || 0).toFixed(0);
    steerSvg.style.transform = `rotate(${ang}deg)`;

    // Brakes
    const brkAmt = Number(v.brake_amount || 0);
    const pct = Math.max(0, Math.min(100, Math.round((brkAmt * 100) / 255)));
    brakeBar.style.width = `${pct}%`;
    brakePct.textContent = `${pct}%`;
    brakeNewton.textContent = `${Number(v.brake_force || 0)} N`;
    setLamp(brakeLamp, Boolean(v.brake_pressed) || brkAmt > 5, "on-red", "BRAKING", "PEDAL OFF");

    // Doors, Locks, Blinkers, Hazards
    const doors = v.doors || {};
    ["fl", "fr", "rl", "rr"].forEach((d) => {
      const node = el(`svg-door-${d}`);
      if (node) node.classList.toggle("open", Boolean(doors[d]));
    });

    const lockBadge = el("lock-badge");
    lockBadge.textContent = v.locked ? "LOCKED" : "UNLOCKED";
    lockBadge.style.color = v.locked ? "#6ee7b7" : "#fcd34d";

    setLamp(el("lamp-park"), Boolean(v.parking_brake), "on-red", "(P) ON", "(P) OFF");
    setLamp(el("lamp-belt"), Boolean(v.seatbelt_unlatched), "on-red", "BELT UNLATCHED", "SEATBELT OK");
    setLamp(el("lamp-dim"), Boolean(v.meter_dimmed), "on-amber", "DIM ON", "DIM OFF");

    const haz = Boolean(v.hazard);
    const turn = String(v.turn_signal || "none");
    const leftOn = haz || turn === "left";
    const rightOn = haz || turn === "right";
    el("ind-left").classList.toggle("blink-on", leftOn);
    el("ind-right").classList.toggle("blink-on", rightOn);
    setLamp(el("ind-hazard"), haz, "on-amber", "HAZARD ON", "HAZARD");
    el("svg-blinker-fl").classList.toggle("active", leftOn);
    el("svg-blinker-rl").classList.toggle("active", leftOn);
    el("svg-blinker-fr").classList.toggle("active", rightOn);
    el("svg-blinker-rr").classList.toggle("active", rightOn);

    // 7-Card Systems Matrix
    const systems = data.systems || {};
    Object.keys(SYSTEMS_META).forEach((name) => {
      const s = systems[name] || {};
      const card = el(`sys-card-${name}`);
      if (!card) return;
      card.classList.toggle("active", Boolean(s.active));
      el(`sys-hz-${name}`).textContent = `${Number(s.hz || 0).toFixed(1)} Hz`;
      el(`sys-cnt-${name}`).textContent = `${s.count || 0} frames`;
    });

    // Live Sniffer Table
    const frames = data.frames || [];
    const rowsHtml = frames
      .map((f) => {
        const sysColor = SYSTEMS_META[f.system] || SYSTEMS_META.Unknown;
        const bytesHtml = (f.hex_bytes || [])
          .map((hb, idx) => {
            const hot = f.hot_bytes && f.hot_bytes[idx] ? " hot" : "";
            return `<span class="byte-box${hot}">${hb}</span>`;
          })
          .join("");
        const sigText = formatSignals(f.signals, f.choices);
        return `
          <tr>
            <td>${f.hex_id}</td>
            <td>${f.id}</td>
            <td>${f.name}</td>
            <td><span class="sys-pill" style="color:${sysColor}">${f.system}</span></td>
            <td>${f.dlc}</td>
            <td>${Number(f.hz || 0).toFixed(1)}</td>
            <td class="bytes-cell">${bytesHtml}</td>
            <td class="sig-list">${sigText}</td>
          </tr>`;
      })
      .join("");
    snifferTbody.innerHTML = rowsHtml;

    // Highlight active scene button
    document.querySelectorAll("[data-scene]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.scene === data.scene);
    });
  }

  // Simulation only: send one command, then draw the state the server returns.
  function sendCommand(payload) {
    if (!simMode) return;
    fetch("/api/control", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then((resp) => (resp.ok ? resp.json() : null))
      .then((data) => data && renderTelemetry(data))
      .catch(() => {});
  }

  function bindSimControls() {
    document.querySelectorAll("[data-scene]").forEach((btn) => {
      btn.addEventListener("click", () => sendCommand({ type: "scene", scene: btn.dataset.scene }));
    });

    for (const control of ["throttle", "brake", "steer"]) {
      el("ctrl-" + control).addEventListener("input", (event) => {
        sendCommand({ type: "control", [control]: Number(event.target.value) / 100 });
      });
    }
    el("btn-steer-zero").addEventListener("click", () => {
      el("ctrl-steer").value = "0";
      sendCommand({ type: "control", steer: 0 });
    });

    document.querySelectorAll("[data-gear-cmd]").forEach((btn) => {
      btn.addEventListener("click", () => sendCommand({ type: "control", gear: btn.dataset.gearCmd }));
    });
    document.querySelectorAll("[data-turn-cmd]").forEach((btn) => {
      btn.addEventListener("click", () => sendCommand({ type: "control", turn_signal: btn.dataset.turnCmd }));
    });

    function toggle(field) {
      sendCommand({ type: "control", [field]: !currentState?.vehicle?.[field] });
    }

    el("btn-hazard").addEventListener("click", () => toggle("hazard"));
    el("btn-lock").addEventListener("click", () => toggle("locked"));
    el("btn-park").addEventListener("click", () => toggle("parking_brake"));
    el("btn-belt").addEventListener("click", () => toggle("seatbelt_unlatched"));

    document.querySelectorAll("[data-door-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const dk = btn.dataset.doorToggle;
        const cur = currentState?.vehicle?.doors?.[dk];
        sendCommand({ type: "control", doors: { [dk]: !cur } });
      });
    });

    el("btn-ac-down").addEventListener("click", () => {
      const sp = Number(currentState?.vehicle?.climate_setpoint || 22);
      sendCommand({ type: "control", climate_setpoint: Math.max(16, sp - 1) });
    });
    el("btn-ac-up").addEventListener("click", () => {
      const sp = Number(currentState?.vehicle?.climate_setpoint || 22);
      sendCommand({ type: "control", climate_setpoint: Math.min(32, sp + 1) });
    });

    // Keep the sliders and the sent command in sync for keyboard driving.
    function drive(controls) {
      for (const [name, value] of Object.entries(controls)) {
        el("ctrl-" + name).value = String(value * 100);
      }
      sendCommand({ type: "control", ...controls });
    }

    function drivingKey(ev) {
      if (!simMode || ["INPUT", "TEXTAREA", "SELECT"].includes(ev.target?.tagName)) return null;
      return ev.key.toLowerCase();
    }

    window.addEventListener("keydown", (ev) => {
      const key = drivingKey(ev);
      if (!key) return;
      if (key === "w" || key === "arrowup") drive({ throttle: 0.75, brake: 0 });
      else if (key === "s" || key === "arrowdown") drive({ throttle: 0, brake: 0.8 });
      else if (key === "a" || key === "arrowleft") drive({ steer: -0.65 });
      else if (key === "d" || key === "arrowright") drive({ steer: 0.65 });
      else if (/^[1-5]$/.test(key)) sendCommand({ type: "control", gear: "PRNDS"[Number(key) - 1] });
      else if (key === "q") sendCommand({ type: "control", turn_signal: "left" });
      else if (key === "e") sendCommand({ type: "control", turn_signal: "right" });
      else if (key === "h") toggle("hazard");
    });

    window.addEventListener("keyup", (ev) => {
      const key = drivingKey(ev);
      if (key === "w" || key === "arrowup") drive({ throttle: 0 });
      else if (key === "s" || key === "arrowdown") drive({ brake: 0 });
      else if (["a", "arrowleft", "d", "arrowright"].includes(key)) drive({ steer: 0 });
    });
  }

  // Ask the server for the latest state ten times a second.
  async function poll() {
    try {
      const resp = await fetch("/api/state", { cache: "no-store" });
      renderTelemetry(await resp.json());
      linkDot.className = "dot dot-on";
      linkLabel.textContent = "Connected";
    } catch (_err) {
      linkDot.className = "dot dot-off";
      linkLabel.textContent = "Reconnecting...";
    }
    setTimeout(poll, 100);
  }

  buildGaugeTicks(el("spd-ticks"), 220, 20, 0);
  buildGaugeTicks(el("rpm-ticks"), 8000, 1000, 1000);
  initSystemsCards();
  bindSimControls();
  poll();
})();
