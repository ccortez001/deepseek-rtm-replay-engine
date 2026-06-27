/**
 * ORB Replay HUD — TradingView-style bar replay on your local NQ 5m RTH data.
 */
(function () {
  const ET = "America/New_York";

  let sessions = [];
  let issueDates = [];
  let sessionIdx = 0;
  let payload = null;
  let barIdx = 0;
  let playing = false;
  let playTimer = null;
  let issueCursor = 0;
  let fixedRangeSet = false;

  /** Cumulative equity across sequential prev/next day navigation. */
  let runChain = {
    anchor: 100000,
    days: [],
    sequential: false,
  };

  let priceChart = null;
  let candleSeries = null;
  let priceLines = [];
  let crosshairActive = false;
  const $ = (id) => document.getElementById(id);

  function showError(msg) {
    const el = $("error-banner");
    if (!msg) { el.classList.add("hidden"); el.textContent = ""; return; }
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  /** Clear ET time e.g. "10:15 AM ET" */
  function fmtEt(unix, withEt = true) {
    if (!unix) return "—";
    const t = new Date(unix * 1000).toLocaleString("en-US", {
      timeZone: ET,
      hour: "numeric",
      minute: "2-digit",
      hour12: true,
    });
    return withEt ? `${t} ET` : t;
  }

  /** Axis labels: 9:30a, 10a, 11:30a … */
  function fmtAxisTick(unix) {
    if (!unix) return "";
    const d = new Date(unix * 1000);
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: ET,
      hour: "numeric",
      minute: "2-digit",
      hour12: true,
    }).formatToParts(d);
    const hour = parts.find((p) => p.type === "hour")?.value || "";
    const minute = parts.find((p) => p.type === "minute")?.value || "00";
    const dayPeriod = parts.find((p) => p.type === "dayPeriod")?.value?.toLowerCase() || "";
    if (minute === "00") return `${hour}${dayPeriod.charAt(0)}`;
    if (minute === "30") return `${hour}:${minute}${dayPeriod.charAt(0)}`;
    return "";
  }

  function fmtNum(n, { min = 0, max = 2 } = {}) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    return v.toLocaleString("en-US", {
      minimumFractionDigits: min,
      maximumFractionDigits: max,
      useGrouping: true,
    });
  }

  function fmtPrice(n) {
    return fmtNum(n, { min: 2, max: 2 });
  }

  function fmtPts(n) {
    return fmtNum(n, { min: 1, max: 1 });
  }

  function fmtMoney(n, { signed = false, decimals = 0 } = {}) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    const abs = Math.abs(v).toLocaleString("en-US", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
      useGrouping: true,
    });
    if (signed) {
      if (v > 0) return `+$${abs}`;
      if (v < 0) return `-$${abs}`;
      return `$${abs}`;
    }
    return v >= 0 ? `$${abs}` : `-$${abs}`;
  }

  function fmtPnL(n) {
    return fmtMoney(n, { signed: true, decimals: 0 });
  }

  function parseNumInput(raw) {
    const v = Number(String(raw).replace(/,/g, "").trim());
    return Number.isFinite(v) ? v : 0;
  }

  async function fetchJson(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  }

  function applyFixedTimeRange(chart, window) {
    if (!chart || !window) return;
    chart.timeScale().setVisibleRange({ from: window.from, to: window.to });
  }

  function fmtPct(n, signed = true) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    const s = v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (!signed) return `${s}%`;
    return v > 0 ? `+${s}%` : `${s}%`;
  }

  function decisionLogClass(verdict) {
    if (verdict === "taken_long" || verdict === "signal_long") return "entry-signal-long";
    if (verdict === "taken_short" || verdict === "signal_short") return "entry-signal-short";
    if (verdict?.startsWith("blocked")) return "entry-blocked";
    if (verdict?.startsWith("inside") || verdict?.startsWith("near")) return "entry-inside";
    if (verdict === "no_trade" || verdict === "no_trade_summary") return "no_trade";
    if (verdict === "orb_complete") return "orb_complete";
    if (verdict === "window_closed") return "no_trade_summary";
    if (verdict === "session_skip" || verdict === "outside_window" || verdict === "after_trade") return "entry-muted";
    if (verdict === "ignored_after_trade") return "entry-blocked";
    return "entry-check";
  }

  function crosshairTimeUnix(time) {
    if (typeof time === "number" && Number.isFinite(time)) return time;
    if (time && typeof time === "object" && time.year != null) {
      return Math.floor(Date.UTC(time.year, (time.month || 1) - 1, time.day || 1) / 1000);
    }
    return null;
  }

  function currentReplayBar() {
    if (!payload?.bars?.length) return null;
    return payload.bars[barIdx] ?? null;
  }

  function renderOhlcLegend(bar) {
    const el = $("ohlc-legend");
    if (!el) return;
    if (!bar || !Number.isFinite(Number(bar.open))) {
      el.classList.add("hidden");
      el.innerHTML = "";
      return;
    }
    const up = Number(bar.close) >= Number(bar.open);
    const cls = up ? "up" : "down";
    el.classList.remove("hidden");
    el.innerHTML = `
      <div class="ohlc-time">${fmtEt(bar.time)}</div>
      <div class="ohlc-row">
        <span class="ohlc-cell"><span class="lbl">O</span><b class="${cls}">${fmtPrice(bar.open)}</b></span>
        <span class="ohlc-cell"><span class="lbl">H</span><b class="${cls}">${fmtPrice(bar.high)}</b></span>
        <span class="ohlc-cell"><span class="lbl">L</span><b class="${cls}">${fmtPrice(bar.low)}</b></span>
        <span class="ohlc-cell"><span class="lbl">C</span><b class="${cls}">${fmtPrice(bar.close)}</b></span>
      </div>`;
  }

  function barFromCrosshair(param) {
    if (!param?.point || param.time === undefined) return null;
    const data = param.seriesData?.get(candleSeries);
    if (data && data.open !== undefined) {
      const t = crosshairTimeUnix(param.time) ?? param.time;
      return { time: t, open: data.open, high: data.high, low: data.low, close: data.close };
    }
    const t = crosshairTimeUnix(param.time);
    if (t == null) return null;
    return payload?.bars?.find((b) => b.time === t) ?? null;
  }

  function setupCrosshairOhlc() {
    if (!priceChart) return;
    const crosshairMode = LightweightCharts.CrosshairMode?.Normal ?? 0;
    priceChart.applyOptions({ crosshair: { mode: crosshairMode } });
    priceChart.subscribeCrosshairMove((param) => {
      if (!param.point) {
        crosshairActive = false;
        renderOhlcLegend(currentReplayBar());
        return;
      }
      crosshairActive = true;
      const hovered = barFromCrosshair(param);
      if (hovered) renderOhlcLegend(hovered);
    });
  }


  function resizeChart() {
    const pm = $("price-chart");
    if (!priceChart || !pm) return;
    const pw = pm.clientWidth || pm.offsetWidth || 800;
    const ph = Math.max(pm.clientHeight || 360, 260);
    priceChart.applyOptions({ width: pw, height: ph });
    if (payload?.chart_window) {
      applyFixedTimeRange(priceChart, payload.chart_window);
    }
  }

  function initCharts() {
    const pm = $("price-chart");
    const pw = pm.clientWidth || pm.offsetWidth || 800;
    const ph = Math.max(pm.clientHeight || 360, 260);

    const timeScaleBase = {
      timeVisible: true,
      secondsVisible: false,
      borderColor: "#1e2a38",
      fixLeftEdge: true,
      fixRightEdge: true,
      tickMarkFormatter: (time) => fmtAxisTick(time),
    };

    const chartOpts = {
      layout: { background: { color: "#121a24" }, textColor: "#9eb0c4" },
      grid: { vertLines: { color: "#1a2430" }, horzLines: { color: "#1a2430" } },
      localization: {
        locale: "en-US",
        timeFormatter: (t) => fmtEt(t, true),
        priceFormatter: (price) => fmtPrice(price),
      },
      rightPriceScale: { borderColor: "#1e2a38" },
    };

    if (typeof LightweightCharts === "undefined") {
      throw new Error("Chart library failed to load. Check internet connection or restart the HUD.");
    }

    priceChart = LightweightCharts.createChart(pm, { ...chartOpts, width: pw, height: ph });
    priceChart.applyOptions({ timeScale: timeScaleBase });
    candleSeries = priceChart.addCandlestickSeries({
      upColor: "#2eb872",
      downColor: "#e05d5d",
      borderVisible: false,
      wickUpColor: "#2eb872",
      wickDownColor: "#e05d5d",
    });

    window.addEventListener("resize", resizeChart);
    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => resizeChart()).observe(pm);
    }
    setupCrosshairOhlc();
  }

  function clearPriceLines() {
    priceLines.forEach((pl) => candleSeries.removePriceLine(pl));
    priceLines = [];
  }

  function addPriceLine(price, color, title, lineWidth = 2, style = LightweightCharts.LineStyle.Solid) {
    if (!Number.isFinite(price)) return;
    priceLines.push(candleSeries.createPriceLine({
      price,
      color,
      lineWidth,
      lineStyle: style,
      axisLabelVisible: true,
      title,
    }));
  }

  const ORB_YELLOW = "#f0b429";

  /** Running ORB high/low while bars print inside configured ORB window */
  function developingOrb(visibleBars, orbWindow) {
    if (!orbWindow) return { high: null, low: null, forming: false };
    const inOrb = visibleBars.filter((b) => b.time >= orbWindow.from && b.time < orbWindow.to);
    if (!inOrb.length) return { high: null, low: null, forming: false };
    return {
      high: Math.max(...inOrb.map((b) => b.high)),
      low: Math.min(...inOrb.map((b) => b.low)),
      forming: true,
    };
  }

  /** ORB high / low / mid — always drawn together once levels are known */
  function drawOrbPriceLines(high, low, { forming = false } = {}) {
    if (!Number.isFinite(high) || !Number.isFinite(low)) return;
    const mid = (high + low) / 2;
    const tag = forming ? " (forming)" : "";
    addPriceLine(high, ORB_YELLOW, `ORB high${tag}`, 2, LightweightCharts.LineStyle.Solid);
    addPriceLine(low, ORB_YELLOW, `ORB low${tag}`, 2, LightweightCharts.LineStyle.Solid);
    addPriceLine(mid, ORB_YELLOW, `ORB mid${tag}`, 1, LightweightCharts.LineStyle.Dashed);
  }

  function resolveOrbLevels(curTime, visible, orbWindow, ann) {
    const orb = payload.orb_levels || ann.orb || {};
    const hi = Number(orb.high);
    const lo = Number(orb.low);
    const orbDone = ann.orb_complete_time != null && curTime >= ann.orb_complete_time;
    const pastOrbWindow = orbWindow && curTime >= orbWindow.to;

    if (Number.isFinite(hi) && Number.isFinite(lo) && (orbDone || pastOrbWindow)) {
      return { high: hi, low: lo, forming: false };
    }
    const forming = developingOrb(visible, orbWindow);
    if (forming.high != null && forming.low != null) {
      return { high: forming.high, low: forming.low, forming: true };
    }
    if (Number.isFinite(hi) && Number.isFinite(lo)) {
      return { high: hi, low: lo, forming: false };
    }
    return null;
  }

  function buildMarkers(curTime) {
    const ann = payload.chart_annotations || {};
    const markers = (ann.markers || [])
      .filter((m) => m.time <= curTime)
      .map((m) => ({
        time: m.time,
        position: m.position,
        shape: m.shape,
        color: m.color,
        text: m.text || "",
        size: m.size ?? 1.2,
      }));
    markers.sort((a, b) => a.time - b.time);
    return markers;
  }

  function visibleTradePriceLines(curTime) {
    const ann = payload.chart_annotations || {};
    const entryTime = ann.entry_time || 0;
    const entryDone = entryTime > 0 && curTime >= entryTime;
    const lines = [];
    for (const pl of ann.price_lines || []) {
      const kind = pl.kind || "";
      if (kind === "orb_high" || kind === "orb_low" || kind === "orb_mid") continue;
      if ((kind === "scale_target" || kind === "stop") && !entryDone) continue;
      if (pl.line_visible === false) continue;
      lines.push(pl);
    }
    return lines;
  }

  function renderFills(curTime) {
    const tbody = $("exec-table")?.querySelector("tbody");
    if (!tbody) return;
    tbody.innerHTML = "";

    for (const f of payload.fills || []) {
      if (f.time > curTime) continue;
      const tr = document.createElement("tr");
      const cls = f.side === "entry" ? "entry" : f.leg_pnl > 0 ? "win" : f.leg_pnl < 0 ? "loss" : "exit";
      tr.className = `${cls} visible`;
      const legPnl = f.side === "entry" ? "—" : fmtPnL(f.leg_pnl);
      tr.innerHTML = `
        <td>${fmtEt(f.time)}</td>
        <td>${f.label}</td>
        <td>${f.qty}</td>
        <td>${fmtPrice(f.price)}</td>
        <td>${legPnl}</td>
        <td>${fmtMoney(f.equity, { decimals: 0 })}</td>`;
      tbody.appendChild(tr);
    }
  }

  function resetRunChain(anchor) {
    runChain = {
      anchor,
      days: [],
      sequential: false,
    };
  }

  function recordDayFromPayload(p) {
    if (!p?.session_date) return;
    const stats = p.session_stats || {};
    const entry = {
      date: p.session_date,
      startEquity: Number(p.equity_start) || runChain.anchor,
      endEquity: Number(p.equity_end) ?? Number(stats.final_equity) ?? runChain.anchor,
      wins: stats.wins || 0,
      losses: stats.losses || 0,
      sessionPeak: Number(stats.peak_equity) || Number(p.equity_end) || runChain.anchor,
      sessionMaxDd: Number(stats.max_drawdown_pct) || 0,
    };
    const idx = runChain.days.findIndex((d) => d.date === entry.date);
    if (idx >= 0) runChain.days[idx] = entry;
    else runChain.days.push(entry);
  }

  function runDayIndex(dateStr) {
    return runChain.days.findIndex((d) => d.date === dateStr);
  }

  function resolveCarryCapital(targetDate, delta) {
    const targetIdx = runDayIndex(targetDate);
    if (targetIdx >= 0) return runChain.days[targetIdx].startEquity;

    const curDate = payload?.session_date || $("session-date").value;
    const curIdx = runDayIndex(curDate);

    if (delta > 0) {
      if (curIdx >= 0) return runChain.days[curIdx].endEquity;
    } else if (curIdx > 0) {
      return runChain.days[curIdx - 1].startEquity;
    }
    return runChain.anchor;
  }

  function isCumulativeRun() {
    if (!payload || !runChain.sequential) return false;
    const dayStart = Number(payload.equity_start) || 0;
    return runChain.days.length > 1 || Math.abs(dayStart - runChain.anchor) > 0.01;
  }

  function applyRunOverlay(dayState, curTime) {
    if (!isCumulativeRun()) {
      return { ...dayState, cumulative: false };
    }

    const dayIdx = runDayIndex(payload.session_date);
    let priorWins = 0;
    let priorLosses = 0;
    let priorPeak = runChain.anchor;
    let priorMaxDd = 0;

    for (let i = 0; i < dayIdx; i++) {
      const d = runChain.days[i];
      if (!d) continue;
      priorWins += d.wins;
      priorLosses += d.losses;
      priorPeak = Math.max(priorPeak, d.sessionPeak);
      const dd = priorPeak > 0 ? ((priorPeak - d.endEquity) / priorPeak) * 100 : 0;
      priorMaxDd = Math.max(priorMaxDd, d.sessionMaxDd, dd);
    }

    const runEquity = dayState.equity;
    const runPeak = Math.max(priorPeak, dayState.peak);
    const runCumPnl = runEquity - runChain.anchor;
    const runCumPct = runChain.anchor ? (runCumPnl / runChain.anchor) * 100 : 0;
    const runWins = priorWins + dayState.wins;
    const runLosses = priorLosses + dayState.losses;
    const runClosed = runWins + runLosses;
    const runWinRate = runClosed ? (runWins / runClosed) * 100 : null;
    const runPeakPct = runChain.anchor ? ((runPeak - runChain.anchor) / runChain.anchor) * 100 : 0;
    const ddNow = runPeak > 0 ? ((runPeak - runEquity) / runPeak) * 100 : 0;
    const runMaxDd = Math.max(priorMaxDd, dayState.maxDrawdownPct, ddNow);

    return {
      ...dayState,
      cumulative: true,
      runDayNum: dayIdx >= 0 ? dayIdx + 1 : runChain.days.length,
      runDayCount: runChain.days.length,
      dayPnl: dayState.cumPnl,
      dayPct: dayState.cumPct,
      equity: runEquity,
      cumPnl: runCumPnl,
      cumPct: runCumPct,
      peak: runPeak,
      peakPct: runPeakPct,
      maxDrawdownPct: runMaxDd,
      wins: runWins,
      losses: runLosses,
      winRate: runWinRate,
    };
  }

  function getEquityLog() {
    if (!payload) return [];
    if (payload.equity_log?.length) return payload.equity_log;
    return buildEquityFallback();
  }

  function inferPointValue() {
    const fills = payload.fills || [];
    const entry = fills.find((f) => f.side === "entry");
    const exit = fills.find((f) => f.side !== "entry" && Number(f.leg_pnl));
    if (entry && exit) {
      const diff = Number(exit.price) - Number(entry.price);
      const qty = Number(exit.qty) || 0;
      if (diff && qty) {
        const pv = Math.abs(Number(exit.leg_pnl) / (diff * qty));
        if (Number.isFinite(pv) && pv > 0) return pv;
      }
    }
    return payload.strategy_config?.symbol === "NQ" ? 20 : 2;
  }

  function openPositionAt(curTime) {
    let entry = null;
    let qty = 0;
    for (const f of payload.fills || []) {
      if (Number(f.time) > curTime) continue;
      if (f.side === "entry") {
        entry = f;
        qty = Number(f.qty) || 0;
      } else {
        qty -= Number(f.qty) || 0;
      }
    }
    if (!entry || qty <= 0) return null;
    const label = String(entry.label || "").toUpperCase();
    const long = label.includes("L") || (!label.includes("S") && payload.orb_levels?.long_bias !== false);
    return { qty, entryPrice: Number(entry.price), long };
  }

  function liveEquityState(curTime) {
    const start = Number(payload.equity_start) || 0;
    const stats = payload.session_stats || {};
    const visible = getEquityLog().filter((e) => Number(e.time) <= curTime);

    let realizedEquity = start;
    let realizedCumPnl = 0;
    let realizedCumPct = 0;
    let peak = start;
    let maxDd = 0;
    let wins = 0;
    let losses = 0;
    let hasEntry = false;
    let last = null;
    let sessionEndEvent = null;

    for (const e of visible) {
      last = e;
      if (e.outcome === "ENTRY") hasEntry = true;
      if (e.outcome === "WIN") wins += 1;
      if (e.outcome === "LOSS") losses += 1;
      if (e.outcome === "SESSION_END" || e.outcome === "FLAT") sessionEndEvent = e;

      if (
        e.cum_pnl != null
        && ["WIN", "LOSS", "FLAT", "SESSION_END"].includes(e.outcome)
      ) {
        realizedCumPnl = Number(e.cum_pnl) || 0;
        realizedCumPct = Number(e.cum_pct) ?? (start ? (realizedCumPnl / start) * 100 : 0);
        realizedEquity = Number(e.equity) ?? start + realizedCumPnl;
      } else if (e.outcome === "START" || e.outcome === "ENTRY") {
        realizedEquity = Number(e.equity) ?? realizedEquity;
      }

      if (e.peak_equity != null) peak = Math.max(peak, Number(e.peak_equity));
      if (e.max_drawdown_pct != null) maxDd = Math.max(maxDd, Number(e.max_drawdown_pct));
    }

    const closed = wins + losses;
    const hasExits = closed > 0;
    const sessionDone = payload.bars?.length
      && curTime >= payload.bars[payload.bars.length - 1].time;
    const openPos = !sessionDone ? openPositionAt(curTime) : null;

    let cumPnl = realizedCumPnl;
    let cumPct = realizedCumPct;
    let equity = realizedEquity;
    let mtmActive = false;

    if (openPos) {
      const bar = payload.bars?.find((b) => b.time === curTime) || currentReplayBar();
      if (bar && Number.isFinite(Number(bar.close))) {
        const pv = inferPointValue();
        const pts = openPos.long
          ? Number(bar.close) - openPos.entryPrice
          : openPos.entryPrice - Number(bar.close);
        const mtm = pts * pv * openPos.qty;
        cumPnl = realizedCumPnl + mtm;
        cumPct = start ? (cumPnl / start) * 100 : 0;
        equity = start + cumPnl;
        peak = Math.max(peak, equity);
        const ddNow = peak > 0 ? ((peak - equity) / peak) * 100 : 0;
        maxDd = Math.max(maxDd, ddNow);
        mtmActive = true;
      }
    }

    let winRate = closed ? (wins / closed) * 100 : null;
    let rr = null;
    let sharpe = null;

    if (hasExits && stats.initial_risk_usd) {
      rr = cumPnl / stats.initial_risk_usd;
    }
    if (sessionEndEvent || sessionDone) {
      const end = sessionEndEvent || (last?.outcome === "SESSION_END" ? last : null);
      if (end?.rr != null) rr = end.rr;
      if (end?.win_rate_pct != null) winRate = end.win_rate_pct;
      if (end?.sharpe != null) sharpe = end.sharpe;
      else if (sessionDone) sharpe = stats.sharpe;
      if (end?.outcome === "SESSION_END") {
        cumPnl = Number(end.cum_pnl) ?? cumPnl;
        cumPct = Number(end.cum_pct) ?? cumPct;
        equity = Number(end.equity) ?? equity;
        maxDd = Number(end.max_drawdown_pct) ?? maxDd;
        if (end.rr != null) rr = end.rr;
        mtmActive = false;
      }
    }

    const peakPct = start ? ((peak - start) / start) * 100 : 0;
    const positionOpen = !!openPos;
    const started = visible.some((e) => e.outcome === "START") || visible.length > 0;

    const dayState = {
      equity,
      cumPnl,
      cumPct,
      peak,
      peakPct,
      maxDrawdownPct: maxDd,
      wins,
      losses,
      winRate,
      rr,
      sharpe,
      hasEntry,
      hasExits,
      positionOpen,
      mtmActive,
      started,
      sessionDone,
      noTradeDay: !payload.has_trade,
    };

    return applyRunOverlay(dayState, curTime);
  }

  function equityLogClass(outcome) {
    if (outcome === "START") return "equity-start";
    if (outcome === "ENTRY") return "equity-entry";
    if (outcome === "WIN") return "equity-win";
    if (outcome === "LOSS") return "equity-loss";
    if (outcome === "SESSION_END" || outcome === "FLAT") return "equity-end";
    return "equity-flat";
  }

  function renderEquityLog(curTime) {
    const el = $("equity-log");
    if (!el) return;
    el.innerHTML = "";
    for (const e of getEquityLog()) {
      const li = document.createElement("li");
      li.className = equityLogClass(e.outcome);
      li.textContent = `${fmtEt(e.time)} — ${e.message}`;
      if (Number(e.time) <= curTime) li.classList.add("visible");
      el.appendChild(li);
    }
    el.scrollTop = el.scrollHeight;
  }

  function renderEquityStats(curTime) {
    const el = $("equity-grid");
    if (!el) return;
    const s = liveEquityState(curTime);
    const showMetrics = !!(payload?.bars?.length);
    const pnlLabel = s.cumulative ? "Run P/L" : "Session P/L";
    const pctLabel = s.cumulative ? "Run %" : "Session %";
    const showRunDd = s.cumulative
      ? s.runDayNum > 1 || s.hasEntry || s.hasExits || s.sessionDone
      : s.hasEntry || s.hasExits || s.mtmActive;

    let status = "";
    if (s.cumulative) {
      const dayNote = s.sessionDone && showMetrics
        ? ` · today ${fmtMoney(s.dayPnl, { signed: true })}`
        : "";
      status = `<div class="equity-status flat">Run day ${s.runDayNum}${dayNote}</div>`;
    } else if (s.positionOpen && s.mtmActive) {
      status = '<div class="equity-status open">Open — mark-to-market P/L (updates each bar)</div>';
    } else if (s.positionOpen) {
      status = '<div class="equity-status open">Position open</div>';
    } else if (s.sessionDone && s.hasExits) {
      status = `<div class="equity-status ${s.cumPnl >= 0 ? "pos" : "neg"}">Session ${s.cumPnl >= 0 ? "win" : "loss"}</div>`;
    } else if (s.sessionDone && s.noTradeDay) {
      status = '<div class="equity-status flat">Flat — no trade</div>';
    } else if (showMetrics) {
      status = '<div class="equity-status flat">Session in progress</div>';
    }

    el.innerHTML = `
      ${status}
      <div class="stat-box"><div class="label">${pnlLabel}</div><div class="value ${s.cumPnl >= 0 ? "pos" : "neg"}">${showMetrics || s.cumulative ? fmtMoney(s.cumPnl, { signed: true }) : "—"}</div></div>
      <div class="stat-box"><div class="label">${pctLabel}</div><div class="value ${s.cumPct >= 0 ? "pos" : "neg"}">${showMetrics || s.cumulative ? fmtPct(s.cumPct) : "—"}</div></div>
      <div class="stat-box"><div class="label">Peak %</div><div class="value">${showMetrics || s.cumulative ? fmtPct(s.peakPct) : "—"}</div></div>
      <div class="stat-box"><div class="label">Max drawdown</div><div class="value neg">${showRunDd ? `-${fmtNum(s.maxDrawdownPct, { min: 2, max: 2 })}%` : "—"}</div></div>
      <div class="stat-box"><div class="label">Win rate</div><div class="value">${s.winRate != null ? `${fmtNum(s.winRate, { min: 0, max: 0 })}%` : "—"}</div></div>
      <div class="stat-box"><div class="label">Day R:R</div><div class="value">${s.rr != null ? (s.rr >= 0 ? "+" : "") + fmtNum(s.rr, { min: 2, max: 2 }) : "—"}</div></div>
      <div class="stat-box"><div class="label">Day Sharpe</div><div class="value">${s.sharpe != null ? fmtNum(s.sharpe, { min: 2, max: 2 }) : "—"}</div></div>
      <div class="stat-box"><div class="label">Equity</div><div class="value">${fmtMoney(s.equity, { decimals: 0 })}</div></div>
    `;
  }

  function renderFrame(idx) {
    if (!payload || !payload.bars.length) return;
    barIdx = Math.max(0, Math.min(idx, payload.bars.length - 1));
    const visible = payload.bars.slice(0, barIdx + 1);
    candleSeries.setData(visible);

    const curTime = payload.bars[barIdx].time;
    const ann = payload.chart_annotations || {};
    const orbWin = payload.orb_window;
    const orbDone = ann.orb_complete_time != null && curTime >= ann.orb_complete_time;
    const forming = developingOrb(visible, orbWin);

    clearPriceLines();

    const orbLevels = resolveOrbLevels(curTime, visible, orbWin, ann);
    if (orbLevels) {
      drawOrbPriceLines(orbLevels.high, orbLevels.low, { forming: orbLevels.forming });
    }

    for (const pl of visibleTradePriceLines(curTime)) {
      const kind = pl.kind || "";
      const style = kind === "scale_target"
        ? LightweightCharts.LineStyle.Dashed
        : LightweightCharts.LineStyle.Solid;
      addPriceLine(pl.price, pl.color, pl.title, 1, style);
    }

    candleSeries.setMarkers(buildMarkers(curTime));

    if (payload.chart_window) {
      applyFixedTimeRange(priceChart, payload.chart_window);
    }

    $("scrubber").value = barIdx;
    $("scrubber").max = payload.bars.length - 1;
    $("bar-clock").textContent = `Bar ${barIdx + 1}/${payload.bars.length} · ${fmtEt(curTime)}`;

    const log = $("event-log");
    log.innerHTML = "";
    const logRows = [];

    if (forming.forming && !orbDone) {
      logRows.push({
        time: curTime,
        cls: "orb-forming visible",
        text: `${fmtEt(curTime)} — ORB forming… H ${fmtPrice(forming.high)} L ${fmtPrice(forming.low)}`,
      });
    }

    const decisionLog = payload.decision_log || [];
    if (decisionLog.length) {
      for (const row of decisionLog) {
        logRows.push({
          time: row.time,
          cls: decisionLogClass(row.verdict),
          text: row.message,
        });
      }
    } else {
      for (const n of payload.session_notes || []) {
        logRows.push({ time: n.time, cls: "no_trade", text: `${fmtEt(n.time)} — ${n.message}` });
      }
      if (orbDone && curTime >= (ann.orb_complete_time || payload.orb_window?.to || 0)) {
        const orb = payload.orb_levels || {};
        const orbEnd = ann.orb_complete_time || payload.orb_window?.to || curTime;
        logRows.push({
          time: orbEnd,
          cls: "orb_complete",
          text: `${fmtEt(orbEnd)} — ORB set · H ${fmtPrice(orb.high)} L ${fmtPrice(orb.low)} · ${orb.long_bias ? "LONG" : "SHORT"} bias`,
        });
      }
      for (const c of payload.entry_checks || []) {
        logRows.push({
          time: c.time,
          cls: decisionLogClass(c.verdict),
          text: `${fmtEt(c.time)} — ${c.message}`,
        });
      }
      for (const n of payload.session_close_notes || []) {
        logRows.push({
          time: n.time,
          cls: "no_trade_summary",
          text: `${fmtEt(n.time)} — ${n.message}`,
        });
      }
    }

    logRows.sort((a, b) => a.time - b.time);
    for (const row of logRows) {
      const li = document.createElement("li");
      li.textContent = row.text;
      li.className = row.cls;
      if (row.time <= curTime) li.classList.add("visible");
      log.appendChild(li);
    }
    log.scrollTop = log.scrollHeight;

    renderFills(curTime);
    renderEquityStats(curTime);
    renderEquityLog(curTime);
    if (!crosshairActive) renderOhlcLegend(currentReplayBar());
  }

  function renderBotStrategy(cfg) {
    const el = $("bot-strategy");
    if (!el || !cfg) return;
    const wed = cfg.avoid_wednesday ? "skip Wed" : "trade Wed";
    const ver = cfg.bot_version ? `v${cfg.bot_version} · ` : "";
    const trail = cfg.runner_trail_hwm_ticks != null && cfg.runner_trail_after_scale != null
      ? ` · HWM ${cfg.runner_trail_hwm_ticks}t@${cfg.runner_trail_after_scale}`
      : "";
    el.textContent =
      `${ver}${cfg.risk_pct}% risk · ${cfg.orb_window_label || cfg.orb_preset || "ORB"} · ${wed}${trail}`;
    el.title = [cfg.label, cfg.scale_exit_label, cfg.orb_config_path].filter(Boolean).join(" · ");
  }

  function renderMeta() {
    if (!payload) return;
    const p = payload;
    if (p.strategy_config) renderBotStrategy(p.strategy_config);
    const issueBadge = p.in_issue_bank ? '<span class="badge-issue">ISSUE BANK</span>' : "";
    const trade = p.has_trade
      ? `${p.legs.filter((l) => l.side === "entry").length} entry · ${fmtMoney(p.equity_end - p.equity_start, { signed: true })} day PnL`
      : (p.no_trade_reason || "No trade");
    const orb = p.orb_levels || {};
    $("session-meta").innerHTML = `
      <strong>${p.session_date}</strong> (${p.weekday})${issueBadge}<br/>
      <span class="muted">5m bars · RTH 9:30–4:00 · chart view 9:00–5:00 ET</span><br/>
      <span class="muted">${trade}</span>
    `;

    $("stat-grid").innerHTML = `
      <div class="stat-box"><div class="label">ORB high</div><div class="value">${orb.high != null ? fmtPrice(orb.high) : "—"}</div></div>
      <div class="stat-box"><div class="label">ORB low</div><div class="value">${orb.low != null ? fmtPrice(orb.low) : "—"}</div></div>
      <div class="stat-box"><div class="label">ORB range</div><div class="value">${orb.range != null ? `${fmtPts(orb.range)} pts` : "—"}</div></div>
      <div class="stat-box"><div class="label">Bias</div><div class="value">${orb.long_bias ? "LONG" : "SHORT"}</div></div>
    `;

    const il = $("issue-log");
    il.innerHTML = p.issues.length
      ? p.issues.map((iss) => `<li class="${iss.severity}">[${iss.code}] ${iss.message}</li>`).join("")
      : '<li class="muted">No mechanical issues</li>';

    const ex = $("trade-explanation");
    const exp = p.trade_explanation;
    if (!ex) return;
    if (!exp?.headline) {
      ex.classList.add("hidden");
      ex.innerHTML = "";
      return;
    }
    ex.classList.remove("hidden");
    ex.className = `trade-explanation ${exp.outcome || "no_trade"}`;
    ex.innerHTML = `
      <div class="exp-headline">${exp.headline}</div>
      <div class="exp-body">${exp.body}</div>
      <div class="exp-rule">Rule: ${exp.rule}</div>
    `;
  }

  function buildEquityFallback() {
    if (!payload || payload.equity_log?.length) return payload?.equity_log || [];
    const start = Number(payload.equity_start) || 0;
    const openTime = payload.bars?.[0]?.time;
    const endTime = payload.bars?.[payload.bars.length - 1]?.time;
    const rows = [];
    if (openTime) {
      rows.push({
        time: openTime,
        outcome: "START",
        cum_pnl: 0,
        cum_pct: 0,
        equity: start,
        peak_equity: start,
        max_drawdown_pct: 0,
        message: `Session start — equity ${fmtMoney(start, { decimals: 0 })}`,
      });
    }
    let equity = start;
    let peak = start;
    let maxDd = 0;
    for (const leg of payload.legs || []) {
      if (leg.side === "entry") {
        rows.push({
          time: Math.floor(new Date(leg.datetime).getTime() / 1000),
          outcome: "ENTRY",
          cum_pnl: 0,
          cum_pct: 0,
          equity,
          peak_equity: peak,
          max_drawdown_pct: maxDd,
          message: `ENTERED ${leg.tag || "entry"} ${leg.qty}x @ ${fmtPrice(leg.price)}`,
        });
        continue;
      }
      if (leg.side !== "exit") continue;
      const pnl = Number(leg.pnl) || 0;
      equity += pnl;
      peak = Math.max(peak, equity);
      const dd = peak > 0 ? ((peak - equity) / peak) * 100 : 0;
      maxDd = Math.max(maxDd, dd);
      const cumPnl = equity - start;
      rows.push({
        time: Math.floor(new Date(leg.datetime).getTime() / 1000),
        outcome: pnl > 0 ? "WIN" : pnl < 0 ? "LOSS" : "FLAT",
        cum_pnl: cumPnl,
        cum_pct: start ? (cumPnl / start) * 100 : 0,
        equity,
        peak_equity: peak,
        max_drawdown_pct: maxDd,
        leg_pnl: pnl,
        message: `${pnl >= 0 ? "WIN" : "LOSS"} ${fmtPnL(pnl)} on ${leg.tag || "exit"}`,
      });
    }
    if (endTime) {
      const cumPnl = equity - start;
      const hadEntry = (payload.legs || []).some((l) => l.side === "entry");
      rows.push({
        time: endTime,
        outcome: hadEntry ? "SESSION_END" : "FLAT",
        cum_pnl: cumPnl,
        cum_pct: start ? (cumPnl / start) * 100 : 0,
        equity: hadEntry ? equity : start,
        peak_equity: hadEntry ? peak : start,
        max_drawdown_pct: hadEntry ? maxDd : 0,
        message: hadEntry
          ? `SESSION END — ${fmtPnL(cumPnl)}`
          : `SESSION END — flat at ${fmtMoney(start, { decimals: 0 })} (no trade)`,
      });
    }
    return rows;
  }

  async function loadSession(dateStr, options = {}) {
    if (!dateStr) { showError("Pick a session date first."); return; }
    const { sequential = false, carryCapital = null } = options;
    pause();
    showError("");
    const inputCapital = parseNumInput($("capital").value) || 100000;

    if (!sequential) {
      resetRunChain(inputCapital);
    } else {
      runChain.sequential = true;
      if (!runChain.anchor) runChain.anchor = inputCapital;
    }

    const capital = carryCapital ?? (sequential ? resolveCarryCapital(dateStr, 1) : inputCapital);
    const slip = Number($("slippage").value) || 0;
    $("session-meta").textContent = "Loading your 5m RTH bars…";
    payload = await fetchJson(
      `/api/session/${dateStr}?capital=${capital}&slippage_points=${slip}&entry_tf=15`,
    );
    if (!payload.bars?.length) throw new Error("No RTH bars returned for this session.");
    if (!payload.equity_log?.length) {
      payload.equity_log = buildEquityFallback();
      if (!payload.session_stats && payload.equity_end != null) {
        payload.session_stats = {
          final_pnl: payload.equity_end - payload.equity_start,
          final_pnl_pct: payload.equity_start
            ? ((payload.equity_end - payload.equity_start) / payload.equity_start) * 100
            : 0,
          final_equity: payload.equity_end,
          peak_equity: payload.equity_start,
          max_drawdown_pct: 0,
        };
      }
      showError(
        "Equity log missing from server — using fallback. Stop the HUD (Ctrl+C) and run start_replay_hud.bat to load the latest build.",
      );
    }
    barIdx = 0;
    fixedRangeSet = false;
    $("session-date").value = dateStr;
    sessionIdx = sessions.indexOf(dateStr);
    recordDayFromPayload(payload);
    renderMeta();
    const t0 = payload.bars[0]?.time || 0;
    renderEquityStats(t0);
    renderEquityLog(t0);
    renderFrame(0);
    if (payload.chart_window) {
      applyFixedTimeRange(priceChart, payload.chart_window);
      fixedRangeSet = true;
    }
    requestAnimationFrame(resizeChart);
  }

  async function loadSessions() {
    try {
      const data = await fetchJson("/api/sessions");
      sessions = data.sessions || [];
      issueDates = data.issue_dates || [];
    } catch (err) {
      sessions = [];
      issueDates = [];
      showError(`Session list failed: ${err.message}. Pick a date manually.`);
    }
    if (sessions.length && !$("session-date").value) {
      $("session-date").value = sessions[sessions.length - 1];
    } else if (!$("session-date").value) {
      $("session-date").value = "2024-01-05";
    }
    $("btn-jump-issue").classList.toggle("hidden", issueDates.length === 0);
  }

  function pause() {
    playing = false;
    if (playTimer) { clearInterval(playTimer); playTimer = null; }
  }

  function play() {
    if (!payload?.bars?.length) return;
    pause();
    playing = true;
    const speed = Number($("speed").value) || 5;
    const ms = Math.max(30, 500 / speed);
    playTimer = setInterval(() => {
      if (barIdx >= payload.bars.length - 1) { pause(); return; }
      renderFrame(barIdx + 1);
    }, ms);
  }

  function step() {
    pause();
    if (payload && barIdx < payload.bars.length - 1) renderFrame(barIdx + 1);
  }

  async function navDay(delta) {
    const cur = $("session-date").value;
    if (!cur) return;
    pause();
    try {
      if (payload) {
        recordDayFromPayload(payload);
        const curIdx = runDayIndex(cur);
        if (delta > 0 && curIdx >= 0) {
          runChain.days = runChain.days.slice(0, curIdx + 1);
        }
      }
      if (!runChain.sequential) {
        runChain.anchor = parseNumInput($("capital").value) || 100000;
      }
      runChain.sequential = true;

      const data = await fetchJson(
        `/api/sessions/adjacent?date=${encodeURIComponent(cur)}&direction=${delta}`,
      );
      if (data?.date) {
        const carryCapital = resolveCarryCapital(data.date, delta);
        await loadSession(data.date, { sequential: true, carryCapital });
        return;
      }
      showError(
        delta > 0
          ? "No later trading days in dataset."
          : "No earlier trading days in dataset.",
      );
    } catch (err) {
      showError(`Day navigation failed: ${err.message}`);
    }
  }

  async function loadRandomDay() {
    pause();
    showError("");
    try {
      const data = await fetchJson("/api/sessions/random");
      if (data?.date) await loadSession(data.date);
      else showError("No sessions found in dataset.");
    } catch (err) {
      showError(`Random day failed: ${err.message}`);
    }
  }

  function formatCapitalInput() {
    const el = $("capital");
    const v = parseNumInput(el.value);
    if (v > 0) el.value = fmtNum(v, { min: 0, max: 0 });
  }

  $("capital").addEventListener("blur", formatCapitalInput);
  $("capital").addEventListener("focus", (e) => {
    e.target.value = String(parseNumInput(e.target.value) || "");
  });

  $("btn-reload").addEventListener("click", () => loadSession($("session-date").value));
  $("btn-prev").addEventListener("click", () => { navDay(-1); });
  $("btn-next").addEventListener("click", () => { navDay(1); });
  $("btn-random").addEventListener("click", () => { loadRandomDay(); });
  $("btn-play").addEventListener("click", play);
  $("btn-pause").addEventListener("click", pause);
  $("btn-step").addEventListener("click", step);
  $("scrubber").addEventListener("input", (e) => { pause(); renderFrame(Number(e.target.value)); });
  $("session-date").addEventListener("change", (e) => loadSession(e.target.value));
  $("btn-issues").addEventListener("click", () => issueDates.length && loadSession(issueDates[(issueCursor++) % issueDates.length]));
  $("btn-jump-issue").addEventListener("click", () => issueDates.length && loadSession(issueDates[(issueCursor++) % issueDates.length]));

  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
    if (e.code === "Space") { e.preventDefault(); playing ? pause() : play(); }
    if (e.code === "ArrowRight") step();
    if (e.code === "ArrowLeft") { pause(); if (barIdx > 0) renderFrame(barIdx - 1); }
    if (e.code === "PageDown") navDay(1);
    if (e.code === "PageUp") navDay(-1);
  });

  (async function boot() {
    try { initCharts(); } catch (err) { showError(err.message); throw err; }
    try {
      const [defs, bot] = await Promise.all([
        fetchJson("/api/defaults"),
        fetchJson("/api/bot-config"),
      ]);
      $("capital").value = fmtNum(defs.capital || 100000, { min: 0, max: 0 });
      $("slippage").value = defs.slippage_points ?? 1;
      renderBotStrategy(bot);
    } catch (_) { /* ignore */ }
    await loadSessions();
    if ($("session-date").value) await loadSession($("session-date").value);
  })().catch((err) => {
    showError(err.message);
    $("session-meta").textContent = `Error: ${err.message}`;
  });
})();