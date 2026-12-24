(() => {
  "use strict";

  const CIRCUMFERENCE = 2 * Math.PI * 50; // r=50 -> ~314.16
  const MAX_HISTORY = 60;
  const cpuHistory = [];
  const ramHistory = [];
  let ws = null;
  let lastScanData = null;

  const TAB_META = {
    vitals: {
      title: "System Vitals",
      subtitle: "Canlı donanım telemetrisi ve performans göstergeleri",
    },
    diagnostics: {
      title: "Hardware Diagnostics",
      subtitle: "Batarya raporu, mikrofon seviye testi ve kamera kontrolü",
    },
    optimizer: {
      title: "Safe Optimizer",
      subtitle: "Onaylı geçici dosya taraması ve güvenli temizlik motoru",
    },
    benchmark: {
      title: "System Benchmark",
      subtitle: "5–10 saniyelik hızlı CPU, RAM ve Disk performans testi",
    },
    "ai-radar": {
      title: "AI Anomaly Radar",
      subtitle: "Isolation Forest canlı anomali tespiti ve sistem sağlık skoru",
    },
  };

  function $(id) {
    return document.getElementById(id);
  }

  function setGauge(id, percent) {
    const el = $(id);
    if (!el) return;
    const clamped = Math.max(0, Math.min(100, Number(percent) || 0));
    const offset = CIRCUMFERENCE * (1 - clamped / 100);
    el.style.strokeDasharray = `${CIRCUMFERENCE}`;
    el.style.strokeDashoffset = `${offset}`;
  }

  function formatUptime(secs) {
    if (!secs && secs !== 0) return "--";
    const d = Math.floor(secs / 86400);
    const h = Math.floor((secs % 86400) / 3600);
    const m = Math.floor((secs % 3600) / 60);
    if (d > 0) return `${d}g ${h}s ${m}d`;
    return `${h}s ${m}d`;
  }

  function formatDate(ts) {
    if (!ts) return "--";
    try {
      return new Date(ts * 1000).toLocaleString("tr-TR");
    } catch {
      return "--";
    }
  }

  function formatBytes(bytes) {
    let val = Math.max(0, Number(bytes) || 0);
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (val >= 1024 && i < units.length - 1) {
      val /= 1024;
      i++;
    }
    return i === 0 ? `${Math.round(val)} B` : `${val.toFixed(1)} ${units[i]}`;
  }

  // ---- Navigation ----
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = btn.dataset.tab;
      document.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      const panel = $(`tab-${tab}`);
      if (panel) panel.classList.add("active");
      if (TAB_META[tab]) {
        $("page-title").textContent = TAB_META[tab].title;
        $("page-subtitle").textContent = TAB_META[tab].subtitle;
      }
      if (tab === "diagnostics") loadAudioDevices();
      if (tab === "optimizer") loadCleanupHistory();
      if (tab === "benchmark") loadBenchmarkHistory();
      if (tab === "ai-radar") {
        loadAnomalies();
        loadForecast();
        loadRootCause();
      }
    });
  });

  // ---- Live Chart (Canvas) ----
  function drawChart() {
    const canvas = $("vitals-chart");
    if (!canvas) return;
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(200, Math.floor(rect.width));
    const height = 170;
    if (canvas.width !== width * dpr || canvas.height !== height * dpr) {
      canvas.width = width * dpr;
      canvas.height = height * dpr;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    // Grid lines
    ctx.strokeStyle = "rgba(255,255,255,0.06)";
    ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) {
      const y = 10 + (height - 24) * (i / 4);
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
      ctx.stroke();
    }

    const plotSeries = (data, color, fillColor) => {
      if (data.length < 2) return;
      ctx.beginPath();
      data.forEach((val, idx) => {
        const x = (idx / (MAX_HISTORY - 1)) * width;
        const y = 10 + (height - 24) * (1 - Math.max(0, Math.min(100, val)) / 100);
        if (idx === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.stroke();

      // Soft area fill
      ctx.lineTo(((data.length - 1) / (MAX_HISTORY - 1)) * width, height - 14);
      ctx.lineTo(0, height - 14);
      ctx.closePath();
      ctx.fillStyle = fillColor;
      ctx.fill();
    };

    plotSeries(ramHistory, "#00e5ff", "rgba(0,229,255,0.08)");
    plotSeries(cpuHistory, "#ff2e4c", "rgba(255,46,76,0.12)");
  }

  // ---- Render Live Metrics ----
  function renderMetrics(payload) {
    if (!payload || !payload.metrics) return;
    const m = payload.metrics;
    const ai = payload.ai || {};

    // Topbar badges
    $("badge-uptime").textContent = `Uptime: ${formatUptime(m.uptime_seconds)}`;
    if (ai.health_score !== undefined) {
      $("badge-health").textContent = `Sağlık: ${ai.health_score}/100`;
    }

    // CPU
    const cpuPct = m.cpu?.percent ?? 0;
    setGauge("gauge-cpu", cpuPct);
    $("val-cpu").textContent = `${cpuPct.toFixed(0)}%`;
    $("sub-cpu").textContent = m.cpu?.freq?.current_mhz
      ? `${(m.cpu.freq.current_mhz / 1000).toFixed(2)} GHz`
      : "-- GHz";
    $("cpu-temp-chip").textContent =
      m.cpu?.temperature != null ? `${m.cpu.temperature}°C` : "Sensör Yok";
    $("name-cpu").textContent = m.cpu?.name || "--";
    $("name-cpu").title = m.cpu?.name || "";

    // RAM
    const ramPct = m.ram?.percent ?? 0;
    setGauge("gauge-ram", ramPct);
    $("val-ram").textContent = `${ramPct.toFixed(0)}%`;
    $("sub-ram").textContent = `${m.ram?.available_gb ?? "--"} GB boş`;
    $("ram-detail-chip").textContent = `${m.ram?.used_gb ?? "--"} / ${m.ram?.total_gb ?? "--"} GB`;
    if (m.ram?.swap && m.ram.swap.total_gb > 0) {
      $("sub-swap").textContent = `Swap: ${m.ram.swap.used_gb} / ${m.ram.swap.total_gb} GB (%${m.ram.swap.percent})`;
    } else {
      $("sub-swap").textContent = "Swap: Yok";
    }

    // GPU
    const gpu = m.gpu || {};
    $("name-gpu").textContent = gpu.name || "GPU algılanamadı";
    $("name-gpu").title = gpu.name || "";
    $("gpu-source-chip").textContent = (gpu.source || "none").toUpperCase();
    if (gpu.percent != null) {
      setGauge("gauge-gpu", gpu.percent);
      $("val-gpu").textContent = `${gpu.percent.toFixed(0)}%`;
    } else {
      setGauge("gauge-gpu", 0);
      $("val-gpu").textContent = gpu.vendor && gpu.vendor !== "Unknown" ? gpu.vendor : "WMI";
    }
    $("sub-gpu-temp").textContent = gpu.temperature != null ? `${gpu.temperature}°C` : "Sensör Yok";

    // Health + VRAM card
    const health = ai.health_score ?? 100;
    setGauge("gauge-health", health);
    $("val-health").textContent = `${Math.round(health)}`;
    if (gpu.vram_used_mb != null && gpu.vram_total_mb) {
      $("sub-vram").textContent = `VRAM: ${(gpu.vram_used_mb / 1024).toFixed(1)}/${(gpu.vram_total_mb / 1024).toFixed(1)} GB`;
    } else if (gpu.vram_total_mb) {
      $("sub-vram").textContent = `VRAM: ~${(gpu.vram_total_mb / 1024).toFixed(1)} GB`;
    } else {
      $("sub-vram").textContent = "Sağlık Skoru";
    }
    $("sub-procs").textContent = `Aktif işlem: ${m.process_count ?? "--"}`;
    $("ai-mini-chip").textContent = ai.model_ready
      ? ai.is_anomaly
        ? "AI: ANOMALİ"
        : "AI: Normal"
      : `AI: ${ai.samples_collected ?? 0}/${ai.samples_required ?? 30}`;

    // Disk & Network I/O
    $("val-disk-read").textContent = `${(m.disk?.read_mbps ?? 0).toFixed(2)} MB/s`;
    $("val-disk-write").textContent = `${(m.disk?.write_mbps ?? 0).toFixed(2)} MB/s`;
    $("val-net-down").textContent = `${(m.network?.down_mbps ?? 0).toFixed(3)} MB/s`;
    $("val-net-up").textContent = `${(m.network?.up_mbps ?? 0).toFixed(3)} MB/s`;

    // Disk partitions
    const partEl = $("disk-partitions");
    partEl.innerHTML = (m.disk?.partitions || [])
      .slice(0, 4)
      .map(
        (p) => `
      <div class="disk-row">
        <div class="disk-row-top">
          <span><strong>${p.mountpoint}</strong> <span class="muted">(${p.fstype})</span></span>
          <span class="muted">${p.used_gb} / ${p.total_gb} GB (${p.percent}%)</span>
        </div>
        <div class="progress-bar-wrap">
          <div class="progress-bar-fill" style="width:${p.percent}%"></div>
        </div>
      </div>`
      )
      .join("");

    // CPU Per-Core
    const cores = m.cpu?.per_core || [];
    $("core-count-label").textContent = `${m.cpu?.cores_physical ?? "?"} Fiziksel / ${m.cpu?.cores_logical ?? cores.length} Mantıksal`;
    $("cpu-cores-grid").innerHTML = cores
      .map(
        (val, i) => `
      <div class="core-pill">
        <div class="core-pill-top">
          <span class="muted">Core ${i}</span>
          <strong>${val.toFixed(0)}%</strong>
        </div>
        <div class="progress-bar-wrap">
          <div class="progress-bar-fill" style="width:${val}%"></div>
        </div>
      </div>`
      )
      .join("");

    // Live chart history
    cpuHistory.push(cpuPct);
    ramHistory.push(ramPct);
    if (cpuHistory.length > MAX_HISTORY) cpuHistory.shift();
    if (ramHistory.length > MAX_HISTORY) ramHistory.shift();
    drawChart();

    // Update AI Radar tab live fields
    const ring = $("ai-radar-ring");
    if (ring) {
      ring.classList.toggle("anomaly", Boolean(ai.is_anomaly));
      $("ai-core-label").textContent = ai.model_ready
        ? ai.is_anomaly
          ? "ANOMALİ"
          : "NORMAL"
        : "WARMUP";
      $("ai-state-text").textContent = ai.model_ready
        ? ai.is_anomaly
          ? "Anomali Tespit Edildi!"
          : "Aktif İzleniyor"
        : "Temel Profil Toplanıyor...";
      const col = ai.samples_collected ?? 0;
      const req = ai.samples_required ?? 30;
      $("ai-samples-text").textContent = `${col} / ${req}`;
      $("ai-warmup-bar").style.width = `${Math.min(100, (col / Math.max(req, 1)) * 100)}%`;
      $("ai-health-text").textContent = `${ai.health_score ?? "--"} / 100`;
      $("ai-score-text").textContent = (ai.anomaly_score ?? 0).toFixed(4);
      $("ai-total-text").textContent = String(ai.total_anomalies ?? 0);
      const reasons = ai.reasons || [];
      $("ai-reasons-box").textContent =
        reasons.length > 0 ? reasons.join(" • ") : "Aktif anomali tespit edilmedi.";
    }

    // Live root-cause processes & stress status from WebSocket
    if (Array.isArray(payload.top_processes)) {
      renderRootProcesses(payload.top_processes);
    }
    if (payload.stress_test) {
      const chip = $("stress-status-chip");
      const btnStress = $("btn-demo-stress");
      if (chip) {
        if (payload.stress_test.running) {
          chip.textContent = `Stres: ${payload.stress_test.remaining_seconds} sn`;
          chip.className = "chip red";
          if (btnStress) btnStress.disabled = true;
        } else {
          chip.textContent = "Demo: Hazır";
          chip.className = "chip cyan";
          if (btnStress) btnStress.disabled = false;
        }
      }
    }
  }

  // ---- System Static Info ----
  async function loadSystemInfo() {
    try {
      const res = await fetch("/api/system/info");
      const info = await res.json();
      $("mini-host").textContent = info.hostname || "Unknown";
      $("mini-os").textContent = `${info.os || ""} (${info.architecture || ""})`;
      $("badge-device").textContent = `${info.device_type || "PC"} • ${info.ram_total_gb || "--"} GB RAM`;
    } catch {
      // ignore
    }
  }

  // ---- WebSocket ----
  function connectWS() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws/metrics`);

    ws.onopen = () => {
      const pill = $("ws-status");
      pill.classList.remove("disconnected");
      pill.classList.add("connected");
      pill.querySelector(".text").textContent = "Canlı Akış Aktif";
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === "metrics") renderMetrics(data);
      } catch {
        // ignore malformed message
      }
    };

    ws.onclose = () => {
      const pill = $("ws-status");
      pill.classList.remove("connected");
      pill.classList.add("disconnected");
      pill.querySelector(".text").textContent = "Yeniden bağlanıyor...";
      setTimeout(connectWS, 2500);
    };

    ws.onerror = () => {
      ws.close();
    };
  }

  // ---- Diagnostics: Battery ----
  $("btn-battery-scan").addEventListener("click", async () => {
    const box = $("battery-content");
    box.innerHTML = `<p class="muted">powercfg /batteryreport çalıştırılıyor...</p>`;
    try {
      const res = await fetch("/api/diagnostics/battery");
      const d = await res.json();
      if (!d.has_battery) {
        box.innerHTML = `<p class="muted">${d.message || "Batarya bulunamadı."}</p>`;
        return;
      }
      box.innerHTML = `
        <div class="kv-grid">
          <div class="kv-box"><span>Sağlık Durumu</span><strong class="cyan-text">${d.health_percent != null ? "%" + d.health_percent : "N/A"}</strong></div>
          <div class="kv-box"><span>Döngü Sayısı (Cycle)</span><strong class="red-text">${d.cycle_count != null ? d.cycle_count : "N/A"}</strong></div>
          <div class="kv-box"><span>Tasarım Kapasitesi</span><strong>${d.design_capacity_mwh ? d.design_capacity_mwh + " mWh" : "N/A"}</strong></div>
          <div class="kv-box"><span>Tam Şarj Kapasitesi</span><strong>${d.full_charge_capacity_mwh ? d.full_charge_capacity_mwh + " mWh" : "N/A"}</strong></div>
          <div class="kv-box"><span>Anlık Şarj</span><strong>${d.live ? "%" + d.live.percent + (d.live.plugged ? " (Prizde)" : " (Pilde)") : "N/A"}</strong></div>
          <div class="kv-box"><span>Yıpranma (Wear)</span><strong>${d.wear_percent != null ? "%" + d.wear_percent : "N/A"}</strong></div>
        </div>
        <p class="muted small">${d.name ? d.name + " • " : ""}${d.manufacturer || ""} ${d.chemistry || ""}</p>
      `;
    } catch (e) {
      box.innerHTML = `<p class="red-text">Batarya analizi hatası: ${e.message}</p>`;
    }
  });

  // ---- Diagnostics: Microphone ----
  async function loadAudioDevices() {
    const sel = $("mic-select");
    if (!sel) return;
    try {
      const res = await fetch("/api/diagnostics/audio/devices");
      const data = await res.json();
      if (!data.available || !data.devices.length) {
        sel.innerHTML = `<option value="">Mikrofon bulunamadı</option>`;
        return;
      }
      sel.innerHTML = data.devices
        .map((d) => `<option value="${d.index}" ${d.is_default ? "selected" : ""}>${d.name}</option>`)
        .join("");
    } catch {
      sel.innerHTML = `<option value="">Ses cihazları okunamadı</option>`;
    }
  }

  $("btn-mic-test").addEventListener("click", async () => {
    const btn = $("btn-mic-test");
    const out = $("mic-result");
    const meter = $("mic-meter-fill");
    const devVal = $("mic-select").value;
    btn.disabled = true;
    out.textContent = "Kayıt alınıyor, lütfen konuşun...";
    try {
      const res = await fetch("/api/diagnostics/audio/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          duration_seconds: 1.2,
          device_index: devVal !== "" ? Number(devVal) : null,
        }),
      });
      const data = await res.json();
      if (!data.ok) {
        meter.style.width = "0%";
        out.textContent = data.message || "Test başarısız.";
      } else {
        meter.style.width = `${data.level_percent}%`;
        out.innerHTML = `<strong>${data.signal_status}</strong> • Seviye: %${data.level_percent} • RMS: ${data.rms_dbfs} dBFS • Peak: ${data.peak_dbfs} dBFS`;
      }
    } catch (e) {
      out.textContent = `Hata: ${e.message}`;
    } finally {
      btn.disabled = false;
    }
  });

  // ---- Diagnostics: Camera ----
  $("btn-cam-check").addEventListener("click", async () => {
    const btn = $("btn-cam-check");
    const preview = $("cam-preview-box");
    const info = $("cam-result");
    btn.disabled = true;
    preview.innerHTML = `<span class="muted">Kamera kontrol ediliyor...</span>`;
    try {
      const res = await fetch("/api/diagnostics/camera/check?index=0&preview=true");
      const data = await res.json();
      if (!data.ok) {
        preview.innerHTML = `<span class="red-text">${data.message || "Kamera açılamadı."}</span>`;
        info.innerHTML = `<p class="muted">${data.message || ""}</p>`;
      } else {
        if (data.preview_data_url) {
          preview.innerHTML = `<img src="${data.preview_data_url}" alt="Kamera Önizleme" />`;
        } else {
          preview.innerHTML = `<span class="cyan-text">Kamera aktif (${data.width}x${data.height})</span>`;
        }
        info.innerHTML = `
          <div class="kv-grid">
            <div class="kv-box"><span>Durum</span><strong class="cyan-text">Aktif</strong></div>
            <div class="kv-box"><span>Çözünürlük</span><strong>${data.width} × ${data.height}</strong></div>
            <div class="kv-box"><span>Ort. Parlaklık</span><strong>${data.avg_brightness}</strong></div>
            <div class="kv-box"><span>Kapak Uyarısı</span><strong class="${data.is_covered ? "red-text" : ""}">${data.is_covered ? "Karanlık!" : "Normal"}</strong></div>
          </div>
          <p class="muted small" style="margin-top:10px;">${data.message}</p>
        `;
      }
    } catch (e) {
      preview.innerHTML = `<span class="red-text">Hata: ${e.message}</span>`;
    } finally {
      btn.disabled = false;
    }
  });

  // ---- Optimizer (Safe Cleaner) ----
  function getCleanupSelection() {
    const categoryIds = [];
    const paths = [];
    let totalCount = 0;

    if (!lastScanData || !lastScanData.categories) {
      return { categoryIds, paths, totalCount };
    }

    lastScanData.categories.forEach((cat) => {
      const catCb = document.querySelector(`.clean-cat-cb[data-cat="${cat.id}"]`);
      const allFileCbs = Array.from(document.querySelectorAll(`.clean-file-cb[data-cat="${cat.id}"]`));
      const checkedFileCbs = allFileCbs.filter((cb) => cb.checked);

      // Only send full category_ids for safe temp/cache categories when all shown files remain checked
      const allShownChecked = allFileCbs.length > 0 && checkedFileCbs.length === allFileCbs.length;
      if (cat.id !== "downloads_review" && catCb && catCb.checked && allShownChecked) {
        categoryIds.push(cat.id);
        totalCount += cat.file_count;
      } else {
        checkedFileCbs.forEach((cb) => paths.push(cb.value));
        totalCount += checkedFileCbs.length;
      }
    });

    return { categoryIds, paths, totalCount };
  }

  function updateSelectedCounter() {
    const { totalCount } = getCleanupSelection();
    $("clean-selected-count").textContent = String(totalCount);
    $("btn-clean-selected").disabled = totalCount === 0;
  }

  async function runCleanerScan(keepToast = false) {
    const btn = $("btn-scan-clean");
    const container = $("cleaner-categories");
    const toast = $("cleaner-toast");
    if (!keepToast) toast.style.display = "none";
    btn.disabled = true;
    container.innerHTML = `<div class="card glass empty-state"><p class="muted">Güvenli klasörler taranıyor, lütfen bekleyin...</p></div>`;
    try {
      const res = await fetch("/api/cleaner/scan", { method: "POST" });
      const data = await res.json();
      lastScanData = data;
      $("cleaner-summary").style.display = "flex";
      $("clean-total-files").textContent = String(data.total_files);
      $("clean-total-size").textContent = data.total_human;

      container.innerHTML = data.categories
        .map((cat) => {
          const checked = cat.default_selected ? "checked" : "";
          const filesHtml = cat.files.length
            ? cat.files
                .map(
                  (f) => `
                <div class="file-row">
                  <label class="file-label">
                    <input type="checkbox" class="clean-file-cb" data-cat="${cat.id}" value="${f.path.replace(/"/g, "&quot;")}" ${checked} />
                    <span class="file-name" title="${f.path}">${f.name}</span>
                  </label>
                  <span class="muted">${f.size_human} • ${f.age_days}g</span>
                </div>`
                )
                .join("")
            : `<p class="muted small">Bu kategoride silinecek dosya bulunamadı.</p>`;

          return `
            <div class="card glass cat-card">
              <div class="cat-header">
                <div class="cat-left">
                  <input type="checkbox" class="clean-cat-cb" data-cat="${cat.id}" ${checked} ${cat.file_count === 0 ? "disabled" : ""} />
                  <div>
                    <strong>${cat.label}</strong>
                    <div class="muted small">${cat.description}</div>
                  </div>
                </div>
                <div style="text-align:right;">
                  <strong class="cyan-text">${cat.total_human}</strong>
                  <div class="muted small">${cat.file_count} dosya${cat.truncated ? " (ilk 150 önizlemede)" : ""}</div>
                </div>
              </div>
              <div class="cat-files">${filesHtml}</div>
            </div>
          `;
        })
        .join("");

      container.querySelectorAll(".clean-cat-cb").forEach((cb) => {
        cb.addEventListener("change", () => {
          const catId = cb.dataset.cat;
          container.querySelectorAll(`.clean-file-cb[data-cat="${catId}"]`).forEach((fcb) => {
            fcb.checked = cb.checked;
          });
          updateSelectedCounter();
        });
      });
      container.querySelectorAll(".clean-file-cb").forEach((cb) => {
        cb.addEventListener("change", () => {
          const catId = cb.dataset.cat;
          const allFileCbs = Array.from(container.querySelectorAll(`.clean-file-cb[data-cat="${catId}"]`));
          const catCb = container.querySelector(`.clean-cat-cb[data-cat="${catId}"]`);
          if (catCb) {
            catCb.checked = allFileCbs.length > 0 && allFileCbs.every((x) => x.checked);
          }
          updateSelectedCounter();
        });
      });
      updateSelectedCounter();
    } catch (e) {
      container.innerHTML = `<div class="card glass empty-state"><p class="red-text">Tarama hatası: ${e.message}</p></div>`;
    } finally {
      btn.disabled = false;
    }
  }

  $("btn-scan-clean").addEventListener("click", () => runCleanerScan(false));

  $("btn-clean-selected").addEventListener("click", () => {
    const { totalCount } = getCleanupSelection();
    if (totalCount === 0) return;
    $("confirm-modal-text").textContent = `${totalCount} adet seçili dosya kalıcı olarak silinecek (kilitli/kullanımda olan dosyalar atlanacak). Onaylıyor musunuz?`;
    $("confirm-modal").style.display = "flex";
  });

  $("btn-modal-cancel").addEventListener("click", () => {
    $("confirm-modal").style.display = "none";
  });

  $("btn-modal-confirm").addEventListener("click", async () => {
    $("confirm-modal").style.display = "none";
    const { categoryIds, paths } = getCleanupSelection();
    const toast = $("cleaner-toast");
    try {
      const res = await fetch("/api/cleaner/clean", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm: true, paths, category_ids: categoryIds }),
      });
      const data = await res.json();
      let msg = data.message || "Temizlik tamamlandı.";
      if (data.skipped_sample && data.skipped_sample.length > 0) {
        msg += ` (Örnek kilitli dosyalar: ${data.skipped_sample.slice(0, 5).join(", ")})`;
      }
      toast.style.display = "block";
      toast.textContent = msg;
      loadCleanupHistory();
      // Refresh scan list WITHOUT hiding the toast message
      await runCleanerScan(true);
    } catch (e) {
      toast.style.display = "block";
      toast.textContent = `Temizlik hatası: ${e.message}`;
    }
  });

  async function loadCleanupHistory() {
    const body = $("cleanup-history-body");
    try {
      const res = await fetch("/api/cleaner/history");
      const data = await res.json();
      if (!data.items || !data.items.length) {
        body.innerHTML = `<tr><td colspan="4" class="muted">Kayıt yok.</td></tr>`;
        return;
      }
      body.innerHTML = data.items
        .map(
          (item) => `
        <tr>
          <td>${formatDate(item.ts)}</td>
          <td>${item.files_deleted}</td>
          <td class="cyan-text">${formatBytes(item.bytes_freed)}</td>
          <td>${item.skipped_count}</td>
        </tr>`
        )
        .join("");
    } catch {
      // ignore
    }
  }

  // ---- Benchmark ----
  $("btn-run-bench").addEventListener("click", async () => {
    const btn = $("btn-run-bench");
    const status = $("bench-status-msg");
    btn.disabled = true;
    status.textContent = "Test çalışıyor (~6–8 saniye)...";
    try {
      const res = await fetch("/api/benchmark/run", { method: "POST" });
      const data = await res.json();
      if (!data.ok) {
        status.textContent = data.message || "Benchmark başarısız.";
        return;
      }
      setGauge("gauge-bench", data.total_score);
      $("val-bench").textContent = `${data.total_score}`;
      $("sub-bench-tier").textContent = data.tier || "OK";
      $("bench-cpu").textContent = `${data.cpu_score}`;
      $("bench-ram").textContent = `${data.ram_score}`;
      $("bench-disk").textContent = `${data.disk_score}`;
      const det = data.details || {};
      $("bench-details").innerHTML = `
        <strong>CPU:</strong> ST ${det.cpu?.single_thread_ops_s ?? "--"} ops/s | MT ${det.cpu?.multi_thread_ops_s ?? "--"} ops/s (${det.cpu?.threads_used ?? "?"} thread) &nbsp;•&nbsp;
        <strong>RAM:</strong> ${det.ram?.bandwidth_gbs ?? "--"} GB/s &nbsp;•&nbsp;
        <strong>Disk:</strong> Yazma ${det.disk?.write_mbps ?? "--"} MB/s | Okuma ${det.disk?.read_mbps ?? "--"} MB/s &nbsp;•&nbsp;
        <strong>Süre:</strong> ${data.total_duration_s ?? "--"} sn
      `;
      status.textContent = "Tamamlandı!";
      loadBenchmarkHistory();
    } catch (e) {
      status.textContent = `Hata: ${e.message}`;
    } finally {
      btn.disabled = false;
    }
  });

  async function loadBenchmarkHistory() {
    const body = $("bench-history-body");
    try {
      const res = await fetch("/api/benchmark/history");
      const data = await res.json();
      if (!data.items || !data.items.length) {
        body.innerHTML = `<tr><td colspan="6" class="muted">Kayıt yok.</td></tr>`;
        return;
      }
      body.innerHTML = data.items
        .map(
          (r) => `
        <tr>
          <td>${formatDate(r.ts)}</td>
          <td class="red-text"><strong>${r.total_score}</strong></td>
          <td>${r.cpu_score}</td>
          <td>${r.ram_score}</td>
          <td>${r.disk_score}</td>
          <td><span class="chip cyan">${r.tier || "--"}</span></td>
        </tr>`
        )
        .join("");
    } catch {
      // ignore
    }
  }

  // ---- AI Radar (Phase 2) ----
  function showAiToast(msg, kind = "ok") {
    const toast = $("ai-action-toast");
    if (!toast) return;
    toast.className = `toast${kind === "warn" ? " warn" : kind === "danger" ? " danger" : ""}`;
    toast.textContent = msg;
    toast.style.display = "block";
  }

  function renderRootProcesses(processes) {
    const body = $("ai-root-body");
    if (!body) return;
    if (!processes || !processes.length) {
      body.innerHTML = `<tr><td colspan="4" class="muted">Süreç bilgisi yok.</td></tr>`;
      return;
    }
    body.innerHTML = processes
      .map(
        (p) => `
      <tr>
        <td title="${p.name}"><strong>${p.name}</strong></td>
        <td class="muted">${p.pid}</td>
        <td class="red-text">${Number(p.cpu_percent ?? 0).toFixed(1)}%</td>
        <td class="cyan-text">${Number(p.memory_mb ?? 0).toFixed(1)} MB</td>
      </tr>`
      )
      .join("");
  }

  async function loadRootCause() {
    try {
      const res = await fetch("/api/ml/root-cause?limit=5");
      const data = await res.json();
      if (data.processes) renderRootProcesses(data.processes);
    } catch {
      // ignore
    }
  }

  function trendLabel(trend) {
    if (trend === "rising") return { text: "↑ Yükseliyor", cls: "chip red" };
    if (trend === "falling") return { text: "↓ Düşüyor", cls: "chip cyan" };
    if (trend === "stable") return { text: "→ Stabil", cls: "chip" };
    return { text: "Veri Bekleniyor", cls: "chip" };
  }

  async function loadForecast() {
    try {
      const res = await fetch("/api/ml/forecast");
      const data = await res.json();
      if (!data.ok) {
        $("fc-cpu-val").textContent = "--%";
        $("fc-ram-val").textContent = "--%";
        $("fc-cpu-meta").textContent = data.message || "Veri bekleniyor...";
        $("fc-ram-meta").textContent = data.message || "Veri bekleniyor...";
        return;
      }
      const ct = trendLabel(data.cpu_trend);
      const rt = trendLabel(data.ram_trend);
      $("fc-cpu-val").textContent = data.cpu_forecast != null ? `${data.cpu_forecast}%` : "--%";
      $("fc-ram-val").textContent = data.ram_forecast != null ? `${data.ram_forecast}%` : "--%";
      $("fc-cpu-trend").textContent = ct.text;
      $("fc-cpu-trend").className = ct.cls;
      $("fc-ram-trend").textContent = rt.text;
      $("fc-ram-trend").className = rt.cls;
      $("fc-cpu-meta").textContent = `Mevcut: ${data.cpu_current ?? "--"}% • Eğim: ${data.cpu_slope_per_min ?? 0}%/dk`;
      $("fc-ram-meta").textContent = `Mevcut: ${data.ram_current ?? "--"}% • Eğim: ${data.ram_slope_per_min ?? 0}%/dk`;
    } catch {
      // ignore
    }
  }

  $("btn-ai-retrain").addEventListener("click", async () => {
    const btn = $("btn-ai-retrain");
    btn.disabled = true;
    try {
      const res = await fetch("/api/ml/train", { method: "POST" });
      const data = await res.json();
      showAiToast(data.message || "İşlem tamamlandı.", data.ok ? "ok" : "warn");
      $("ai-reasons-box").textContent = data.message || "İşlem tamamlandı.";
    } catch (e) {
      showAiToast(`Model eğitim hatası: ${e.message}`, "danger");
    } finally {
      btn.disabled = false;
    }
  });

  $("btn-demo-stress").addEventListener("click", async () => {
    const btn = $("btn-demo-stress");
    btn.disabled = true;
    try {
      const res = await fetch("/api/demo/stress-test", { method: "POST" });
      const data = await res.json();
      showAiToast(data.message || "Stres testi başlatıldı.", data.ok ? "ok" : "warn");
    } catch (e) {
      showAiToast(`Stres testi hatası: ${e.message}`, "danger");
      btn.disabled = false;
    }
  });

  $("btn-export-report").addEventListener("click", async () => {
    const btn = $("btn-export-report");
    btn.disabled = true;
    try {
      const res = await fetch("/api/export-report");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const disp = res.headers.get("Content-Disposition") || "";
      const match = disp.match(/filename="?([^"]+)"?/i);
      const filename = match ? match[1] : `netchronos-report.html`;
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showAiToast(`HTML sistem raporu indirildi: ${filename}`, "ok");
    } catch (e) {
      showAiToast(`Rapor dışa aktarma hatası: ${e.message}`, "danger");
    } finally {
      btn.disabled = false;
    }
  });

  $("btn-root-refresh").addEventListener("click", loadRootCause);
  $("btn-ai-refresh").addEventListener("click", loadAnomalies);

  // Periodically refresh 5m forecast while AI Radar tab is visible
  setInterval(() => {
    const panel = $("tab-ai-radar");
    if (panel && panel.classList.contains("active")) {
      loadForecast();
    }
  }, 5000);

  async function loadAnomalies() {
    const body = $("ai-anomaly-body");
    try {
      const res = await fetch("/api/ai/anomalies");
      const data = await res.json();
      if (!data.items || !data.items.length) {
        body.innerHTML = `<tr><td colspan="4" class="muted">Henüz anomali kaydı yok.</td></tr>`;
        return;
      }
      body.innerHTML = data.items
        .map(
          (a) => `
        <tr>
          <td>${formatDate(a.ts)}</td>
          <td><span class="chip ${a.severity === "critical" ? "red" : "cyan"}">${a.severity}</span></td>
          <td>${a.health_score ?? "--"}</td>
          <td>${(a.reasons || []).join(", ") || "--"}</td>
        </tr>`
        )
        .join("");
    } catch {
      // ignore
    }
  }

  // ---- Init ----
  loadSystemInfo();
  connectWS();
  window.addEventListener("resize", drawChart);
})();
