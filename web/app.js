(() => {
  'use strict';

  // -------------------------------------------------------------------------
  // Telegram WebApp SDK & Safe CloudStorage Adapter
  // -------------------------------------------------------------------------
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  if (tg) {
    try {
      tg.ready();
      tg.expand();
      if (typeof tg.setHeaderColor === 'function') tg.setHeaderColor('#0A0D16');
      if (typeof tg.setBackgroundColor === 'function') tg.setBackgroundColor('#0A0D16');
    } catch (_) {}
  }

  function hapticSelection() {
    try { if (tg && tg.HapticFeedback) tg.HapticFeedback.selectionChanged(); } catch (_) {}
  }
  function hapticImpact(style = 'light') {
    try { if (tg && tg.HapticFeedback) tg.HapticFeedback.impactOccurred(style); } catch (_) {}
  }

  const STORAGE_PREFIX = 'fnhub_v5_';
  function hasCloudStorage() {
    return Boolean(tg && tg.CloudStorage && typeof tg.CloudStorage.getItem === 'function');
  }
  function storageGet(key) {
    return new Promise((resolve) => {
      const fullKey = STORAGE_PREFIX + key;
      if (hasCloudStorage()) {
        try {
          tg.CloudStorage.getItem(fullKey, (err, val) => {
            if (!err && val) return resolve(val);
            resolve(localStorage.getItem(fullKey));
          });
          return;
        } catch (_) {}
      }
      resolve(localStorage.getItem(fullKey));
    });
  }
  function storageSet(key, value) {
    const fullKey = STORAGE_PREFIX + key;
    try { localStorage.setItem(fullKey, value); } catch (_) {}
    if (hasCloudStorage()) {
      try { tg.CloudStorage.setItem(fullKey, value, () => {}); } catch (_) {}
    }
  }
  async function saveChunkedArray(baseKey, arr) {
    const raw = JSON.stringify(arr);
    const CHUNK = 3500;
    const count = Math.max(1, Math.ceil(raw.length / CHUNK));
    storageSet(`${baseKey}_n`, String(count));
    for (let i = 0; i < count; i++) {
      storageSet(`${baseKey}_${i}`, raw.slice(i * CHUNK, (i + 1) * CHUNK));
    }
  }
  async function loadChunkedArray(baseKey) {
    const nStr = await storageGet(`${baseKey}_n`);
    const count = parseInt(nStr || '0', 10);
    if (!count || count < 1) return [];
    const parts = [];
    for (let i = 0; i < count; i++) {
      parts.push((await storageGet(`${baseKey}_${i}`)) || '');
    }
    try {
      const parsed = JSON.parse(parts.join(''));
      return Array.isArray(parsed) ? parsed : [];
    } catch (_) {
      return [];
    }
  }

  // -------------------------------------------------------------------------
  // Constants
  // -------------------------------------------------------------------------
  const VBUCK_ICON = 'https://fortnite-api.com/images/vbuck.png';

  const CORE_TABS = [
    { key: 'new_today', label: '🔥 Новинки', isNewTab: true },
    { key: 'bundles', label: '📦 Наборы' },
    { key: 'outfits', label: '👕 Скины' },
    { key: 'emotes', label: '💃 Эмоции' },
    { key: 'pickaxes', label: '⛏ Кирки' },
    { key: 'gliders', label: '🪂 Дельтапланы' },
  ];
  const EXTRA_TABS = [
    { key: 'kicks', label: '👟 Обувь' },
    { key: 'cars', label: '🚗 Транспорт' },
    { key: 'tracks', label: '🎵 Треки' },
  ];

  const CATEGORY_SECTIONS = [
    { key: 'bundles', label: '📦 Наборы', newLabel: '📦 НАБОРЫ (НОВИНКИ)' },
    { key: 'outfits', label: '👕 Скины', newLabel: '👕 СКИНЫ (НОВИНКИ)' },
    { key: 'emotes', label: '💃 Эмоции', newLabel: '💃 ЭМОЦИИ (НОВИНКИ)' },
    { key: 'pickaxes', label: '⛏ Кирки', newLabel: '⛏ КИРКИ (НОВИНКИ)' },
    { key: 'gliders', label: '🪂 Дельтапланы', newLabel: '🪂 ДЕЛЬТАПЛАНЫ (НОВИНКИ)' },
  ];

  const CODE_TO_LABEL = { o: 'Скин', e: 'Эмоция', p: 'Кирка', g: 'Дельтаплан' };

  const DEFAULT_SELLERS = [
    { id: 'turkey_official', name: 'Турция (оф. TRY)', url: '', p1000: 520, p2800: 1320, p5000: 2090, p13500: 5220, crew: 520, giftPer100: 42 },
    { id: 'tg_shop_bot', name: 'Telegram-бот (подарки)', url: 'https://t.me/', p1000: 650, p2800: 1650, p5000: 2650, p13500: 6400, crew: 690, giftPer100: 38 },
    { id: 'funpay_seller', name: 'FunPay продавец', url: 'https://funpay.com/', p1000: 620, p2800: 1590, p5000: 2550, p13500: 6150, crew: 650, giftPer100: 36 },
  ];

  // -------------------------------------------------------------------------
  // App State
  // -------------------------------------------------------------------------
  const state = {
    view: 'shop',
    morePane: 'upcoming',
    shopMode: 'ingame', // 'ingame' (1:1 like game!) | 'categories'
    data: null,
    shopById: new Map(),
    rates: { try_to_rub: 2.75, usd_to_rub: 96, usd_to_try: 35, source: 'default' },
    cosmeticsIndex: null,
    cosmeticsMeta: { bp_seasons: [] },
    cosmeticsMap: new Map(),
    upcomingData: null,
    archiveIndex: null,
    archiveDaysCache: new Map(),
    activeArchiveDate: null,
    statsLoadedOnce: false,
    // Shop UI
    activeTab: 'new_today',
    sortMode: 'rarity_price',
    searchQuery: '',
    onlyNew: false,
    showExtras: false, // Kicks / Cars / Tracks hidden by default!
    grid2x: false,
    openItem: null,
    // Locker UI
    lockerMode: 'owned',
    lockerQuery: '',
    lockerCat: 'all',
    lockerSource: 'all',
    lockerFiltered: [],
    lockerRenderedCount: 0,
    // Persisted
    cart: [],
    wishlist: {},
    lockerSet: new Set(),
    prefs: {
      balance: 0,
      discount: 0,
      useCrew: false,
      activeSellerId: 'turkey_official',
      customTryToRub: null,
      sellers: JSON.parse(JSON.stringify(DEFAULT_SELLERS)),
      statsApiKey: '',
      lastNick: '',
    },
  };

  // -------------------------------------------------------------------------
  // DOM Cache
  // -------------------------------------------------------------------------
  const $ = (id) => document.getElementById(id);
  const els = {
    shopDate: $('shop-date'),
    totalBadge: $('total-badge'),
    liveCountdown: $('live-countdown'),
    gridToggleBtn: $('grid-toggle-btn'),
    shopControls: $('shop-controls'),
    searchInput: $('search-input'),
    searchClear: $('search-clear'),
    onlyNewCheckbox: $('only-new-checkbox'),
    showExtrasCheckbox: $('show-extras-checkbox'),
    modeIngameBtn: $('mode-ingame-btn'),
    modeCatsBtn: $('mode-cats-btn'),
    sortPillsWrap: $('sort-pills-wrap'),
    sortRarityBtn: $('sort-rarity-btn'),
    sortPriceBtn: $('sort-price-btn'),
    tabsBar: $('tabs-bar'),
    tabsScroll: $('tabs-scroll'),
    wishlistShopBanner: $('wishlist-shop-banner'),
    loadingState: $('loading-state'),
    errorState: $('error-state'),
    errorMessage: $('error-message'),
    retryBtn: $('retry-btn'),
    emptyState: $('empty-state'),
    catalogRoot: $('catalog-root'),
    // Cart
    cartCountTitle: $('cart-count-title'),
    cartItemsList: $('cart-items-list'),
    calcBalance: $('calc-balance'),
    calcDiscount: $('calc-discount'),
    calcSeller: $('calc-seller'),
    calcCrew: $('calc-crew'),
    calcSummary: $('calc-summary'),
    cartShareBtn: $('cart-share-btn'),
    cartClearBtn: $('cart-clear-btn'),
    // Locker
    lockerStats: $('locker-stats'),
    lockerBreakdown: $('locker-breakdown'),
    bpSeasonSelect: $('bp-season-select'),
    bpSeasonAddBtn: $('bp-season-add-btn'),
    lockerTabOwned: $('locker-tab-owned'),
    lockerTabBrowse: $('locker-tab-browse'),
    lockerSearch: $('locker-search'),
    lockerCatFilter: $('locker-cat-filter'),
    lockerSourceFilter: $('locker-source-filter'),
    lockerLoading: $('locker-loading'),
    lockerGrid: $('locker-grid'),
    lockerSentinel: $('locker-sentinel'),
    lockerExportBtn: $('locker-export-btn'),
    // Wishlist
    wishTodayHits: $('wish-today-hits'),
    wishCountTitle: $('wish-count-title'),
    wishList: $('wish-list'),
    wishShareBtn: $('wish-share-btn'),
    wishExportSniperBtn: $('wish-export-sniper-btn'),
    wishAddFromBaseBtn: $('wish-add-from-base-btn'),
    // More
    upcomingMeta: $('upcoming-meta'),
    upcomingGrid: $('upcoming-grid'),
    archiveDays: $('archive-days'),
    archiveContent: $('archive-content'),
    statsNick: $('stats-nick'),
    statsKey: $('stats-key'),
    statsFetchBtn: $('stats-fetch-btn'),
    statsResult: $('stats-result'),
    fxMeta: $('fx-meta'),
    fxTryRub: $('fx-try-rub'),
    fxResetBtn: $('fx-reset-btn'),
    sellersList: $('sellers-list'),
    sellerAddBtn: $('seller-add-btn'),
    backupExportBtn: $('backup-export-btn'),
    backupImportInput: $('backup-import-input'),
    // Toast & Modal
    toast: $('toast'),
    modal: $('item-modal'),
    modalBackdrop: $('modal-backdrop'),
    modalClose: $('modal-close'),
    modalArtWrap: $('modal-art-wrap'),
    modalImg: $('modal-img'),
    modalBadge: $('modal-badge'),
    modalVideoBtn: $('modal-video-btn'),
    modalVideoBox: $('modal-video-box'),
    modalRarityPill: $('modal-rarity-pill'),
    modalCategoryPill: $('modal-category-pill'),
    modalOutPill: $('modal-out-pill'),
    modalTitle: $('modal-title'),
    modalTitleEn: $('modal-title-en'),
    modalSet: $('modal-set'),
    modalCartBtn: $('modal-cart-btn'),
    modalWishBtn: $('modal-wish-btn'),
    modalLockerBtn: $('modal-locker-btn'),
    modalPrice: $('modal-price'),
    modalRegularPrice: $('modal-regular-price'),
    modalFiatEst: $('modal-fiat-est'),
    modalOwnedNote: $('modal-owned-note'),
    modalDescRu: $('modal-desc-ru'),
    modalDescEn: $('modal-desc-en'),
    modalFirstRelease: $('modal-first-release'),
    modalDaysAbsent: $('modal-days-absent'),
    modalDaysRow: $('modal-days-row'),
    modalAppearances: $('modal-appearances'),
    modalInsideSection: $('modal-inside-section'),
    modalInsideList: $('modal-inside-list'),
  };

  // -------------------------------------------------------------------------
  // Live Shop Countdown Timer (to 00:00 UTC / 03:00 MSK)
  // -------------------------------------------------------------------------
  function updateLiveCountdown() {
    const now = new Date();
    const nextReset = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1, 0, 0, 0));
    const diffSec = Math.max(0, Math.floor((nextReset.getTime() - now.getTime()) / 1000));
    const h = String(Math.floor(diffSec / 3600)).padStart(2, '0');
    const m = String(Math.floor((diffSec % 3600) / 60)).padStart(2, '0');
    const s = String(diffSec % 60).padStart(2, '0');
    els.liveCountdown.textContent = `⏱ ${h}:${m}:${s}`;
  }
  updateLiveCountdown();
  setInterval(updateLiveCountdown, 1000);

  // -------------------------------------------------------------------------
  // Utilities
  // -------------------------------------------------------------------------
  function fmtNum(num) {
    return String(Math.round(num || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  }

  function formatDateRu(isoDate) {
    if (!isoDate) return '—';
    const parts = isoDate.slice(0, 10).split('-');
    return parts.length === 3 ? `${parts[2]}.${parts[1]}.${parts[0]}` : isoDate;
  }

  function pluralDays(n) {
    const abs = Math.abs(n);
    const m100 = abs % 100;
    const m10 = abs % 10;
    if (m100 >= 11 && m100 <= 14) return `${n} дн.`;
    if (m10 === 1) return `${n} день`;
    if (m10 >= 2 && m10 <= 4) return `${n} дня`;
    return `${n} дн.`;
  }

  function formatIndexPrice(price, flag) {
    if (flag === 'bp') return 'БП';
    if (flag === 'crew') return 'Отряд';
    if (flag === 'pack') return 'Пак';
    if (flag === 'excl') return 'Экскл.';
    if (!price || price <= 0) return '—';
    return flag === 1 ? `${fmtNum(price)} V` : `~${fmtNum(price)} V`;
  }

  let toastTimer = null;
  function showToast(msg) {
    els.toast.textContent = msg;
    els.toast.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => els.toast.classList.add('hidden'), 2200);
  }

  function downloadJson(filename, obj) {
    const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function getActiveSeller() {
    const list = state.prefs.sellers && state.prefs.sellers.length ? state.prefs.sellers : DEFAULT_SELLERS;
    return list.find((s) => s.id === state.prefs.activeSellerId) || list[0];
  }

  function getTryToRub() {
    return state.prefs.customTryToRub > 0 ? state.prefs.customTryToRub : (state.rates.try_to_rub || 2.75);
  }

  function isItemOwned(item) {
    if (item.cosmetic_ids && item.cosmetic_ids.length > 0) {
      return item.cosmetic_ids.every((cid) => state.lockerSet.has(cid));
    }
    return Boolean(item.cosmetic_id && state.lockerSet.has(item.cosmetic_id));
  }

  function countOwnedInside(item) {
    const ids = item.cosmetic_ids || [];
    let c = 0;
    for (const id of ids) if (state.lockerSet.has(id)) c++;
    return c;
  }

  function getWishKey(item) {
    return item.cosmetic_id || item.id;
  }

  function isItemWished(item) {
    if (state.wishlist[item.id] || (item.cosmetic_id && state.wishlist[item.cosmetic_id])) return true;
    if (item.cosmetic_ids) {
      for (const cid of item.cosmetic_ids) if (state.wishlist[cid]) return true;
    }
    return false;
  }

  // -------------------------------------------------------------------------
  // Exact Minimum-Cost V-Bucks Pack Optimizer (Dynamic Programming)
  // -------------------------------------------------------------------------
  function optimizeVBucksPacks(deficit, seller, allowCrew) {
    if (deficit <= 0) return { totalRub: 0, totalV: 0, leftover: 0, counts: {}, usedCrew: false };
    const packs = [
      { v: 1000, cost: Number(seller.p1000) || 520, label: '1 000 V' },
      { v: 2800, cost: Number(seller.p2800) || 1320, label: '2 800 V' },
      { v: 5000, cost: Number(seller.p5000) || 2090, label: '5 000 V' },
      { v: 13500, cost: Number(seller.p13500) || 5220, label: '13 500 V' },
    ];
    const step = 100;
    const needUnits = Math.ceil(deficit / step);
    const maxPackUnits = 135;

    function solveStandard(targetUnits) {
      if (targetUnits <= 0) return { cost: 0, units: 0, counts: {} };
      const dp = new Float64Array(targetUnits + maxPackUnits + 1);
      dp.fill(Infinity);
      const prevPack = new Int8Array(dp.length);
      prevPack.fill(-1);
      dp[0] = 0;

      for (let u = 0; u < targetUnits; u++) {
        if (dp[u] === Infinity) continue;
        for (let i = 0; i < packs.length; i++) {
          const nu = u + Math.round(packs[i].v / step);
          if (nu < dp.length) {
            const nc = dp[u] + packs[i].cost;
            if (nc < dp[nu]) {
              dp[nu] = nc;
              prevPack[nu] = i;
            }
          }
        }
      }
      let bestU = targetUnits;
      let bestCost = Infinity;
      for (let u = targetUnits; u < dp.length; u++) {
        if (dp[u] < bestCost) {
          bestCost = dp[u];
          bestU = u;
        }
      }
      const counts = {};
      let cur = bestU;
      while (cur > 0 && prevPack[cur] !== -1) {
        const pk = packs[prevPack[cur]];
        counts[pk.label] = (counts[pk.label] || 0) + 1;
        cur -= Math.round(pk.v / step);
      }
      return { cost: bestCost, units: bestU, counts };
    }

    let best = solveStandard(needUnits);
    let usedCrew = false;
    if (allowCrew && Number(seller.crew) > 0) {
      const remUnits = Math.max(0, needUnits - 10);
      const withCrew = solveStandard(remUnits);
      const totalWithCrew = withCrew.cost + Number(seller.crew);
      if (totalWithCrew < best.cost) {
        best = { cost: totalWithCrew, units: withCrew.units + 10, counts: { 'Отряд Fortnite (1 000 V)': 1, ...withCrew.counts } };
        usedCrew = true;
      }
    }
    const totalV = best.units * step;
    return { totalRub: Math.round(best.cost), totalV, leftover: Math.max(0, totalV - deficit), counts: best.counts, usedCrew };
  }

  // -------------------------------------------------------------------------
  // Persistence
  // -------------------------------------------------------------------------
  async function loadUserState() {
    try {
      const [cartRaw, wishRaw, prefsRaw, lockerArr] = await Promise.all([
        storageGet('cart'),
        storageGet('wishlist'),
        storageGet('prefs'),
        loadChunkedArray('locker'),
      ]);
      if (cartRaw) {
        const p = JSON.parse(cartRaw);
        if (Array.isArray(p)) state.cart = p;
      }
      if (wishRaw) {
        const p = JSON.parse(wishRaw);
        if (p && typeof p === 'object') state.wishlist = p;
      }
      if (prefsRaw) {
        const p = JSON.parse(prefsRaw);
        if (p && typeof p === 'object') {
          state.prefs = { ...state.prefs, ...p };
          if (!Array.isArray(state.prefs.sellers) || !state.prefs.sellers.length) {
            state.prefs.sellers = JSON.parse(JSON.stringify(DEFAULT_SELLERS));
          }
        }
      }
      state.lockerSet = new Set(lockerArr);
    } catch (_) {}

    els.calcBalance.value = String(state.prefs.balance || 0);
    els.calcDiscount.value = String(state.prefs.discount || 0);
    els.calcCrew.checked = Boolean(state.prefs.useCrew);
    els.statsKey.value = state.prefs.statsApiKey || '';
    els.statsNick.value = state.prefs.lastNick || '';
    updateNavBadges();
  }

  function persistCart() { storageSet('cart', JSON.stringify(state.cart)); updateNavBadges(); }
  function persistWishlist() { storageSet('wishlist', JSON.stringify(state.wishlist)); updateNavBadges(); }
  function persistLocker() { saveChunkedArray('locker', Array.from(state.lockerSet)); updateNavBadges(); }
  function persistPrefs() { storageSet('prefs', JSON.stringify(state.prefs)); }

  function updateNavBadges() {
    const counts = { cart: state.cart.length, locker: state.lockerSet.size, wishlist: Object.keys(state.wishlist).length };
    document.querySelectorAll('[data-badge]').forEach((el) => {
      const c = counts[el.dataset.badge] || 0;
      el.textContent = String(c);
      el.classList.toggle('hidden', c <= 0);
    });
  }

  // -------------------------------------------------------------------------
  // Navigation
  // -------------------------------------------------------------------------
  function switchView(viewName) {
    state.view = viewName;
    hapticSelection();

    document.querySelectorAll('.app-view').forEach((sec) => {
      sec.classList.toggle('hidden', sec.id !== `view-${viewName}`);
    });
    document.querySelectorAll('[data-view]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.view === viewName);
    });

    els.shopControls.classList.toggle('hidden', viewName !== 'shop');
    els.gridToggleBtn.classList.toggle('hidden', viewName !== 'shop');

    if (viewName === 'cart') {
      ensureRatesLoaded().then(renderCartView);
    } else if (viewName === 'locker') {
      Promise.all([ensureRatesLoaded(), ensureCosmeticsIndexLoaded()]).then(renderLockerView);
    } else if (viewName === 'wishlist') {
      renderWishlistView();
    } else if (viewName === 'more') {
      switchMorePane(state.morePane);
    }
  }

  function switchMorePane(pane) {
    state.morePane = pane;
    document.querySelectorAll('[data-more]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.more === pane);
    });
    document.querySelectorAll('.more-pane').forEach((p) => {
      p.classList.toggle('hidden', p.id !== `more-${pane}`);
    });
    if (pane === 'upcoming') loadUpcomingData();
    else if (pane === 'archive') loadArchiveIndex();
    else if (pane === 'stats') {
      if (!state.statsLoadedOnce && state.prefs.lastNick && state.prefs.statsApiKey) {
        fetchPublicStats();
      }
    } else if (pane === 'settings') {
      ensureRatesLoaded().then(renderSettingsView);
    }
  }

  // -------------------------------------------------------------------------
  // Lazy Data Loaders
  // -------------------------------------------------------------------------
  let ratesPromise = null;
  function ensureRatesLoaded() {
    if (ratesPromise) return ratesPromise;
    ratesPromise = fetch(`./rates.json?v=${Date.now()}`, { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (d && d.try_to_rub) state.rates = d; return state.rates; })
      .catch(() => state.rates);
    return ratesPromise;
  }

  let cosmeticsPromise = null;
  function ensureCosmeticsIndexLoaded() {
    if (state.cosmeticsIndex) return Promise.resolve(state.cosmeticsIndex);
    if (cosmeticsPromise) return cosmeticsPromise;
    els.lockerLoading.classList.remove('hidden');
    cosmeticsPromise = fetch(`./cosmetics_index.json?v=${Date.now()}`)
      .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then((data) => {
        state.cosmeticsIndex = data.rows || [];
        state.cosmeticsMeta = { bp_seasons: data.bp_seasons || [] };
        state.cosmeticsMap.clear();
        for (const row of state.cosmeticsIndex) state.cosmeticsMap.set(row[0], row);
        populateBpSeasonsSelect();
        els.lockerLoading.classList.add('hidden');
        return state.cosmeticsIndex;
      })
      .catch(() => {
        els.lockerLoading.classList.add('hidden');
        state.cosmeticsIndex = [];
        return [];
      });
    return cosmeticsPromise;
  }

  // -------------------------------------------------------------------------
  // VIEW 1: SHOP (In-Game Sections + Category Mode)
  // -------------------------------------------------------------------------
  function matchesSearch(item, q) {
    if (!q) return true;
    const hay = [
      item.name, item.name_en, item.series_name, item.rarity_name,
      item.set_name, item.set_name_en, item.description,
      ...(item.items_inside || []).map((s) => `${s.name} ${s.name_en || ''}`),
    ].filter(Boolean).join(' ').toLowerCase();
    return hay.includes(q);
  }

  function filterAndOrder(items, requireNew = false) {
    const q = state.searchQuery.trim().toLowerCase();
    const filtered = items.filter((item) => {
      if (!state.showExtras && item.is_extra) return false;
      if ((requireNew || state.onlyNew) && !item.is_new) return false;
      if (q && !matchesSearch(item, q)) return false;
      return true;
    });
    if (state.sortMode === 'price_only') {
      return filtered.slice().sort((a, b) => {
        const diff = (b.price || 0) - (a.price || 0);
        return diff !== 0 ? diff : (a.sort_index ?? 0) - (b.sort_index ?? 0);
      });
    }
    return filtered.slice().sort((a, b) => (a.sort_index ?? 0) - (b.sort_index ?? 0));
  }

  function resolveTileSrc(item) {
    if (item.tile_url) {
      const v = state.data && state.data.date ? `?v=${encodeURIComponent(state.data.date)}` : '';
      return `./${item.tile_url}${v}`;
    }
    return item.fallback_img || VBUCK_ICON;
  }

  function createTileElement(item, allowWide = true) {
    const card = document.createElement('div');
    card.role = 'button';
    card.tabIndex = 0;
    const isWide = allowWide && Boolean(item.wide);
    card.className = 'item-card' + (isWide ? ' is-wide' : '') + (item.is_new ? ' is-new' : '');

    const colors = item.colors || {};
    card.style.setProperty('--c1', colors.color1 || '#1B6AC9');
    card.style.setProperty('--c2', colors.color2 || '#12468A');
    card.style.setProperty('--c3', colors.color3 || '#0A234A');
    if (!item.tile_url) card.classList.add('is-fallback');

    const visual = document.createElement('div');
    visual.className = 'tile-visual';

    const img = document.createElement('img');
    img.className = 'tile-img';
    img.alt = item.name;
    img.loading = 'lazy';
    img.decoding = 'async';
    img.referrerPolicy = 'no-referrer';
    img.src = resolveTileSrc(item);
    img.addEventListener('error', () => {
      if (img.dataset.fb === 'done') return;
      if (img.dataset.fb !== 'api' && item.fallback_img && img.src !== item.fallback_img) {
        img.dataset.fb = 'api';
        card.classList.add('is-fallback');
        img.src = item.fallback_img;
      } else {
        img.dataset.fb = 'done';
        card.classList.add('is-fallback');
        img.src = VBUCK_ICON;
      }
    });
    visual.appendChild(img);

    // Top-right yellow NEW! ribbon
    if (item.is_new) {
      const rib = document.createElement('span');
      rib.className = 'tile-new-ribbon';
      rib.textContent = item.badge_type === 'debut' ? '★ NEW!' : 'NEW!';
      visual.appendChild(rib);
    }

    // Top-left 1-click Quick Cart + Owned/Wish flags
    const flags = document.createElement('div');
    flags.className = 'tile-flags';

    const inCart = state.cart.includes(item.id);
    const qCart = document.createElement('button');
    qCart.type = 'button';
    qCart.className = 'tile-quick-cart' + (inCart ? ' in-cart' : '');
    qCart.textContent = inCart ? '✓ 🛍' : '+🛍';
    qCart.title = inCart ? 'Убрать из корзины' : 'Добавить в корзину';
    qCart.addEventListener('click', (e) => {
      e.stopPropagation();
      const idx = state.cart.indexOf(item.id);
      if (idx >= 0) {
        state.cart.splice(idx, 1);
        qCart.classList.remove('in-cart');
        qCart.textContent = '+🛍';
        showToast('Убрано из корзины');
      } else {
        state.cart.push(item.id);
        qCart.classList.add('in-cart');
        qCart.textContent = '✓ 🛍';
        showToast('Добавлено в корзину');
      }
      hapticImpact('light');
      persistCart();
    });
    flags.appendChild(qCart);

    if (isItemOwned(item)) {
      const f = document.createElement('span');
      f.className = 'tile-flag flag-owned';
      f.textContent = '✓';
      flags.appendChild(f);
    }
    if (isItemWished(item)) {
      const f = document.createElement('span');
      f.className = 'tile-flag flag-wish';
      f.textContent = '★';
      flags.appendChild(f);
    }
    visual.appendChild(flags);

    // Soft In-Game Bottom Overlay (Discount pill / Status / Name / Price + Out Date)
    const overlay = document.createElement('div');
    overlay.className = 'tile-overlay';

    if (item.discount_v > 0) {
      const dp = document.createElement('span');
      dp.className = 'tile-discount-pill';
      dp.textContent = `СКИДКА: ${fmtNum(item.discount_v)} В-БАКСОВ`;
      overlay.appendChild(dp);
    } else if (item.badge_type === 'debut' || item.badge_type === 'vaulted') {
      const sp = document.createElement('span');
      sp.className = `tile-status-pill badge-${item.badge_type}`;
      sp.textContent = item.badge_text;
      overlay.appendChild(sp);
    }

    const nm = document.createElement('div');
    nm.className = 'tile-name';
    nm.textContent = item.name;
    overlay.appendChild(nm);

    const brow = document.createElement('div');
    brow.className = 'tile-bottom-row';

    const pg = document.createElement('span');
    pg.className = 'tile-price-group';
    const vb = document.createElement('img');
    vb.className = 'vbuck-icon';
    vb.src = VBUCK_ICON;
    vb.alt = 'V';
    vb.loading = 'lazy';
    vb.referrerPolicy = 'no-referrer';
    const pv = document.createElement('span');
    pv.className = 'tile-price-val';
    pv.textContent = fmtNum(item.price);
    pg.appendChild(vb);
    pg.appendChild(pv);
    if (item.regular_price > item.price) {
      const op = document.createElement('span');
      op.className = 'tile-old-price';
      op.textContent = fmtNum(item.regular_price);
      pg.appendChild(op);
    }
    brow.appendChild(pg);

    if (item.out_date) {
      const od = document.createElement('span');
      od.className = 'tile-out-date' + (item.leaving_soon ? ' leaving-soon' : '');
      od.textContent = item.out_date;
      od.title = item.leaving_soon ? 'Уходит из магазина уже скоро!' : `В магазине до ${item.out_date}`;
      brow.appendChild(od);
    }
    overlay.appendChild(brow);
    visual.appendChild(overlay);
    card.appendChild(visual);

    card.addEventListener('click', () => openModal(item));
    card.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openModal(item); } });
    return card;
  }

  function renderGrid(items, allowWide = true) {
    const grid = document.createElement('div');
    grid.className = 'shop-grid';
    const frag = document.createDocumentFragment();
    for (const item of items) frag.appendChild(createTileElement(item, allowWide));
    grid.appendChild(frag);
    return grid;
  }

  function renderTabs() {
    els.tabsScroll.innerHTML = '';
    const tabs = [...CORE_TABS, ...(state.showExtras ? EXTRA_TABS : []), { key: 'all', label: '🌐 Все' }];
    const cats = (state.data && state.data.categories) || {};
    const frag = document.createDocumentFragment();

    for (const tab of tabs) {
      let count = 0;
      if (tab.key === 'new_today') count = (state.data?.new_today || []).length;
      else if (tab.key === 'all') count = (state.data?.counts?.total || 0) + (state.showExtras ? (state.data?.counts?.extra_total || 0) : 0);
      else count = (cats[tab.key] || []).length;

      const btn = document.createElement('button');
      btn.type = 'button';
      btn.role = 'tab';
      btn.className = 'tab-btn' + (tab.isNewTab ? ' tab-new' : '') + (state.activeTab === tab.key ? ' active' : '');
      btn.innerHTML = `<span>${tab.label}</span><span class="tab-count">${count}</span>`;
      btn.addEventListener('click', () => {
        if (state.activeTab === tab.key) return;
        state.activeTab = tab.key;
        hapticSelection();
        renderTabs();
        renderCatalog();
        btn.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' });
      });
      frag.appendChild(btn);
    }
    els.tabsScroll.appendChild(frag);
  }

  function renderInGameSections() {
    const sections = state.data.sections || [];
    const q = state.searchQuery.trim().toLowerCase();
    const frag = document.createDocumentFragment();
    let totalRendered = 0;

    for (const sec of sections) {
      if (!state.showExtras && sec.is_extra) continue;
      const items = [];
      for (const id of sec.item_ids || []) {
        const it = state.shopById.get(id);
        if (!it) continue;
        if (!state.showExtras && it.is_extra) continue;
        if (state.onlyNew && !it.is_new) continue;
        if (q && !matchesSearch(it, q) && !sec.name.toLowerCase().includes(q)) continue;
        items.push(it);
      }
      if (!items.length) continue;
      totalRendered += items.length;

      const box = document.createElement('section');
      box.className = 'ingame-section';
      box.style.setProperty('--sec-c1', sec.c1 || '#1B6AC9');
      box.style.setProperty('--sec-c2', sec.c2 || '#0A234A');

      const head = document.createElement('div');
      head.className = 'ingame-section-head';
      const tw = document.createElement('div');
      tw.className = 'ingame-section-title-wrap';
      const h2 = document.createElement('h2');
      h2.className = 'ingame-section-title';
      h2.textContent = sec.name;
      tw.appendChild(h2);
      if (items.some((i) => i.is_new)) {
        const nr = document.createElement('span');
        nr.className = 'new-ribbon';
        nr.textContent = 'NEW!';
        tw.appendChild(nr);
      }
      const cnt = document.createElement('span');
      cnt.className = 'section-count';
      cnt.textContent = `${items.length} шт.`;
      head.appendChild(tw);
      head.appendChild(cnt);

      box.appendChild(head);
      box.appendChild(renderGrid(items, true));
      frag.appendChild(box);
    }
    return { frag, totalRendered };
  }

  function renderWishlistShopBanner() {
    if (!state.data) return;
    const hits = getWishlistShopMatches();
    if (!hits.length) {
      els.wishlistShopBanner.classList.add('hidden');
      return;
    }
    els.wishlistShopBanner.innerHTML = '';
    const txt = document.createElement('span');
    txt.textContent = `🎯 Из твоего вишлиста сегодня в магазине: ${hits.length} шт. (${hits.slice(0, 2).map((h) => h.name).join(', ')})`;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'secondary-btn';
    btn.textContent = 'Открыть';
    btn.addEventListener('click', () => switchView('wishlist'));
    els.wishlistShopBanner.appendChild(txt);
    els.wishlistShopBanner.appendChild(btn);
    els.wishlistShopBanner.classList.remove('hidden');
  }

  function renderCatalog() {
    if (!state.data) return;
    renderWishlistShopBanner();
    els.catalogRoot.innerHTML = '';
    let totalRendered = 0;

    const totalVisible = (state.data.counts?.total || 0) + (state.showExtras ? (state.data.counts?.extra_total || 0) : 0);
    els.totalBadge.textContent = String(totalVisible);

    if (state.shopMode === 'ingame') {
      const res = renderInGameSections();
      totalRendered = res.totalRendered;
      els.catalogRoot.appendChild(res.frag);
    } else {
      const cats = state.data.categories || {};
      if (state.activeTab === 'new_today' || state.activeTab === 'all') {
        const onlyNewFlag = state.activeTab === 'new_today';
        const secList = [...CATEGORY_SECTIONS, ...(state.showExtras && !onlyNewFlag ? [
          { key: 'kicks', label: '👟 Обувь', newLabel: '👟 ОБУВЬ' },
          { key: 'cars', label: '🚗 Транспорт', newLabel: '🚗 ТРАНСПОРТ' },
          { key: 'tracks', label: '🎵 Треки', newLabel: '🎵 ТРЕКИ' },
        ] : [])];
        const frag = document.createDocumentFragment();
        for (const sec of secList) {
          const ordered = filterAndOrder(cats[sec.key] || [], onlyNewFlag);
          if (!ordered.length) continue;
          totalRendered += ordered.length;
          const block = document.createElement('section');
          block.className = 'section-block';
          block.innerHTML = `<div class="section-header"><h2 class="section-title">${onlyNewFlag ? sec.newLabel : sec.label}</h2><span class="section-count">${ordered.length} шт.</span></div>`;
          block.appendChild(renderGrid(ordered, sec.key === 'bundles' || sec.key === 'cars'));
          frag.appendChild(block);
        }
        els.catalogRoot.appendChild(frag);
      } else {
        const ordered = filterAndOrder(cats[state.activeTab] || [], false);
        totalRendered = ordered.length;
        if (ordered.length) els.catalogRoot.appendChild(renderGrid(ordered, state.activeTab === 'bundles' || state.activeTab === 'cars'));
      }
    }
    els.emptyState.classList.toggle('hidden', totalRendered > 0);
  }

  function setShopMode(mode) {
    state.shopMode = mode;
    els.modeIngameBtn.classList.toggle('active', mode === 'ingame');
    els.modeCatsBtn.classList.toggle('active', mode === 'categories');
    els.tabsBar.classList.toggle('hidden', mode === 'ingame');
    els.sortPillsWrap.classList.toggle('hidden', mode === 'ingame');
    hapticSelection();
    if (mode === 'categories') renderTabs();
    renderCatalog();
  }

  els.modeIngameBtn.addEventListener('click', () => setShopMode('ingame'));
  els.modeCatsBtn.addEventListener('click', () => setShopMode('categories'));

  // -------------------------------------------------------------------------
  // MODAL (with Lazy YouTube Showcase Video!)
  // -------------------------------------------------------------------------
  function syncModalActionButtons(item) {
    const inCart = state.cart.includes(item.id);
    const wished = isItemWished(item);
    const owned = isItemOwned(item);

    els.modalCartBtn.textContent = inCart ? '✓ В корзине' : '🛍 В корзину';
    els.modalCartBtn.className = 'action-btn' + (inCart ? ' active-cart' : '');
    els.modalWishBtn.textContent = wished ? '★ В вишлисте' : '⭐ В вишлист';
    els.modalWishBtn.className = 'action-btn' + (wished ? ' active-wish' : '');
    els.modalLockerBtn.textContent = owned ? '✓ В шкафчике' : '🎒 В шкафчик';
    els.modalLockerBtn.className = 'action-btn' + (owned ? ' active-locker' : '');

    const ownedCount = countOwnedInside(item);
    const totalCount = (item.cosmetic_ids || []).length;
    if (ownedCount > 0) {
      els.modalOwnedNote.textContent = item.is_bundle
        ? `✓ У тебя уже есть ${ownedCount} из ${totalCount} предм. этого набора в шкафчике (в игре будет скидка!).`
        : '✓ Этот предмет уже отмечен в твоём шкафчике.';
      els.modalOwnedNote.classList.remove('hidden');
    } else {
      els.modalOwnedNote.classList.add('hidden');
    }
  }

  function openModal(item) {
    state.openItem = item;
    hapticImpact('light');

    // Reset lazy video player
    els.modalVideoBox.innerHTML = '';
    els.modalVideoBox.classList.add('hidden');
    if (item.showcase_video) {
      els.modalVideoBtn.classList.remove('hidden');
      els.modalVideoBtn.textContent = '▶ Видео-обзор';
    } else {
      els.modalVideoBtn.classList.add('hidden');
    }

    const colors = item.colors || {};
    els.modalArtWrap.style.setProperty('--c1', colors.color1 || '#1B6AC9');
    els.modalArtWrap.style.setProperty('--c2', colors.color2 || '#12468A');
    els.modalArtWrap.style.setProperty('--c3', colors.color3 || '#0A234A');

    els.modalImg.dataset.fb = '';
    els.modalImg.alt = item.name;
    els.modalImg.src = resolveTileSrc(item);
    els.modalImg.onerror = () => {
      if (els.modalImg.dataset.fb === 'done') return;
      if (els.modalImg.dataset.fb !== 'api' && item.fallback_img && els.modalImg.src !== item.fallback_img) {
        els.modalImg.dataset.fb = 'api';
        els.modalImg.src = item.fallback_img;
      } else {
        els.modalImg.dataset.fb = 'done';
        els.modalImg.src = VBUCK_ICON;
      }
    };

    els.modalBadge.className = `modal-badge badge-${item.badge_type || 'staying'}`;
    els.modalBadge.textContent = item.badge_full || item.badge_text || '';
    els.modalRarityPill.textContent = item.series_name || item.rarity_name || 'Стандартная';
    els.modalRarityPill.style.borderColor = colors.color1 || '';
    els.modalCategoryPill.textContent = item.category_label || '';

    if (item.out_date) {
      els.modalOutPill.textContent = `До ${item.out_date}`;
      els.modalOutPill.classList.remove('hidden');
    } else {
      els.modalOutPill.classList.add('hidden');
    }

    els.modalTitle.textContent = item.name;
    if (item.name_en && item.name_en.toLowerCase() !== item.name.toLowerCase()) {
      els.modalTitleEn.textContent = item.name_en;
      els.modalTitleEn.classList.remove('hidden');
    } else {
      els.modalTitleEn.classList.add('hidden');
    }

    if (item.set_name) {
      els.modalSet.textContent = `Комплект: ${item.set_name}`;
      els.modalSet.classList.remove('hidden');
    } else {
      els.modalSet.classList.add('hidden');
    }

    els.modalPrice.textContent = fmtNum(item.price);
    if (item.regular_price && item.regular_price > item.price) {
      els.modalRegularPrice.textContent = fmtNum(item.regular_price);
      els.modalRegularPrice.classList.remove('hidden');
    } else {
      els.modalRegularPrice.classList.add('hidden');
    }

    const seller = getActiveSeller();
    const estRub = Math.round(((item.price || 0) / 100) * (seller.giftPer100 || 40));
    els.modalFiatEst.textContent = item.price ? `≈ ${fmtNum(estRub)} ₽ (подарок)` : '';

    syncModalActionButtons(item);

    els.modalDescRu.textContent = item.description || 'Описание отсутствует.';
    if (item.description_en && item.description_en.toLowerCase() !== (item.description || '').toLowerCase()) {
      els.modalDescEn.textContent = item.description_en;
      els.modalDescEn.classList.remove('hidden');
    } else {
      els.modalDescEn.classList.add('hidden');
    }

    els.modalFirstRelease.textContent = formatDateRu(item.first_release);
    els.modalDaysAbsent.textContent =
      item.badge_type === 'debut' ? 'Дебют в игре!' : (item.days_absent > 0 ? `${pluralDays(item.days_absent)} назад` : 'Недавно');
    els.modalDaysRow.textContent = pluralDays(item.days_in_row || 1);
    els.modalAppearances.textContent = `${item.appearances || 1} раз`;

    const inside = item.items_inside || [];
    if (inside.length > 0) {
      els.modalInsideList.innerHTML = '';
      const frag = document.createDocumentFragment();
      for (const sub of inside) {
        const li = document.createElement('li');
        li.className = 'inside-row';
        const icon = document.createElement('img');
        icon.className = 'inside-icon';
        icon.src = sub.icon || VBUCK_ICON;
        icon.alt = sub.name || '';
        icon.loading = 'lazy';
        icon.referrerPolicy = 'no-referrer';
        icon.onerror = () => { icon.src = VBUCK_ICON; };
        const info = document.createElement('div');
        info.className = 'inside-info';
        const sName = document.createElement('div');
        sName.className = 'inside-name';
        sName.textContent = (sub.id && state.lockerSet.has(sub.id) ? '✓ ' : '') + (sub.name || 'Предмет');
        const sType = document.createElement('div');
        sType.className = 'inside-type';
        sType.textContent = sub.type_label || sub.type || '';
        info.appendChild(sName);
        info.appendChild(sType);
        li.appendChild(icon);
        li.appendChild(info);
        frag.appendChild(li);
      }
      els.modalInsideList.appendChild(frag);
      els.modalInsideSection.classList.remove('hidden');
    } else {
      els.modalInsideSection.classList.add('hidden');
    }

    els.modal.classList.remove('hidden');
    document.body.style.overflow = 'hidden';
    if (tg && tg.BackButton) try { tg.BackButton.show(); } catch (_) {}
  }

  function closeModal() {
    if (!state.openItem) return;
    state.openItem = null;
    els.modalVideoBox.innerHTML = '';
    els.modalVideoBox.classList.add('hidden');
    els.modal.classList.add('hidden');
    document.body.style.overflow = '';
    if (tg && tg.BackButton) try { tg.BackButton.hide(); } catch (_) {}
  }

  if (tg && tg.BackButton) try { tg.BackButton.onClick(closeModal); } catch (_) {}

  els.modalVideoBtn.addEventListener('click', () => {
    if (!state.openItem || !state.openItem.showcase_video) return;
    if (!els.modalVideoBox.classList.contains('hidden')) {
      els.modalVideoBox.innerHTML = '';
      els.modalVideoBox.classList.add('hidden');
      els.modalVideoBtn.textContent = '▶ Видео-обзор';
      return;
    }
    const vid = encodeURIComponent(state.openItem.showcase_video);
    els.modalVideoBox.innerHTML = `<iframe src="https://www.youtube-nocookie.com/embed/${vid}?autoplay=1&rel=0" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe>`;
    els.modalVideoBox.classList.remove('hidden');
    els.modalVideoBtn.textContent = '✕ Скрыть видео';
  });

  els.modalCartBtn.addEventListener('click', () => {
    if (!state.openItem) return;
    const id = state.openItem.id;
    const idx = state.cart.indexOf(id);
    if (idx >= 0) { state.cart.splice(idx, 1); showToast('Убрано из корзины'); }
    else { state.cart.push(id); showToast('Добавлено в корзину'); }
    hapticImpact('light');
    persistCart();
    syncModalActionButtons(state.openItem);
    renderCatalog();
  });

  els.modalWishBtn.addEventListener('click', () => {
    if (!state.openItem) return;
    const item = state.openItem;
    const key = getWishKey(item);
    if (state.wishlist[key] || state.wishlist[item.id]) {
      delete state.wishlist[key];
      delete state.wishlist[item.id];
      showToast('Убрано из вишлиста');
    } else {
      state.wishlist[key] = { id: item.id, cosmetic_id: item.cosmetic_id || '', name: item.name, icon: item.fallback_img || '', price: item.price || 0, cat: item.category_label || '' };
      showToast('Добавлено в вишлист');
    }
    hapticImpact('light');
    persistWishlist();
    syncModalActionButtons(item);
    renderCatalog();
  });

  els.modalLockerBtn.addEventListener('click', () => {
    if (!state.openItem) return;
    const item = state.openItem;
    const ids = item.cosmetic_ids && item.cosmetic_ids.length ? item.cosmetic_ids : (item.cosmetic_id ? [item.cosmetic_id] : []);
    if (!ids.length) return;
    const allOwned = ids.every((c) => state.lockerSet.has(c));
    if (allOwned) { for (const c of ids) state.lockerSet.delete(c); showToast('Убрано из шкафчика'); }
    else { for (const c of ids) state.lockerSet.add(c); showToast('Отмечено в шкафчике'); }
    hapticImpact('light');
    persistLocker();
    syncModalActionButtons(item);
    renderCatalog();
  });

  // -------------------------------------------------------------------------
  // VIEW 2: CART & CALCULATOR
  // -------------------------------------------------------------------------
  function renderSellerSelect() {
    els.calcSeller.innerHTML = '';
    for (const s of state.prefs.sellers) {
      const opt = document.createElement('option');
      opt.value = s.id;
      opt.textContent = s.name;
      if (s.id === state.prefs.activeSellerId) opt.selected = true;
      els.calcSeller.appendChild(opt);
    }
  }

  function renderCartView() {
    renderSellerSelect();
    const activeItems = state.cart.map((id) => state.shopById.get(id)).filter(Boolean);
    els.cartCountTitle.textContent = String(activeItems.length);
    els.cartItemsList.innerHTML = '';

    if (!activeItems.length) {
      els.cartItemsList.innerHTML = '<p class="panel-note">Корзина пуста. Нажми «+🛍» на любой карточке во вкладке «Магазин».</p>';
    } else {
      const frag = document.createDocumentFragment();
      for (const item of activeItems) {
        const row = document.createElement('div');
        row.className = 'list-row';
        row.innerHTML = `
          <img class="list-row-thumb" src="${resolveTileSrc(item)}" alt="" referrerpolicy="no-referrer">
          <div class="list-row-info">
            <div class="list-row-name">${item.name}</div>
            <div class="list-row-meta">${fmtNum(item.price)} V-Bucks · ${item.category_label}</div>
          </div>
        `;
        const rm = document.createElement('button');
        rm.type = 'button';
        rm.className = 'icon-btn danger';
        rm.textContent = '✕';
        rm.addEventListener('click', () => {
          state.cart = state.cart.filter((x) => x !== item.id);
          persistCart();
          renderCartView();
          renderCatalog();
        });
        row.appendChild(rm);
        frag.appendChild(row);
      }
      els.cartItemsList.appendChild(frag);
    }

    const grossV = activeItems.reduce((acc, it) => acc + (it.price || 0), 0);
    const discountV = Math.max(0, Number(state.prefs.discount) || 0);
    const balanceV = Math.max(0, Number(state.prefs.balance) || 0);
    const netV = Math.max(0, grossV - discountV);
    const deficitV = Math.max(0, netV - balanceV);
    const seller = getActiveSeller();
    const tryToRub = getTryToRub();
    const opt = optimizeVBucksPacks(deficitV, seller, Boolean(state.prefs.useCrew));
    const optTry = Math.round(opt.totalRub / tryToRub);
    const giftRub = Math.round((netV / 100) * (Number(seller.giftPer100) || 40));
    const giftTry = Math.round(giftRub / tryToRub);
    const packsText = Object.entries(opt.counts).map(([lbl, cnt]) => `${lbl} × ${cnt}`).join(' + ');

    els.calcSummary.innerHTML = `
      <div class="calc-card">
        <div class="calc-card-head"><span class="calc-card-title">Итого к покупке</span><span class="calc-card-title">${fmtNum(netV)} V-Bucks</span></div>
        <div class="calc-detail">Баланс: <b>${fmtNum(balanceV)} V</b> · Не хватает: <b>${fmtNum(deficitV)} V</b></div>
      </div>
    `;

    if (deficitV === 0 && netV > 0) {
      els.calcSummary.innerHTML += `<div class="calc-card winner"><div class="calc-card-title">✓ Баланса хватает!</div><div class="calc-detail">Останется: <b>${fmtNum(balanceV - netV)} V</b></div></div>`;
    } else if (deficitV > 0) {
      const giftCheaper = giftRub < opt.totalRub;
      els.calcSummary.innerHTML += `
        <div class="calc-card ${!giftCheaper ? 'winner' : ''}">
          <div class="calc-card-head">
            <span class="calc-card-title">📦 Оптимальные паки (${seller.name})</span>
            ${!giftCheaper ? `<span class="calc-pill">Выгоднее на ${fmtNum(giftRub - opt.totalRub)} ₽</span>` : ''}
          </div>
          <div class="calc-big">${fmtNum(opt.totalRub)} ₽ <span style="font-size:13px;color:var(--text-muted)">(≈ ${fmtNum(optTry)} ₺)</span></div>
          <div class="calc-detail">Докупить: <b>${packsText}</b><br>Получите: ${fmtNum(opt.totalV)} V · Сдача: <b>+${fmtNum(opt.leftover)} V</b></div>
        </div>
        <div class="calc-card ${giftCheaper ? 'winner' : ''}">
          <div class="calc-card-head">
            <span class="calc-card-title">🎁 Подарком (${seller.giftPer100} ₽ / 100 V)</span>
            ${giftCheaper ? `<span class="calc-pill">Выгоднее на ${fmtNum(opt.totalRub - giftRub)} ₽</span>` : ''}
          </div>
          <div class="calc-big">${fmtNum(giftRub)} ₽ <span style="font-size:13px;color:var(--text-muted)">(≈ ${fmtNum(giftTry)} ₺)</span></div>
          <div class="calc-detail">Без переплаты за лишние V-Bucks на балансе.</div>
        </div>
      `;
      if (seller.url && seller.url.startsWith('http')) {
        const link = document.createElement('a');
        link.className = 'primary-btn';
        link.href = seller.url;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.textContent = `Открыть продавца: ${seller.name}`;
        els.calcSummary.appendChild(link);
      }
    }
  }

  els.calcBalance.addEventListener('input', (e) => { state.prefs.balance = Math.max(0, parseInt(e.target.value || '0', 10) || 0); persistPrefs(); renderCartView(); });
  els.calcDiscount.addEventListener('input', (e) => { state.prefs.discount = Math.max(0, parseInt(e.target.value || '0', 10) || 0); persistPrefs(); renderCartView(); });
  els.calcSeller.addEventListener('change', (e) => { state.prefs.activeSellerId = e.target.value; persistPrefs(); renderCartView(); });
  els.calcCrew.addEventListener('change', (e) => { state.prefs.useCrew = e.target.checked; persistPrefs(); renderCartView(); });
  els.cartClearBtn.addEventListener('click', () => { state.cart = []; persistCart(); renderCartView(); renderCatalog(); showToast('Корзина очищена'); });
  els.cartShareBtn.addEventListener('click', () => {
    const activeItems = state.cart.map((id) => state.shopById.get(id)).filter(Boolean);
    if (!activeItems.length) return showToast('Корзина пуста');
    const totalV = activeItems.reduce((s, x) => s + (x.price || 0), 0);
    shareText(`Моя корзина Fortnite (${state.data?.date_formatted || ''}):\n` + activeItems.map((i) => `• ${i.name} — ${fmtNum(i.price)} V`).join('\n') + `\nИтого: ${fmtNum(totalV)} V-Bucks`);
  });

  function shareText(text) {
    if (tg && typeof tg.openTelegramLink === 'function') {
      tg.openTelegramLink(`https://t.me/share/url?url=${encodeURIComponent(window.location.href)}&text=${encodeURIComponent(text)}`);
      return;
    }
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(() => showToast('Скопировано в буфер'));
  }

  // -------------------------------------------------------------------------
  // VIEW 3: SAFE LOCKER & FULL ENCYCLOPEDIA (Bulk BP Seasons + Video Previews)
  // -------------------------------------------------------------------------
  const LOCKER_BATCH_SIZE = window.innerWidth >= 900 ? 72 : 48;

  function populateBpSeasonsSelect() {
    els.bpSeasonSelect.innerHTML = '';
    const seasons = state.cosmeticsMeta.bp_seasons || [];
    if (!seasons.length) {
      els.bpSeasonSelect.innerHTML = '<option value="">Нет сезонов</option>';
      return;
    }
    for (const s of seasons) {
      const opt = document.createElement('option');
      opt.value = s;
      opt.textContent = `Боевой пропуск ${s}`;
      els.bpSeasonSelect.appendChild(opt);
    }
  }

  els.bpSeasonAddBtn.addEventListener('click', () => {
    const season = els.bpSeasonSelect.value;
    if (!season || !state.cosmeticsIndex) return;
    let added = 0;
    for (const r of state.cosmeticsIndex) {
      if (r[5] === season && r[8] === 'bp' && !state.lockerSet.has(r[0])) {
        state.lockerSet.add(r[0]);
        added++;
      }
    }
    persistLocker();
    renderLockerView();
    showToast(added > 0 ? `✓ Добавлено ${added} предм. БП ${season}` : `БП ${season} уже в шкафчике`);
  });

  function renderLockerStats() {
    let totalV = 0;
    let bpCount = 0;
    const byCat = { o: 0, e: 0, p: 0, g: 0 };

    for (const cid of state.lockerSet) {
      const row = state.cosmeticsMap.get(cid);
      if (!row) continue;
      byCat[row[2]] = (byCat[row[2]] || 0) + 1;
      if (row[8] === 'bp' || row[8] === 'crew' || row[8] === 'pack' || row[8] === 'excl') bpCount++;
      else totalV += (row[4] || 0);
    }

    const seller = getActiveSeller();
    const rubPerV = (Number(seller.p5000) || 2090) / 5000;
    const totalRub = Math.round(totalV * rubPerV);
    const totalTry = Math.round(totalRub / getTryToRub());

    els.lockerStats.innerHTML = `
      <div class="kpi-card"><div class="kpi-label">Всего предметов</div><div class="kpi-value">${fmtNum(state.lockerSet.size)}</div><div class="kpi-sub">вкл. ${bpCount} БП/экскл.</div></div>
      <div class="kpi-card"><div class="kpi-label">Магазинная стоимость</div><div class="kpi-value">${fmtNum(totalV)} V</div><div class="kpi-sub">без накрутки за БП</div></div>
      <div class="kpi-card"><div class="kpi-label">Оценка в рублях</div><div class="kpi-value">${fmtNum(totalRub)} ₽</div><div class="kpi-sub">прайс ${seller.name}</div></div>
      <div class="kpi-card"><div class="kpi-label">Оценка в лирах</div><div class="kpi-value">${fmtNum(totalTry)} ₺</div><div class="kpi-sub">1 ₺ = ${getTryToRub().toFixed(2)} ₽</div></div>
    `;

    els.lockerBreakdown.innerHTML = `
      <div class="panel-title">Разбивка шкафчика</div>
      <div class="breakdown-chips">
        <span class="breakdown-chip">👕 Скины: <b>${byCat.o}</b></span>
        <span class="breakdown-chip">💃 Эмоции: <b>${byCat.e}</b></span>
        <span class="breakdown-chip">⛏ Кирки: <b>${byCat.p}</b></span>
        <span class="breakdown-chip">🪂 Дельтапланы: <b>${byCat.g}</b></span>
        <span class="breakdown-chip">🏆 БП / Эксклюзивы: <b>${bpCount}</b></span>
      </div>
    `;
  }

  function buildLockerFilteredList() {
    const rows = state.cosmeticsIndex || [];
    const q = state.lockerQuery.trim().toLowerCase();
    const cat = state.lockerCat;
    const src = state.lockerSource;
    const onlyOwned = state.lockerMode === 'owned';

    state.lockerFiltered = rows.filter((r) => {
      if (onlyOwned && !state.lockerSet.has(r[0])) return false;
      if (cat !== 'all' && r[2] !== cat) return false;
      if (src === 'bp' && r[8] !== 'bp') return false;
      if (src === 'shop' && (r[8] === 'bp' || r[8] === 'crew' || r[8] === 'pack' || r[8] === 'excl')) return false;
      if (src === 'video' && !r[9]) return false;
      if (q) {
        const hay = `${r[1]} ${r[5]} ${r[7]} ${r[10] || ''} ${r[0]}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    state.lockerRenderedCount = 0;
    els.lockerGrid.innerHTML = '';

    if (!state.lockerFiltered.length) {
      els.lockerGrid.innerHTML = `<div class="state-box" style="grid-column:1/-1"><p class="state-title">${onlyOwned ? 'Шкафчик пока пуст' : 'Ничего не найдено'}</p><p class="state-sub">${onlyOwned ? 'Выбери целый сезон БП выше или перейди во вкладку «Вся база Fortnite».' : 'Попробуй другой запрос.'}</p></div>`;
      return;
    }
    appendLockerBatch();
  }

  function appendLockerBatch() {
    if (state.lockerRenderedCount >= state.lockerFiltered.length) return;
    const slice = state.lockerFiltered.slice(state.lockerRenderedCount, state.lockerRenderedCount + LOCKER_BATCH_SIZE);
    state.lockerRenderedCount += slice.length;

    const frag = document.createDocumentFragment();
    for (const r of slice) {
      const [cid, name, catCode, , price, season, icon, tier, pFlag, videoId, setName] = r;
      const owned = state.lockerSet.has(cid);
      const card = document.createElement('button');
      card.type = 'button';
      card.className = 'mini-card' + (owned ? ' owned' : '');

      const art = document.createElement('div');
      art.className = 'mini-card-art';
      const img = document.createElement('img');
      img.className = 'mini-card-img';
      img.src = icon || VBUCK_ICON;
      img.alt = name;
      img.loading = 'lazy';
      img.decoding = 'async';
      img.referrerPolicy = 'no-referrer';
      img.onerror = () => { img.src = VBUCK_ICON; };
      art.appendChild(img);

      if (videoId) {
        const vb = document.createElement('span');
        vb.className = 'mini-video-badge';
        vb.textContent = '▶';
        vb.title = 'Открыть видео-обзор';
        vb.addEventListener('click', (e) => {
          e.stopPropagation();
          openModal({
            id: `item:${cid}`,
            cosmetic_id: cid,
            cosmetic_ids: [cid],
            name,
            category_label: CODE_TO_LABEL[catCode] || '',
            price: price || 0,
            regular_price: price || 0,
            rarity_name: tier,
            set_name: setName || '',
            fallback_img: icon,
            showcase_video: videoId,
            badge_type: 'staying',
            badge_text: season || tier,
            description: `Сезон появления: ${season || '—'}${setName ? ` · Комплект: ${setName}` : ''}`,
          });
        });
        art.appendChild(vb);
      }

      const foot = document.createElement('div');
      foot.className = 'mini-card-foot';
      const nm = document.createElement('div');
      nm.className = 'mini-card-name';
      nm.textContent = (owned ? '✓ ' : '') + name;
      const meta = document.createElement('div');
      meta.className = 'mini-card-meta';
      meta.innerHTML = `<span>${season || CODE_TO_LABEL[catCode] || ''}</span><span>${formatIndexPrice(price, pFlag)}</span>`;
      foot.appendChild(nm);
      foot.appendChild(meta);
      card.appendChild(art);
      card.appendChild(foot);

      card.addEventListener('click', () => {
        if (state.lockerSet.has(cid)) {
          state.lockerSet.delete(cid);
          card.classList.remove('owned');
          nm.textContent = name;
        } else {
          state.lockerSet.add(cid);
          card.classList.add('owned');
          nm.textContent = '✓ ' + name;
        }
        hapticSelection();
        persistLocker();
        renderLockerStats();
      });

      card.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        state.wishlist[cid] = { id: `item:${cid}`, cosmetic_id: cid, name, icon, price, cat: CODE_TO_LABEL[catCode] || '' };
        persistWishlist();
        showToast(`⭐ «${name}» добавлен в вишлист`);
      });

      frag.appendChild(card);
    }
    els.lockerGrid.appendChild(frag);
  }

  function renderLockerView() {
    renderLockerStats();
    buildLockerFilteredList();
  }

  const lockerObserver = new IntersectionObserver(
    (entries) => { if (state.view === 'locker' && entries.some((e) => e.isIntersecting)) appendLockerBatch(); },
    { rootMargin: '400px' }
  );
  lockerObserver.observe(els.lockerSentinel);

  els.lockerTabOwned.addEventListener('click', () => { state.lockerMode = 'owned'; els.lockerTabOwned.classList.add('active'); els.lockerTabBrowse.classList.remove('active'); buildLockerFilteredList(); });
  els.lockerTabBrowse.addEventListener('click', () => { state.lockerMode = 'browse'; els.lockerTabBrowse.classList.add('active'); els.lockerTabOwned.classList.remove('active'); buildLockerFilteredList(); });

  let lockerTimer = null;
  els.lockerSearch.addEventListener('input', (e) => { state.lockerQuery = e.target.value; clearTimeout(lockerTimer); lockerTimer = setTimeout(buildLockerFilteredList, 120); });
  els.lockerCatFilter.addEventListener('change', (e) => { state.lockerCat = e.target.value; buildLockerFilteredList(); });
  els.lockerSourceFilter.addEventListener('change', (e) => { state.lockerSource = e.target.value; buildLockerFilteredList(); });
  els.lockerExportBtn.addEventListener('click', () => { downloadJson('fortnite_locker_backup.json', { exported_at: new Date().toISOString(), owned_ids: Array.from(state.lockerSet) }); showToast('Шкафчик экспортирован'); });

  // -------------------------------------------------------------------------
  // VIEW 4: GLOBAL WISHLIST
  // -------------------------------------------------------------------------
  function getWishlistShopMatches() {
    if (!state.data) return [];
    const hits = [];
    const seen = new Set();
    for (const cat of Object.keys(state.data.categories || {})) {
      for (const item of state.data.categories[cat] || []) {
        if (isItemWished(item) && !seen.has(item.id)) {
          seen.add(item.id);
          hits.push(item);
        }
      }
    }
    return hits;
  }

  function renderWishlistView() {
    const entries = Object.entries(state.wishlist);
    els.wishCountTitle.textContent = String(entries.length);

    const hits = getWishlistShopMatches();
    if (hits.length) {
      els.wishTodayHits.classList.remove('hidden');
      els.wishTodayHits.innerHTML = '<h3 class="panel-title">🔥 ЕСТЬ СЕГОДНЯ В МАГАЗИНЕ!</h3>';
      const list = document.createElement('div');
      list.className = 'item-list';
      for (const item of hits) {
        const row = document.createElement('div');
        row.className = 'list-row';
        row.innerHTML = `<img class="list-row-thumb" src="${resolveTileSrc(item)}" alt="" referrerpolicy="no-referrer"><div class="list-row-info"><div class="list-row-name">${item.name}</div><div class="list-row-meta">${fmtNum(item.price)} V-Bucks · ${item.badge_full || item.badge_text}</div></div>`;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'primary-btn';
        btn.textContent = state.cart.includes(item.id) ? '✓ В корзине' : '+ В корзину';
        btn.addEventListener('click', () => { if (!state.cart.includes(item.id)) { state.cart.push(item.id); persistCart(); showToast('Добавлено в корзину'); renderWishlistView(); } });
        row.appendChild(btn);
        list.appendChild(row);
      }
      els.wishTodayHits.appendChild(list);
    } else {
      els.wishTodayHits.classList.add('hidden');
    }

    els.wishList.innerHTML = '';
    if (!entries.length) {
      els.wishList.innerHTML = '<p class="panel-note">Список желаний пуст. Добавляй предметы из магазина, «Скоро в игре» или удерживая карточку в базе.</p>';
      return;
    }

    const frag = document.createDocumentFragment();
    for (const [key, w] of entries) {
      const row = document.createElement('div');
      row.className = 'list-row';
      row.innerHTML = `<img class="list-row-thumb" src="${w.icon || VBUCK_ICON}" alt="" referrerpolicy="no-referrer"><div class="list-row-info"><div class="list-row-name">${w.name || key}</div><div class="list-row-meta">${w.price ? fmtNum(w.price) + ' V' : '—'}${w.cat ? ' · ' + w.cat : ''}</div></div>`;
      const rm = document.createElement('button');
      rm.type = 'button';
      rm.className = 'icon-btn danger';
      rm.textContent = '✕';
      rm.addEventListener('click', () => { delete state.wishlist[key]; persistWishlist(); renderWishlistView(); renderCatalog(); });
      row.appendChild(rm);
      frag.appendChild(row);
    }
    els.wishList.appendChild(frag);
  }

  els.wishAddFromBaseBtn.addEventListener('click', () => { state.lockerMode = 'browse'; els.lockerTabBrowse.classList.add('active'); els.lockerTabOwned.classList.remove('active'); switchView('locker'); showToast('Правый клик / удержание добавит предмет в вишлист'); });
  els.wishExportSniperBtn.addEventListener('click', () => { downloadJson('wishlist.json', { items: Object.entries(state.wishlist).map(([k, w]) => w.cosmetic_id || k) }); showToast('Сохрани wishlist.json в корень репо для пушей'); });
  els.wishShareBtn.addEventListener('click', () => {
    const entries = Object.values(state.wishlist);
    if (!entries.length) return showToast('Вишлист пуст');
    shareText('Мой вишлист Fortnite:\n' + entries.map((w) => `★ ${w.name}${w.price ? ` (${fmtNum(w.price)} V)` : ''}`).join('\n'));
  });

  // -------------------------------------------------------------------------
  // VIEW 5: MORE (Upcoming, Archive, Auto-Loading Live Stats, Sellers & Backup)
  // -------------------------------------------------------------------------
  async function loadUpcomingData() {
    if (state.upcomingData) return renderUpcoming();
    try {
      const r = await fetch(`./upcoming_data.json?v=${Date.now()}`, { cache: 'no-store' });
      state.upcomingData = r.ok ? await r.json() : { items: [] };
    } catch (_) { state.upcomingData = { items: [] }; }
    renderUpcoming();
  }

  function renderUpcoming() {
    const d = state.upcomingData || { items: [] };
    els.upcomingMeta.textContent = d.build ? `Патч: ${d.build} · Найдено: ${d.items.length} шт.` : `Найдено: ${d.items.length} шт.`;
    els.upcomingGrid.innerHTML = '';
    const frag = document.createDocumentFragment();
    for (const it of d.items || []) {
      const wished = Boolean(state.wishlist[it.cosmetic_id]);
      const card = document.createElement('button');
      card.type = 'button';
      card.className = 'mini-card' + (wished ? ' owned' : '');
      card.innerHTML = `
        <div class="mini-card-art">
          <img class="mini-card-img" src="${it.icon || VBUCK_ICON}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer">
          ${it.video ? '<span class="mini-video-badge">▶</span>' : ''}
        </div>
        <div class="mini-card-foot">
          <div class="mini-card-name">${wished ? '★ ' : ''}${it.name}</div>
          <div class="mini-card-meta"><span>${it.category_label}</span><span>${formatIndexPrice(it.est_price, it.price_flag)}</span></div>
        </div>
      `;
      card.addEventListener('click', () => {
        if (state.wishlist[it.cosmetic_id]) { delete state.wishlist[it.cosmetic_id]; showToast('Убрано из вишлиста'); }
        else { state.wishlist[it.cosmetic_id] = { id: it.id, cosmetic_id: it.cosmetic_id, name: it.name, icon: it.icon, price: it.est_price, cat: it.category_label }; showToast(`★ «${it.name}» добавлен в вишлист`); }
        persistWishlist();
        renderUpcoming();
      });
      frag.appendChild(card);
    }
    els.upcomingGrid.appendChild(frag);
  }

  async function loadArchiveIndex() {
    if (!state.archiveIndex) {
      try {
        const r = await fetch(`./archive/index.json?v=${Date.now()}`, { cache: 'no-store' });
        state.archiveIndex = r.ok ? await r.json() : { days: [] };
      } catch (_) { state.archiveIndex = { days: [] }; }
    }
    const days = state.archiveIndex.days || [];
    els.archiveDays.innerHTML = '';
    if (!days.length) {
      els.archiveContent.innerHTML = '<p class="panel-note">Архив начнёт наполняться автоматически после первого ежедневного запуска.</p>';
      return;
    }
    if (!state.activeArchiveDate) state.activeArchiveDate = days[0].date;
    for (const d of days) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'archive-day-btn' + (d.date === state.activeArchiveDate ? ' active' : '');
      btn.textContent = `${d.date_formatted} (${d.total})`;
      btn.addEventListener('click', () => { state.activeArchiveDate = d.date; loadArchiveIndex(); });
      els.archiveDays.appendChild(btn);
    }
    loadArchiveDay(state.activeArchiveDate);
  }

  async function loadArchiveDay(dateStr) {
    let snap = state.archiveDaysCache.get(dateStr);
    if (!snap) {
      els.archiveContent.innerHTML = '<div class="state-box"><div class="spinner"></div></div>';
      try {
        const r = await fetch(`./archive/${dateStr}.json`);
        snap = r.ok ? await r.json() : null;
        if (snap) state.archiveDaysCache.set(dateStr, snap);
      } catch (_) {}
    }
    if (!snap) { els.archiveContent.innerHTML = '<p class="panel-note">Снимок недоступен.</p>'; return; }
    els.archiveContent.innerHTML = '';
    const frag = document.createDocumentFragment();
    for (const sec of CATEGORY_SECTIONS) {
      const items = (snap.categories || {})[sec.key] || [];
      if (!items.length) continue;
      const block = document.createElement('div');
      block.className = 'section-block';
      block.innerHTML = `<div class="section-header"><h3 class="section-title">${sec.label}</h3><span class="section-count">${items.length} шт.</span></div>`;
      const grid = document.createElement('div');
      grid.className = 'mini-grid';
      for (const it of items) {
        const card = document.createElement('div');
        card.className = 'mini-card';
        card.innerHTML = `<div class="mini-card-art"><img class="mini-card-img" src="${it.img || VBUCK_ICON}" alt="" loading="lazy" decoding="async" referrerpolicy="no-referrer"></div><div class="mini-card-foot"><div class="mini-card-name">${it.name}</div><div class="mini-card-meta"><span>${it.out_date || it.badge_text || ''}</span><span>${fmtNum(it.price)} V</span></div></div>`;
        grid.appendChild(card);
      }
      block.appendChild(grid);
      frag.appendChild(block);
    }
    els.archiveContent.appendChild(frag);
  }

  // Live Auto-Loading Public Stats
  async function fetchPublicStats() {
    const nick = els.statsNick.value.trim();
    const apiKey = els.statsKey.value.trim();
    state.prefs.lastNick = nick;
    state.prefs.statsApiKey = apiKey;
    persistPrefs();
    if (!nick || !apiKey) return showToast('Укажи никнейм и ключ fortnite-api.com');

    state.statsLoadedOnce = true;
    els.statsResult.innerHTML = '<div class="state-box"><div class="spinner"></div></div>';
    try {
      const resp = await fetch(`https://fortnite-api.com/v2/stats/br/v2?name=${encodeURIComponent(nick)}`, { headers: { Authorization: apiKey } });
      const json = await resp.json();
      if (!resp.ok || !json.data) throw new Error(json.error || `HTTP ${resp.status}`);
      const all = (json.data.stats && json.data.stats.all) || {};
      const ov = all.overall || {};
      const bp = json.data.battlePass || {};
      const hours = Math.round((ov.minutesPlayed || 0) / 60);
      const modeRow = (label, m) => m ? `<span class="breakdown-chip">${label}: <b>${fmtNum(m.wins || 0)}</b> побед · K/D <b>${(m.kd || 0).toFixed(2)}</b></span>` : '';
      els.statsResult.innerHTML = `
        <div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-label">Уровень БП</div><div class="kpi-value">${bp.level || 0}</div><div class="kpi-sub">${json.data.account?.name || nick}</div></div>
          <div class="kpi-card"><div class="kpi-label">Побед</div><div class="kpi-value">${fmtNum(ov.wins || 0)}</div><div class="kpi-sub">Винрейт ${(ov.winRate || 0).toFixed(1)}%</div></div>
          <div class="kpi-card"><div class="kpi-label">K/D</div><div class="kpi-value">${(ov.kd || 0).toFixed(2)}</div><div class="kpi-sub">${fmtNum(ov.kills || 0)} убийств</div></div>
          <div class="kpi-card"><div class="kpi-label">Время в игре</div><div class="kpi-value">${fmtNum(hours)} ч</div><div class="kpi-sub">${fmtNum(ov.matches || 0)} матчей</div></div>
        </div>
        <div class="breakdown-chips">
          ${modeRow('Solo', all.solo)}
          ${modeRow('Duo', all.duo)}
          ${modeRow('Squad', all.squad)}
        </div>
      `;
    } catch (err) {
      els.statsResult.innerHTML = `<p class="panel-note" style="color:#FCA5A5">Ошибка: ${err.message}</p>`;
    }
  }
  els.statsFetchBtn.addEventListener('click', fetchPublicStats);

  function renderSettingsView() {
    els.fxMeta.textContent = `Автокурс (${state.rates.source || 'default'}): 1 USD = ${state.rates.usd_to_rub} ₽ · 1 TRY = ${state.rates.try_to_rub} ₽`;
    els.fxTryRub.value = String(getTryToRub());
    els.sellersList.innerHTML = '';
    for (const s of state.prefs.sellers) {
      const card = document.createElement('div');
      card.className = 'seller-card';
      card.innerHTML = `
        <div class="seller-head">
          <input class="input" data-f="name" value="${s.name}" placeholder="Название продавца">
          <button type="button" class="icon-btn danger" data-del="1">Удалить</button>
        </div>
        <div class="form-grid">
          <label class="field"><span class="field-label">Ссылка (FunPay / Telegram-бот)</span><input class="input" data-f="url" value="${s.url || ''}" placeholder="https://..."></label>
          <label class="field"><span class="field-label">Подарок (₽ за 100 V-Bucks)</span><input class="input" type="number" data-f="giftPer100" value="${s.giftPer100 || 40}"></label>
        </div>
        <div class="seller-grid">
          <label class="field"><span class="field-label">1 000 V (₽)</span><input class="input" type="number" data-f="p1000" value="${s.p1000 || 0}"></label>
          <label class="field"><span class="field-label">2 800 V (₽)</span><input class="input" type="number" data-f="p2800" value="${s.p2800 || 0}"></label>
          <label class="field"><span class="field-label">5 000 V (₽)</span><input class="input" type="number" data-f="p5000" value="${s.p5000 || 0}"></label>
          <label class="field"><span class="field-label">13 500 V (₽)</span><input class="input" type="number" data-f="p13500" value="${s.p13500 || 0}"></label>
        </div>
      `;
      card.querySelectorAll('input[data-f]').forEach((inp) => {
        inp.addEventListener('change', () => {
          s[inp.dataset.f] = inp.type === 'number' ? Number(inp.value || 0) : inp.value.trim();
          persistPrefs();
          showToast('Прайс сохранён');
        });
      });
      card.querySelector('[data-del]').addEventListener('click', () => {
        if (state.prefs.sellers.length <= 1) return showToast('Нужен хотя бы 1 продавец');
        state.prefs.sellers = state.prefs.sellers.filter((x) => x.id !== s.id);
        persistPrefs();
        renderSettingsView();
      });
      els.sellersList.appendChild(card);
    }
  }

  els.fxTryRub.addEventListener('change', (e) => { const v = parseFloat(e.target.value); state.prefs.customTryToRub = v > 0 ? v : null; persistPrefs(); showToast('Курс TRY сохранён'); });
  els.fxResetBtn.addEventListener('click', () => { state.prefs.customTryToRub = null; persistPrefs(); renderSettingsView(); showToast('Сброшено к автокурсу'); });
  els.sellerAddBtn.addEventListener('click', () => { state.prefs.sellers.push({ id: `seller_${Date.now()}`, name: 'Новый продавец', url: '', p1000: 600, p2800: 1550, p5000: 2500, p13500: 6000, crew: 620, giftPer100: 38 }); persistPrefs(); renderSettingsView(); });
  els.backupExportBtn.addEventListener('click', () => { downloadJson('fortnite_hub_full_backup.json', { version: 5, exported_at: new Date().toISOString(), cart: state.cart, wishlist: state.wishlist, locker: Array.from(state.lockerSet), prefs: state.prefs }); showToast('Полный бэкап скачан'); });
  els.backupImportInput.addEventListener('change', (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result || '{}'));
        if (Array.isArray(parsed.cart)) state.cart = parsed.cart;
        if (parsed.wishlist && typeof parsed.wishlist === 'object') state.wishlist = parsed.wishlist;
        if (Array.isArray(parsed.locker)) state.lockerSet = new Set(parsed.locker);
        if (Array.isArray(parsed.owned_ids)) state.lockerSet = new Set(parsed.owned_ids);
        if (parsed.prefs && typeof parsed.prefs === 'object') state.prefs = { ...state.prefs, ...parsed.prefs };
        persistCart(); persistWishlist(); persistLocker(); persistPrefs();
        renderCatalog(); renderSettingsView();
        showToast('Бэкап восстановлен!');
      } catch (_) { showToast('Ошибка: некорректный JSON'); }
    };
    reader.readAsText(file);
  });

  // -------------------------------------------------------------------------
  // Global Listeners & Hotkeys (RedmiBook 16 2024: /, Esc, 1-5)
  // -------------------------------------------------------------------------
  document.querySelectorAll('[data-view]').forEach((btn) => btn.addEventListener('click', () => switchView(btn.dataset.view)));
  document.querySelectorAll('[data-more]').forEach((btn) => btn.addEventListener('click', () => switchMorePane(btn.dataset.more)));
  els.modalBackdrop.addEventListener('click', closeModal);
  els.modalClose.addEventListener('click', closeModal);

  const VIEW_HOTKEYS = { '1': 'shop', '2': 'cart', '3': 'locker', '4': 'wishlist', '5': 'more' };
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { closeModal(); return; }
    if (document.activeElement && (document.activeElement.tagName === 'INPUT' || document.activeElement.tagName === 'TEXTAREA' || document.activeElement.tagName === 'SELECT')) return;
    if (e.key === '/') {
      e.preventDefault();
      if (state.view === 'shop') els.searchInput.focus();
      else if (state.view === 'locker') els.lockerSearch.focus();
    } else if (VIEW_HOTKEYS[e.key]) {
      switchView(VIEW_HOTKEYS[e.key]);
    }
  });

  els.gridToggleBtn.addEventListener('click', () => {
    state.grid2x = !state.grid2x;
    document.body.classList.toggle('grid-2x', state.grid2x);
    els.gridToggleBtn.classList.toggle('active', state.grid2x);
    els.gridToggleBtn.querySelector('.grid-toggle-label').textContent = state.grid2x ? '2×' : '3×';
    hapticSelection();
  });

  els.sortRarityBtn.addEventListener('click', () => { state.sortMode = 'rarity_price'; els.sortRarityBtn.classList.add('active'); els.sortPriceBtn.classList.remove('active'); hapticSelection(); renderCatalog(); });
  els.sortPriceBtn.addEventListener('click', () => { state.sortMode = 'price_only'; els.sortPriceBtn.classList.add('active'); els.sortRarityBtn.classList.remove('active'); hapticSelection(); renderCatalog(); });

  let searchTimer = null;
  els.searchInput.addEventListener('input', (e) => {
    state.searchQuery = e.target.value;
    els.searchClear.classList.toggle('hidden', !state.searchQuery);
    clearTimeout(searchTimer);
    searchTimer = setTimeout(renderCatalog, 100);
  });
  els.searchClear.addEventListener('click', () => { state.searchQuery = ''; els.searchInput.value = ''; els.searchClear.classList.add('hidden'); els.searchInput.focus(); renderCatalog(); });
  els.onlyNewCheckbox.addEventListener('change', (e) => { state.onlyNew = e.target.checked; hapticSelection(); renderCatalog(); });
  els.showExtrasCheckbox.addEventListener('change', (e) => { state.showExtras = e.target.checked; hapticSelection(); if (state.shopMode === 'categories') renderTabs(); renderCatalog(); });
  els.retryBtn.addEventListener('click', loadShopData);

  // -------------------------------------------------------------------------
  // Boot
  // -------------------------------------------------------------------------
  async function loadShopData() {
    els.loadingState.classList.remove('hidden');
    els.errorState.classList.add('hidden');
    els.emptyState.classList.add('hidden');
    els.catalogRoot.innerHTML = '';

    try {
      const resp = await fetch(`./shop_data.json?v=${Date.now()}`, { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.data = data;

      state.shopById.clear();
      for (const cat of Object.keys(data.categories || {})) {
        for (const it of data.categories[cat] || []) state.shopById.set(it.id, it);
      }

      els.shopDate.textContent = data.date_formatted ? `Обновлено: ${data.date_formatted}` : `Дата: ${data.date || '—'}`;
      const hasNewToday = Array.isArray(data.new_today) && data.new_today.length > 0;
      state.activeTab = hasNewToday ? 'new_today' : 'bundles';

      els.loadingState.classList.add('hidden');
      renderCatalog();
    } catch (err) {
      els.loadingState.classList.add('hidden');
      els.errorMessage.textContent = `Ошибка: ${err.message}`;
      els.errorState.classList.remove('hidden');
    }
  }

  Promise.all([loadUserState(), loadShopData()]).then(() => {
    if (state.data) renderCatalog();
  });
})();
