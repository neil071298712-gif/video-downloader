const $ = (id) => document.getElementById(id);
let current = null; // 解析結果
let mode = "video";
let pollTimer = null;

function fmtDuration(sec) {
  if (sec == null || isNaN(sec)) return "時長未知";
  sec = Math.floor(sec);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${m}:${String(s).padStart(2, "0")}`;
}
function showError(el, msg) {
  el.textContent = msg;
  el.hidden = !msg;
}

async function loadPlatforms() {
  try {
    const r = await fetch("/api/platforms");
    const j = await r.json();
    if (j.platforms) {
      $("platformList").textContent = j.platforms.map(p => p.tested ? `${p.name}（已實測）` : `${p.name}（尚未完成實測）`).join("、");
    }
  } catch {}
}
loadPlatforms();

function refreshOptions() {
  const fmtSel = $("formatSel"), qSel = $("qualitySel");
  fmtSel.innerHTML = ""; qSel.innerHTML = "";
  if (!current) return;
  if (mode === "video") {
    $("qualityLabel").textContent = "畫質";
    // 格式：先列出所有在任一畫質出現過的格式，預設 MP4
    const fmts = new Set();
    current.video_options.forEach(o => o.formats.forEach(f => fmts.add(f)));
    const list = ["mp4", "webm"].filter(f => fmts.has(f));
    list.forEach(f => {
      const o = document.createElement("option");
      o.value = f; o.textContent = f.toUpperCase(); fmtSel.appendChild(o);
    });
    // 畫質依所選格式過濾
    const fillQuality = () => {
      const f = fmtSel.value;
      qSel.innerHTML = "";
      current.video_options.filter(o => o.formats.includes(f)).forEach(o => {
        const opt = document.createElement("option");
        opt.value = String(o.height); opt.textContent = o.label; qSel.appendChild(opt);
      });
      if (qSel.options.length) qSel.value = qSel.options[qSel.options.length - 1].value;
    };
    fmtSel.onchange = fillQuality;
    fillQuality();
  } else {
    $("qualityLabel").textContent = "輸出位元率";
    if (!current.has_audio) {
      fmtSel.innerHTML = "<option value=''>原片無聲音</option>";
      return;
    }
    current.audio_options.forEach(a => {
      const o = document.createElement("option");
      o.value = a.format; o.textContent = a.label; fmtSel.appendChild(o);
    });
    const fillBitrate = () => {
      const a = current.audio_options.find(x => x.format === fmtSel.value);
      qSel.innerHTML = "";
      (a ? a.bitrates : []).forEach(b => {
        const opt = document.createElement("option");
        opt.value = String(b); opt.textContent = `${b} kbps`; qSel.appendChild(opt);
      });
      if (qSel.options.length) qSel.value = "192";
    };
    fmtSel.onchange = fillBitrate;
    fillBitrate();
  }
}

$("modeVideo").onclick = () => { mode = "video"; $("modeVideo").classList.add("active"); $("modeAudio").classList.remove("active"); refreshOptions(); };
$("modeAudio").onclick = () => {
  mode = "audio";
  $("modeAudio").classList.add("active"); $("modeVideo").classList.remove("active");
  if (current && !current.has_audio) {
    showError($("dlError"), "原片無聲音，無法使用僅音訊模式");
  } else {
    showError($("dlError"), "");
  }
  refreshOptions();
};

$("parseBtn").onclick = async () => {
  const url = $("urlInput").value.trim();
  showError($("parseError"), "");
  if (!url) { showError($("parseError"), "請先貼上影片連結"); return; }
  $("parseBtn").disabled = true; $("parseBtn").textContent = "解析中…";
  try {
    const r = await fetch("/api/parse", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url }) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || "目前無法取得這支影片");
    current = j; mode = "video";
    $("modeVideo").classList.add("active"); $("modeAudio").classList.remove("active");
    $("result").hidden = false;
    $("title").textContent = j.title;
    $("platform").textContent = j.platform;
    $("duration").textContent = fmtDuration(j.duration);
    $("uploader").textContent = j.uploader ? `上傳者：${j.uploader}` : "";
    if (j.thumbnail) { $("thumb").src = j.thumbnail; $("thumb").hidden = false; } else { $("thumb").hidden = true; }
    $("noAudio").hidden = !!j.has_audio;
    if (!j.has_audio) {
      $("modeAudio").disabled = true;
    } else {
      $("modeAudio").disabled = false;
    }
    $("statusBox").hidden = true; $("fileBtn").hidden = true; showError($("dlError"), "");
    refreshOptions();
    $("result").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (e) {
    showError($("parseError"), e.message || "目前無法取得這支影片");
  } finally {
    $("parseBtn").disabled = false; $("parseBtn").textContent = "解析連結";
  }
};

$("downloadBtn").onclick = async () => {
  if (!current) return;
  const url = $("urlInput").value.trim();
  const format = $("formatSel").value;
  const quality = $("qualitySel").value;
  showError($("dlError"), "");
  if (!format || !quality) { showError($("dlError"), "請先選擇格式與品質"); return; }
  $("downloadBtn").disabled = true; $("downloadBtn").textContent = "處理中…";
  $("statusBox").hidden = false; $("fileBtn").hidden = true;
  $("stageText").textContent = "正在建立任務"; $("pctText").textContent = ""; $("barFill").style.width = "0%";
  try {
    const r = await fetch("/api/download", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url, mode, format, quality }) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || "下載建立失敗");
    pollStatus(j.job_id);
  } catch (e) {
    showError($("dlError"), e.message);
    $("downloadBtn").disabled = false; $("downloadBtn").textContent = "下載";
  }
};

function pollStatus(jobId) {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    try {
      const r = await fetch(`/api/jobs/${jobId}`);
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "查不到任務狀態");
      $("stageText").textContent = j.stage || j.status;
      if (typeof j.progress === "number") {
        $("pctText").textContent = ` ${Math.round(j.progress)}%`;
        $("barFill").style.width = `${j.progress}%`;
      } else {
        $("pctText").textContent = "";
        // 無實際進度時不顯示百分比，只保留狀態文字
        if (j.status !== "done") $("barFill").style.width = "30%";
      }
      if (j.status === "done") {
        clearInterval(pollTimer);
        $("barFill").style.width = "100%";
        $("fileInfo").textContent = `檔案：${j.filename || ""}${j.file_size ? `（${(j.file_size / 1048576).toFixed(1)} MB）` : ""}，下載連結保留 ${j.expires_in_seconds ? Math.round(j.expires_in_seconds / 60) : 60} 分鐘。`;
        const a = $("fileBtn");
        a.href = j.download_url; a.download = j.filename || ""; a.hidden = false;
        $("downloadBtn").disabled = false; $("downloadBtn").textContent = "下載";
      } else if (j.status === "failed") {
        clearInterval(pollTimer);
        showError($("dlError"), j.error || "處理失敗，請改選其他畫質或格式再試");
        $("downloadBtn").disabled = false; $("downloadBtn").textContent = "下載";
      }
    } catch (e) {
      clearInterval(pollTimer);
      showError($("dlError"), e.message);
      $("downloadBtn").disabled = false; $("downloadBtn").textContent = "下載";
    }
  }, 1000);
}
