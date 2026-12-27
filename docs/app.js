(() => {
  "use strict";

  const SPEEDS = [1.0, 1.25, 1.5];
  let speedIndex = 0;

  const els = {
    todayBadge: document.getElementById("today-badge"),
    loadingPanel: document.getElementById("loading-panel"),
    stalePanel: document.getElementById("stale-panel"),
    staleReason: document.getElementById("stale-reason"),
    staleTodayDate: document.getElementById("stale-today-date"),
    staleDataDate: document.getElementById("stale-data-date"),
    staleLastLog: document.getElementById("stale-last-log"),
    retryBtn: document.getElementById("retry-btn"),
    todayContent: document.getElementById("today-content"),
    briefingDateTitle: document.getElementById("briefing-date-title"),
    metaDuration: document.getElementById("meta-duration"),
    metaCounts: document.getElementById("meta-counts"),
    metaGenerated: document.getElementById("meta-generated"),
    playToggleBtn: document.getElementById("play-toggle-btn"),
    playIcon: document.getElementById("play-icon"),
    playLabel: document.getElementById("play-label"),
    currentTime: document.getElementById("current-time"),
    totalTime: document.getElementById("total-time"),
    seekSlider: document.getElementById("seek-slider"),
    rewindBtn: document.getElementById("rewind-btn"),
    speedBtn: document.getElementById("speed-btn"),
    forwardBtn: document.getElementById("forward-btn"),
    playerError: document.getElementById("player-error"),
    audio: document.getElementById("news-audio"),
    domesticList: document.getElementById("domestic-list"),
    internationalList: document.getElementById("international-list"),
  };

  function getTaipeiTodayISO() {
    const now = new Date();
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Asia/Taipei",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(now);
    const map = {};
    for (const p of parts) {
      map[p.type] = p.value;
    }
    return `${map.year}-${map.month}-${map.day}`;
  }

  function formatTaipeiDatePretty(isoDate) {
    const [y, m, d] = isoDate.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d, 12, 0, 0));
    const weekdays = ["週日", "週一", "週二", "週三", "週四", "週五", "週六"];
    return `${y} 年 ${m} 月 ${d} 日（${weekdays[dt.getUTCDay()]}）`;
  }

  function formatMMSS(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const whole = Math.floor(sec);
    const m = Math.floor(whole / 60);
    const s = whole % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function showStale({ todayISO, dataDate, reason, lastLogText }) {
    els.loadingPanel.classList.add("hidden");
    els.todayContent.classList.add("hidden");
    els.stalePanel.classList.remove("hidden");

    els.staleReason.textContent = reason;
    els.staleTodayDate.textContent = `${todayISO}（${formatTaipeiDatePretty(todayISO)}）`;
    els.staleDataDate.textContent = dataDate || "尚無資料";
    els.staleLastLog.textContent = lastLogText || "尚無排程紀錄";
  }

  function setPlayingUI(isPlaying) {
    els.playToggleBtn.classList.toggle("is-playing", isPlaying);
    els.playIcon.textContent = isPlaying ? "❚❚" : "▶";
    els.playLabel.textContent = isPlaying ? "暫停播放" : "點一下播放今日新聞";
  }

  function renderNewsList(container, items, isIntl) {
    container.innerHTML = "";
    items.forEach((item, index) => {
      const li = document.createElement("li");
      li.className = "news-card";

      const meta = document.createElement("div");
      meta.className = "news-meta";

      const badge = document.createElement("span");
      badge.className = isIntl ? "num-badge intl" : "num-badge";
      badge.textContent = `${item.category_label} ${index + 1}`;

      const source = document.createElement("span");
      source.className = "source-tag";
      source.textContent = item.source_name;

      const pub = document.createElement("span");
      pub.className = "pub-time";
      pub.textContent = item.published_display || "";

      meta.append(badge, source, pub);

      const h3 = document.createElement("h3");
      h3.className = "news-headline";
      h3.textContent = item.headline;

      const p = document.createElement("p");
      p.className = "news-brief";
      p.textContent = item.brief;

      const link = document.createElement("a");
      link.className = "source-link";
      link.href = item.source_url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = `查看 ${item.source_name} 原文 ↗`;

      li.append(meta, h3, p, link);
      container.appendChild(li);
    });
  }

  let playerBound = false;

  function setupPlayer(audioMeta) {
    const version = encodeURIComponent(audioMeta.version || Date.now());
    const audioSrc = `${audioMeta.path}?v=${version}`;
    els.audio.src = audioSrc;
    els.audio.load();

    const fallbackDuration = Number(audioMeta.duration_sec) || 0;
    els.totalTime.textContent = formatMMSS(fallbackDuration);
    els.metaDuration.textContent = audioMeta.duration_display || formatMMSS(fallbackDuration);
    els.audio.dataset.fallbackDuration = String(fallbackDuration);

    if (playerBound) return;
    playerBound = true;

    const getDuration = () => {
      if (Number.isFinite(els.audio.duration) && els.audio.duration > 0) {
        return els.audio.duration;
      }
      return Number(els.audio.dataset.fallbackDuration) || 0;
    };

    els.playToggleBtn.addEventListener("click", async () => {
      els.playerError.classList.add("hidden");
      if (els.audio.paused) {
        try {
          await els.audio.play();
        } catch (err) {
          els.playerError.textContent = "無法開始播放音檔，請確認網路連線後再點一次。";
          els.playerError.classList.remove("hidden");
        }
      } else {
        els.audio.pause();
      }
    });

    els.audio.addEventListener("play", () => setPlayingUI(true));
    els.audio.addEventListener("pause", () => setPlayingUI(false));
    els.audio.addEventListener("ended", () => {
      setPlayingUI(false);
      els.seekSlider.value = "0";
      els.currentTime.textContent = "0:00";
    });

    els.audio.addEventListener("loadedmetadata", () => {
      if (Number.isFinite(els.audio.duration) && els.audio.duration > 0) {
        els.totalTime.textContent = formatMMSS(els.audio.duration);
        els.metaDuration.textContent = formatMMSS(els.audio.duration);
      }
    });

    els.audio.addEventListener("timeupdate", () => {
      const dur = getDuration();
      if (dur > 0) {
        const pct = Math.min(100, (els.audio.currentTime / dur) * 100);
        els.seekSlider.value = String(pct);
      }
      els.currentTime.textContent = formatMMSS(els.audio.currentTime);
    });

    els.audio.addEventListener("error", () => {
      els.playerError.textContent = "音檔載入失敗，請重新整理頁面再試。";
      els.playerError.classList.remove("hidden");
      setPlayingUI(false);
    });

    els.seekSlider.addEventListener("input", () => {
      const dur = getDuration();
      if (dur > 0) {
        els.audio.currentTime = (Number(els.seekSlider.value) / 100) * dur;
      }
    });

    els.rewindBtn.addEventListener("click", () => {
      els.audio.currentTime = Math.max(0, els.audio.currentTime - 15);
    });

    els.forwardBtn.addEventListener("click", () => {
      const dur = getDuration();
      els.audio.currentTime = Math.min(dur || els.audio.currentTime + 15, els.audio.currentTime + 15);
    });

    els.speedBtn.addEventListener("click", () => {
      speedIndex = (speedIndex + 1) % SPEEDS.length;
      const rate = SPEEDS[speedIndex];
      els.audio.playbackRate = rate;
      els.speedBtn.textContent = `${rate.toFixed(rate % 1 === 0 ? 1 : 2)}x`;
    });
  }

  async function fetchJsonNoCache(path) {
    const sep = path.includes("?") ? "&" : "?";
    const resp = await fetch(`${path}${sep}_=${Date.now()}`, { cache: "no-store" });
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status}`);
    }
    return resp.json();
  }

  async function loadBriefing() {
    const todayISO = getTaipeiTodayISO();
    els.todayBadge.textContent = `台灣今日：${todayISO}`;
    els.loadingPanel.classList.remove("hidden");
    els.stalePanel.classList.add("hidden");
    els.todayContent.classList.add("hidden");

    let lastLogText = "尚無排程紀錄";
    try {
      const logs = await fetchJsonNoCache("data/run-log.json");
      if (Array.isArray(logs) && logs.length > 0) {
        const latest = logs[0];
        const statusText = latest.status === "ok" ? "成功" : `失敗（${latest.error || "未知原因"}）`;
        lastLogText = `${latest.date || "—"}｜${statusText}`;
      }
    } catch (_) {
      // run-log.json 非必要，載入失敗不影響主判定
    }

    let data;
    try {
      data = await fetchJsonNoCache("data/latest.json");
    } catch (err) {
      showStale({
        todayISO,
        dataDate: "讀取失敗",
        reason: "無法取得今日新聞資料檔，可能尚未完成首次產製或網路連線異常。系統不會以舊聞冒充今日新聞。",
        lastLogText,
      });
      return;
    }

    // 嚴格驗證：狀態必須 ok、日期必須是台灣今天、篇數國內4+國際3、音檔長度 3～5 分鐘
    if (data.status !== "ok") {
      showStale({
        todayISO,
        dataDate: data.date || "未知",
        reason: `今日新聞產製失敗（${data.error || "產製程序未完成"}），為避免誤導，系統明確標示今天尚未更新。`,
        lastLogText,
      });
      return;
    }

    if (data.date !== todayISO) {
      showStale({
        todayISO,
        dataDate: data.date || "未知",
        reason: `今日（${todayISO}）06:30 排程尚未完成或產製失敗，目前網站資料仍停留在 ${data.date || "先前日期"}。為避免將舊新聞冒充為今日新聞，系統已暫停顯示舊版播報。`,
        lastLogText,
      });
      return;
    }

    const items = Array.isArray(data.items) ? data.items : [];
    const domesticItems = items.filter((it) => it.category === "domestic");
    const internationalItems = items.filter((it) => it.category === "international");
    const durationSec = Number(data.audio && data.audio.duration_sec);

    if (
      domesticItems.length !== 4 ||
      internationalItems.length !== 3 ||
      !data.audio ||
      !data.audio.path ||
      !Number.isFinite(durationSec) ||
      durationSec < 180 ||
      durationSec > 300
    ) {
      showStale({
        todayISO,
        dataDate: data.date,
        reason: "今日產出的新聞篇數或音檔長度未通過 3～5 分鐘完整性檢查，為維持品質暫不發布。",
        lastLogText,
      });
      return;
    }

    // 全部驗證通過：渲染今日畫面
    els.briefingDateTitle.textContent = data.date_display || formatTaipeiDatePretty(todayISO);
    els.metaCounts.textContent = `國內 ${domesticItems.length} 則 · 國際 ${internationalItems.length} 則`;
    els.metaGenerated.textContent = `更新時間：${data.generated_display || "今日"}（台灣時間）`;

    renderNewsList(els.domesticList, domesticItems, false);
    renderNewsList(els.internationalList, internationalItems, true);
    setupPlayer(data.audio);

    els.loadingPanel.classList.add("hidden");
    els.stalePanel.classList.add("hidden");
    els.todayContent.classList.remove("hidden");
  }

  els.retryBtn.addEventListener("click", () => {
    loadBriefing();
  });

  loadBriefing();
})();
