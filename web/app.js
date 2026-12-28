(() => {
  "use strict";

  const CITY = {};
  let CITY_ORDER = [];
  const FALLBACK_CITY_CATALOG = [
    { key: "chengdu", name: "成都", color: "#d75b3d", colorDeep: "#b7462b", colorSoft: "#fae6dd", hubs: [] },
    { key: "mianyang", name: "绵阳", color: "#2f6660", colorDeep: "#2f6660", colorSoft: "#e0ece7", hubs: [] },
    { key: "beijing", name: "北京", color: "#7a3e55", colorDeep: "#6f344a", colorSoft: "#f2e5ea", hubs: [] },
    { key: "shanghai", name: "上海", color: "#3d5f86", colorDeep: "#355576", colorSoft: "#e5edf4", hubs: [] },
    { key: "kunming", name: "昆明", color: "#5f7f4b", colorDeep: "#4e6d3c", colorSoft: "#e8efe1", hubs: [] },
    { key: "guangzhou", name: "广州", color: "#9a6528", colorDeep: "#87551c", colorSoft: "#f3e8d7", hubs: [] },
  ];
  const DEFAULT_PREFS = { minRating: 4.5, minReviews: 30, topN: 10, refresh: false };
  const WEIGHT_MIN = 0;
  const WEIGHT_MAX = 5;
  const WEIGHT_DEFAULT = 1.0;
  const WEIGHT_STEP = 0.1;
  const LS_UNITS = "qidian.units.v2";
  const LS_UNITS_LEGACY = "qidian.units.v1";
  const LS_CITY = "qidian.city.v1";
  const LS_HUB_SEEDS = "qidian.hubSeeds.v1";
  const LS_PREFS = "qidian.prefs.v1";
  const LS_RECORDS = "qidian.records.v1";
  const LS_MAP_LAYERS = "qidian.mapLayers.v1";
  const FALLBACK_SAMPLE = [
    { id: "sample-cd-1", name: "航空工业成都飞机工业（集团）有限责任公司", address: "四川省成都市青羊区黄田坝街道纬一路147号", city: "chengdu", lat: 30.708274, lng: 103.955905 },
    { id: "sample-cd-2", name: "通威股份有限公司", address: "中国（四川）自由贸易试验区成都市高新区天府大道中段588号", city: "chengdu", lat: 30.594689, lng: 104.063448 },
    { id: "sample-cd-3", name: "成都天府软件园", address: "四川省成都市武侯区天府大道中段108号", city: "chengdu", lat: 30.544476, lng: 104.068822 },
    { id: "sample-my-1", name: "四川长虹电子控股集团有限公司", address: "四川省绵阳市涪城区绵兴东路35号", city: "mianyang", lat: 31.470941, lng: 104.671073 },
    { id: "sample-my-2", name: "绵阳京东方光电科技有限公司", address: "四川省绵阳市涪城区科发大道中段198号", city: "mianyang", lat: 31.467515, lng: 104.563726 },
    { id: "sample-my-3", name: "绵阳惠科光电科技有限公司", address: "四川省绵阳市涪城区吴家镇惠科路1号", city: "mianyang", lat: 31.408284, lng: 104.731797 },
  ];
  const LOADING_MESSAGES = [
    "读取当前城市酒店、筛选口碑、计算驾车路网…",
    "先剔除评分或点评数不达标的酒店…",
    "正在计算酒店到参访单位与交通枢纽的驾车距离…",
    "整理当前城市的住宿名单…",
  ];
  const IS_LOCAL_HOST = ["localhost", "127.0.0.1", "::1", "[::1]"].includes(window.location.hostname);
  const TILE_PROVIDERS = {
    osm: {
      id: "osm",
      name: "OpenStreetMap",
      baseUrl: "https://tile.openstreetmap.de/{z}/{x}/{y}.png",
      options: {
        maxZoom: 22,
        maxNativeZoom: 20,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors',
      },
    },
    esri: {
      id: "esri",
      name: "Esri Light Gray",
      baseUrl: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
      labelsUrl: "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
      options: {
        maxZoom: 22,
        maxNativeZoom: 16,
        attribution: "Tiles &copy; Esri &mdash; Esri, HERE, Garmin, &copy; OpenStreetMap contributors",
      },
    },
  };

  const state = {
    units: [],
    cityUnits: {},
    activeCity: "chengdu",
    hubSeeds: {},
    sampleUnits: [],
    unitsInitialized: false,
    prefs: { ...DEFAULT_PREFS },
    results: null,
    loading: false,
    locating: false,
    reportLoading: false,
    pending: null,
    resultsError: null,
    tileProviderPromise: null,
    tileProvider: null,
    inlineMaps: new Map(),
    inlineMapToken: 0,
    modalMap: null,
    modalMapToken: 0,
    nameLookup: null,
    nameLookupSeq: 0,
    nameLookupTimer: null,
    nameLookupPromise: null,
    addressAutoFilled: false,
    addressUserEdited: false,
    nameCandidate: null,
    savedRecords: [],
    mapLayers: { units: true, hotels: true, searched: true },
    hotelSearch: {
      query: "",
      loading: false,
      data: null,
      error: null,
      signature: null,
      stale: false,
    },
    prices: {},
    priceMeta: null,
    priceLoading: false,
    priceError: null,
    priceSignature: "",
    priceFetchSignature: "",
  };

  let searchSequence = 0;
  let hotelSearchSequence = 0;
  let priceSequence = 0;
  let autoSearchTimer = null;
  let priceTimer = null;
  let loadingTicker = null;
  let loadingMessageIndex = 0;

  const els = {};

  // --------------------------------------------------------------- utilities
  const $ = (id) => document.getElementById(id);

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[char]));
  }

  function safeUrl(value) {
    try {
      const url = new URL(String(value || ""));
      if (url.protocol === "https:" && (url.hostname === "hotels.ctrip.com" || url.hostname.endsWith(".ctrip.com"))) {
        return url.href;
      }
    } catch (error) {
      // 非法链接回退到不可点击的占位。
    }
    return "#";
  }

  function uid(prefix) {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return `${prefix}-${window.crypto.randomUUID()}`;
    }
    return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function shortText(value, maxLength) {
    const chars = Array.from(String(value || ""));
    return chars.length > maxLength ? `${chars.slice(0, maxLength).join("")}…` : chars.join("");
  }

  function formatNumber(value) {
    const number = Number(value || 0);
    return Number.isFinite(number) ? number.toLocaleString("zh-CN") : "0";
  }

  function formatKm(value) {
    const number = Number(value);
    return Number.isFinite(number) ? number.toFixed(1) : "—";
  }

  function formatDuration(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return "—";
    if (number < 60) return `${Math.round(number)} 分钟`;
    const hours = Math.floor(number / 60);
    const minutes = Math.round(number % 60);
    return minutes ? `${hours} 小时 ${minutes} 分` : `${hours} 小时`;
  }

  function pad(number) {
    return String(number).padStart(2, "0");
  }

  function formatDateTime(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "—";
    return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function cityOf(key) {
    return CITY[key] || CITY[state.activeCity] || CITY[CITY_ORDER[0]] || FALLBACK_CITY_CATALOG[0];
  }

  function installCityTheme() {
    let node = document.getElementById("city-theme");
    if (!node) {
      node = document.createElement("style");
      node.id = "city-theme";
      document.head.appendChild(node);
    }
    node.textContent = CITY_ORDER.map((key) => {
      const city = CITY[key];
      return `.city-${key},.is-${key},body[data-active-city="${key}"]{--city-color:${city.color};--city-color-deep:${city.colorDeep};--city-soft:${city.colorSoft};}`;
    }).join("\n");
  }

  function applyCityCatalog(rawCities) {
    const catalog = Array.isArray(rawCities) && rawCities.length ? rawCities : FALLBACK_CITY_CATALOG;
    Object.keys(CITY).forEach((key) => delete CITY[key]);
    CITY_ORDER = [];
    catalog.forEach((raw) => {
      const key = String(raw && raw.key || "");
      if (!key || CITY[key]) return;
      CITY[key] = {
        key,
        name: String(raw.name || key),
        color: String(raw.color || "#d75b3d"),
        colorDeep: String(raw.colorDeep || raw.color || "#b7462b"),
        colorSoft: String(raw.colorSoft || "#fae6dd"),
        center: raw.center && Number.isFinite(Number(raw.center.lat)) && Number.isFinite(Number(raw.center.lng))
          ? { lat: Number(raw.center.lat), lng: Number(raw.center.lng) }
          : null,
        hubs: Array.isArray(raw.hubs) ? raw.hubs : [],
      };
      CITY_ORDER.push(key);
    });
    if (!CITY_ORDER.length) {
      applyCityCatalog(FALLBACK_CITY_CATALOG);
      return;
    }
    installCityTheme();
  }

  function isHubUnit(unit) {
    return Boolean(unit && unit.kind === "hub" && (unit.hubType === "airport" || unit.hubType === "railway"));
  }

  function hubTypeLabel(unitOrType) {
    const type = typeof unitOrType === "string" ? unitOrType : unitOrType && unitOrType.hubType;
    return type === "airport" ? "机场" : "火车站";
  }

  function hubGlyphSvg(type) {
    const plane = '<path d="M21 16v-2l-8-5V3.5A1.5 1.5 0 0 0 11.5 2 1.5 1.5 0 0 0 10 3.5V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5z"/>';
    const train = '<path d="M12 2C8.13 2 5 2.9 5 6v9.5C5 17.43 6.57 19 8.5 19L7 20.5V21h10v-.5L15.5 19c1.93 0 3.5-1.57 3.5-3.5V6c0-3.1-3.13-4-7-4zm0 2c3.26 0 5 1 5 2v3H7V6c0-1 1.74-2 5-2zM7 15v-4h10v4H7zm1.5 2.5a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3zm7 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z"/>';
    return `<svg class="hub-glyph" viewBox="0 0 24 24" aria-hidden="true">${type === "airport" ? plane : train}</svg>`;
  }

  function defaultHubsForCity(cityKey) {
    const city = CITY[cityKey];
    if (!city || !Array.isArray(city.hubs)) return [];
    return city.hubs
      .map((hub) => normalizeUnit({
        id: hub.id,
        name: hub.name,
        address: hub.address,
        city: cityKey,
        lat: hub.lat,
        lng: hub.lng,
        kind: "hub",
        hubType: hub.type,
      }))
      .filter(Boolean);
  }

  async function api(path, { method = "GET", body = null, timeout = 120000 } = {}) {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeout);
    try {
      const response = await fetch(path, {
        method,
        headers: body ? { "Content-Type": "application/json" } : undefined,
        body: body ? JSON.stringify(body) : undefined,
        signal: controller.signal,
      });
      const text = await response.text();
      let data = null;
      try {
        data = text ? JSON.parse(text) : null;
      } catch (error) {
        data = null;
      }
      if (!response.ok || !data || data.ok === false) {
        throw new Error((data && data.error) || `请求失败（HTTP ${response.status}）`);
      }
      return data;
    } catch (error) {
      if (error.name === "AbortError") {
        throw new Error("请求超时，请检查网络后重试");
      }
      if (error instanceof TypeError) {
        throw new Error(IS_LOCAL_HOST
          ? "无法连接本地服务，请确认启动窗口仍在运行"
          : "无法连接在线服务，请检查网络后重试");
      }
      throw error;
    } finally {
      window.clearTimeout(timer);
    }
  }

  function storageGet(key) {
    try {
      return window.localStorage.getItem(key);
    } catch (error) {
      return null;
    }
  }

  function storageSet(key, value) {
    try {
      window.localStorage.setItem(key, value);
    } catch (error) {
      // 隐私模式或存储已满时，仅当前会话生效。
    }
  }

  function toast(message, type = "info") {
    const node = document.createElement("div");
    node.className = `toast${type === "error" ? " is-error" : ""}`;
    const mark = document.createElement("i");
    const text = document.createElement("span");
    text.textContent = String(message);
    node.append(mark, text);
    els.toastRegion.appendChild(node);
    window.setTimeout(() => {
      node.style.opacity = "0";
      node.style.transform = "translateY(6px)";
      node.style.transition = "opacity .25s ease, transform .25s ease";
      window.setTimeout(() => node.remove(), 280);
    }, 4400);
  }

  // ------------------------------------------------------------ state + persist
  function normalizeWeight(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return WEIGHT_DEFAULT;
    return Math.round(clamp(number, WEIGHT_MIN, WEIGHT_MAX) * 10) / 10;
  }

  function formatWeight(value) {
    return normalizeWeight(value).toFixed(1);
  }

  function hasCustomWeight(unit) {
    return Math.abs(normalizeWeight(unit && unit.weight) - WEIGHT_DEFAULT) > 1e-9;
  }

  function customWeightCount(units) {
    return (units || []).filter(hasCustomWeight).length;
  }

  function normalizeUnit(raw, index = 0) {
    if (!raw || !CITY[raw.city]) return null;
    const lat = Number(raw.lat);
    const lng = Number(raw.lng);
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
    const address = String(raw.address || "").trim();
    const name = String(raw.name || "").trim() || shortText(address, 24);
    const isHub = raw.kind === "hub";
    const hubType = isHub
      ? (raw.hubType === "airport" || raw.hubType === "railway"
        ? raw.hubType
        : (name.includes("机场") ? "airport" : "railway"))
      : "";
    return {
      id: String(raw.id || uid(`unit-${index}`)),
      name,
      address,
      city: raw.city,
      lat,
      lng,
      kind: isHub ? "hub" : "unit",
      weight: normalizeWeight(raw.weight),
      ...(isHub ? { hubType } : {}),
    };
  }

  function normalizeUnits(raw) {
    if (!Array.isArray(raw)) return [];
    return raw.map(normalizeUnit).filter((unit) => unit && unit.name && unit.address).slice(0, 40);
  }

  function unitPayload(unit) {
    const payload = {
      id: unit.id,
      name: unit.name,
      address: unit.address,
      city: unit.city,
      lat: unit.lat,
      lng: unit.lng,
      kind: isHubUnit(unit) ? "hub" : "unit",
      weight: normalizeWeight(unit.weight),
    };
    if (isHubUnit(unit)) payload.hubType = unit.hubType;
    return payload;
  }

  function unitSignature(units) {
    return units.map((unit) => (
      `${unit.city}|${unit.name}|${unit.address}|${Number(unit.lat).toFixed(5)}|${Number(unit.lng).toFixed(5)}|${unit.kind || "unit"}|${unit.hubType || ""}|${formatWeight(unit.weight)}`
    )).join("||");
  }

  function makeRecordLabel(units) {
    const counts = {};
    units.forEach((unit) => {
      if (!counts[unit.city]) counts[unit.city] = { visit: 0, hub: 0 };
      if (isHubUnit(unit)) counts[unit.city].hub += 1;
      else counts[unit.city].visit += 1;
    });
    const parts = CITY_ORDER
      .filter((key) => counts[key] && (counts[key].visit || counts[key].hub))
      .map((key) => {
        const bits = [];
        if (counts[key].visit) bits.push(`${counts[key].visit} 家单位`);
        if (counts[key].hub) bits.push(`${counts[key].hub} 个枢纽`);
        return `${cityOf(key).name} ${bits.join(" + ")}`;
      });
    return parts.join(" · ");
  }

  function normalizeRecord(raw, index = 0) {
    if (!raw || typeof raw !== "object") return null;
    const units = normalizeUnits(raw.units);
    if (!units.length) return null;
    return {
      id: String(raw.id || uid(`record-${index}`)),
      name: String(raw.name || makeRecordLabel(units)),
      createdAt: String(raw.createdAt || new Date().toISOString()),
      signature: String(raw.signature || unitSignature(units)),
      units,
    };
  }

  function emptyCityUnits() {
    const map = {};
    CITY_ORDER.forEach((key) => {
      map[key] = [];
    });
    return map;
  }

  function normalizeCityUnitsMap(raw) {
    const map = emptyCityUnits();
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return map;
    CITY_ORDER.forEach((key) => {
      map[key] = normalizeUnits(raw[key]);
    });
    return map;
  }

  function legacyUnitsToMap(raw) {
    const map = emptyCityUnits();
    if (!Array.isArray(raw)) return map;
    raw.forEach((item) => {
      if (!item || !CITY[item.city]) return;
      const normalized = normalizeUnit(item);
      if (normalized) map[normalized.city].push(normalized);
    });
    CITY_ORDER.forEach((key) => {
      map[key] = map[key].slice(0, 40);
    });
    return map;
  }

  function unitPointKey(unit) {
    return `${unit.city}|${Number(unit.lat).toFixed(5)}|${Number(unit.lng).toFixed(5)}`;
  }

  function ensureDefaultHubsInStore(cityKey) {
    if (!CITY[cityKey] || state.hubSeeds[cityKey]) return 0;
    const units = state.cityUnits[cityKey] || [];
    const ids = new Set(units.map((unit) => unit.id));
    const points = new Set(units.map(unitPointKey));
    const additions = [];
    defaultHubsForCity(cityKey).forEach((hub) => {
      const key = unitPointKey(hub);
      if (ids.has(hub.id) || points.has(key)) return;
      additions.push(hub);
      ids.add(hub.id);
      points.add(key);
    });
    state.cityUnits[cityKey] = units.concat(additions);
    state.hubSeeds[cityKey] = true;
    return additions.length;
  }

  function loadSavedState() {
    const rawUnits = storageGet(LS_UNITS);
    const rawLegacyUnits = storageGet(LS_UNITS_LEGACY);
    let storedMap = null;
    if (rawUnits !== null) {
      try {
        const parsed = JSON.parse(rawUnits);
        storedMap = Array.isArray(parsed) ? legacyUnitsToMap(parsed) : normalizeCityUnitsMap(parsed);
      } catch (error) {
        storedMap = emptyCityUnits();
      }
    } else if (rawLegacyUnits !== null) {
      try {
        storedMap = legacyUnitsToMap(JSON.parse(rawLegacyUnits));
      } catch (error) {
        storedMap = emptyCityUnits();
      }
    }
    state.unitsInitialized = rawUnits !== null || rawLegacyUnits !== null;
    state.cityUnits = storedMap || emptyCityUnits();
    const rawHubSeeds = storageGet(LS_HUB_SEEDS);
    if (rawHubSeeds) {
      try {
        const parsed = JSON.parse(rawHubSeeds);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          CITY_ORDER.forEach((key) => {
            if (parsed[key]) state.hubSeeds[key] = true;
          });
        }
      } catch (error) {
        state.hubSeeds = {};
      }
    }
    const savedCity = storageGet(LS_CITY);
    if (savedCity && CITY[savedCity]) {
      state.activeCity = savedCity;
    } else {
      const firstWithUnits = CITY_ORDER.find((key) => (state.cityUnits[key] || []).length);
      state.activeCity = firstWithUnits || "chengdu";
    }
    ensureDefaultHubsInStore(state.activeCity);
    state.units = state.cityUnits[state.activeCity] || [];
    const rawPrefs = storageGet(LS_PREFS);
    if (rawPrefs) {
      try {
        const parsed = JSON.parse(rawPrefs);
        const savedRating = Number(parsed.minRating);
        const savedReviews = Number(parsed.minReviews);
        state.prefs = {
          minRating: Number.isFinite(savedRating) ? clamp(savedRating, 4.0, 4.9) : DEFAULT_PREFS.minRating,
          minReviews: Number.isFinite(savedReviews) ? clamp(savedReviews, 0, 300) : DEFAULT_PREFS.minReviews,
          topN: [5, 8, 10, 15].includes(Number(parsed.topN)) ? Number(parsed.topN) : DEFAULT_PREFS.topN,
          refresh: Boolean(parsed.refresh),
        };
      } catch (error) {
        state.prefs = { ...DEFAULT_PREFS };
      }
    }
    const rawRecords = storageGet(LS_RECORDS);
    if (rawRecords) {
      try {
        const parsed = JSON.parse(rawRecords);
        state.savedRecords = Array.isArray(parsed)
          ? parsed.map(normalizeRecord).filter(Boolean).slice(0, 30)
          : [];
      } catch (error) {
        state.savedRecords = [];
      }
    }
    const rawLayers = storageGet(LS_MAP_LAYERS);
    if (rawLayers) {
      try {
        const parsed = JSON.parse(rawLayers);
        state.mapLayers = {
          units: parsed.units !== false,
          hotels: parsed.hotels !== false,
          searched: parsed.searched !== false,
        };
      } catch (error) {
        state.mapLayers = { units: true, hotels: true, searched: true };
      }
    }
  }

  function saveUnits() {
    state.cityUnits[state.activeCity] = state.units;
    storageSet(LS_UNITS, JSON.stringify(state.cityUnits));
  }

  function saveHubSeeds() {
    storageSet(LS_HUB_SEEDS, JSON.stringify(state.hubSeeds));
  }

  function saveActiveCity() {
    storageSet(LS_CITY, state.activeCity);
  }

  function cityVisitCount(cityKey) {
    const units = cityKey === state.activeCity ? state.units : (state.cityUnits[cityKey] || []);
    return units.filter((unit) => !isHubUnit(unit)).length;
  }

  function cityHubCount(cityKey) {
    const units = cityKey === state.activeCity ? state.units : (state.cityUnits[cityKey] || []);
    return units.filter((unit) => isHubUnit(unit)).length;
  }

  function populateCitySelect() {
    if (!els.unitCity) return;
    els.unitCity.innerHTML = CITY_ORDER
      .map((key) => `<option value="${escapeHtml(key)}">${escapeHtml(CITY[key].name)}</option>`)
      .join("");
    els.unitCity.value = state.activeCity;
  }

  function renderCitySwitcher() {
    if (!els.citySwitcher) return;
    els.citySwitcher.innerHTML = CITY_ORDER.map((key) => {
      const city = CITY[key];
      const active = key === state.activeCity;
      const visits = cityVisitCount(key);
      return `
        <button class="city-switch-btn city-${escapeHtml(key)}${active ? " is-active" : ""}" type="button" data-switch-city="${escapeHtml(key)}" aria-pressed="${active}" title="切换到${escapeHtml(city.name)}">
          <i class="city-switch-dot" aria-hidden="true"></i>
          <span>${escapeHtml(city.name)}</span>
          ${visits ? `<small>${visits}</small>` : ""}
        </button>
      `;
    }).join("");
  }

  function updateCityChrome() {
    const city = cityOf(state.activeCity);
    const visits = cityVisitCount(state.activeCity);
    const hubs = cityHubCount(state.activeCity);
    if (els.heroCityName) els.heroCityName.textContent = city.name;
    if (els.setupCityName) els.setupCityName.textContent = city.name;
    if (els.cityCurrentName) els.cityCurrentName.textContent = city.name;
    if (els.cityCurrentSummary) {
      els.cityCurrentSummary.textContent = visits || hubs
        ? `${visits} 家参访单位 · ${hubs} 个交通枢纽`
        : "暂无点位";
    }
    if (els.unitCity && els.unitCity.value !== state.activeCity) els.unitCity.value = state.activeCity;
    if (els.hotelSearchInput) {
      els.hotelSearchInput.placeholder = `例如：全季酒店(${city.name}中心店)`;
    }
    document.body.dataset.activeCity = state.activeCity;
    document.title = `${city.name} · 栖点企业参访酒店决策`;
    renderCitySwitcher();
    updateSampleButtons();
  }

  function sampleUnitsForCity(cityKey) {
    return (state.sampleUnits || []).filter((unit) => unit.city === cityKey);
  }

  function updateSampleButtons() {
    const available = sampleUnitsForCity(state.activeCity).length > 0;
    const name = cityOf(state.activeCity).name;
    if (els.loadSampleBtn) {
      els.loadSampleBtn.disabled = !available;
      els.loadSampleBtn.title = available ? "用当前城市的示例单位替换本城已有点位" : `${name}暂无示例单位`;
    }
    if (els.emptySampleBtn) {
      els.emptySampleBtn.disabled = !available;
      els.emptySampleBtn.textContent = available ? "载入当前城市示例" : `${name}暂无示例单位`;
    }
  }

  function clearHotelSearchState() {
    hotelSearchSequence += 1;
    state.hotelSearch = {
      query: "",
      loading: false,
      data: null,
      error: null,
      signature: null,
      stale: false,
    };
    if (els.hotelSearchInput) els.hotelSearchInput.value = "";
    syncHotelSearchClear();
    renderHotelSearchResults();
  }

  function resetFormForCitySwitch() {
    const hadTyped = Boolean(els.unitName && els.unitName.value.trim()) || Boolean(els.unitAddress && els.unitAddress.value.trim());
    resetNameLookupState();
    hideCandidatePanel();
    if (els.unitAddress) {
      els.unitAddress.value = "";
      els.unitAddress.classList.remove("is-auto-filled", "is-invalid");
    }
    if (els.unitName) els.unitName.classList.remove("is-invalid");
    if (els.locateError) {
      els.locateError.hidden = true;
      els.locateError.textContent = "";
    }
    if (els.manualCoords) els.manualCoords.value = "";
    if (els.manualBox) els.manualBox.open = false;
    if (hadTyped) {
      setNameLookupStatus("warning", `已切换到${cityOf(state.activeCity).name}，地址已清空，请重新填写或点击“定位地址”。`);
    }
  }

  async function activateCity(cityKey, { force = false, announce = true, scroll = false } = {}) {
    if (!CITY[cityKey]) return false;
    if (!force && cityKey === state.activeCity) {
      if (els.unitCity) els.unitCity.value = cityKey;
      return false;
    }
    state.cityUnits[state.activeCity] = state.units;
    searchSequence += 1;
    hotelSearchSequence += 1;
    priceSequence += 1;
    window.clearTimeout(autoSearchTimer);
    autoSearchTimer = null;
    window.clearTimeout(priceTimer);
    priceTimer = null;
    state.loading = false;
    state.results = null;
    state.resultsError = null;
    state.priceLoading = false;
    state.priceError = null;
    state.priceMeta = null;
    state.priceSignature = "";
    state.priceFetchSignature = "";
    state.activeCity = cityKey;
    ensureDefaultHubsInStore(cityKey);
    if (!Array.isArray(state.cityUnits[cityKey])) state.cityUnits[cityKey] = [];
    state.units = state.cityUnits[cityKey];
    closeMapDialog();
    destroyInlineMaps();
    clearHotelSearchState();
    if (els.unitCity) els.unitCity.value = cityKey;
    if (els.weightsPanel) els.weightsPanel.open = false;
    resetFormForCitySwitch();
    els.resultsContent.innerHTML = "";
    els.resultsError.hidden = true;
    updateCityChrome();
    populateCitySelect();
    renderUnits();
    updatePriceUI();
    syncUI();
    saveUnits();
    saveHubSeeds();
    saveActiveCity();
    if (announce) {
      toast(`已切换到${cityOf(cityKey).name}：${state.units.length} 个点位`);
    }
    if (state.units.length) {
      await runSearch({ scroll });
    }
    return true;
  }

  function handleCitySwitcherClick(event) {
    const button = event.target.closest("[data-switch-city]");
    if (!button) return;
    const cityKey = button.getAttribute("data-switch-city");
    if (cityKey && cityKey !== state.activeCity) activateCity(cityKey);
  }

  function restoreDefaultHubs() {
    const cityKey = state.activeCity;
    const points = new Set(state.units.map(unitPointKey));
    let added = 0;
    let restored = 0;
    defaultHubsForCity(cityKey).forEach((hub) => {
      const key = unitPointKey(hub);
      const existingIndex = state.units.findIndex((unit) => unit.id === hub.id);
      if (existingIndex >= 0) {
        if (!isHubUnit(state.units[existingIndex])) {
          state.units[existingIndex] = hub;
          restored += 1;
        }
        return;
      }
      if (points.has(key)) return;
      state.units.push(hub);
      points.add(key);
      added += 1;
    });
    if (!added && !restored) {
      toast("当前城市的默认交通枢纽已全部恢复");
      return;
    }
    state.cityUnits[cityKey] = state.units;
    state.hubSeeds[cityKey] = true;
    saveUnits();
    saveHubSeeds();
    saveActiveCity();
    renderUnits();
    updateCityChrome();
    toast(`已恢复 ${added + restored} 个默认交通枢纽，正在重新计算距离`);
    scheduleAutoSearch();
  }

  function savePrefs() {
    storageSet(LS_PREFS, JSON.stringify(state.prefs));
  }

  function saveRecords() {
    storageSet(LS_RECORDS, JSON.stringify(state.savedRecords));
  }

  function saveMapLayers() {
    storageSet(LS_MAP_LAYERS, JSON.stringify(state.mapLayers));
  }

  function renderRecordCard(record) {
    const units = record.units || [];
    const preview = units.slice(0, 4);
    const remaining = units.length - preview.length;
    const rows = preview.map((unit, index) => `
      <div class="record-unit city-${unit.city}">
        <span class="record-unit-index" aria-hidden="true">${String(index + 1).padStart(2, "0")}</span>
        <div>
          <span class="record-unit-name">${escapeHtml(shortText(unit.name, 32))}${hasCustomWeight(unit) ? `<span class="unit-weight-badge">×${formatWeight(unit.weight)}</span>` : ""}${isHubUnit(unit) ? `<span class="unit-kind-badge">${hubTypeLabel(unit)}</span>` : ""}<span class="unit-city city-${unit.city}">${cityOf(unit.city).name}</span></span>
          <span class="record-unit-address">${escapeHtml(unit.address)}</span>
        </div>
      </div>
    `).join("");
    return `
      <article class="record-card">
        <div class="record-head">
          <div>
            <h3 class="record-title">${escapeHtml(record.name || makeRecordLabel(units))}</h3>
            <time class="record-time" datetime="${escapeHtml(record.createdAt)}">保存于 ${escapeHtml(formatDateTime(record.createdAt))}</time>
          </div>
          <button class="text-btn text-danger record-delete" type="button" data-record-delete="${escapeHtml(record.id)}">删除</button>
        </div>
        <div class="record-units">${rows}</div>
        ${remaining > 0 ? `<p class="record-more">另有 ${remaining} 个点位，载入后可查看完整名单。</p>` : ""}
        <div class="record-foot">
          <span class="record-meta">共 ${units.length} 个点位</span>
          <button class="btn btn-primary record-load" type="button" data-record-load="${escapeHtml(record.id)}">
            载入并搜索酒店
            <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3 9l6-6M4.2 3H9v4.8"/></svg>
          </button>
        </div>
      </article>
    `;
  }

  function renderRecordsUI() {
    const records = state.savedRecords || [];
    if (els.recordsCount) els.recordsCount.textContent = String(records.length);
    if (els.saveRecordBtn) {
      const empty = state.units.length === 0;
      els.saveRecordBtn.disabled = empty;
      els.saveRecordBtn.title = empty ? "当前城市没有可保存的点位" : "把当前城市输入保存为一条记录";
    }
    if (els.recordsSaveCurrent) els.recordsSaveCurrent.disabled = state.units.length === 0;
    if (els.recordsCurrentSummary) {
      els.recordsCurrentSummary.textContent = state.units.length
        ? `当前${cityOf(state.activeCity).name}：${makeRecordLabel(state.units)}（共 ${state.units.length} 个点位）`
        : `${cityOf(state.activeCity).name}当前还没有点位`;
    }
    if (!els.recordsList || !els.recordsEmpty) return;
    els.recordsEmpty.hidden = records.length > 0;
    els.recordsList.hidden = records.length === 0;
    els.recordsList.innerHTML = records.length ? records.map(renderRecordCard).join("") : "";
  }

  function openRecordsDialog() {
    renderRecordsUI();
    if (!els.recordsDialog.open) els.recordsDialog.showModal();
    if (state.units.length) els.recordsSaveCurrent.focus();
    else els.recordsDialogClose.focus();
  }

  function closeRecordsDialog() {
    if (els.recordsDialog.open) els.recordsDialog.close();
  }

  function handleRecordsDialogBackdrop(event) {
    if (event.target === els.recordsDialog) closeRecordsDialog();
  }

  function saveCurrentRecord() {
    if (!state.units.length) {
      toast("请先添加当前城市的参访单位，再保存记录", "error");
      return false;
    }
    const units = normalizeUnits(state.units);
    if (!units.length) return false;
    const signature = unitSignature(units);
    const now = new Date().toISOString();
    const existing = state.savedRecords.find((record) => record.signature === signature);
    if (existing) {
      existing.createdAt = now;
      existing.units = units;
      existing.name = makeRecordLabel(units);
      state.savedRecords = [existing, ...state.savedRecords.filter((record) => record.id !== existing.id)];
    } else {
      state.savedRecords.unshift({
        id: uid("record"),
        name: makeRecordLabel(units),
        createdAt: now,
        signature,
        units,
      });
    }
    state.savedRecords = state.savedRecords.slice(0, 30);
    saveRecords();
    renderRecordsUI();
    toast(existing ? "已更新当前输入记录" : "已保存当前输入记录");
    return true;
  }

  function handleRecordsListClick(event) {
    const deleteButton = event.target.closest("[data-record-delete]");
    if (deleteButton) {
      const id = deleteButton.getAttribute("data-record-delete");
      const record = state.savedRecords.find((item) => item.id === id);
      if (!record) return;
      if (!window.confirm(`删除输入记录“${record.name}”？`)) return;
      state.savedRecords = state.savedRecords.filter((item) => item.id !== id);
      saveRecords();
      renderRecordsUI();
      toast("已删除输入记录");
      return;
    }
    const loadButton = event.target.closest("[data-record-load]");
    if (loadButton) {
      const id = loadButton.getAttribute("data-record-load");
      loadRecordAndSearch(id).catch((error) => toast(error.message, "error"));
    }
  }

  async function loadRecordAndSearch(id) {
    const record = state.savedRecords.find((item) => item.id === id);
    if (!record) return;
    const units = normalizeUnits(record.units);
    if (!units.length) {
      toast("这条记录没有可载入的单位", "error");
      return;
    }
    const byCity = {};
    units.forEach((unit) => {
      if (!byCity[unit.city]) byCity[unit.city] = [];
      byCity[unit.city].push(unit);
    });
    const recordCities = CITY_ORDER.filter((key) => byCity[key] && byCity[key].length);
    if (!recordCities.length) {
      toast("这条记录没有可载入的单位", "error");
      return;
    }
    const targetCity = byCity[state.activeCity] ? state.activeCity : recordCities[0];
    recordCities.forEach((cityKey) => {
      state.cityUnits[cityKey] = byCity[cityKey];
    });
    if (targetCity === state.activeCity) {
      state.units = state.cityUnits[targetCity];
    }
    state.unitsInitialized = true;
    closeRecordsDialog();
    toast(`已载入记录：${record.name}，正在搜索酒店并计算距离…`);
    await activateCity(targetCity, { force: true, announce: false, scroll: true });
  }

  // --------------------------------------------------------------------- boot
  function initElements() {
    [
      "service-pill", "help-btn", "method-panel", "unit-form", "unit-name", "unit-city",
      "unit-address", "locate-btn", "locate-error", "manual-box", "manual-coords",
      "manual-add-btn", "candidate-panel", "unit-count", "unit-list", "unit-empty",
      "load-sample-btn", "clear-units-btn", "min-rating", "min-rating-value", "min-reviews",
      "min-reviews-value", "top-n", "refresh-toggle", "search-btn", "results-section",
      "results-empty", "results-loading", "results-content", "results-error", "empty-sample-btn",
      "loading-copy", "toast-region", "map-dialog", "map-dialog-close", "map-dialog-title",
      "modal-map", "modal-map-warning", "map-dialog-list", "map-dialog-source",
      "name-lookup", "address-dialog", "address-dialog-close", "address-dialog-title",
      "address-dialog-subtitle", "address-dialog-warning", "address-options", "address-dialog-manual",
      "records-btn", "records-count", "records-dialog", "records-dialog-close", "records-dialog-title",
      "records-save-current", "records-current-summary", "records-empty", "records-list", "save-record-btn",
      "map-dialog-legend",
      "hotel-search-panel", "hotel-search-form", "hotel-search-input", "hotel-search-clear",
      "hotel-search-btn", "hotel-search-btn-label", "hotel-search-status", "hotel-search-results",
      "city-switcher", "city-current-name", "city-current-summary", "hero-city-name", "setup-city-name",
      "unit-summary", "restore-hubs-btn",
      "weights-panel", "weights-summary", "weight-list", "weights-reset",
      "unit-edit-dialog", "unit-edit-form", "unit-edit-id", "unit-edit-title", "unit-edit-subtitle",
      "unit-edit-name", "unit-edit-address", "unit-edit-kind", "unit-edit-lat", "unit-edit-lng",
      "unit-edit-error", "unit-edit-close", "unit-edit-cancel", "unit-edit-save",
    ].forEach((id) => {
      els[id.replace(/-([a-z])/g, (match, letter) => letter.toUpperCase())] = $(id);
    });
    els.searchLabel = els.searchBtn.querySelector(".search-label");
  }

  function bindEvents() {
    els.unitForm.addEventListener("submit", handleLocate);
    els.manualAddBtn.addEventListener("click", handleManualAdd);
    els.unitName.addEventListener("input", handleNameInput);
    els.unitAddress.addEventListener("input", handleAddressInput);
    els.unitCity.addEventListener("change", handleCityChange);
    els.citySwitcher.addEventListener("click", handleCitySwitcherClick);
    els.restoreHubsBtn.addEventListener("click", restoreDefaultHubs);
    els.unitEditForm.addEventListener("submit", handleUnitEditSubmit);
    els.unitEditClose.addEventListener("click", closeUnitEdit);
    els.unitEditCancel.addEventListener("click", closeUnitEdit);
    els.unitEditDialog.addEventListener("click", handleUnitEditBackdrop);
    els.nameLookup.addEventListener("click", handleNameLookupStatusClick);
    els.addressDialogClose.addEventListener("click", () => closeAddressDialog());
    els.addressDialogManual.addEventListener("click", handleAddressManual);
    els.addressOptions.addEventListener("click", handleAddressOptionClick);
    els.addressDialog.addEventListener("click", handleAddressDialogBackdrop);
    els.recordsBtn.addEventListener("click", openRecordsDialog);
    els.recordsDialogClose.addEventListener("click", closeRecordsDialog);
    els.recordsDialog.addEventListener("click", handleRecordsDialogBackdrop);
    els.recordsList.addEventListener("click", handleRecordsListClick);
    els.recordsSaveCurrent.addEventListener("click", () => saveCurrentRecord());
    els.saveRecordBtn.addEventListener("click", () => saveCurrentRecord());
    els.manualCoords.addEventListener("input", () => clearFieldValidity(els.manualCoords));
    els.candidatePanel.addEventListener("click", handleCandidateClick);
    els.unitList.addEventListener("click", handleUnitListClick);
    els.weightList.addEventListener("input", handleWeightsInput);
    els.weightList.addEventListener("change", handleWeightsChange);
    els.weightsReset.addEventListener("click", resetWeights);
    els.weightsPanel.addEventListener("toggle", updateWeightsSummary);
    els.loadSampleBtn.addEventListener("click", () => loadSample({ confirmReplace: true }));
    els.emptySampleBtn.addEventListener("click", () => loadSample({ confirmReplace: true }));
    els.clearUnitsBtn.addEventListener("click", clearUnits);
    els.searchBtn.addEventListener("click", () => runSearch({ scroll: true }));
    els.helpBtn.addEventListener("click", toggleMethodPanel);
    els.resultsContent.addEventListener("click", handleResultsClick);
    els.mapDialogClose.addEventListener("click", closeMapDialog);
    els.mapDialog.addEventListener("close", () => {
      if (!els.mapDialog.open) cleanupModalMap();
    });
    els.mapDialog.addEventListener("click", handleMapDialogBackdrop);
    els.mapDialog.addEventListener("click", handleMapDialogLayerClick);
    els.mapDialogList.addEventListener("click", handleMapDialogListClick);
    els.hotelSearchForm.addEventListener("submit", handleHotelSearchSubmit);
    els.hotelSearchInput.addEventListener("input", syncHotelSearchClear);
    els.hotelSearchClear.addEventListener("click", resetHotelSearch);

    els.minRating.addEventListener("input", () => {
      state.prefs.minRating = Number(els.minRating.value);
      updatePrefsUI();
      savePrefs();
    });
    els.minReviews.addEventListener("input", () => {
      state.prefs.minReviews = Number(els.minReviews.value);
      updatePrefsUI();
      savePrefs();
    });
    els.topN.addEventListener("change", () => {
      state.prefs.topN = Number(els.topN.value);
      savePrefs();
    });
    els.refreshToggle.addEventListener("change", () => {
      state.prefs.refresh = els.refreshToggle.checked;
      savePrefs();
    });
  }

  async function loadCityCatalog() {
    try {
      const data = await api("/api/cities", { timeout: 10000 });
      applyCityCatalog(data.cities);
    } catch (error) {
      applyCityCatalog(FALLBACK_CITY_CATALOG);
    }
  }

  async function init() {
    initElements();
    await loadCityCatalog();
    populateCitySelect();
    await ensureSampleUnits();
    loadSavedState();
    bindEvents();
    updatePrefsUI();
    renderRecordsUI();
    renderHotelSearchResults();
    state.tileProviderPromise = chooseTileProvider();
    await checkHealth();
    if (state.unitsInitialized) {
      saveUnits();
      saveHubSeeds();
      saveActiveCity();
      updateCityChrome();
      renderUnits();
      syncUI();
      if (state.units.length) {
        await runSearch({ scroll: false });
      }
    } else {
      updateCityChrome();
      await loadSample({ firstLoad: true });
    }
  }

  async function checkHealth() {
    try {
      const health = await api("/api/health", { timeout: 8000 });
      els.servicePill.classList.remove("is-offline");
      els.servicePill.querySelector("span").textContent = IS_LOCAL_HOST ? "本地服务已连接" : "在线服务已连接";
      const runtimeLabel = IS_LOCAL_HOST ? "本地运行" : "在线服务运行中";
      els.servicePill.title = health.snapshot && health.snapshot.generatedAt
        ? `${runtimeLabel}；内置快照生成于 ${formatDateTime(health.snapshot.generatedAt)}`
        : runtimeLabel;
    } catch (error) {
      els.servicePill.classList.add("is-offline");
      els.servicePill.querySelector("span").textContent = IS_LOCAL_HOST ? "本地服务未连接" : "在线服务未连接";
      els.servicePill.title = error.message;
    }
  }

  // ------------------------------------------------------------------- prefs
  function updatePrefsUI() {
    els.minRating.value = String(state.prefs.minRating);
    els.minRatingValue.textContent = Number(state.prefs.minRating).toFixed(1);
    els.minReviews.value = String(state.prefs.minReviews);
    els.minReviewsValue.textContent = `${state.prefs.minReviews} 条`;
    els.topN.value = String(state.prefs.topN);
    els.refreshToggle.checked = state.prefs.refresh;
    [els.minRating, els.minReviews].forEach((input) => {
      const min = Number(input.min);
      const max = Number(input.max);
      const percentage = ((Number(input.value) - min) / (max - min)) * 100;
      input.style.setProperty("--fill", `${percentage}%`);
    });
  }

  function toggleMethodPanel() {
    const willShow = els.methodPanel.hidden;
    els.methodPanel.hidden = !willShow;
    els.helpBtn.setAttribute("aria-expanded", String(willShow));
    if (willShow) {
      window.setTimeout(() => els.methodPanel.scrollIntoView({ behavior: "smooth", block: "nearest" }), 30);
    }
  }

  // ------------------------------------------------------------------- units
  function clearFieldValidity(input) {
    input.classList.remove("is-invalid");
    els.locateError.hidden = true;
  }

  function markInvalid(input) {
    input.classList.add("is-invalid");
    input.focus();
  }

  function showLocateError(message) {
    els.locateError.textContent = message;
    els.locateError.hidden = false;
  }

  function hideNameLookupStatus() {
    if (!els.nameLookup) return;
    els.nameLookup.hidden = true;
    els.nameLookup.className = "name-lookup";
    els.nameLookup.innerHTML = "";
  }

  function setNameLookupStatus(kind, message, actionLabel = null, action = null) {
    if (!els.nameLookup) return;
    const icon = kind === "success" ? "✓" : (kind === "warning" || kind === "error" ? "!" : "");
    els.nameLookup.className = `name-lookup is-${kind}`;
    els.nameLookup.hidden = false;
    els.nameLookup.innerHTML = `
      <span class="lookup-icon" aria-hidden="true">${icon}</span>
      <span class="lookup-text">${escapeHtml(message)}</span>
      ${actionLabel && action ? `<button type="button" class="lookup-link" data-lookup-action="${escapeHtml(action)}">${escapeHtml(actionLabel)}</button>` : ""}
    `;
  }

  function canAutoFillAddress() {
    const address = els.unitAddress.value.trim();
    return !address || (state.addressAutoFilled && !state.addressUserEdited);
  }

  function resetNameLookupState() {
    window.clearTimeout(state.nameLookupTimer);
    state.nameLookupTimer = null;
    state.nameLookupSeq += 1;
    state.nameLookup = null;
    state.nameLookupPromise = null;
    state.addressAutoFilled = false;
    state.addressUserEdited = false;
    state.nameCandidate = null;
    if (els.unitAddress) els.unitAddress.classList.remove("is-auto-filled");
    hideNameLookupStatus();
    if (els.addressDialog && els.addressDialog.open) els.addressDialog.close();
  }

  function handleNameInput() {
    clearFieldValidity(els.unitName);
    if (state.pending) hideCandidatePanel();
    window.clearTimeout(state.nameLookupTimer);
    state.nameLookupTimer = null;
    state.nameLookupSeq += 1;
    state.nameLookup = null;
    state.nameLookupPromise = null;
    if (state.addressAutoFilled && !state.addressUserEdited) {
      els.unitAddress.value = "";
      els.unitAddress.classList.remove("is-auto-filled");
      state.addressAutoFilled = false;
      state.nameCandidate = null;
    }
    const name = els.unitName.value.trim();
    if (name.length < 2 || !canAutoFillAddress()) {
      hideNameLookupStatus();
      return;
    }
    setNameLookupStatus("loading", "正在根据单位名称查找地址…");
    state.nameLookupTimer = window.setTimeout(() => {
      state.nameLookupTimer = null;
      runNameLookup().catch(() => {});
    }, 600);
  }

  function handleAddressInput() {
    clearFieldValidity(els.unitAddress);
    const address = els.unitAddress.value.trim();
    if (address) {
      state.addressUserEdited = true;
      state.addressAutoFilled = false;
      state.nameCandidate = null;
      els.unitAddress.classList.remove("is-auto-filled");
      window.clearTimeout(state.nameLookupTimer);
      state.nameLookupTimer = null;
      state.nameLookupSeq += 1;
      state.nameLookup = null;
      state.nameLookupPromise = null;
      hideNameLookupStatus();
    } else {
      state.addressUserEdited = false;
      state.addressAutoFilled = false;
      state.nameCandidate = null;
      els.unitAddress.classList.remove("is-auto-filled");
      hideNameLookupStatus();
    }
  }

  function handleCityChange() {
    const cityKey = els.unitCity.value;
    if (CITY[cityKey] && cityKey !== state.activeCity) activateCity(cityKey);
  }

  function handleNameLookupStatusClick(event) {
    const button = event.target.closest("[data-lookup-action]");
    if (!button) return;
    const action = button.getAttribute("data-lookup-action");
    if (action === "select-address") {
      openAddressDialog();
    } else if (action === "retry-lookup") {
      window.clearTimeout(state.nameLookupTimer);
      state.nameLookupTimer = null;
      state.nameLookupSeq += 1;
      state.nameLookup = null;
      state.nameLookupPromise = null;
      runNameLookup().catch(() => {});
    }
  }

  async function runNameLookup() {
    const name = els.unitName.value.trim();
    const cityKey = els.unitCity.value;
    if (name.length < 2 || !canAutoFillAddress()) return null;
    const key = `${name.toLowerCase()}|${cityKey}`;
    if (state.nameLookup && state.nameLookup.key === key) return state.nameLookup.data;
    if (state.nameLookupPromise && state.nameLookupPromise.key === key) {
      return state.nameLookupPromise.promise;
    }
    const seq = ++state.nameLookupSeq;
    setNameLookupStatus("loading", "正在根据单位名称查找地址…");
    const request = api("/api/lookup-unit", {
      method: "POST",
      timeout: 45000,
      body: { query: name, city: cityKey },
    }).then((data) => {
      if (state.nameLookupPromise && state.nameLookupPromise.promise === request) {
        state.nameLookupPromise = null;
      }
      if (seq !== state.nameLookupSeq) return null;
      if (
        els.unitName.value.trim().toLowerCase() !== name.toLowerCase()
        || els.unitCity.value !== cityKey
        || !canAutoFillAddress()
      ) {
        return null;
      }
      state.nameLookup = { key, name, cityKey, data };
      if (data.autoPick) {
        applyLookupCandidateToForm(data.autoPick, { announce: false });
        setNameLookupStatus("success", "已按单位名称自动填入地址，可点击“定位地址”继续。");
      } else if (data.ambiguous && Array.isArray(data.candidates) && data.candidates.length) {
        if (state.addressAutoFilled && !state.addressUserEdited) {
          els.unitAddress.value = "";
          els.unitAddress.classList.remove("is-auto-filled");
          state.addressAutoFilled = false;
          state.nameCandidate = null;
        }
        const count = data.candidates.length;
        setNameLookupStatus(
          "warning",
          `“${shortText(data.query || name, 20)}”匹配到 ${count} 个地址，请选择与单位对应的地址。`,
          "选择地址",
          "select-address",
        );
      } else {
        setNameLookupStatus(
          "warning",
          "没有找到与单位名称匹配的地址，请换用单位全称，或手动填写地址。",
          "重试",
          "retry-lookup",
        );
      }
      return data;
    }).catch((error) => {
      if (state.nameLookupPromise && state.nameLookupPromise.promise === request) {
        state.nameLookupPromise = null;
      }
      if (seq !== state.nameLookupSeq) return null;
      state.nameLookup = null;
      setNameLookupStatus(
        "error",
        "按名称查找地址暂不可用，请手动填写地址。",
        "重试",
        "retry-lookup",
      );
      throw error;
    });
    state.nameLookupPromise = { key, promise: request };
    return request;
  }

  function applyLookupCandidateToForm(candidate, { announce = true, focus = false, updateName = false } = {}) {
    if (!candidate) return false;
    const cityKey = CITY[candidate.city] ? candidate.city : els.unitCity.value;
    if (updateName && candidate.name) els.unitName.value = candidate.name;
    els.unitCity.value = cityKey;
    els.unitAddress.value = String(candidate.address || "");
    els.unitAddress.classList.remove("is-invalid");
    els.unitAddress.classList.add("is-auto-filled");
    els.locateError.hidden = true;
    state.addressAutoFilled = true;
    state.addressUserEdited = false;
    state.nameCandidate = candidate;
    if (announce) {
      setNameLookupStatus("success", "已填入所选地址，可点击“定位地址”继续。");
    }
    if (focus) {
      window.setTimeout(() => {
        if (!els.addressDialog.open) els.locateBtn.focus();
      }, 60);
    }
    return true;
  }

  function addressMatchLabel(matchType) {
    if (matchType === "exact") return "名称完全匹配";
    if (matchType === "prefix" || matchType === "contains" || matchType === "query_contains") return "名称相关";
    return "相近结果，请核对";
  }

  function renderAddressOption(candidate, index) {
    const city = CITY[candidate.city] ? candidate.city : state.activeCity;
    const cityName = candidate.cityName || cityOf(city).name;
    const matchType = candidate.matchType || "similar";
    const metaParts = [];
    if (candidate.tag) metaParts.push(candidate.tag.replace(/;/g, " / "));
    if (candidate.distanceToCityKm != null) {
      metaParts.push(`距${cityName}市中心 ${formatKm(candidate.distanceToCityKm)} km`);
    }
    return `
      <button class="address-option city-${city}" type="button" data-address-index="${index}">
        <span class="address-option-index" aria-hidden="true">${String(index + 1).padStart(2, "0")}</span>
        <span class="address-option-main">
          <span class="address-option-top">
            <span class="address-option-name">${escapeHtml(candidate.name || "未命名地点")}</span>
            <span class="unit-city city-${city}">${cityName}</span>
            <span class="address-match${matchType === "exact" ? " is-exact" : ""}">${addressMatchLabel(matchType)}</span>
          </span>
          <span class="address-option-address">${escapeHtml(candidate.address || "")}</span>
          ${metaParts.length ? `<span class="address-option-meta">${escapeHtml(metaParts.join(" · "))}</span>` : ""}
        </span>
        <span class="address-option-arrow" aria-hidden="true">→</span>
      </button>
    `;
  }

  function openAddressDialog() {
    if (!state.nameLookup || !state.nameLookup.data) return;
    const { data, name } = state.nameLookup;
    const candidates = Array.isArray(data.candidates) ? data.candidates : [];
    if (!candidates.length || els.addressDialog.open) return;
    els.addressDialogTitle.textContent = `找到 ${candidates.length} 个匹配地址`;
    els.addressDialogSubtitle.textContent = `“${shortText(name, 34)}”可能对应以下地点，请选择你要拜访的单位所在地。`;
    if (data.stale && data.warning) {
      els.addressDialogWarning.textContent = data.warning;
      els.addressDialogWarning.hidden = false;
    } else {
      els.addressDialogWarning.hidden = true;
      els.addressDialogWarning.textContent = "";
    }
    els.addressOptions.innerHTML = candidates.map(renderAddressOption).join("");
    els.addressDialog.showModal();
    const firstOption = els.addressOptions.querySelector(".address-option");
    if (firstOption) window.setTimeout(() => firstOption.focus(), 30);
  }

  function closeAddressDialog() {
    if (els.addressDialog.open) els.addressDialog.close();
  }

  function handleAddressDialogBackdrop(event) {
    if (event.target === els.addressDialog) closeAddressDialog();
  }

  function handleAddressOptionClick(event) {
    const option = event.target.closest("[data-address-index]");
    if (!option || !state.nameLookup) return;
    const index = Number(option.getAttribute("data-address-index"));
    const candidate = (state.nameLookup.data.candidates || [])[index];
    if (!candidate) return;
    applyLookupCandidateToForm(candidate, { announce: true, focus: true, updateName: true });
    closeAddressDialog();
  }

  function handleAddressManual() {
    closeAddressDialog();
    setNameLookupStatus("warning", "请手动填写单位地址，然后点击“定位地址”。");
    els.unitAddress.focus();
  }

  function renderUnits() {
    const units = state.units;
    const visitCount = units.filter((unit) => !isHubUnit(unit)).length;
    const hubCount = units.length - visitCount;
    els.unitCount.textContent = String(units.length);
    if (els.unitSummary) {
      els.unitSummary.textContent = `${visitCount} 家参访单位 · ${hubCount} 个交通枢纽`;
    }
    els.unitEmpty.hidden = units.length > 0;
    els.unitList.hidden = units.length === 0;
    els.clearUnitsBtn.disabled = units.length === 0;
    const missingHubs = defaultHubsForCity(state.activeCity).filter((hub) => (
      !units.some((unit) => unit.id === hub.id && isHubUnit(unit))
    )).length;
    if (els.restoreHubsBtn) els.restoreHubsBtn.hidden = missingHubs === 0;
    els.unitList.innerHTML = units.map((unit, index) => {
      const city = cityOf(unit.city);
      const hub = isHubUnit(unit);
      const coords = `${Number(unit.lat).toFixed(4)}°N, ${Number(unit.lng).toFixed(4)}°E`;
      return `
        <article class="unit-item city-${unit.city}${hub ? ` is-hub is-${unit.hubType}` : ""}" style="animation-delay:${Math.min(index, 8) * 35}ms">
          <span class="unit-marker city-${unit.city}${hub ? " unit-hub-marker" : ""}" aria-hidden="true">${hub ? hubGlyphSvg(unit.hubType) : String(index + 1).padStart(2, "0")}</span>
          <div class="unit-body">
            <div class="unit-name-row">
              <span class="unit-name" title="${escapeHtml(unit.name)}">${escapeHtml(unit.name)}</span>
              <span class="unit-weight-badge" data-unit-weight="${escapeHtml(unit.id)}" title="节点权重（默认 1.0）"${hasCustomWeight(unit) ? "" : " hidden"}>×${formatWeight(unit.weight)}</span>
              ${hub ? `<span class="unit-kind-badge">${hubTypeLabel(unit)}</span>` : ""}
              <span class="unit-city city-${unit.city}">${city.name}</span>
            </div>
            <p class="unit-address" title="${escapeHtml(unit.address)}">${escapeHtml(unit.address)}</p>
            <span class="unit-coords">${coords}</span>
          </div>
          <div class="unit-actions">
            <button class="unit-edit" type="button" data-edit-unit="${escapeHtml(unit.id)}" aria-label="编辑 ${escapeHtml(unit.name)}" title="编辑点位">
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10.8 2.8l2.4 2.4M3 13l.5-2.7L10.4 3.4a1.1 1.1 0 011.6 0l.6.6a1.1 1.1 0 010 1.6L5.7 12.5 3 13z"/></svg>
            </button>
            <button class="unit-remove" type="button" data-remove-unit="${escapeHtml(unit.id)}" aria-label="移除 ${escapeHtml(unit.name)}" title="移除">
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.2 4.2h9.6M6.3 4.2V2.8h3.4v1.4M5 4.2l.5 8.8h5l.5-8.8M6.8 6.6v4M9.2 6.6v4"/></svg>
            </button>
          </div>
        </article>
      `;
    }).join("");
    renderWeightsPanel();
    updateCityChrome();
    renderRecordsUI();
    handleHotelSearchUnitsChanged();
  }

  function updateWeightsSummary() {
    if (!els.weightsSummary) return;
    const count = customWeightCount(state.units);
    if (count) {
      els.weightsSummary.textContent = `已调整 ${count} 项 · ${els.weightsPanel && els.weightsPanel.open ? "点击收起" : "点击展开"}`;
    } else {
      els.weightsSummary.textContent = `默认 1.0 · ${els.weightsPanel && els.weightsPanel.open ? "点击收起" : "点击展开"}`;
    }
    if (els.weightsReset) els.weightsReset.disabled = count === 0;
  }

  function renderWeightsPanel() {
    if (!els.weightsPanel || !els.weightList) return;
    const units = state.units;
    els.weightsPanel.hidden = units.length === 0;
    if (!units.length) {
      els.weightsPanel.open = false;
      els.weightList.innerHTML = "";
      updateWeightsSummary();
      return;
    }
    els.weightList.innerHTML = units.map((unit, index) => {
      const hub = isHubUnit(unit);
      const weight = normalizeWeight(unit.weight);
      const fill = ((weight - WEIGHT_MIN) / (WEIGHT_MAX - WEIGHT_MIN)) * 100;
      return `
        <div class="weight-row${hasCustomWeight(unit) ? " is-custom" : ""}${hub ? " is-hub" : ""}" data-weight-row="${escapeHtml(unit.id)}" style="--weight-fill:${fill}%">
          <span class="weight-marker${hub ? " is-hub" : ""}" aria-hidden="true">${hub ? hubGlyphSvg(unit.hubType) : String(index + 1).padStart(2, "0")}</span>
          <div class="weight-row-head">
            <span class="weight-name" title="${escapeHtml(unit.name)}">${escapeHtml(unit.name)}</span>
            ${hub ? `<span class="unit-kind-badge">${hubTypeLabel(unit)}</span>` : ""}
          </div>
          <div class="weight-control">
            <input class="weight-range" type="range" min="${WEIGHT_MIN}" max="${WEIGHT_MAX}" step="${WEIGHT_STEP}" value="${formatWeight(weight)}" data-weight-range="${escapeHtml(unit.id)}" aria-label="调整${escapeHtml(unit.name)}的权重">
            <label class="weight-number-wrap" title="输入 0 到 5 之间的权重">
              <span aria-hidden="true">×</span>
              <input class="weight-number" type="number" min="${WEIGHT_MIN}" max="${WEIGHT_MAX}" step="${WEIGHT_STEP}" value="${formatWeight(weight)}" inputmode="decimal" data-weight-number="${escapeHtml(unit.id)}" aria-label="${escapeHtml(unit.name)}的权重数值">
            </label>
          </div>
        </div>
      `;
    }).join("");
    updateWeightsSummary();
  }

  function weightInputPercent(weight) {
    const value = normalizeWeight(weight);
    return ((value - WEIGHT_MIN) / (WEIGHT_MAX - WEIGHT_MIN)) * 100;
  }

  function updateUnitWeightBadge(unit) {
    if (!unit) return;
    document.querySelectorAll("[data-unit-weight]").forEach((badge) => {
      if (badge.getAttribute("data-unit-weight") !== unit.id) return;
      badge.hidden = !hasCustomWeight(unit);
      badge.textContent = `×${formatWeight(unit.weight)}`;
    });
  }

  function handleWeightsInput(event) {
    const range = event.target.closest("[data-weight-range]");
    const number = event.target.closest("[data-weight-number]");
    const input = range || number;
    if (!input) return;
    const unitId = input.getAttribute(range ? "data-weight-range" : "data-weight-number");
    const unit = state.units.find((item) => item.id === unitId);
    if (!unit) return;
    if (number && number.value.trim() === "") return;
    const raw = range ? range.value : number.value;
    const weight = normalizeWeight(raw);
    unit.weight = weight;
    const row = input.closest(".weight-row");
    if (row) {
      row.classList.toggle("is-custom", hasCustomWeight(unit));
      row.style.setProperty("--weight-fill", `${weightInputPercent(weight)}%`);
      const slider = row.querySelector("[data-weight-range]");
      const valueBox = row.querySelector("[data-weight-number]");
      if (slider && slider !== input) slider.value = formatWeight(weight);
      if (valueBox && valueBox !== input) valueBox.value = formatWeight(weight);
    }
    updateUnitWeightBadge(unit);
    updateWeightsSummary();
  }

  function handleWeightsChange(event) {
    const range = event.target.closest("[data-weight-range]");
    const number = event.target.closest("[data-weight-number]");
    const input = range || number;
    if (!input) return;
    const unitId = input.getAttribute(range ? "data-weight-range" : "data-weight-number");
    const unit = state.units.find((item) => item.id === unitId);
    if (!unit) return;
    const weight = normalizeWeight(input.value === "" ? WEIGHT_DEFAULT : input.value);
    unit.weight = weight;
    const row = input.closest(".weight-row");
    if (row) {
      row.classList.toggle("is-custom", hasCustomWeight(unit));
      row.style.setProperty("--weight-fill", `${weightInputPercent(weight)}%`);
      const slider = row.querySelector("[data-weight-range]");
      const valueBox = row.querySelector("[data-weight-number]");
      if (slider) slider.value = formatWeight(weight);
      if (valueBox) valueBox.value = formatWeight(weight);
    }
    updateUnitWeightBadge(unit);
    updateWeightsSummary();
    saveUnits();
    handleHotelSearchUnitsChanged();
    scheduleAutoSearch();
  }

  function resetWeights() {
    const changed = state.units.some(hasCustomWeight);
    if (!changed) return;
    state.units.forEach((unit) => {
      unit.weight = WEIGHT_DEFAULT;
    });
    saveUnits();
    renderUnits();
    toast("已将当前城市所有点位的权重恢复为 1.0");
    scheduleAutoSearch();
    if (els.weightsReset) els.weightsReset.focus();
  }

  function handleUnitListClick(event) {
    const editButton = event.target.closest("[data-edit-unit]");
    if (editButton) {
      openUnitEdit(editButton.getAttribute("data-edit-unit"));
      return;
    }
    const button = event.target.closest("[data-remove-unit]");
    if (!button) return;
    const id = button.getAttribute("data-remove-unit");
    const unit = state.units.find((item) => item.id === id);
    if (!unit) return;
    state.units = state.units.filter((item) => item.id !== id);
    saveUnits();
    renderUnits();
    toast(`已移除：${shortText(unit.name, 22)}`);
    scheduleAutoSearch();
  }

  function openUnitEdit(unitId) {
    const unit = state.units.find((item) => item.id === unitId);
    if (!unit || !els.unitEditDialog) return;
    const hub = isHubUnit(unit);
    els.unitEditId.value = unit.id;
    els.unitEditName.value = unit.name;
    els.unitEditAddress.value = unit.address;
    els.unitEditLat.value = Number(unit.lat).toFixed(6);
    els.unitEditLng.value = Number(unit.lng).toFixed(6);
    const unitOption = Array.from(els.unitEditKind.options).find((option) => option.value === "unit");
    const isDefaultHub = unit.id.startsWith("hub-") && hub;
    if (unitOption) unitOption.disabled = isDefaultHub;
    els.unitEditKind.value = hub ? unit.hubType : "unit";
    els.unitEditTitle.textContent = hub ? "编辑交通枢纽" : "编辑参访单位";
    els.unitEditSubtitle.textContent = hub
      ? `当前城市：${cityOf(unit.city).name}。默认交通枢纽可修改名称、地址与类型；修改后会自动重新计算排名。`
      : `当前城市：${cityOf(unit.city).name}。修改名称、地址或坐标后，会自动重新计算排名。`;
    els.unitEditError.hidden = true;
    els.unitEditError.textContent = "";
    els.unitEditDialog.showModal();
    window.setTimeout(() => els.unitEditName.focus(), 30);
  }

  function closeUnitEdit() {
    if (els.unitEditDialog && els.unitEditDialog.open) els.unitEditDialog.close();
  }

  function handleUnitEditBackdrop(event) {
    if (event.target === els.unitEditDialog) closeUnitEdit();
  }

  function handleUnitEditSubmit(event) {
    event.preventDefault();
    const unit = state.units.find((item) => item.id === els.unitEditId.value);
    if (!unit) {
      closeUnitEdit();
      return;
    }
    const name = els.unitEditName.value.trim();
    const address = els.unitEditAddress.value.trim();
    const kindChoice = els.unitEditKind.value;
    let message = "";
    if (!name) message = "请填写点位名称。";
    else if (!address) message = "请填写点位地址。";
    if (unit.id.startsWith("hub-") && isHubUnit(unit) && kindChoice === "unit") {
      message = "默认交通枢纽不能直接改成普通单位；如需调整，请删除后重新添加。";
    }
    const coords = message ? null : parseManualCoords(`${els.unitEditLat.value.trim()},${els.unitEditLng.value.trim()}`);
    if (message || !coords || coords.error) {
      els.unitEditError.textContent = message || coords.error || "请检查输入的坐标。";
      els.unitEditError.hidden = false;
      return;
    }
    const duplicate = state.units.some((other) => (
      other.id !== unit.id
      && (
        other.name === name
        || (Math.abs(Number(other.lat) - coords.lat) < 0.0004 && Math.abs(Number(other.lng) - coords.lng) < 0.0004)
      )
    ));
    if (duplicate) {
      els.unitEditError.textContent = "当前城市已有同名或位置相同的点位。";
      els.unitEditError.hidden = false;
      return;
    }
    unit.name = name;
    unit.address = address;
    unit.lat = coords.lat;
    unit.lng = coords.lng;
    if (kindChoice === "airport" || kindChoice === "railway") {
      unit.kind = "hub";
      unit.hubType = kindChoice;
    } else {
      unit.kind = "unit";
      delete unit.hubType;
    }
    saveUnits();
    renderUnits();
    closeUnitEdit();
    toast(`已更新：${shortText(unit.name, 24)}`);
    scheduleAutoSearch();
  }

  function commitUnit(unit) {
    const duplicate = state.units.some((item) => (
      item.city === unit.city
      && (
        item.name === unit.name
        || (Math.abs(item.lat - unit.lat) < 0.0004 && Math.abs(item.lng - unit.lng) < 0.0004)
      )
    ));
    if (duplicate) {
      toast("这家单位已经在参访名单里了", "error");
      return false;
    }
    const visitCount = state.units.filter((item) => !isHubUnit(item)).length;
    if (visitCount >= 30) {
      toast("一次最多比较 30 家参访单位，建议按城市或行程拆分", "error");
      return false;
    }
    if (state.units.length >= 40) {
      toast("每个城市最多比较 40 个点位（含交通枢纽）", "error");
      return false;
    }
    if (unit.kind !== "hub") unit.kind = "unit";
    state.units.push(unit);
    state.unitsInitialized = true;
    saveUnits();
    renderUnits();
    toast(`已添加：${shortText(unit.name, 24)}`);
    scheduleAutoSearch();
    return true;
  }

  function resetFormAfterAdd() {
    els.unitName.value = "";
    els.unitAddress.value = "";
    els.unitName.classList.remove("is-invalid");
    els.unitAddress.classList.remove("is-invalid");
    els.locateError.hidden = true;
    els.manualCoords.value = "";
    els.manualBox.open = false;
    resetNameLookupState();
  }

  function setLocateBusy(busy, label = "定位地址") {
    state.locating = busy;
    els.locateBtn.disabled = busy;
    const buttonLabel = els.locateBtn.querySelector("span");
    if (buttonLabel) buttonLabel.textContent = label;
  }

  async function performAddressGeocode(name, address, cityKey) {
    setLocateBusy(true, "正在定位…");
    hideCandidatePanel();
    try {
      const data = await api("/api/geocode", {
        method: "POST",
        body: { query: address, city: cityKey },
        timeout: 60000,
      });
      state.pending = { name, address, cityKey, data };
      renderCandidatePanel();
    } catch (error) {
      showLocateError(error.message);
      toast(error.message, "error");
    } finally {
      setLocateBusy(false, "定位地址");
    }
  }

  async function handleLocate(event) {
    if (event) event.preventDefault();
    if (state.locating) return;
    const name = els.unitName.value.trim();
    const cityKey = els.unitCity.value;
    let address = els.unitAddress.value.trim();
    els.locateError.hidden = true;

    if (!address) {
      if (name.length < 2) {
        showLocateError("请输入单位名称（至少 2 个字），或填写单位地址。");
        markInvalid(name ? els.unitAddress : els.unitName);
        return;
      }
      window.clearTimeout(state.nameLookupTimer);
      state.nameLookupTimer = null;
      setLocateBusy(true, "正在查找地址…");
      let lookup = null;
      try {
        lookup = await runNameLookup();
      } catch (error) {
        setLocateBusy(false, "定位地址");
        showLocateError("按单位名称查找地址失败，请手动填写单位地址。");
        return;
      }
      if (!lookup) {
        setLocateBusy(false, "定位地址");
        return;
      }
      if (lookup.autoPick) {
        applyLookupCandidateToForm(lookup.autoPick, { announce: false });
        address = els.unitAddress.value.trim();
        if (address) {
          await performAddressGeocode(els.unitName.value.trim(), address, els.unitCity.value);
          return;
        }
      }
      if (lookup.ambiguous) {
        setLocateBusy(false, "定位地址");
        openAddressDialog();
        return;
      }
      setLocateBusy(false, "定位地址");
      showLocateError("没有找到该单位名称对应的地址，请手动填写地址。");
      markInvalid(els.unitName);
      return;
    }

    await performAddressGeocode(name, address, cityKey);
  }

  function renderCandidatePanel() {
    if (!state.pending) {
      hideCandidatePanel();
      return;
    }
    const { data, cityKey } = state.pending;
    const candidates = Array.isArray(data.candidates) ? data.candidates : [];
    const city = cityOf(cityKey);
    const sourceNote = data.cached
      ? `百度地图公开检索（${data.stale ? "旧缓存" : "缓存"}）`
      : "百度地图公开检索";

    if (!candidates.length) {
      els.candidatePanel.innerHTML = `
        <div class="candidate-head">
          <div>
            <strong>没有找到匹配地点</strong>
            <small>${escapeHtml(city.name)} · ${escapeHtml(sourceNote)}</small>
          </div>
          <button class="candidate-close" type="button" data-candidate-close aria-label="关闭">×</button>
        </div>
        <div class="candidate-empty">
          <b>试试这样改：</b>补全区县或街道门牌号；换用单位全称；或者展开“手动填写坐标”，直接输入纬度、经度。
        </div>
      `;
      els.candidatePanel.hidden = false;
      return;
    }

    const warning = data.stale && data.warning
      ? `<div class="inline-error">${escapeHtml(data.warning)}</div>`
      : "";
    els.candidatePanel.innerHTML = `
      <div class="candidate-head">
        <div>
          <strong>选择准确地点，再添加单位</strong>
          <small>${escapeHtml(city.name)} · ${escapeHtml(sourceNote)} · 找到 ${candidates.length} 个可能地点</small>
        </div>
        <button class="candidate-close" type="button" data-candidate-close aria-label="关闭候选地点">×</button>
      </div>
      ${warning}
      <div class="candidate-list">
        ${candidates.map((candidate, index) => `
          <button class="candidate-option" type="button" data-candidate-index="${index}">
            <span class="candidate-pin" aria-hidden="true">
              <svg viewBox="0 0 14 14"><path d="M7 12.3S11.2 8.4 11.2 5.4A4.2 4.2 0 002.8 5.4C2.8 8.4 7 12.3 7 12.3z"/><circle cx="7" cy="5.3" r="1.35"/></svg>
            </span>
            <span>
              <span class="candidate-name" title="${escapeHtml(candidate.name)}">${escapeHtml(candidate.name)}</span>
              <span class="candidate-address" title="${escapeHtml(candidate.address)}">${escapeHtml(candidate.address || state.pending.address)}</span>
              <span class="candidate-tag">${candidate.precise ? "精确匹配" : "地图检索"}${candidate.distanceToCityKm > 45 ? ` · 距市中心 ${formatKm(candidate.distanceToCityKm)} km` : ""}</span>
            </span>
          </button>
        `).join("")}
      </div>
    `;
    els.candidatePanel.hidden = false;
    if (window.matchMedia("(max-width: 980px)").matches) {
      window.setTimeout(() => els.candidatePanel.scrollIntoView({ behavior: "smooth", block: "nearest" }), 40);
    }
  }

  function hideCandidatePanel() {
    state.pending = null;
    els.candidatePanel.hidden = true;
    els.candidatePanel.innerHTML = "";
  }

  function handleCandidateClick(event) {
    if (event.target.closest("[data-candidate-close]")) {
      hideCandidatePanel();
      return;
    }
    const option = event.target.closest("[data-candidate-index]");
    if (!option || !state.pending) return;
    const index = Number(option.getAttribute("data-candidate-index"));
    const candidate = (state.pending.data.candidates || [])[index];
    if (!candidate) return;
    const unit = {
      id: uid("unit"),
      name: state.pending.name || candidate.name || shortText(candidate.address || state.pending.address, 24),
      address: candidate.address || state.pending.address,
      city: state.pending.cityKey,
      lat: Number(candidate.lat),
      lng: Number(candidate.lng),
      kind: "unit",
      weight: WEIGHT_DEFAULT,
    };
    if (commitUnit(unit)) {
      resetFormAfterAdd();
      hideCandidatePanel();
    }
  }

  function parseManualCoords(raw) {
    const parts = String(raw || "")
      .replace(/，/g, ",")
      .replace(/[；;]/g, ",")
      .split(/[\s,]+/)
      .filter(Boolean)
      .map(Number);
    if (parts.length < 2 || !Number.isFinite(parts[0]) || !Number.isFinite(parts[1])) {
      return { error: "请按“纬度, 经度”填写两个数字，例如 30.5723, 104.0665。" };
    }
    const [lat, lng] = parts;
    if (lat < 18 || lat > 54 || lng < 73 || lng > 136) {
      if (lat >= 73 && lat <= 136 && lng >= 18 && lng <= 54) {
        return { error: "坐标顺序似乎写反了：请先写纬度，再写经度。" };
      }
      return { error: "坐标超出中国境内范围，请检查纬度、经度是否填反。" };
    }
    return { lat, lng };
  }

  function handleManualAdd() {
    const name = els.unitName.value.trim();
    const address = els.unitAddress.value.trim();
    const cityKey = els.unitCity.value;
    els.locateError.hidden = true;
    if (!address) {
      showLocateError("请填写单位地址，方便在名单中核对。");
      markInvalid(els.unitAddress);
      return;
    }
    const coords = parseManualCoords(els.manualCoords.value);
    if (coords.error) {
      showLocateError(coords.error);
      markInvalid(els.manualCoords);
      return;
    }
    const unit = {
      id: uid("unit"),
      name: name || shortText(address, 24),
      address,
      city: cityKey,
      lat: coords.lat,
      lng: coords.lng,
      kind: "unit",
      weight: WEIGHT_DEFAULT,
    };
    if (commitUnit(unit)) {
      resetFormAfterAdd();
      hideCandidatePanel();
    }
  }

  async function ensureSampleUnits() {
    if (state.sampleUnits.length) return;
    let rawUnits = FALLBACK_SAMPLE;
    try {
      const data = await api("/api/sample", { timeout: 15000 });
      if (Array.isArray(data.units) && data.units.length) rawUnits = data.units;
    } catch (error) {
      rawUnits = FALLBACK_SAMPLE;
    }
    state.sampleUnits = normalizeUnits(rawUnits);
    updateSampleButtons();
  }

  async function loadSample({ firstLoad = false, confirmReplace = false } = {}) {
    await ensureSampleUnits();
    const cityKey = state.activeCity;
    const sample = sampleUnitsForCity(cityKey);
    if (!sample.length) {
      toast(`${cityOf(cityKey).name}暂无示例参访单位，可手动添加或恢复默认交通枢纽`, "error");
      return;
    }
    if (confirmReplace && state.units.length) {
      const confirmed = window.confirm(`载入示例会替换${cityOf(cityKey).name}当前的全部点位（含已修改或删除的交通枢纽），是否继续？`);
      if (!confirmed) return;
    }
    const hubs = defaultHubsForCity(cityKey);
    state.units = sample.concat(hubs);
    state.cityUnits[cityKey] = state.units;
    state.hubSeeds[cityKey] = true;
    state.unitsInitialized = true;
    state.results = null;
    state.resultsError = null;
    closeMapDialog();
    destroyInlineMaps();
    saveUnits();
    saveHubSeeds();
    saveActiveCity();
    renderUnits();
    hideCandidatePanel();
    resetFormAfterAdd();
    syncUI();
    if (!firstLoad) toast(`已载入${cityOf(cityKey).name}的 ${sample.length} 家示例单位，并加入默认交通枢纽`);
    await runSearch({ scroll: !firstLoad });
  }

  function clearUnits() {
    if (!state.units.length) return;
    if (!window.confirm(`确定清空${cityOf(state.activeCity).name}当前的全部点位（含默认交通枢纽）吗？可以稍后恢复默认枢纽。`)) return;
    state.units = [];
    state.cityUnits[state.activeCity] = state.units;
    state.unitsInitialized = true;
    state.results = null;
    state.resultsError = null;
    priceSequence += 1;
    window.clearTimeout(priceTimer);
    state.priceLoading = false;
    state.priceError = null;
    state.priceMeta = null;
    state.priceSignature = "";
    state.priceFetchSignature = "";
    closeMapDialog();
    destroyInlineMaps();
    clearHotelSearchState();
    searchSequence += 1;
    state.loading = false;
    saveUnits();
    renderUnits();
    hideCandidatePanel();
    resetFormAfterAdd();
    els.resultsContent.innerHTML = "";
    syncUI();
    updatePriceUI();
    toast("当前城市的点位已清空，可随时恢复默认枢纽或重新添加单位");
  }

  function scheduleAutoSearch() {
    window.clearTimeout(autoSearchTimer);
    autoSearchTimer = window.setTimeout(() => {
      runSearch({ scroll: false });
    }, 180);
  }

  // ------------------------------------------------------------------ search
  async function runSearch({ scroll = false } = {}) {
    window.clearTimeout(autoSearchTimer);
    const sequence = ++searchSequence;
    if (!state.units.length) {
      state.results = null;
      state.resultsError = null;
      state.loading = false;
      closeMapDialog();
      destroyInlineMaps();
      els.resultsContent.innerHTML = "";
      syncUI();
      return;
    }

    state.loading = true;
    state.resultsError = null;
    loadingMessageIndex = 0;
    if (els.loadingCopy) els.loadingCopy.textContent = LOADING_MESSAGES[0];
    syncUI();

    try {
      const response = await api("/api/search", {
        method: "POST",
        timeout: 180000,
        body: {
          units: state.units.map(unitPayload),
          prefs: { ...state.prefs },
        },
      });
      if (sequence !== searchSequence) return;
      state.results = response;
      state.loading = false;
      renderResults();
      syncUI();
      schedulePriceFetch();
      if (scroll) {
        window.setTimeout(() => {
          els.resultsSection.scrollIntoView({ behavior: "smooth", block: "start" });
        }, 80);
      }
    } catch (error) {
      if (sequence !== searchSequence) return;
      state.loading = false;
      state.resultsError = error.message;
      syncUI();
      toast(error.message, "error");
    }
  }

  function startLoadingTicker() {
    if (loadingTicker) return;
    loadingTicker = window.setInterval(() => {
      loadingMessageIndex = (loadingMessageIndex + 1) % LOADING_MESSAGES.length;
      if (els.loadingCopy) els.loadingCopy.textContent = LOADING_MESSAGES[loadingMessageIndex];
    }, 2200);
  }

  function stopLoadingTicker() {
    if (!loadingTicker) return;
    window.clearInterval(loadingTicker);
    loadingTicker = null;
  }

  function syncUI() {
    const loading = state.loading;
    const hasResults = Boolean(state.results);
    els.searchBtn.disabled = loading;
    els.searchBtn.classList.toggle("is-loading", loading);
    els.searchLabel.textContent = loading ? "正在计算…" : "开始寻找栖点";

    els.resultsEmpty.hidden = hasResults || loading;
    els.resultsLoading.hidden = !(loading && !hasResults);
    els.resultsContent.hidden = !hasResults;
    els.resultsSection.classList.toggle("is-updating", loading && hasResults);

    const showError = Boolean(state.resultsError) && !loading;
    els.resultsError.hidden = !showError;
    if (showError) {
      els.resultsError.textContent = hasResults
        ? `本次重新计算未完成，下方仍是上一次结果：${state.resultsError}`
        : `本次计算未完成：${state.resultsError}`;
    }

    if (loading) startLoadingTicker();
    else stopLoadingTicker();
  }

  // ------------------------------------------------------------------ prices
  function priceKey(city, name) {
    return `${city}|${String(name || "").trim()}`;
  }

  function formatPrice(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return "—";
    return Number.isInteger(number)
      ? `¥${number.toLocaleString("zh-CN")}`
      : `¥${number.toFixed(2)}`;
  }

  function formatPriceDate(value) {
    const parts = String(value || "").split("-");
    if (parts.length !== 3) return String(value || "");
    return `${Number(parts[1])}月${Number(parts[2])}日`;
  }

  function collectPriceHotels() {
    const entries = [];
    const seen = new Set();
    function add(city, name) {
      const clean = String(name || "").trim();
      if (!city || !clean) return;
      const key = priceKey(city, clean);
      if (seen.has(key)) return;
      seen.add(key);
      entries.push({ key, name: clean, city });
    }
    if (state.results && Array.isArray(state.results.groups)) {
      state.results.groups.forEach((group) => {
        (group.results || []).forEach((hotel) => add(group.city, hotel.name));
      });
    }
    const custom = currentSearchedData();
    if (custom && Array.isArray(custom.groups)) {
      custom.groups.forEach((group) => {
        (group.results || []).forEach((hotel) => add(group.city, hotel.name));
      });
    }
    return entries;
  }

  function priceSignatureOf(hotels) {
    return hotels.map((hotel) => hotel.key).join("||");
  }

  function priceValueHtml(info) {
    if (!info) return "—";
    if (info.price == null) return '<span class="price-unavailable">暂无报价</span>';
    return `<span class="price-amount">${escapeHtml(formatPrice(info.price))}</span><small>起</small>`;
  }

  function priceTitle(info) {
    if (!info) return "";
    if (info.price == null) return info.error || "暂无公开参考价";
    const parts = [];
    if (info.source) parts.push(info.source);
    if (info.basis) parts.push(info.basis);
    return parts.join("；");
  }

  function priceMetricHtml(city, name) {
    const key = priceKey(city, name);
    const info = state.prices[key];
    return `
      <div class="price-metric" data-price-metric="${escapeHtml(key)}"${info ? "" : " hidden"}>
        <dt>今晚房价 <span>2人·1晚</span></dt>
        <dd class="price-value" data-price-key="${escapeHtml(key)}" title="${escapeHtml(priceTitle(info))}">${info ? priceValueHtml(info) : "—"}</dd>
      </div>
    `;
  }

  function priceSummaryHtml() {
    const hotels = collectPriceHotels();
    if (!hotels.length) return "";
    const signature = priceSignatureOf(hotels);
    if (state.priceLoading) {
      return `
        <div class="price-summary is-loading">
          <span class="price-spinner" aria-hidden="true"></span>
          <div>
            <strong>正在查询今晚房价（2 人 / 1 晚）</strong>
            <span>正在从百度地图获取 ${hotels.length} 家酒店的公开参考价，请稍候…</span>
          </div>
        </div>
      `;
    }
    if (state.priceError) {
      return `
        <div class="price-summary is-error">
          <div>
            <strong>房价查询未完成</strong>
            <span>${escapeHtml(state.priceError)}</span>
          </div>
          <button class="price-refresh-btn" type="button" data-action="price-refresh">重试</button>
        </div>
      `;
    }
    const meta = state.priceMeta;
    if (!meta || state.priceSignature !== signature) return "";
    const found = hotels.filter((hotel) => {
      const info = state.prices[hotel.key];
      return info && info.ok && info.price != null;
    }).length;
    const missing = hotels.length - found;
    return `
      <div class="price-summary">
        <div>
          <strong>今晚房价 · 2 人 / 1 晚</strong>
          <span>${escapeHtml(formatPriceDate(meta.checkIn))}入住 · ${escapeHtml(formatPriceDate(meta.checkOut))}离店 · 已查询 ${hotels.length} 家，查到 ${found} 家${missing ? `，${missing} 家暂无报价` : ""}。</span>
          <small>${escapeHtml(meta.source || "百度地图公开参考价")}；${escapeHtml(meta.basis || "1 间 1 晚参考价")}</small>
        </div>
        <button class="price-refresh-btn" type="button" data-action="price-refresh">刷新房价</button>
      </div>
    `;
  }

  function updatePriceUI() {
    const summary = document.getElementById("price-summary");
    if (summary) {
      const html = priceSummaryHtml();
      summary.innerHTML = html;
      summary.hidden = !html;
    }
    document.querySelectorAll("[data-price-key]").forEach((node) => {
      const key = node.getAttribute("data-price-key");
      const info = state.prices[key];
      const metric = node.closest("[data-price-metric]");
      if (!info) {
        if (metric) metric.hidden = true;
        return;
      }
      if (metric) metric.hidden = false;
      node.innerHTML = priceValueHtml(info);
      node.title = priceTitle(info);
    });
  }

  function schedulePriceFetch() {
    window.clearTimeout(priceTimer);
    priceTimer = window.setTimeout(() => {
      fetchHotelPrices({ force: false }).catch(() => {});
    }, 280);
  }

  async function fetchHotelPrices({ force = false } = {}) {
    const hotels = collectPriceHotels();
    if (!hotels.length) {
      state.priceLoading = false;
      state.priceError = null;
      state.priceMeta = null;
      state.priceSignature = "";
      state.priceFetchSignature = "";
      updatePriceUI();
      return;
    }
    const signature = priceSignatureOf(hotels);
    if (
      !force
      && signature === state.priceSignature
      && hotels.every((hotel) => Object.prototype.hasOwnProperty.call(state.prices, hotel.key))
    ) {
      updatePriceUI();
      return;
    }
    if (!force && state.priceLoading && signature === state.priceFetchSignature) return;
    const sequence = ++priceSequence;
    state.priceLoading = true;
    state.priceError = null;
    state.priceFetchSignature = signature;
    updatePriceUI();
    try {
      const response = await api("/api/hotel-prices", {
        method: "POST",
        timeout: 180000,
        body: {
          hotels: hotels.map((hotel) => ({ key: hotel.key, name: hotel.name, city: hotel.city })),
          refresh: Boolean(force),
        },
      });
      if (sequence !== priceSequence) return;
      state.priceLoading = false;
      Object.assign(state.prices, response.results || {});
      state.priceMeta = {
        checkIn: response.checkIn,
        checkOut: response.checkOut,
        nights: response.nights,
        adults: response.adults,
        rooms: response.rooms,
        date: response.date,
        source: response.source,
        basis: response.basis,
        generatedAt: response.generatedAt,
        total: response.total,
        found: response.found,
      };
      state.priceSignature = signature;
      updatePriceUI();
      const latest = collectPriceHotels();
      if (priceSignatureOf(latest) !== signature) schedulePriceFetch();
    } catch (error) {
      if (sequence !== priceSequence) return;
      state.priceLoading = false;
      state.priceError = error.message || "房价查询失败";
      updatePriceUI();
    }
  }

  // ----------------------------------------------------------------- results
  function renderResults() {
    const data = state.results;
    closeMapDialog();
    destroyInlineMaps();
    if (!data || !Array.isArray(data.groups)) {
      els.resultsContent.innerHTML = "";
      return;
    }
    const groups = data.groups;
    const successful = groups.filter((group) => group.stats);
    const totalCandidates = successful.reduce((sum, group) => sum + Number(group.stats.candidate_count || 0), 0);
    const totalEligible = successful.reduce((sum, group) => sum + Number(group.stats.eligible_count || 0), 0);
    const totalShown = successful.reduce((sum, group) => sum + Number(group.stats.ranked_count || 0), 0);
    const prefs = data.prefs || state.prefs;
    const activeGroup = groups.find((group) => group.city === state.activeCity) || groups[0];
    const activeUnits = activeGroup ? (activeGroup.units || []) : state.units;
    const visitCount = activeUnits.filter((unit) => !isHubUnit(unit)).length;
    const hubCount = activeUnits.length - visitCount;

    els.resultsContent.innerHTML = `
      <div class="results-header">
        <div class="results-heading">
          <p class="eyebrow"><span>RESULTS</span><i></i><em>酒店名单</em></p>
          <h2 id="results-title">先看口碑，<em>再量路程。</em></h2>
        </div>
        <div class="results-actions">
          <div class="result-kpis" aria-label="结果概况">
            <div class="result-kpi"><strong>${visitCount}</strong><span>参访单位</span></div>
            <div class="result-kpi"><strong>${hubCount}</strong><span>交通枢纽</span></div>
            <div class="result-kpi"><strong>${totalShown}</strong><span>展示酒店</span></div>
          </div>
          <button class="btn btn-outline export-btn" id="export-btn" type="button">
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2v7.5M5.2 7.1L8 9.9l2.8-2.8M3 11.5v1.8h10v-1.8"/></svg>
            导出 CSV
          </button>
          <button class="btn btn-outline export-btn report-btn" id="report-btn" type="button" title="生成含地图页与推荐 Top 10 的 HTML 报告，可直接打开或打印为 PDF">
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2v7.5M5.2 7.1L8 9.9l2.8-2.8M3 11.5v1.8h10v-1.8"/></svg>
            下载行程酒店报告
          </button>
        </div>
      </div>
      <div class="result-summary">
        <p>已比较 <strong>${formatNumber(totalCandidates)}</strong> 家酒店，<strong>${formatNumber(totalEligible)}</strong> 家通过口碑门槛，最终展示 <strong>${formatNumber(totalShown)}</strong> 家。</p>
        <time datetime="${escapeHtml(data.generatedAt || "")}">计算于 ${escapeHtml(formatDateTime(data.generatedAt))}</time>
      </div>
      <div id="price-summary" hidden></div>
      ${groups.map((group) => renderCityGroup(group, prefs)).join("")}
    `;
    updatePriceUI();
    scheduleInlineMaps();
  }

  function renderCityGroup(group, prefs) {
    const city = cityOf(group.city);
    const stats = group.stats || {};
    const source = group.hotelSource || {};
    const cityUnits = group.units || [];
    const visitCount = cityUnits.filter((unit) => !isHubUnit(unit)).length;
    const hubCount = cityUnits.length - visitCount;
    const hubOnlyNote = !visitCount && hubCount
      ? `当前没有参访单位，排名仅按 ${hubCount} 个默认交通枢纽计算；添加单位后会自动重排。`
      : "";
    const routeIsOsrm = stats.route_source === "osrm";
    const badges = [];
    if (source.label) {
      badges.push(`<span class="badge"><i></i>${escapeHtml(source.label)}</span>`);
    }
    badges.push(
      routeIsOsrm
        ? '<span class="badge">OSRM 实际路网</span>'
        : '<span class="badge is-warn">直线距离估算</span>',
    );
    if (source.partial) {
      badges.push('<span class="badge is-warn">抓取未完整</span>');
    }
    if (customWeightCount(cityUnits) > 0) {
      badges.push(`<span class="badge"><i></i>自定义权重 ${customWeightCount(cityUnits)} 项</span>`);
    }
    if (group.error) {
      badges.push('<span class="badge is-error">本轮不可用</span>');
    }

    const header = `
      <header class="city-header">
        <div class="city-title">
          <span class="city-dot city-${group.city}" aria-hidden="true"></span>
          <h3>${escapeHtml(group.cityName || city.name)}</h3>
          <span class="city-count">${visitCount} 家参访单位${hubCount ? ` · ${hubCount} 个交通枢纽` : ""}</span>
        </div>
        <div class="city-badges">${badges.join("")}</div>
      </header>
    `;

    if (group.error) {
      return `
        <section class="city-group city-${group.city} ${group.city}" aria-label="${escapeHtml(city.name)}当前城市酒店结果">
          ${header}
          <div class="group-error">
            <h4>暂时没有拿到 ${escapeHtml(city.name)} 的酒店数据</h4>
            <p>${escapeHtml(group.error)}。这通常是携程或网络临时不可用，也可能是本地快照尚未覆盖该城市。可以稍后点击“开始寻找栖点”重试，或先取消“忽略缓存”选项。</p>
          </div>
        </section>
      `;
    }

    const exclusions = [];
    if (Number(stats.excluded_rating || 0) > 0) {
      exclusions.push(`评分低于 ${Number(prefs.minRating).toFixed(1)}：${stats.excluded_rating} 家`);
    }
    if (Number(stats.excluded_reviews || 0) > 0) {
      exclusions.push(`点评数不足 ${prefs.minReviews} 条：${stats.excluded_reviews} 家`);
    }
    if (Number(stats.excluded_missing_location || 0) > 0) {
      exclusions.push(`缺少坐标：${stats.excluded_missing_location} 家`);
    }
    const excludedTotal = Number(stats.excluded_rating || 0) + Number(stats.excluded_reviews || 0) + Number(stats.excluded_missing_location || 0);
    const exclusionCopy = exclusions.length
      ? `剔除 ${excludedTotal} 家（${exclusions.join("、")}）。`
      : "候选酒店全部通过评分与点评数门槛。";
    let routeCopy = "";
    if (routeIsOsrm) {
      routeCopy = stats.used_prefilter
        ? `口碑达标 ${formatNumber(stats.eligible_count)} 家；酒店较多，先按直线距离取前 ${stats.prefilter_limit} 家，再计算真实驾车路网。`
        : `口碑达标 ${formatNumber(stats.eligible_count)} 家，全部进入真实驾车路网计算。`;
    } else {
      routeCopy = "路网服务本轮不可用，下方距离已明确回退为直线估算，不能当作实际驾车里程。";
    }

    const sourceParts = [];
    if (source.fetchedAt) {
      sourceParts.push(`酒店列表抓取于 ${escapeHtml(formatDateTime(source.fetchedAt))}`);
    }
    if (source.pagesOk != null && source.pagesRequested != null) {
      sourceParts.push(`抓取 ${source.pagesOk}/${source.pagesRequested} 页`);
    }
    sourceParts.push(routeIsOsrm ? "距离：OSRM 驾车路网" : "距离：直线估算");
    const sourceClass = routeIsOsrm && !["snapshot", "stale_cache"].includes(source.type) && !source.partial ? "" : " is-warn";
    const sourceLine = `
      <p class="source-line${sourceClass}">
        ${sourceParts.map((part, index) => `${index ? '<span class="sep" aria-hidden="true"></span>' : ""}<span>${part}</span>`).join("")}
      </p>
    `;
    const sourceWarning = source.note
      ? `<p class="source-line is-warn"><span>${escapeHtml(source.note)}</span></p>`
      : "";

    const overview = `
      <div class="city-overview">
        ${renderMiniMap(group)}
        <div class="funnel">
          <p class="funnel-label">筛选漏斗</p>
          <div class="funnel-steps" aria-label="从候选到展示的酒店数量">
            <div class="funnel-step"><strong>${formatNumber(stats.candidate_count)}</strong><span>候选酒店</span></div>
            <span class="funnel-arrow" aria-hidden="true">→</span>
            <div class="funnel-step"><strong>${formatNumber(stats.eligible_count)}</strong><span>口碑达标</span></div>
            <span class="funnel-arrow" aria-hidden="true">→</span>
            <div class="funnel-step"><strong>${formatNumber(stats.ranked_count)}</strong><span>展示名单</span></div>
          </div>
          <p class="funnel-note">${hubOnlyNote ? `${escapeHtml(hubOnlyNote)}<br>` : ""}${escapeHtml(exclusionCopy)}<br>${escapeHtml(routeCopy)}</p>
          ${sourceLine}
          ${sourceWarning}
        </div>
      </div>
    `;

    let body = "";
    if (group.results && group.results.length) {
      body = `
        <div class="hotel-list">
          ${group.results.map((hotel, index) => renderHotelCard(hotel, group, index)).join("")}
        </div>
        <p class="group-footnote">排序口径：酒店到本城各参访单位及交通枢纽的加权单程距离合计（单程距离 × 各自节点权重）由近到远；默认权重 1.0，权重 0 表示该点位不计入合计。总路程相同时，评分高者优先。预计在途时间为各段实际驾车耗时之和，不乘权重${routeIsOsrm ? "，不含单位停留与实时拥堵。" : "；当前为直线距离估算，仅用于相对比较。"}</p>
      `;
    } else {
      body = `
        <div class="no-eligible">
          <h4>没有酒店通过当前口碑门槛</h4>
          <p>${formatNumber(stats.candidate_count)} 家候选酒店中，没有同时达到 ${Number(prefs.minRating).toFixed(1)} 分与 ${prefs.minReviews} 条点评。可以降低门槛后再试，或确认携程城市列表是否覆盖了该区域。</p>
          <button class="btn btn-outline btn-small" type="button" data-action="relax">降低口碑门槛并重试</button>
        </div>
      `;
    }

    return `
      <section class="city-group city-${group.city} ${group.city}" aria-label="${escapeHtml(city.name)}酒店结果">
        ${header}
        ${overview}
        ${body}
      </section>
    `;
  }

  function unitDistanceChip(unit, distance) {
    const hub = isHubUnit(unit);
    const customWeight = hasCustomWeight(unit);
    const weightTitle = customWeight ? `；节点权重 ×${formatWeight(unit.weight)}` : "";
    return `
      <span class="distance-chip${hub ? " is-hub" : ""}" title="${hub ? `${hubTypeLabel(unit)} · ` : ""}${escapeHtml(unit.name)}：${formatKm(distance)} km${weightTitle}">
        ${hub ? `<span class="chip-hub-glyph">${hubGlyphSvg(unit.hubType)}</span>` : ""}
        <span class="chip-name">${escapeHtml(shortText(unit.name, 18))}</span>
        <b>${formatKm(distance)} km</b>
        ${customWeight ? `<span class="chip-weight" title="节点权重">×${formatWeight(unit.weight)}</span>` : ""}
      </span>
    `;
  }

  function renderHotelCard(hotel, group, index) {
    const chips = (group.units || []).map((unit, unitIndex) => (
      unitDistanceChip(unit, hotel.distances_km && hotel.distances_km[unitIndex])
    )).join("");
    const hasDuration = hotel.duration_min_total != null;
    return `
      <article class="hotel-card${index === 0 ? " is-top" : ""}" style="--order:${index}">
        <div class="hotel-rank">
          <span class="rank-number">${String(hotel.rank).padStart(2, "0")}</span>
          ${index === 0 ? '<span class="rank-tag">首选</span><span class="rank-rule" aria-hidden="true"></span>' : ""}
        </div>
        <div class="hotel-main">
          <div class="hotel-topline">
            <h4 class="hotel-name">${escapeHtml(hotel.name)}</h4>
            <div class="hotel-rating" aria-label="携程评分 ${escapeHtml(hotel.score == null ? "暂无" : Number(hotel.score).toFixed(1))}，${formatNumber(hotel.review_count)} 条点评">
              <span class="rating-score">
                <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M6 .8l1.55 3.16 3.48.5-2.52 2.46.6 3.48L6 8.75 2.89 10.4l.6-3.48L.97 4.46l3.48-.5L6 .8z"/></svg>
                ${hotel.score == null ? "—" : Number(hotel.score).toFixed(1)}
              </span>
              <span>${formatNumber(hotel.review_count)} 条点评</span>
            </div>
          </div>
          <div class="hotel-metrics">
            <div class="metric-total">
              <span class="metric-label" title="各点位单程距离 × 各自权重之和">加权单程合计</span>
              <strong>${formatKm(hotel.total_km)}<small>km</small></strong>
            </div>
            <dl class="metric-side">
              <div><dt>最远点位</dt><dd>${formatKm(hotel.max_km)} km</dd></div>
              <div><dt>预计在途</dt><dd>${hasDuration ? escapeHtml(formatDuration(hotel.duration_min_total)) : "—"}</dd></div>
              ${priceMetricHtml(group.city, hotel.name)}
            </dl>
          </div>
          <div class="hotel-chips">${chips}</div>
          <p class="hotel-address">
            <svg viewBox="0 0 14 14" aria-hidden="true"><path d="M7 12.4s4.1-3.8 4.1-6.7A4.1 4.1 0 002.9 5.7c0 2.9 4.1 6.7 4.1 6.7z"/><circle cx="7" cy="5.6" r="1.35"/></svg>
            <span>${escapeHtml(hotel.address || "地址未提供")}${hotel.zone ? `<span class="hotel-zone">· ${escapeHtml(hotel.zone)}</span>` : ""}</span>
          </p>
        </div>
        <a class="hotel-action" href="${escapeHtml(safeUrl(hotel.url))}" target="_blank" rel="noopener noreferrer" aria-label="在携程查看 ${escapeHtml(hotel.name)}">
          携程详情
          <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3.2 8.8l5.6-5.6M4.6 3.2h4.2v4.2"/></svg>
        </a>
      </article>
    `;
  }

  // ------------------------------------------------------ specified hotel search
  function syncHotelSearchClear() {
    if (!els.hotelSearchClear || !els.hotelSearchInput) return;
    els.hotelSearchClear.hidden = !els.hotelSearchInput.value;
  }

  function setHotelSearchStatus(kind, html) {
    if (!els.hotelSearchStatus) return;
    if (!html) {
      els.hotelSearchStatus.hidden = true;
      els.hotelSearchStatus.className = "hotel-search-status";
      els.hotelSearchStatus.innerHTML = "";
      return;
    }
    els.hotelSearchStatus.hidden = false;
    els.hotelSearchStatus.className = `hotel-search-status${kind ? ` is-${kind}` : ""}`;
    els.hotelSearchStatus.innerHTML = html;
  }

  function handleHotelSearchSubmit(event) {
    event.preventDefault();
    const query = els.hotelSearchInput.value.trim().replace(/\s+/g, " ");
    if (!state.units.length) {
      setHotelSearchStatus("warning", "请先添加当前城市的参访单位或恢复默认交通枢纽，再查询指定酒店到这些点位的距离。");
      return;
    }
    if (Array.from(query).length < 2) {
      setHotelSearchStatus("warning", `请至少输入 2 个字的酒店名称，例如“全季酒店(${escapeHtml(cityOf(state.activeCity).name)}中心店)”。`);
      els.hotelSearchInput.focus();
      return;
    }
    els.hotelSearchInput.value = query;
    syncHotelSearchClear();
    runHotelSearch(query).catch((error) => toast(error.message, "error"));
  }

  function resetHotelSearch() {
    hotelSearchSequence += 1;
    state.hotelSearch = {
      query: "",
      loading: false,
      data: null,
      error: null,
      signature: null,
      stale: false,
    };
    els.hotelSearchInput.value = "";
    syncHotelSearchClear();
    renderHotelSearchResults();
    syncSearchedHotelMaps({ fit: true });
    schedulePriceFetch();
    els.hotelSearchInput.focus();
  }

  function handleHotelSearchUnitsChanged() {
    const search = state.hotelSearch;
    const signature = unitSignature(state.units);
    const hasSearchState = search.loading || search.data || search.error || search.stale;
    let invalidated = false;
    if (hasSearchState && search.signature !== signature) {
      hotelSearchSequence += 1;
      search.loading = false;
      search.data = null;
      search.error = null;
      search.signature = signature;
      search.stale = Boolean(search.query);
      invalidated = true;
    }
    renderHotelSearchResults();
    if (invalidated) syncSearchedHotelMaps({ fit: true });
  }

  async function runHotelSearch(query) {
    const sequence = ++hotelSearchSequence;
    const signature = unitSignature(state.units);
    state.hotelSearch.loading = true;
    state.hotelSearch.data = null;
    state.hotelSearch.error = null;
    state.hotelSearch.stale = false;
    state.hotelSearch.query = query;
    state.hotelSearch.signature = signature;
    renderHotelSearchResults();
    try {
      const response = await api("/api/search-hotel", {
        method: "POST",
        timeout: 180000,
        body: {
          query,
          units: state.units.map(unitPayload),
          prefs: { ...state.prefs },
        },
      });
      if (sequence !== hotelSearchSequence) return;
      state.hotelSearch.loading = false;
      state.hotelSearch.data = response;
      state.hotelSearch.error = null;
      state.hotelSearch.signature = signature;
      renderHotelSearchResults();
      if (state.mapLayers.searched === false) {
        state.mapLayers.searched = true;
        saveMapLayers();
      }
      syncSearchedHotelMaps({ fit: true });
      schedulePriceFetch();
      els.hotelSearchPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      if (sequence !== hotelSearchSequence) return;
      state.hotelSearch.loading = false;
      state.hotelSearch.data = null;
      state.hotelSearch.error = error.message;
      renderHotelSearchResults();
      syncSearchedHotelMaps({ fit: true });
    }
  }

  function renderHotelSearchResults() {
    if (!els.hotelSearchInput || !els.hotelSearchResults) return;
    const search = state.hotelSearch;
    els.hotelSearchBtn.disabled = !state.units.length || search.loading;
    els.hotelSearchBtn.classList.toggle("is-loading", search.loading);
    els.hotelSearchBtnLabel.textContent = search.loading ? "查询中…" : "查距离";
    syncHotelSearchClear();
    els.hotelSearchResults.hidden = true;
    els.hotelSearchResults.innerHTML = "";
    updatePriceUI();

    if (!state.units.length) {
      setHotelSearchStatus("info", "请先添加当前城市的参访单位或恢复默认交通枢纽，再查询指定酒店距离。");
      return;
    }
    if (search.loading) {
      const hubCount = state.units.filter((unit) => isHubUnit(unit)).length;
      const visitCount = state.units.length - hubCount;
      const pointText = hubCount
        ? `${visitCount} 家参访单位和 ${hubCount} 个交通枢纽`
        : `${visitCount} 家参访单位`;
      setHotelSearchStatus(
        "loading",
        `<span class="hotel-search-spinner" aria-hidden="true"></span><span>正在搜索“${escapeHtml(search.query)}”，并计算它到当前城市 ${pointText}的驾车距离…</span>`,
      );
      return;
    }
    if (search.error) {
      setHotelSearchStatus("error", `查询未完成：${escapeHtml(search.error)}`);
      return;
    }
    if (search.stale) {
      setHotelSearchStatus(
        "warning",
        `点位或权重已更新（含参访单位、交通枢纽或节点权重），请重新点击“查距离”，查看${search.query ? `“${escapeHtml(search.query)}”` : "这家酒店"}到新名单的距离。`,
      );
      return;
    }
    const data = search.data;
    if (!data || !Array.isArray(data.groups)) {
      setHotelSearchStatus("", "");
      return;
    }
    const groups = data.groups;
    const shownGroups = groups.filter((group) => (group.results || []).length);
    const total = shownGroups.reduce((sum, group) => sum + group.results.length, 0);
    const cityNames = groups.map((group) => group.cityName).join("、") || "当前城市";
    const matchedCityNames = shownGroups.map((group) => group.cityName).join("、");
    const queryLabel = escapeHtml(data.query || search.query);
    const warningBits = [];
    groups.forEach((group) => {
      const stats = group.stats || {};
      if (group.error) warningBits.push(`${group.cityName}：${group.error}`);
      else {
        if (stats.pool_error) warningBits.push(`${group.cityName}携程候选池不可用：${stats.pool_error}`);
        if (stats.baidu_error) warningBits.push(`${group.cityName}：${stats.baidu_error}`);
      }
    });
    if (!total) {
      const note = warningBits.length
        ? `<small>${escapeHtml(warningBits.join("；"))}</small>`
        : `<small>已搜索${escapeHtml(cityNames)}的携程候选池${groups.some((group) => (group.stats || {}).baidu_used) ? "，并补查百度地图酒店检索" : ""}。</small>`;
      const searchQuery = String(data.query || search.query || "");
      const cityHints = [];
      const otherCities = CITY_ORDER.filter((key) => (
        key !== state.activeCity && searchQuery.includes(cityOf(key).name)
      ));
      if (otherCities.length) {
        cityHints.push(`当前工作城市是${cityOf(state.activeCity).name}；酒店名称中包含${otherCities.map((key) => cityOf(key).name).join("、")}，如需查询请先切换城市。`);
      }
      const hintNote = cityHints.length ? `<small>${escapeHtml(cityHints.join(""))}</small>` : "";
      setHotelSearchStatus(
        "warning",
        `<span>在${escapeHtml(cityNames)}没有找到匹配“${queryLabel}”的酒店。${hintNote}${note}</span>`,
      );
      return;
    }
    const warningNote = warningBits.length
      ? `<small>${escapeHtml(warningBits.join("；"))}</small>`
      : "";
    setHotelSearchStatus(
      "success",
      `<span>“${queryLabel}”在${escapeHtml(matchedCityNames)}找到 <strong>${total}</strong> 家匹配酒店，已按到各参访单位及交通枢纽的加权单程距离合计由近到远排序。${warningNote}</span>`,
    );
    els.hotelSearchResults.hidden = false;
    els.hotelSearchResults.innerHTML = shownGroups.map((group) => renderHotelSearchGroup(group, data)).join("");
    updatePriceUI();
  }

  function renderHotelSearchGroup(group, data) {
    const stats = group.stats || {};
    const city = cityOf(group.city);
    const prefs = state.prefs;
    const groupUnits = group.units || [];
    const visitCount = groupUnits.filter((unit) => !isHubUnit(unit)).length;
    const hubCount = groupUnits.length - visitCount;
    const routeOsrm = stats.route_source === "osrm";
    const badges = [];
    if (Number(stats.pool_matched || 0) > 0) {
      badges.push(`<span class="badge"><i></i>携程候选池命中 ${formatNumber(stats.pool_matched)} 家</span>`);
    }
    if (stats.baidu_used && Number(stats.baidu_matched || 0) > 0) {
      badges.push(`<span class="badge"><i></i>百度地图补充 ${formatNumber(stats.baidu_matched)} 家</span>`);
    }
    badges.push(
      routeOsrm
        ? '<span class="badge">OSRM 实际路网</span>'
        : '<span class="badge is-warn">直线距离估算</span>',
    );
    if (stats.prefiltered) {
      badges.push(`<span class="badge is-warn">候选较多，按直线预筛前 ${Number(stats.prefilter_limit) || 40} 家</span>`);
    }
    if (customWeightCount(groupUnits) > 0) {
      badges.push(`<span class="badge"><i></i>自定义权重 ${customWeightCount(groupUnits)} 项</span>`);
    }

    const metaBits = [];
    const source = group.hotelSource || {};
    if (source.label) {
      metaBits.push(`携程候选池：${source.label}${source.fetchedAt ? `（抓取于 ${formatDateTime(source.fetchedAt)}）` : ""}`);
    }
    if (stats.pool_total) metaBits.push(`本轮扫描 ${formatNumber(stats.pool_total)} 家`);
    if (stats.baidu_used) {
      metaBits.push(`已补查百度地图酒店检索${Number(stats.baidu_matched || 0) > 0 ? `（命中 ${formatNumber(stats.baidu_matched)} 家）` : ""}`);
    }
    if (stats.pool_error) metaBits.push(`携程候选池不可用：${stats.pool_error}`);
    if (stats.baidu_error) metaBits.push(stats.baidu_error);
    if (Number(stats.candidate_count || 0) > Number(stats.ranked_count || 0)) {
      metaBits.push(`匹配 ${formatNumber(stats.candidate_count)} 家，展示最近 ${formatNumber(stats.ranked_count)} 家`);
    }
    const lowerCount = group.results.filter((hotel) => hotelPreferenceGap(hotel)).length;
    const mapCount = group.results.filter((hotel) => hotel.ratingMissing).length;
    const notes = [];
    if (lowerCount > 0) notes.push(`${lowerCount} 家低于当前口碑门槛（仅查距离，不代表推荐）`);
    if (mapCount > 0) notes.push(`${mapCount} 家来自百度地图检索，暂无携程评分与点评数`);
    const badgeLine = badges.length ? `<div class="city-badges">${badges.join("")}</div>` : "";
    return `
      <section class="hotel-search-group city-group city-${group.city} ${group.city}" aria-label="${escapeHtml(group.cityName || city.name)}指定酒店查询结果">
        <header class="city-header">
          <div class="city-title">
            <span class="city-dot city-${group.city}" aria-hidden="true"></span>
            <h3>${escapeHtml(group.cityName || city.name)}</h3>
            <span class="city-count">${visitCount} 家参访单位${hubCount ? ` · ${hubCount} 个交通枢纽` : ""}</span>
          </div>
          ${badgeLine}
        </header>
        ${metaBits.length ? `<p class="hotel-search-source">${escapeHtml(metaBits.join(" · "))}</p>` : ""}
        <div class="hotel-list">
          ${group.results.map((hotel, index) => renderHotelSearchCard(hotel, group, index)).join("")}
        </div>
        <p class="group-footnote">排序口径：酒店到本城各参访单位及交通枢纽的加权单程距离合计（单程距离 × 各自节点权重）由近到远；默认权重 1.0，权重 0 表示该点位不计入合计。总路程相同时，携程评分高者优先。这里不受当前口碑门槛（评分 ${Number(prefs.minRating).toFixed(1)}、点评 ${prefs.minReviews} 条）限制。预计在途时间为各段实际驾车耗时之和，不乘权重${routeOsrm ? "，不含单位停留与实时拥堵。" : "；当前为直线距离估算，仅用于相对比较。"}${notes.length ? `<br>${escapeHtml(notes.join("；"))}。` : ""}</p>
      </section>
    `;
  }

  function hotelPreferenceGap(hotel) {
    if (hotel.dataSource !== "ctrip" || hotel.score == null) return "";
    if (Number(hotel.score) < Number(state.prefs.minRating)) {
      return `评分 ${Number(hotel.score).toFixed(1)}，低于当前门槛 ${Number(state.prefs.minRating).toFixed(1)}`;
    }
    if (Number(hotel.review_count || 0) < Number(state.prefs.minReviews)) {
      return `点评数 ${formatNumber(hotel.review_count || 0)} 条，少于当前门槛 ${state.prefs.minReviews} 条`;
    }
    return "";
  }

  function renderHotelSearchCard(hotel, group, index) {
    const cityName = group.cityName || cityOf(group.city).name;
    const chips = (group.units || []).map((unit, unitIndex) => (
      unitDistanceChip(unit, hotel.distances_km && hotel.distances_km[unitIndex])
    )).join("");
    const hasDuration = hotel.duration_min_total != null;
    const isMap = hotel.dataSource === "baidu";
    const sourceLabel = hotel.dataSourceLabel || (isMap ? "百度地图检索" : "携程候选池");
    const preferenceGap = hotelPreferenceGap(hotel);
    const ratingBlock = hotel.ratingMissing || hotel.score == null
      ? '<span class="hotel-rating is-map"><span class="rating-map-tag">地图检索 · 暂无评分</span></span>'
      : `
        <div class="hotel-rating" aria-label="携程评分 ${escapeHtml(Number(hotel.score).toFixed(1))}，${formatNumber(hotel.review_count)} 条点评">
          <span class="rating-score">
            <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M6 .8l1.55 3.16 3.48.5-2.52 2.46.6 3.48L6 8.75 2.89 10.4l.6-3.48L.97 4.46l3.48-.5L6 .8z"/></svg>
            ${Number(hotel.score).toFixed(1)}
          </span>
          <span>${formatNumber(hotel.review_count)} 条点评</span>
        </div>
      `;
    const href = isMap
      ? `https://map.baidu.com/search/${encodeURIComponent(`${hotel.name} ${cityName}`)}`
      : safeUrl(hotel.url);
    const actionLabel = isMap ? "地图查看" : "携程详情";
    return `
      <article class="hotel-card custom-hotel-card" style="--order:${index}">
        <div class="hotel-rank">
          <span class="rank-number">${String(hotel.rank).padStart(2, "0")}</span>
          ${index === 0 ? '<span class="rank-tag">最近</span>' : ""}
        </div>
        <div class="hotel-main">
          <div class="hotel-topline">
            <h4 class="hotel-name">${escapeHtml(hotel.name)}</h4>
            <span class="custom-source-badge${isMap ? " is-map" : ""}" title="${escapeHtml(hotel.matchLabel || "")}">${escapeHtml(sourceLabel)}</span>
            ${ratingBlock}
          </div>
          ${preferenceGap ? `<p class="custom-pref-note"><svg viewBox="0 0 14 14" aria-hidden="true"><path d="M7 1.6l5.8 10.4H1.2L7 1.6z"/><path d="M7 5.2v3.2M7 10.4v.2"/></svg><span>低于当前口碑门槛：${escapeHtml(preferenceGap)}。这里只查距离，不代表推荐。</span></p>` : ""}
          <div class="hotel-metrics">
            <div class="metric-total">
              <span class="metric-label" title="各点位单程距离 × 各自权重之和">加权单程合计</span>
              <strong>${formatKm(hotel.total_km)}<small>km</small></strong>
            </div>
            <dl class="metric-side">
              <div><dt>最远点位</dt><dd>${formatKm(hotel.max_km)} km</dd></div>
              <div><dt>预计在途</dt><dd>${hasDuration ? escapeHtml(formatDuration(hotel.duration_min_total)) : "—"}</dd></div>
              ${priceMetricHtml(group.city, hotel.name)}
            </dl>
          </div>
          <div class="hotel-chips">${chips}</div>
          <p class="hotel-address">
            <svg viewBox="0 0 14 14" aria-hidden="true"><path d="M7 12.4s4.1-3.8 4.1-6.7A4.1 4.1 0 002.9 5.7c0 2.9 4.1 6.7 4.1 6.7z"/><circle cx="7" cy="5.6" r="1.35"/></svg>
            <span>${escapeHtml(hotel.address || "地址未提供")}${hotel.zone ? `<span class="hotel-zone">· ${escapeHtml(hotel.zone)}</span>` : ""}</span>
          </p>
          ${isMap ? `<p class="hotel-source-note">来自百度地图酒店检索（${escapeHtml(hotel.matchLabel || "名称相关")}），暂无携程评分、点评数与房价信息。</p>` : ""}
        </div>
        <a class="hotel-action" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer" aria-label="${isMap ? "在百度地图查看" : "在携程查看"} ${escapeHtml(hotel.name)}">
          ${actionLabel}
          <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3.2 8.8l5.6-5.6M4.6 3.2h4.2v4.2"/></svg>
        </a>
      </article>
    `;
  }

  // -------------------------------------------------------------------- map
  function currentSearchedData() {
    const search = state.hotelSearch;
    if (!search || !search.data || search.loading || search.error || search.stale) return null;
    if (search.signature && search.signature !== unitSignature(state.units)) return null;
    return search.data;
  }

  function searchedHotelsForCity(cityKey) {
    const data = currentSearchedData();
    if (!data || !Array.isArray(data.groups)) return [];
    const group = data.groups.find((item) => item.city === cityKey);
    return group && Array.isArray(group.results) ? group.results : [];
  }

  function layerToggleHtml(city, hotelLabel) {
    const unitsOn = state.mapLayers.units !== false;
    const hotelsOn = state.mapLayers.hotels !== false;
    const searchedOn = state.mapLayers.searched !== false;
    const searchedCount = searchedHotelsForCity(city).length;
    return `
      <button type="button" class="map-layer-toggle${unitsOn ? "" : " is-off"}" data-layer-toggle="units" aria-pressed="${unitsOn}" title="${unitsOn ? "点击隐藏参访单位与交通枢纽图标" : "点击显示参访单位与交通枢纽图标"}">
        <i class="legend-unit" aria-hidden="true"></i><span>参访/枢纽</span>
      </button>
      <button type="button" class="map-layer-toggle${hotelsOn ? "" : " is-off"}" data-layer-toggle="hotels" aria-pressed="${hotelsOn}" title="${hotelsOn ? "点击隐藏酒店图标" : "点击显示酒店图标"}">
        <i class="legend-hotel city-${escapeHtml(city)}" aria-hidden="true"></i><span>${escapeHtml(hotelLabel)}</span>
      </button>
      <button type="button" class="map-layer-toggle${searchedOn ? "" : " is-off"}" data-layer-toggle="searched" data-layer-city="${city}" aria-pressed="${searchedOn}" ${searchedCount ? "" : "hidden"} title="${searchedOn ? "点击隐藏搜索酒店图标" : "点击显示搜索酒店图标"}">
        <i class="legend-hotel legend-hotel-searched" aria-hidden="true"></i><span>搜索酒店${searchedCount ? ` ${searchedCount}` : ""}</span>
      </button>
    `;
  }

  function updateLayerToggleButtons() {
    document.querySelectorAll("[data-layer-toggle]").forEach((button) => {
      const layer = button.getAttribute("data-layer-toggle");
      if (layer === "searched") {
        const city = button.getAttribute("data-layer-city") || "";
        const count = searchedHotelsForCity(city).length;
        button.hidden = count === 0;
        const labelNode = button.querySelector("span");
        if (labelNode) labelNode.textContent = count ? `搜索酒店 ${count}` : "搜索酒店";
        const visible = state.mapLayers.searched !== false;
        button.classList.toggle("is-off", !visible);
        button.setAttribute("aria-pressed", String(visible));
        button.title = visible ? "点击隐藏搜索酒店图标" : "点击显示搜索酒店图标";
        return;
      }
      const visible = state.mapLayers[layer] !== false;
      button.classList.toggle("is-off", !visible);
      button.setAttribute("aria-pressed", String(visible));
      const label = layer === "hotels" ? "酒店" : "参访单位与交通枢纽";
      button.title = visible ? `点击隐藏${label}图标` : `点击显示${label}图标`;
    });
  }

  function applyLayerVisibilityToContext(context, layer, visible) {
    if (!context || context.destroyed || !context.map) return;
    const group = layer === "hotels" ? context.hotelLayer : (layer === "searched" ? context.searchedLayer : context.unitLayer);
    if (!group) return;
    if (visible) {
      if (!context.map.hasLayer(group)) group.addTo(context.map);
    } else if (context.map.hasLayer(group)) {
      context.map.removeLayer(group);
    }
    if (typeof context.layoutLabels === "function") context.layoutLabels();
  }

  function setAllMapLayerVisibility(layer, visible) {
    if (!(layer in state.mapLayers)) return;
    state.mapLayers[layer] = Boolean(visible);
    saveMapLayers();
    state.inlineMaps.forEach((context) => applyLayerVisibilityToContext(context, layer, state.mapLayers[layer]));
    if (state.modalMap) applyLayerVisibilityToContext(state.modalMap, layer, state.mapLayers[layer]);
    updateLayerToggleButtons();
  }

  function handleMapDialogLayerClick(event) {
    const button = event.target.closest("[data-layer-toggle]");
    if (!button) return;
    const layer = button.getAttribute("data-layer-toggle");
    if (layer in state.mapLayers) setAllMapLayerVisibility(layer, !state.mapLayers[layer]);
  }

  function renderMiniMap(group) {
    if (!window.L) return renderSchematicMap(group);
    if (!(group.units || []).length) return "";
    return `
      <div class="city-map-card" data-map-card="${group.city}">
        <div class="city-map-leaflet" data-inline-map="${group.city}" role="application" aria-label="${escapeHtml(group.cityName)}：可缩放地图，显示参访单位、交通枢纽、推荐酒店与首选酒店驾车路线">
          <div class="map-loading-copy">正在加载交互地图…</div>
        </div>
        <div class="map-overlay-actions">
          <button class="map-expand-btn" type="button" data-map-expand="${group.city}" aria-label="放大地图查看${escapeHtml(group.cityName)}">
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M9.5 2.5h4v4M6.5 13.5h-4v-4M13.5 2.5L9 7M2.5 13.5L7 9"/></svg>
            放大地图
          </button>
        </div>
        <div class="map-legend" role="group" aria-label="显示或隐藏地图图标">
          ${layerToggleHtml(group.city, `酒店${(group.results || []).length > 5 ? "前5名" : "排名"}`)}
        </div>
        <div class="map-tile-warning" hidden>底图暂不可用，已保留点位和路线</div>
      </div>
    `;
  }

  function renderSchematicMap(group) {
    const units = group.units || [];
    const hotels = (group.results || []).slice(0, 3);
    if (!units.length) return "";
    const width = 420;
    const height = 244;
    const left = 46;
    const right = 36;
    const top = 34;
    const bottom = 44;
    const meanLat = units.concat(hotels).reduce((sum, point) => sum + Number(point.lat), 0) / (units.length + hotels.length);
    const cos = Math.cos((meanLat * Math.PI) / 180);
    const projectKm = (point) => ({
      x: Number(point.lng) * 111.32 * cos,
      y: Number(point.lat) * 110.57,
    });
    const all = units.concat(hotels).map(projectKm);
    let minX = Math.min(...all.map((point) => point.x));
    let maxX = Math.max(...all.map((point) => point.x));
    let minY = Math.min(...all.map((point) => point.y));
    let maxY = Math.max(...all.map((point) => point.y));
    const spanX = Math.max(maxX - minX, 0.006);
    const spanY = Math.max(maxY - minY, 0.006);
    const centerX = (minX + maxX) / 2;
    const centerY = (minY + maxY) / 2;
    minX = centerX - spanX / 2;
    maxX = centerX + spanX / 2;
    minY = centerY - spanY / 2;
    maxY = centerY + spanY / 2;
    const plotW = width - left - right;
    const plotH = height - top - bottom;
    const toPoint = (point) => {
      const km = projectKm(point);
      return {
        x: left + ((km.x - minX) / spanX) * plotW,
        y: top + plotH - ((km.y - minY) / spanY) * plotH,
      };
    };
    const unitPoints = units.map((unit) => ({ ...toPoint(unit), unit }));
    const hotelPoints = hotels.map((hotel) => ({ ...toPoint(hotel), hotel }));

    const grid = [];
    for (let i = 1; i <= 3; i += 1) {
      const gx = left + (plotW * i) / 4;
      const gy = top + (plotH * i) / 4;
      grid.push(`<line class="map-grid-line" x1="${gx.toFixed(1)}" y1="${top.toFixed(1)}" x2="${gx.toFixed(1)}" y2="${(top + plotH).toFixed(1)}"/>`);
      grid.push(`<line class="map-grid-line" x1="${left.toFixed(1)}" y1="${gy.toFixed(1)}" x2="${(left + plotW).toFixed(1)}" y2="${gy.toFixed(1)}"/>`);
    }

    const routes = [];
    if (hotelPoints[0]) {
      const origin = hotelPoints[0];
      unitPoints.forEach((point) => {
        routes.push(`<line class="map-route" x1="${origin.x.toFixed(1)}" y1="${origin.y.toFixed(1)}" x2="${point.x.toFixed(1)}" y2="${point.y.toFixed(1)}"/>`);
      });
    }

    const unitNodes = unitPoints.map((point, index) => {
      const anchor = point.x > width * 0.68 ? "end" : "start";
      const dx = anchor === "end" ? -16 : 16;
      const dy = -13;
      const hub = isHubUnit(point.unit);
      if (hub) {
        return `
          <g>
            <rect class="map-hub-symbol" x="${(point.x - 8).toFixed(1)}" y="${(point.y - 8).toFixed(1)}" width="16" height="16" rx="4.5"/>
            <text class="map-hub-text" x="${point.x.toFixed(1)}" y="${(point.y + 2.8).toFixed(1)}" text-anchor="middle">${point.unit.hubType === "airport" ? "空" : "铁"}</text>
            <text class="map-label" x="${(point.x + dx).toFixed(1)}" y="${(point.y + dy).toFixed(1)}" text-anchor="${anchor}">${escapeHtml(shortText(point.unit.name, 7))}</text>
          </g>
        `;
      }
      return `
        <g>
          <circle class="map-unit-ring city-${group.city}" cx="${point.x.toFixed(1)}" cy="${point.y.toFixed(1)}" r="9.5"/>
          <circle class="map-unit-core" cx="${point.x.toFixed(1)}" cy="${point.y.toFixed(1)}" r="6.2"/>
          <text class="map-node-text" x="${point.x.toFixed(1)}" y="${(point.y + 2.7).toFixed(1)}" text-anchor="middle">${index + 1}</text>
          <text class="map-label" x="${(point.x + dx).toFixed(1)}" y="${(point.y + dy).toFixed(1)}" text-anchor="${anchor}">${escapeHtml(shortText(point.unit.name, 7))}</text>
        </g>
      `;
    }).join("");

    const hotelNodes = hotelPoints.map((point, index) => {
      if (index === 0) {
        return `
          <g>
            <circle class="map-top-halo" cx="${point.x.toFixed(1)}" cy="${point.y.toFixed(1)}" r="19"/>
            <circle class="map-top-pin" cx="${point.x.toFixed(1)}" cy="${point.y.toFixed(1)}" r="9.5"/>
            <text class="map-top-text" x="${point.x.toFixed(1)}" y="${(point.y + 2.7).toFixed(1)}" text-anchor="middle">1</text>
          </g>
        `;
      }
      return `
        <g>
          <circle class="map-top-pin" cx="${point.x.toFixed(1)}" cy="${point.y.toFixed(1)}" r="6"/>
          <text class="map-top-text" x="${point.x.toFixed(1)}" y="${(point.y + 2.2).toFixed(1)}" text-anchor="middle">${index + 1}</text>
        </g>
      `;
    }).join("");

    const aria = `${group.cityName}：首选酒店与 ${units.length} 个参访单位或交通枢纽的相对位置示意图，数字 1 到 ${hotels.length} 为推荐酒店排名，圆点为参访单位，金色图标为交通枢纽。非导航地图。`;
    return `
      <div class="city-map">
        <svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeHtml(aria)}">
          ${grid.join("")}
          ${routes.join("")}
          ${unitNodes}
          ${hotelNodes}
          <g transform="translate(${width - 22} 25)" aria-hidden="true">
            <path d="M0-10L4 4L0 1L-4 4L0-10Z" fill="currentColor" opacity=".38"/>
            <text class="map-north" x="0" y="-15" text-anchor="middle">N</text>
          </g>
        </svg>
        <span class="map-caption">位置示意 · 大圆点 1 为首选酒店 · 非导航地图</span>
      </div>
    `;
  }

  // ------------------------------------------------------------ live maps
  function probeImage(url, timeout = 4000) {
    return new Promise((resolve) => {
      let settled = false;
      const image = new Image();
      const timer = window.setTimeout(() => finish(false), timeout);
      function finish(ok) {
        if (settled) return;
        settled = true;
        window.clearTimeout(timer);
        image.onload = null;
        image.onerror = null;
        resolve(ok);
      }
      image.onload = () => finish(true);
      image.onerror = () => finish(false);
      image.referrerPolicy = "no-referrer";
      image.src = url;
    });
  }

  function chooseTileProvider() {
    if (state.tileProviderPromise) return state.tileProviderPromise;
    state.tileProviderPromise = probeImage("https://tile.openstreetmap.de/12/3232/1681.png", 4000).then((ok) => {
      state.tileProvider = ok ? "osm" : "esri";
      return state.tileProvider;
    });
    return state.tileProviderPromise;
  }

  function makePinIcon(kind, label, city, isFirst = false) {
    const isCompact = (kind === "hotel" && !isFirst) || kind === "searched";
    const width = isFirst ? 42 : (isCompact ? 28 : 34);
    const height = isFirst ? 50 : (isCompact ? 36 : 42);
    return L.divIcon({
      className: "map-marker-icon",
      html: `<div class="map-pin-wrap ${kind} city-${city}${isFirst ? " is-first" : ""}${isCompact ? " is-compact" : ""}"><span class="map-pin">${escapeHtml(label)}</span></div>`,
      iconSize: [width, height],
      iconAnchor: [width / 2, isFirst ? 45 : (isCompact ? 31 : 36)],
      popupAnchor: [0, isFirst ? -42 : (isCompact ? -29 : -34)],
      tooltipAnchor: [0, isFirst ? -40 : (isCompact ? -27 : -32)],
    });
  }

  function makeHubIcon(type) {
    return L.divIcon({
      className: "map-marker-icon map-hub-marker-icon",
      html: `<div class="map-hub-wrap${type === "airport" ? " is-airport" : " is-railway"}">${hubGlyphSvg(type)}</div>`,
      iconSize: [38, 38],
      iconAnchor: [19, 19],
      popupAnchor: [0, -19],
      tooltipAnchor: [0, -21],
    });
  }

  function mapUnitPopup(unit, group, index) {
    const top = (group.results || [])[0];
    const topDistance = top && Array.isArray(top.distances_km) ? top.distances_km[index] : null;
    const hub = isHubUnit(unit);
    const weightLine = hasCustomWeight(unit)
      ? `<span>节点权重 <b>×${formatWeight(unit.weight)}</b></span>`
      : "";
    return `
      <div class="map-popup-card is-unit city-${group.city}${hub ? " is-hub" : ""}">
        <span class="map-popup-kicker">${hub ? `交通枢纽 · ${escapeHtml(hubTypeLabel(unit))}` : "参访单位"} · ${escapeHtml(group.cityName)}</span>
        <strong>${escapeHtml(unit.name)}</strong>
        <p>${escapeHtml(unit.address || "")}</p>
        ${topDistance != null || weightLine ? `<div class="map-popup-route">${weightLine}${topDistance != null ? `<span>距首选酒店 <b>${formatKm(topDistance)} km</b></span>` : ""}</div>` : ""}
      </div>
    `;
  }

  function mapHotelPopup(hotel, group) {
    const url = safeUrl(hotel.url);
    const score = hotel.score == null ? "—" : Number(hotel.score).toFixed(1);
    const durationText = hotel.duration_min_total != null
      ? `<span>预计在途 <b>${escapeHtml(formatDuration(hotel.duration_min_total))}</b></span>`
      : "";
    return `
      <div class="map-popup-card city-${group.city}">
        <span class="map-popup-kicker">${escapeHtml(group.cityName)} · 第 ${hotel.rank} 名${hotel.rank === 1 ? " · 首选" : ""}</span>
        <strong>${escapeHtml(hotel.name)}</strong>
        <div class="map-popup-meta">
          <span><b>${score}</b> 分</span>
          <span>${formatNumber(hotel.review_count)} 条点评</span>
          <span><b>${formatKm(hotel.total_km)}</b> km 加权合计</span>
        </div>
        <div class="map-popup-route">
          <span>最远点位 <b>${formatKm(hotel.max_km)} km</b></span>
          ${durationText}
        </div>
        <p>${escapeHtml(hotel.address || "")}</p>
        ${url !== "#" ? `<a class="map-popup-link" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">到携程查看酒店 ↗</a>` : ""}
      </div>
    `;
  }

  function mapSearchedHotelPopup(hotel, group) {
    const isMap = hotel.dataSource === "baidu";
    const source = hotel.dataSourceLabel || (isMap ? "百度地图检索" : "携程候选池");
    const rating = isMap || hotel.score == null
      ? '<span class="map-popup-map-tag">地图检索 · 暂无评分</span>'
      : `<span><b>${Number(hotel.score).toFixed(1)}</b> 分 · ${formatNumber(hotel.review_count)} 条点评</span>`;
    const chips = (group.units || []).map((unit, index) => {
      const value = hotel.distances_km && hotel.distances_km[index];
      const weightChip = hasCustomWeight(unit)
        ? `<i class="map-popup-weight" title="节点权重">×${formatWeight(unit.weight)}</i>`
        : "";
      return `<span class="map-popup-unit${isHubUnit(unit) ? " is-hub" : ""}"><em>${isHubUnit(unit) ? `${hubTypeLabel(unit)} · ` : ""}${escapeHtml(shortText(unit.name, 15))}</em>${weightChip}<b>${formatKm(value)} km</b></span>`;
    }).join("");
    const href = isMap
      ? `https://map.baidu.com/search/${encodeURIComponent(`${hotel.name} ${group.cityName || cityOf(group.city).name}`)}`
      : safeUrl(hotel.url);
    const linkText = isMap ? "到百度地图查看 ↗" : "到携程查看酒店 ↗";
    return `
      <div class="map-popup-card is-searched city-${group.city}">
        <span class="map-popup-kicker">指定搜索酒店 · ${escapeHtml(source)}${hotel.rank ? ` · 第 ${hotel.rank} 家` : ""}</span>
        <strong>${escapeHtml(hotel.name)}</strong>
        <div class="map-popup-meta">${rating}</div>
        <div class="map-popup-route">
          <span>加权合计 <b>${formatKm(hotel.total_km)} km</b></span>
          <span>最远点位 <b>${formatKm(hotel.max_km)} km</b></span>
          ${hotel.duration_min_total != null ? `<span>预计在途 <b>${escapeHtml(formatDuration(hotel.duration_min_total))}</b></span>` : ""}
        </div>
        <div class="map-popup-units">${chips}</div>
        <p>${escapeHtml(hotel.address || "")}</p>
        ${href !== "#" ? `<a class="map-popup-link" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${linkText}</a>` : ""}
      </div>
    `;
  }

  function attachTileLayer(map, providerId, warningEl) {
    const provider = TILE_PROVIDERS[providerId] || TILE_PROVIDERS.osm;
    let loaded = 0;
    let errors = 0;
    const layer = L.tileLayer(provider.baseUrl, { ...provider.options });
    layer.on("tileload", () => {
      loaded += 1;
      if (warningEl) warningEl.hidden = true;
    });
    layer.on("tileerror", () => {
      errors += 1;
      if (errors >= 2 && loaded === 0 && warningEl) warningEl.hidden = false;
    });
    layer.addTo(map);
    if (provider.labelsUrl) {
      L.tileLayer(provider.labelsUrl, { ...provider.options, attribution: "" }).addTo(map);
    }
    return layer;
  }

  function rectanglesOverlap(first, second, padding = 2) {
    return (
      first.left < second.right + padding
      && first.right > second.left - padding
      && first.top < second.bottom + padding
      && first.bottom > second.top - padding
    );
  }

  function layoutRouteLabels(context) {
    if (!context || context.destroyed || !context.map) return;
    const map = context.map;
    const container = map.getContainer ? map.getContainer() : null;
    if (!container || !container.isConnected) return;
    const size = map.getSize();
    if (size.x < 80 || size.y < 80) return;
    const unitsVisible = map.hasLayer(context.unitLayer);
    const hotelsVisible = map.hasLayer(context.hotelLayer);
    const searchedVisible = Boolean(context.searchedLayer && map.hasLayer(context.searchedLayer));
    const markerRects = [];
    context.markerEntries.forEach((entry) => {
      if (
        (entry.kind === "unit" && !unitsVisible)
        || (entry.kind === "hotel" && !hotelsVisible)
        || (entry.kind === "searched" && !searchedVisible)
      ) return;
      const point = map.latLngToContainerPoint(entry.marker.getLatLng());
      markerRects.push({
        left: point.x - entry.width / 2 - 5,
        right: point.x + entry.width / 2 + 5,
        top: point.y - entry.height - 5,
        bottom: point.y + 6,
      });
    });
    const placedRects = [];
    const controlRects = [
      { left: 0, top: 0, right: 64, bottom: 94 },
      { left: Math.max(0, size.x - 142), top: 0, right: size.x, bottom: 58 },
      { left: 0, top: Math.max(0, size.y - 46), right: 205, bottom: size.y },
      { left: Math.max(0, size.x - 156), top: Math.max(0, size.y - 30), right: size.x, bottom: size.y },
    ];
    const alongRatios = [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74];
    const offsets = [26, -26, 38, -38, 16, -16, 50, -50];

    context.labelSpecs.forEach((spec) => {
      const element = typeof spec.tooltip.getElement === "function"
        ? spec.tooltip.getElement()
        : spec.tooltip._container;
      const width = element && element.offsetWidth ? element.offsetWidth : Math.max(48, spec.text.length * 6 + 18);
      const height = element && element.offsetHeight ? element.offsetHeight : 20;
      const points = spec.coords.map((coord) => map.latLngToContainerPoint(L.latLng(Number(coord[0]), Number(coord[1]))));
      const segments = [];
      let total = 0;
      for (let index = 1; index < points.length; index += 1) {
        const start = points[index - 1];
        const end = points[index];
        const length = start.distanceTo(end);
        if (length > 0.5) {
          segments.push({ start, end, offset: total, length });
          total += length;
        }
      }
      if (!segments.length) {
        spec.tooltip.setOpacity(0);
        return;
      }
      let chosen = null;
      outer:
      for (const ratio of alongRatios) {
        const target = total * ratio;
        let segment = segments[segments.length - 1];
        for (const candidate of segments) {
          if (target >= candidate.offset && target <= candidate.offset + candidate.length) {
            segment = candidate;
            break;
          }
        }
        const t = (target - segment.offset) / segment.length;
        const anchor = L.point(
          segment.start.x + (segment.end.x - segment.start.x) * t,
          segment.start.y + (segment.end.y - segment.start.y) * t,
        );
        const dx = segment.end.x - segment.start.x;
        const dy = segment.end.y - segment.start.y;
        const length = Math.hypot(dx, dy) || 1;
        const normalX = -dy / length;
        const normalY = dx / length;
        for (const distance of offsets) {
          const center = L.point(anchor.x + normalX * distance, anchor.y + normalY * distance);
          const rect = {
            left: center.x - width / 2,
            right: center.x + width / 2,
            top: center.y - height / 2,
            bottom: center.y + height / 2,
          };
          if (rect.left < 6 || rect.top < 6 || rect.right > size.x - 6 || rect.bottom > size.y - 6) continue;
          if (controlRects.some((reserved) => rectanglesOverlap(rect, reserved, 2))) continue;
          if (markerRects.some((marker) => rectanglesOverlap(rect, marker, 3))) continue;
          if (placedRects.some((placed) => rectanglesOverlap(rect, placed, 3))) continue;
          chosen = { center, rect };
          break outer;
        }
      }
      if (chosen) {
        spec.tooltip.setLatLng(map.containerPointToLatLng(chosen.center));
        spec.tooltip.setOpacity(1);
        placedRects.push(chosen.rect);
      } else {
        spec.tooltip.setOpacity(0);
      }
    });
  }

  function attachSearchedLayer(context, group) {
    if (!context || context.destroyed || !context.map || !window.L || !group) return;
    const map = context.map;
    if (context.searchedLayer) {
      try {
        map.removeLayer(context.searchedLayer);
      } catch (error) {
        // 旧图层可能已随地图实例移除。
      }
    }
    context.markerEntries = (context.markerEntries || []).filter((entry) => entry.kind !== "searched");
    const layer = L.layerGroup();
    const markers = new Map();
    const hotels = searchedHotelsForCity(group.city);
    const base = context.baseBounds;
    const combined = base
      ? L.latLngBounds(base.getSouthWest(), base.getNorthEast())
      : L.latLngBounds([]);
    hotels.forEach((hotel, index) => {
      const lat = Number(hotel.lat);
      const lng = Number(hotel.lng);
      if (!Number.isFinite(lat) || !Number.isFinite(lng)) return;
      const coord = [lat, lng];
      combined.extend(coord);
      const rank = Number(hotel.rank) || index + 1;
      const marker = L.marker(coord, {
        icon: makePinIcon("searched", String(rank), group.city),
        zIndexOffset: 1300 - index,
        title: hotel.name,
        riseOnHover: true,
        keyboard: true,
      }).addTo(layer);
      context.markerEntries.push({ kind: "searched", marker, width: 28, height: 36 });
      marker.bindTooltip(`搜索酒店 · ${shortText(hotel.name, 22)}`, {
        direction: "top",
        offset: [0, -6],
        className: "map-tooltip is-searched",
        opacity: 1,
      });
      marker.bindPopup(mapSearchedHotelPopup(hotel, group), {
        className: "qidian-popup",
        maxWidth: 290,
        minWidth: 230,
        autoPanPadding: [22, 22],
      });
      markers.set(index, marker);
    });
    context.searchedLayer = layer;
    context.searchedMarkers = markers;
    context.currentBounds = combined.isValid() ? combined : context.baseBounds;
    if (hotels.length && state.mapLayers.searched !== false) layer.addTo(map);
  }

  function syncSearchedHotelMaps({ fit = false } = {}) {
    const updateContext = (context) => {
      if (!context || context.destroyed || !context.map || !context.group) return;
      const beforeCount = context.searchedMarkers ? context.searchedMarkers.size : 0;
      attachSearchedLayer(context, context.group);
      const afterCount = context.searchedMarkers ? context.searchedMarkers.size : 0;
      if (fit && (beforeCount > 0 || afterCount > 0) && typeof context.fit === "function") {
        context.fit();
      }
      if (typeof context.layoutLabels === "function") context.layoutLabels();
    };
    state.inlineMaps.forEach((context) => updateContext(context));
    if (state.modalMap) updateContext(state.modalMap);
    updateLayerToggleButtons();
  }

  function initCityMap(container, group, { expanded = false, warningEl = null, onHotelSelect = null, maxHotels = null } = {}) {
    if (!container || !window.L) return null;
    container.innerHTML = "";
    if (warningEl) warningEl.hidden = true;
    const cityColor = cityOf(group.city).color;
    const isMobile = window.matchMedia("(max-width: 700px)").matches;
    const map = L.map(container, {
      zoomControl: true,
      attributionControl: true,
      minZoom: 8,
      maxZoom: 22,
      zoomSnap: 0.5,
      scrollWheelZoom: expanded,
      dragging: expanded || !isMobile,
      touchZoom: expanded,
      doubleClickZoom: expanded || !isMobile,
      boxZoom: expanded,
      keyboard: true,
    });
    if (map.attributionControl) map.attributionControl.setPrefix(false);
    attachTileLayer(map, state.tileProvider || "osm", warningEl);
    const bounds = L.latLngBounds([]);
    const units = group.units || [];
    const hotels = maxHotels ? (group.results || []).slice(0, maxHotels) : (group.results || []);
    const top = hotels[0];
    const topCoord = top ? [Number(top.lat), Number(top.lng)] : null;
    const routesByIndex = new Map((group.topRoutes || []).map((route) => [Number(route.unitIndex), route]));
    const unitLayer = L.layerGroup();
    const hotelLayer = L.layerGroup();
    const labelSpecs = [];
    const markerEntries = [];

    // 路线先画，标记后画，保证标记始终压在路线之上。
    // 路网整体不可用（直线回退）时不画线，避免把直线误读为驾车路线。
    const routeMode = Boolean(group.stats && group.stats.route_source === "osrm");
    if (top && topCoord && routeMode) {
      units.forEach((unit, index) => {
        const end = [Number(unit.lat), Number(unit.lng)];
        const route = routesByIndex.get(index);
        const hasGeometry = route && Array.isArray(route.geometry) && route.geometry.length >= 2;
        const coords = hasGeometry
          ? route.geometry.map((point) => [Number(point[0]), Number(point[1])])
          : [topCoord, end];
        coords.forEach((coord) => bounds.extend(coord));
        L.polyline(coords, {
          color: "#fffdf8",
          weight: 7,
          opacity: 0.82,
          lineCap: "round",
          lineJoin: "round",
          interactive: false,
        }).addTo(map);
        const line = L.polyline(coords, {
          color: cityColor,
          weight: 3,
          opacity: 0.82,
          lineCap: "round",
          lineJoin: "round",
          dashArray: hasGeometry ? null : "6 8",
          interactive: true,
        }).addTo(map);
        const distance = Array.isArray(top.distances_km) ? top.distances_km[index] : route && route.distanceKm;
        const duration = Array.isArray(top.durations_min) ? top.durations_min[index] : route && route.durationMin;
        line.bindTooltip(
          `首选酒店 → ${escapeHtml(unit.name)}<br>${formatKm(distance)} km${duration != null ? ` · 约 ${Math.round(duration)} 分钟` : ""}`,
          { sticky: true, direction: "top", className: "route-hover-tag", opacity: 1 },
        );
        if (expanded || units.length <= 4) {
          const text = `${formatKm(distance)} km`;
          const tooltip = L.tooltip({
            permanent: true,
            direction: "center",
            className: "route-distance-tag",
            opacity: 0,
            interactive: false,
          }).setLatLng(coords[0]).setContent(text).addTo(map);
          labelSpecs.push({ tooltip, coords, text });
        }
      });
    }

    units.forEach((unit, index) => {
      const coord = [Number(unit.lat), Number(unit.lng)];
      bounds.extend(coord);
      const hub = isHubUnit(unit);
      const marker = L.marker(coord, {
        icon: hub ? makeHubIcon(unit.hubType) : makePinIcon("unit", String(index + 1), group.city),
        zIndexOffset: hub ? 1150 : 1100,
        title: unit.name,
        riseOnHover: true,
        keyboard: true,
      }).addTo(unitLayer);
      markerEntries.push({ kind: "unit", marker, width: hub ? 38 : 34, height: hub ? 38 : 42 });
      marker.bindTooltip(`${hub ? `${hubTypeLabel(unit)} · ` : ""}${shortText(unit.name, 22)}${hasCustomWeight(unit) ? ` · 权重×${formatWeight(unit.weight)}` : ""}`, {
        direction: "top",
        offset: [0, -4],
        className: "map-tooltip",
        opacity: 1,
      });
      marker.bindPopup(mapUnitPopup(unit, group, index), {
        className: "qidian-popup",
        maxWidth: 280,
        minWidth: 220,
        autoPanPadding: [22, 22],
      });
    });

    const hotelMarkers = new Map();
    hotels.forEach((hotel, index) => {
      const coord = [Number(hotel.lat), Number(hotel.lng)];
      bounds.extend(coord);
      const isFirst = index === 0;
      const marker = L.marker(coord, {
        icon: makePinIcon("hotel", String(hotel.rank), group.city, isFirst),
        zIndexOffset: isFirst ? 1200 : 500 - index,
        title: hotel.name,
        riseOnHover: true,
        keyboard: true,
      }).addTo(hotelLayer);
      markerEntries.push({
        kind: "hotel",
        marker,
        width: isFirst ? 42 : 28,
        height: isFirst ? 50 : 36,
      });
      marker.bindTooltip(
        `${hotel.rank === 1 ? "首选 · " : `第 ${hotel.rank} 名 · `}${shortText(hotel.name, 20)}`,
        { direction: "top", offset: [0, -6], className: "map-tooltip", opacity: 1 },
      );
      marker.bindPopup(mapHotelPopup(hotel, group), {
        className: "qidian-popup",
        maxWidth: 290,
        minWidth: 230,
        autoPanPadding: [22, 22],
      });
      if (onHotelSelect) marker.on("click", () => onHotelSelect(index));
      hotelMarkers.set(index, marker);
    });

    if (state.mapLayers.units !== false) unitLayer.addTo(map);
    if (state.mapLayers.hotels !== false) hotelLayer.addTo(map);
    const context = {
      map,
      group,
      hotelMarkers,
      unitLayer,
      hotelLayer,
      searchedLayer: null,
      searchedMarkers: new Map(),
      markerEntries,
      labelSpecs,
      baseBounds: L.latLngBounds(bounds.getSouthWest(), bounds.getNorthEast()),
      currentBounds: null,
      destroyed: false,
      fit: null,
    };
    context.layoutLabels = () => layoutRouteLabels(context);
    attachSearchedLayer(context, group);
    const fit = () => {
      const targetBounds = context.currentBounds || context.baseBounds;
      if (!targetBounds || !targetBounds.isValid()) return;
      map.fitBounds(targetBounds, {
        paddingTopLeft: [42, 42],
        paddingBottomRight: [54, 46],
        maxZoom: expanded ? 15 : 14,
        animate: false,
      });
    };
    context.fit = fit;
    map.on("zoomend moveend resize", context.layoutLabels);
    fit();
    context.layoutLabels();
    window.setTimeout(() => {
      if (!context.destroyed && map.getContainer() && map.getContainer().isConnected) {
        map.invalidateSize();
        fit();
        context.layoutLabels();
      }
    }, 180);
    return context;
  }

  function scheduleInlineMaps() {
    if (!window.L || !state.results) return;
    const token = ++state.inlineMapToken;
    const providerPromise = state.tileProviderPromise || chooseTileProvider();
    providerPromise.then(() => {
      if (token !== state.inlineMapToken || !state.results) return;
      const groups = new Map(state.results.groups.map((group) => [group.city, group]));
      document.querySelectorAll("[data-inline-map]").forEach((container) => {
        const city = container.getAttribute("data-inline-map");
        const group = groups.get(city);
        if (!group || group.error) return;
        const card = container.closest(".city-map-card");
        const warning = card ? card.querySelector(".map-tile-warning") : null;
        try {
          const context = initCityMap(container, group, { expanded: false, warningEl: warning, maxHotels: 5 });
          if (context) state.inlineMaps.set(city, context);
        } catch (error) {
          container.innerHTML = '<div class="map-loading-copy">地图初始化失败，请刷新页面重试</div>';
          console.error("Map initialization failed", error);
        }
      });
      updateLayerToggleButtons();
    }).catch(() => {});
  }

  function destroyInlineMaps() {
    state.inlineMapToken += 1;
    for (const context of state.inlineMaps.values()) {
      try {
        context.destroyed = true;
        if (typeof context.map.stop === "function") context.map.stop();
        if (typeof context.map.closePopup === "function") context.map.closePopup();
        if (typeof context.map.eachLayer === "function") {
          context.map.eachLayer((layer) => {
            if (layer && typeof layer.closeTooltip === "function") layer.closeTooltip();
          });
        }
        context.map.remove();
      } catch (error) {
        // 已经跟随 DOM 移除的地图实例可安全忽略。
      }
    }
    state.inlineMaps.clear();
  }

  function highlightMapListItem(index) {
    if (!els.mapDialogList) return;
    els.mapDialogList.querySelectorAll("[data-map-focus]").forEach((button) => {
      button.classList.toggle("is-active", Number(button.getAttribute("data-map-focus")) === index);
    });
  }

  function openMapDialog(cityKey) {
    if (!window.L || !state.results) {
      toast("地图组件暂不可用，请刷新页面重试", "error");
      return;
    }
    const group = state.results.groups.find((item) => item.city === cityKey);
    if (!group || group.error) {
      toast("该城市暂无可显示的地图", "error");
      return;
    }
    if (els.mapDialog.open) els.mapDialog.close();
    cleanupModalMap();
    els.mapDialogTitle.textContent = `${group.cityName} · 参访与交通地图`;
    if (els.mapDialogLegend) {
      els.mapDialogLegend.innerHTML = layerToggleHtml(group.city, "酒店排名");
    }
    updateLayerToggleButtons();
    const hotels = group.results || [];
    els.mapDialogList.innerHTML = hotels.length
      ? hotels.map((hotel, index) => `
          <li class="city-${group.city}">
            <button type="button" data-map-focus="${index}">
              <span class="map-dialog-rank">${String(hotel.rank).padStart(2, "0")}</span>
              <span>
                <span class="map-dialog-name" title="${escapeHtml(hotel.name)}">${escapeHtml(hotel.name)}</span>
                <span class="map-dialog-meta">${hotel.score == null ? "—" : Number(hotel.score).toFixed(1)} 分 · ${formatNumber(hotel.review_count)} 条点评</span>
              </span>
              <span class="map-dialog-km">${formatKm(hotel.total_km)} km</span>
            </button>
          </li>
        `).join("")
      : '<li><div class="candidate-empty">当前没有可展示的酒店。</div></li>';
    els.modalMap.innerHTML = "";
    els.modalMapWarning.hidden = true;
    els.mapDialog.showModal();
    els.mapDialogClose.focus();
    const providerPromise = state.tileProviderPromise || chooseTileProvider();
    const token = ++state.modalMapToken;
    providerPromise.then(() => {
      window.setTimeout(() => {
        if (token !== state.modalMapToken || !els.mapDialog.open) return;
        const provider = TILE_PROVIDERS[state.tileProvider] || TILE_PROVIDERS.osm;
        els.mapDialogSource.textContent = `底图：${provider.name} · 酒店：携程 · 定位：百度地图 · 路网：OSRM`;
        try {
          const context = initCityMap(els.modalMap, group, {
            expanded: true,
            warningEl: els.modalMapWarning,
            onHotelSelect: (index) => highlightMapListItem(index),
          });
          state.modalMap = context;
          if (context) {
            context.map.invalidateSize();
            context.fit();
            context.layoutLabels();
          }
          updateLayerToggleButtons();
        } catch (error) {
          els.modalMap.innerHTML = '<div class="map-loading-copy">地图初始化失败，请刷新页面重试</div>';
          console.error("Modal map initialization failed", error);
        }
      }, 45);
    }).catch(() => {});
  }

  function cleanupModalMap() {
    state.modalMapToken += 1;
    if (state.modalMap) {
      try {
        state.modalMap.destroyed = true;
        if (typeof state.modalMap.map.stop === "function") state.modalMap.map.stop();
        if (typeof state.modalMap.map.closePopup === "function") state.modalMap.map.closePopup();
        if (typeof state.modalMap.map.eachLayer === "function") {
          state.modalMap.map.eachLayer((layer) => {
            if (layer && typeof layer.closeTooltip === "function") layer.closeTooltip();
          });
        }
        state.modalMap.map.remove();
      } catch (error) {
        // 已经关闭的地图实例可安全忽略。
      }
      state.modalMap = null;
    }
    if (els.modalMap) els.modalMap.innerHTML = "";
    if (els.mapDialogList) els.mapDialogList.innerHTML = "";
    if (els.modalMapWarning) els.modalMapWarning.hidden = true;
  }

  function closeMapDialog() {
    if (els.mapDialog && els.mapDialog.open) els.mapDialog.close();
    cleanupModalMap();
  }

  function handleMapDialogBackdrop(event) {
    if (event.target === els.mapDialog) closeMapDialog();
  }

  function handleMapDialogListClick(event) {
    const button = event.target.closest("[data-map-focus]");
    if (!button || !state.modalMap) return;
    if (state.mapLayers.hotels === false) setAllMapLayerVisibility("hotels", true);
    const index = Number(button.getAttribute("data-map-focus"));
    const marker = state.modalMap.hotelMarkers.get(index);
    highlightMapListItem(index);
    if (!marker) return;
    const map = state.modalMap.map;
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduceMotion) map.setView(marker.getLatLng(), Math.max(map.getZoom(), 16));
    else map.flyTo(marker.getLatLng(), Math.max(map.getZoom(), 16), { duration: 0.55 });
    marker.openPopup();
  }

  // --------------------------------------------------------------- results UI
  function handleResultsClick(event) {
    const priceRefresh = event.target.closest('[data-action="price-refresh"]');
    if (priceRefresh) {
      fetchHotelPrices({ force: true }).catch((error) => toast(error.message, "error"));
      return;
    }
    if (event.target.closest("#report-btn")) {
      downloadTripReport();
      return;
    }
    if (event.target.closest("#export-btn")) {
      exportCsv();
      return;
    }
    const layerButton = event.target.closest("[data-layer-toggle]");
    if (layerButton) {
      const layer = layerButton.getAttribute("data-layer-toggle");
      if (layer in state.mapLayers) setAllMapLayerVisibility(layer, !state.mapLayers[layer]);
      return;
    }
    const expandButton = event.target.closest("[data-map-expand]");
    if (expandButton) {
      openMapDialog(expandButton.getAttribute("data-map-expand"));
      return;
    }
    const relaxBtn = event.target.closest('[data-action="relax"]');
    if (relaxBtn) {
      state.prefs.minRating = Number(Math.max(4.0, state.prefs.minRating - 0.2).toFixed(1));
      state.prefs.minReviews = Math.max(0, state.prefs.minReviews - 20);
      updatePrefsUI();
      savePrefs();
      toast("已降低口碑门槛，正在重新筛选");
      runSearch({ scroll: false });
    }
  }

  function activeHotelQuery() {
    const search = state.hotelSearch;
    if (
      search.data
      && !search.loading
      && !search.error
      && !search.stale
      && search.signature === unitSignature(state.units)
    ) {
      return String(search.query || "");
    }
    return "";
  }

  async function downloadTripReport() {
    if (state.reportLoading) return;
    if (!state.results || !Array.isArray(state.results.groups) || !state.results.groups.some((group) => group.stats)) {
      toast("请先生成酒店推荐名单，再下载行程报告", "error");
      return;
    }
    const button = $("#report-btn");
    const originalHtml = button ? button.innerHTML : "";
    state.reportLoading = true;
    if (button) {
      button.disabled = true;
      button.classList.add("is-loading");
      button.innerHTML = '<span class="report-spinner" aria-hidden="true"></span>正在生成报告…';
    }
    toast("正在生成行程酒店报告（含地图页），请稍候…");
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 240000);
    try {
      const response = await fetch("/api/report", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          units: state.units.map(unitPayload),
          prefs: { ...state.prefs },
          hotelQuery: activeHotelQuery(),
        }),
      });
      const html = await response.text();
      if (!response.ok) {
        let message = `报告生成失败（HTTP ${response.status}）`;
        try {
          const payload = JSON.parse(html);
          if (payload && payload.error) message = payload.error;
        } catch (error) {
          // 非 JSON 错误页沿用状态码提示。
        }
        throw new Error(message);
      }
      if (!html || !html.includes("<!DOCTYPE html>")) {
        throw new Error("报告内容不完整，请重试");
      }
      const blob = new Blob([html], { type: "text/html;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      const now = new Date();
      link.href = url;
      link.download = `栖点_行程酒店报告_${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}.html`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 5000);
      toast("行程酒店报告已生成并开始下载");
    } catch (error) {
      if (error.name === "AbortError") toast("报告生成超时，请检查网络后重试", "error");
      else toast(error.message || "报告生成失败", "error");
    } finally {
      window.clearTimeout(timer);
      state.reportLoading = false;
      const current = $("#report-btn");
      if (current) {
        current.disabled = false;
        current.classList.remove("is-loading");
        current.innerHTML = originalHtml;
      }
    }
  }

  function csvCell(value) {
    const text = String(value ?? "");
    return `"${text.replace(/"/g, '""')}"`;
  }

  function exportCsv() {
    const data = state.results;
    if (!data || !Array.isArray(data.groups)) return;
    const header = [
      "城市", "城市排名", "酒店名称", "携程评分", "点评数", "加权单程合计(km)",
      "最远点位(km)", "预计在途合计(分钟)", "酒店地址", "各点位距离", "节点权重", "今晚参考价(元/2人1晚)",
      "房价来源", "房价入住日期", "酒店列表来源", "酒店列表抓取时间", "路网口径",
    ];
    const rows = [];
    data.groups.forEach((group) => {
      if (!group.stats) return;
      (group.results || []).forEach((hotel) => {
        const perUnit = (group.units || []).map((unit, index) => (
          `${isHubUnit(unit) ? "枢纽·" : ""}${unit.name}: ${formatKm(hotel.distances_km && hotel.distances_km[index])} km`
        )).join("；");
        const weightList = (group.units || []).map((unit) => (
          `${isHubUnit(unit) ? "枢纽·" : ""}${unit.name}=${formatWeight(unit.weight)}`
        )).join("；");
        const priceInfo = state.prices[priceKey(group.city, hotel.name)];
        const hasPrice = priceInfo && priceInfo.ok && priceInfo.price != null;
        rows.push([
          group.cityName,
          hotel.rank,
          hotel.name,
          hotel.score == null ? "" : Number(hotel.score).toFixed(1),
          hotel.review_count,
          formatKm(hotel.total_km),
          formatKm(hotel.max_km),
          hotel.duration_min_total == null ? "" : Math.round(hotel.duration_min_total),
          hotel.address,
          perUnit,
          weightList,
          hasPrice ? Number(priceInfo.price).toFixed(2).replace(/\.00$/, "") : "",
          hasPrice ? (priceInfo.source || "") : "",
          hasPrice ? (priceInfo.checkIn || "") : "",
          (group.hotelSource && group.hotelSource.label) || "",
          formatDateTime(group.hotelSource && group.hotelSource.fetchedAt),
          group.stats.route_source === "osrm" ? "OSRM 驾车路网" : "直线距离估算",
        ]);
      });
    });
    if (!rows.length) {
      toast("当前没有可导出的酒店", "error");
      return;
    }
    const csv = `\uFEFF${[header, ...rows].map((row) => row.map(csvCell).join(",")).join("\r\n")}`;
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    const now = new Date();
    link.href = url;
    link.download = `栖点_酒店名单_${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1500);
    toast(`已导出 ${rows.length} 家酒店`);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
