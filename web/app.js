/* Fortnite Hub — Vanilla SPA Frontend (Zero Frameworks, 60 FPS Helio G99 & Desktop 16:10) */
(() => {
  'use strict';

  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;

  const DEFAULT_RATES = {
    updated: '',
    USD_RUB: 92.0,
    USD_TRY: 36.5,
    TRY_RUB: 2.5205
  };

  const BUILTIN_SELLERS = [
    {
      id: 'turkey_official',
      name: 'Турция оф. (TRY)',
      currency: 'TRY',
      builtin: true,
      packs: { 1000: 199.99, 2800: 499.99, 5000: 799.99, 13500: 1999.99 },
      crew: 249.99,
      gift100: 20.0
    },
    {
      id: 'tg_bot',
      name: 'Telegram-бот (₽)',
      currency: 'RUB',
      builtin: true,
      packs: { 1000: 690, 2800: 1750, 5000: 2790, 13500: 6590 },
      crew: 790,
      gift100: 55
    },
    {
      id: 'funpay',
      name: 'FunPay (₽)',
      currency: 'RUB',
      builtin: true,
      packs: { 1000: 650, 2800: 1650, 5000: 2650, 13500: 6200 },
      crew: 720,
      gift100: 49
    }
  ];

  // Canonical list of Battle Pass seasons from Г1С2 through Г7С1
  const CANONICAL_BP_SEASONS = [
    'Г1С2', 'Г1С3', 'Г1С4', 'Г1С5', 'Г1С6', 'Г1С7', 'Г1С8', 'Г1С9', 'Г1С10',
    'Г2С1', 'Г2С2', 'Г2С3', 'Г2С4', 'Г2С5', 'Г2С6', 'Г2С7', 'Г2С8',
    'Г3С1', 'Г3С2', 'Г3С3', 'Г3С4',
    'Г4С1', 'Г4С2', 'Г4С3', 'Г4С4', 'OG С1',
    'Г5С1', 'Г5С2', 'Г5С3', 'Г5С4', 'Г2 Ремикс',
    'Г6С1', 'Г6С2', 'Г6С3', 'Г6С4',
    'Г7С1'
  ];

  const RARITY_FALLBACK_PRICE = {
    legendary: 2000,
    epic: 1500,
    rare: 1200,
    uncommon: 800,
    marvel: 1500,
    dc: 1500,
    starwars: 1500,
    icon: 1500,
    gaming: 1500,
    dark: 1500,
    frozen: 1500,
    lava: 1500,
    shadow: 1500,
    slurp: 1500
  };

  const TYPE_LABELS = {
    bundle: 'Набор',
    outfit: 'Скин',
    emote: 'Эмоция',
    pickaxe: 'Кирка',
    glider: 'Дельтаплан',
    backpack: 'Рюкзак',
    wrap: 'Обёртка',
    kicks: 'Обувь',
    car: 'Транспорт',
    track: 'Джем-трек',
    other: 'Предмет'
  };

  const SRC_LABELS = {
    shop: 'Магазин',
    bp: 'БП',
    crew: 'Отряд',
    pack: 'Пак',
    excl: 'Экскл.'
  };

  const state = {
    activeTab: 'shop',
    shopMode: 'ingame',       // 'ingame' | 'category'
    activeCategory: 'new',
    categorySort: 'rarity',   // 'rarity' | 'price'
    newOnly: false,
    showExtras: false,
    shopSearch: '',

    shopData: null,
    shopById: new Map(),
    rates: { ...DEFAULT_RATES },
    cosmeticsIndex: null,
    cosmeticsById: new Map(),
    upcomingData: null,
    archiveDates: [],
    archiveCache: new Map(),
    activeArchiveDate: '',

    // User persisted data
    cart: [],                 // [{ id, name, final_price, tile, fallback_icon }]
    locker: new Set(),        // Set of cosmetic IDs (lowercase normalized keys kept in lockerLower too)
    wishlist: [],             // [{ id, name, image, fngg_id, rarity }]
    customSellers: [],
    selectedSellerId: 'turkey_official',
    cartBalance: 0,
    cartOwnedDiscount: 0,
    cartIncludeCrew: false,
    statsConfig: { nick: '', apiKey: '' },
    statsCache: null,

    // Locker UI state
    lockerQuickMark: false,
    lockerOnlyOwned: false,
    lockerFiltered: [],
    lockerRenderedCount: 0,
    lockerObserver: null
  };

  const $ = (id) => document.getElementById(id);

  function escHtml(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmtNum(n) {
    return Math.round(Number(n) || 0).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $('toast');
    if (!el) return;
    el.textContent = msg;
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), 2600);
  }

  // ---------------------------------------------------------------------------
  // Persistent Storage (localStorage + Telegram CloudStorage with auto-chunking)
  // ---------------------------------------------------------------------------

  const LS_PREFIX = 'fnhub_v1_';

  function lsRead(key, fallback) {
    try {
      const raw = localStorage.getItem(LS_PREFIX + key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (_) {
      return fallback;
    }
  }

  function lsWrite(key, val) {
    try {
      localStorage.setItem(LS_PREFIX + key, JSON.stringify(val));
    } catch (_) {
      // Ignore quota errors on restricted WebViews
    }
  }

  function cloudSetChunked(baseKey, strVal) {
    if (!tg || !tg.CloudStorage) return;
    const chunkSize = 3600;
    const total = Math.max(1, Math.ceil(strVal.length / chunkSize));
    tg.CloudStorage.setItem(baseKey + '_n', String(total));
    for (let i = 0; i < total; i++) {
      tg.CloudStorage.setItem(baseKey + '_' + i, strVal.slice(i * chunkSize, (i + 1) * chunkSize));
    }
  }

  function cloudGetChunked(baseKey) {
    return new Promise((resolve) => {
      if (!tg || !tg.CloudStorage) {
        resolve(null);
        return;
      }
      tg.CloudStorage.getItem(baseKey + '_n', (err, countStr) => {
        if (err || !countStr) {
          resolve(null);
          return;
        }
        const total = parseInt(countStr, 10);
        if (!total || total < 1 || total > 30) {
          resolve(null);
          return;
        }
        const keys = [];
        for (let i = 0; i < total; i++) keys.push(baseKey + '_' + i);
        tg.CloudStorage.getItems(keys, (err2, map) => {
          if (err2 || !map) {
            resolve(null);
            return;
          }
          let joined = '';
          for (let i = 0; i < total; i++) {
            joined += map[baseKey + '_' + i] || '';
          }
          resolve(joined || null);
        });
      });
    });
  }

  function saveUserState() {
    lsWrite('cart', state.cart);
    lsWrite('locker', Array.from(state.locker));
    lsWrite('wishlist', state.wishlist);
    lsWrite('customSellers', state.customSellers);
    lsWrite('prefs', {
      selectedSellerId: state.selectedSellerId,
      cartBalance: state.cartBalance,
      cartOwnedDiscount: state.cartOwnedDiscount,
      cartIncludeCrew: state.cartIncludeCrew
    });
    lsWrite('statsConfig', state.statsConfig);

    // Sync key personal datasets to Telegram CloudStorage
    if (tg && tg.CloudStorage) {
      cloudSetChunked('fn_locker', JSON.stringify(Array.from(state.locker)));
      cloudSetChunked('fn_wish', JSON.stringify(state.wishlist));
      tg.CloudStorage.setItem('fn_stats', JSON.stringify(state.statsConfig));
      tg.CloudStorage.setItem('fn_sellers', JSON.stringify(state.customSellers));
    }
  }

  async function loadUserState() {
    state.cart = lsRead('cart', []);
    state.locker = new Set(lsRead('locker', []));
    state.wishlist = lsRead('wishlist', []);
    state.customSellers = lsRead('customSellers', []);
    const prefs = lsRead('prefs', {});
    state.selectedSellerId = prefs.selectedSellerId || 'turkey_official';
    state.cartBalance = Number(prefs.cartBalance) || 0;
    state.cartOwnedDiscount = Number(prefs.cartOwnedDiscount) || 0;
    state.cartIncludeCrew = Boolean(prefs.cartIncludeCrew);
    state.statsConfig = lsRead('statsConfig', { nick: '', apiKey: '' });

    // Merge from Telegram CloudStorage if available
    if (tg && tg.CloudStorage) {
      try {
        const [cloudLocker, cloudWish] = await Promise.all([
          cloudGetChunked('fn_locker'),
          cloudGetChunked('fn_wish')
        ]);
        if (cloudLocker) {
          const arr = JSON.parse(cloudLocker);
          if (Array.isArray(arr) && arr.length >= state.locker.size) {
            state.locker = new Set(arr);
            lsWrite('locker', arr);
          }
        }
        if (cloudWish) {
          const arr = JSON.parse(cloudWish);
          if (Array.isArray(arr) && arr.length >= state.wishlist.length) {
            state.wishlist = arr;
            lsWrite('wishlist', arr);
          }
        }
        await new Promise((resolve) => {
          tg.CloudStorage.getItems(['fn_stats', 'fn_sellers'], (err, vals) => {
            if (!err && vals) {
              if (vals.fn_stats) {
                try {
                  const sc = JSON.parse(vals.fn_stats);
                  if (sc && sc.nick) {
                    state.statsConfig = sc;
                    lsWrite('statsConfig', sc);
                  }
                } catch (_) {}
              }
              if (vals.fn_sellers) {
                try {
                  const cs = JSON.parse(vals.fn_sellers);
                  if (Array.isArray(cs) && cs.length > state.customSellers.length) {
                    state.customSellers = cs;
                    lsWrite('customSellers', cs);
                  }
                } catch (_) {}
              }
            }
            resolve();
          });
        });
      } catch (_) {}
    }
  }

  // ---------------------------------------------------------------------------
  // Live Shop Countdown Timer (00:00 UTC / 03:00 MSK)
  // ---------------------------------------------------------------------------

  function startCountdownTimer() {
    const el = $('shopTimer');
    if (!el) return;
    function tick() {
      const now = new Date();
      const nextReset = Date.UTC(
        now.getUTCFullYear(),
        now.getUTCMonth(),
        now.getUTCDate() + 1,
        0, 0, 0
      );
      const diffSec = Math.max(0, Math.floor((nextReset - now.getTime()) / 1000));
      const hh = String(Math.floor(diffSec / 3600)).padStart(2, '0');
      const mm = String(Math.floor((diffSec % 3600) / 60)).padStart(2, '0');
      const ss = String(diffSec % 60).padStart(2, '0');
      el.textContent = `${hh}:${mm}:${ss}`;
    }
    tick();
    setInterval(tick, 1000);
  }

  // ---------------------------------------------------------------------------
  // Seller Helpers & Exact DP V-Bucks Optimizer
  // ---------------------------------------------------------------------------

  function getAllSellers() {
    return [...BUILTIN_SELLERS, ...state.customSellers];
  }

  function getActiveSeller() {
    const all = getAllSellers();
    return all.find((s) => s.id === state.selectedSellerId) || all[0];
  }

  function sellerPriceToRub(amount, currency) {
    const val = Number(amount) || 0;
    if (currency === 'TRY') {
      return val * (state.rates.TRY_RUB || DEFAULT_RATES.TRY_RUB);
    }
    return val;
  }

  function rubToTry(rub) {
    const rate = state.rates.TRY_RUB || DEFAULT_RATES.TRY_RUB;
    return rate > 0 ? rub / rate : 0;
  }

  /**
   * Exact Dynamic Programming optimizer for V-Bucks packs (1000 / 2800 / 5000 / 13500).
   * Minimizes total RUB cost to cover >= neededV V-Bucks.
   * When includeCrew is true, evaluates pure packs vs (1x Crew +1000V + optimal remaining packs)
   * and picks the strictly cheaper option.
   */
  function solveDpPacksPure(neededV, packsRub) {
    if (neededV <= 0) {
      return {
        totalRub: 0,
        totalV: 0,
        leftoverV: 0,
        counts: { 1000: 0, 2800: 0, 5000: 0, 13500: 0 }
      };
    }

    const packDefs = [
      { v: 1000, u: 10, cost: Number(packsRub[1000]) || 0 },
      { v: 2800, u: 28, cost: Number(packsRub[2800]) || 0 },
      { v: 5000, u: 50, cost: Number(packsRub[5000]) || 0 },
      { v: 13500, u: 135, cost: Number(packsRub[13500]) || 0 }
    ].filter((p) => p.cost > 0);

    const needUnits = Math.ceil(neededV / 100);
    const maxU = needUnits + 135;
    const INF = 1e15;
    const dp = new Float64Array(maxU + 1);
    const parentPack = new Int8Array(maxU + 1);
    dp.fill(INF);
    parentPack.fill(-1);
    dp[0] = 0;

    for (let u = 0; u <= maxU; u++) {
      if (dp[u] >= INF) continue;
      for (let pi = 0; pi < packDefs.length; pi++) {
        const nextU = u + packDefs[pi].u;
        if (nextU > maxU) continue;
        const cand = dp[u] + packDefs[pi].cost;
        if (cand + 1e-6 < dp[nextU]) {
          dp[nextU] = cand;
          parentPack[nextU] = pi;
        }
      }
    }

    let bestU = -1;
    let bestCost = INF;
    for (let u = needUnits; u <= maxU; u++) {
      // Strictly lower cost wins; if equal cost within 0.01 RUB, prefer higher leftover V-Bucks
      if (dp[u] + 1e-4 < bestCost || (Math.abs(dp[u] - bestCost) <= 1e-4 && u > bestU)) {
        bestCost = dp[u];
        bestU = u;
      }
    }

    const counts = { 1000: 0, 2800: 0, 5000: 0, 13500: 0 };
    if (bestU > 0) {
      let cur = bestU;
      while (cur > 0 && parentPack[cur] !== -1) {
        const p = packDefs[parentPack[cur]];
        counts[p.v] += 1;
        cur -= p.u;
      }
    }

    const totalV = bestU > 0 ? bestU * 100 : 0;
    return {
      totalRub: bestU > 0 ? bestCost : 0,
      totalV,
      leftoverV: Math.max(0, totalV - neededV),
      counts
    };
  }

  function optimizeVBucksPurchase(cartTotalV, balanceV, ownedDiscountV, seller, includeCrew) {
    const netCartV = Math.max(0, cartTotalV - ownedDiscountV);
    const neededV = Math.max(0, netCartV - balanceV);

    const packsRub = {
      1000: sellerPriceToRub(seller.packs[1000], seller.currency),
      2800: sellerPriceToRub(seller.packs[2800], seller.currency),
      5000: sellerPriceToRub(seller.packs[5000], seller.currency),
      13500: sellerPriceToRub(seller.packs[13500], seller.currency)
    };
    const crewRub = sellerPriceToRub(seller.crew, seller.currency);
    const gift100Rub = sellerPriceToRub(seller.gift100, seller.currency);

    const pure = solveDpPacksPure(neededV, packsRub);
    let best = { ...pure, usedCrew: false, crewRub: 0 };

    if (includeCrew && neededV > 0 && crewRub > 0) {
      const remNeeded = Math.max(0, neededV - 1000);
      const withCrewRem = solveDpPacksPure(remNeeded, packsRub);
      const totalWithCrewRub = crewRub + withCrewRem.totalRub;
      if (totalWithCrewRub <= pure.totalRub + 1e-4) {
        best = {
          totalRub: totalWithCrewRub,
          totalV: 1000 + withCrewRem.totalV,
          leftoverV: Math.max(0, 1000 + withCrewRem.totalV - neededV),
          counts: withCrewRem.counts,
          usedCrew: true,
          crewRub
        };
      }
    }

    // Gift purchase compares buying the net items directly as gifts
    const giftRub = netCartV > 0 ? (netCartV / 100) * gift100Rub : 0;
    const diffRub = giftRub - best.totalRub; // > 0 means packs cheaper, < 0 means gift cheaper

    return {
      cartTotalV,
      netCartV,
      neededV,
      best,
      giftRub,
      diffRub,
      packsBetter: diffRub >= 0,
      savingsRub: Math.abs(diffRub),
      savingsTry: rubToTry(Math.abs(diffRub))
    };
  }

  // ---------------------------------------------------------------------------
  // Ownership, Cart & Wishlist Helpers
  // ---------------------------------------------------------------------------

  function isCosmeticOwned(cid) {
    if (!cid) return false;
    return state.locker.has(cid) || state.locker.has(cid.toLowerCase());
  }

  function isShopItemOwned(item) {
    if (!item) return false;
    const ids = item.cosmetic_ids && item.cosmetic_ids.length ? item.cosmetic_ids : [item.cosmetic_id || item.id];
    return ids.length > 0 && ids.every((cid) => isCosmeticOwned(cid));
  }

  function toggleLockerIds(ids, forceState) {
    let changed = 0;
    for (const cid of ids) {
      if (!cid) continue;
      const exists = state.locker.has(cid);
      const target = typeof forceState === 'boolean' ? forceState : !exists;
      if (target && !exists) {
        state.locker.add(cid);
        changed++;
      } else if (!target && exists) {
        state.locker.delete(cid);
        changed++;
      }
    }
    if (changed > 0) {
      saveUserState();
    }
    return changed;
  }

  function isInCart(itemId) {
    return state.cart.some((c) => c.id === itemId);
  }

  function toggleCartItem(item) {
    const idx = state.cart.findIndex((c) => c.id === item.id);
    if (idx >= 0) {
      state.cart.splice(idx, 1);
      showToast(`Убрано из корзины: ${item.name}`);
    } else {
      state.cart.push({
        id: item.id,
        name: item.name,
        final_price: item.final_price,
        tile: item.tile || '',
        fallback_icon: item.fallback_icon || item.image || ''
      });
      showToast(`Добавлено в корзину: ${item.name}`);
    }
    saveUserState();
    updateBadges();
    if (state.activeTab === 'shop') renderShop();
    if (state.activeTab === 'cart') renderCart();
  }

  function isInWishlist(id) {
    const low = String(id || '').toLowerCase();
    return state.wishlist.some((w) => String(w.id || '').toLowerCase() === low);
  }

  function toggleWishlistItem(entry) {
    const low = String(entry.id || '').toLowerCase();
    const idx = state.wishlist.findIndex((w) => String(w.id || '').toLowerCase() === low);
    if (idx >= 0) {
      state.wishlist.splice(idx, 1);
      showToast(`Удалено из вишлиста: ${entry.name}`);
    } else {
      state.wishlist.push({
        id: entry.id,
        name: entry.name,
        image: entry.image || entry.fallback_icon || entry.tile || '',
        fngg_id: entry.fngg_id || '',
        rarity: entry.rarity || 'rare'
      });
      showToast(`⭐ В вишлисте: ${entry.name}`);
    }
    saveUserState();
    updateBadges();
    renderWishlistMatchBanner();
    if (state.activeTab === 'wishlist') renderWishlistTab();
  }

  function findWishlistShopMatches() {
    if (!state.shopData || !state.wishlist.length) return [];
    const wishIds = new Set(state.wishlist.map((w) => String(w.id || '').toLowerCase()));
    const wishNames = state.wishlist.map((w) => String(w.name || '').toLowerCase()).filter(Boolean);
    const hits = [];
    const seen = new Set();

    for (const item of state.shopData.items || []) {
      const ids = [item.id, item.cosmetic_id, ...(item.cosmetic_ids || [])].map((x) => String(x || '').toLowerCase());
      const nameL = String(item.name || '').toLowerCase();
      const matched = ids.some((id) => wishIds.has(id)) || wishNames.some((wn) => wn === nameL);
      if (matched && !seen.has(item.id)) {
        seen.add(item.id);
        hits.push(item);
      }
    }
    return hits;
  }

  function updateBadges() {
    const cartCount = state.cart.length;
    const wishHits = findWishlistShopMatches().length;
    const wishCount = wishHits > 0 ? wishHits : state.wishlist.length;

    for (const id of ['deskCartCount', 'mobCartCount']) {
      const el = $(id);
      if (!el) continue;
      el.textContent = String(cartCount);
      el.classList.toggle('hidden', cartCount === 0);
    }
    for (const id of ['deskWishCount', 'mobWishCount']) {
      const el = $(id);
      if (!el) continue;
      el.textContent = String(wishCount);
      el.classList.toggle('hidden', wishCount === 0);
    }
  }

  // ---------------------------------------------------------------------------
  // Tab 1: Storefront Rendering (In-Game & Category Modes)
  // ---------------------------------------------------------------------------

  function renderWishlistMatchBanner() {
    const banner = $('wishlistMatchBanner');
    if (!banner) return;
    const hits = findWishlistShopMatches();
    if (!hits.length) {
      banner.classList.add('hidden');
      banner.innerHTML = '';
      return;
    }
    banner.classList.remove('hidden');
    banner.innerHTML = `
      <div class="wish-banner-title">⭐ СНАЙПЕР ВИШЛИСТА: ${hits.length} совпад. сегодня в магазине!</div>
      <div class="wish-banner-chips">
        ${hits.map((it) => `
          <button class="wish-hit-chip" type="button" data-open-shop="${escHtml(it.id)}">
            🎯 ${escHtml(it.name)} — ${fmtNum(it.final_price)} V
          </button>
        `).join('')}
      </div>
    `;
  }

  function renderShopCardHtml(item) {
    const owned = isShopItemOwned(item);
    const inCart = isInCart(item.id);
    const imgSrc = item.tile || item.fallback_icon || '';

    const tlBadges = [];
    if (item.discount_v > 0) {
      tlBadges.push(`<span class="badge-discount">СКИДКА: ${fmtNum(item.discount_v)} В-БАКСОВ</span>`);
    }
    if (!item.is_debut && item.days_absent && item.days_absent >= 100) {
      tlBadges.push(`<span class="badge-rare">⚡ ${item.days_absent} ДН.</span>`);
    }
    if (owned) {
      tlBadges.push('<span class="badge-owned">✓ В шкафчике</span>');
    }

    const oldPriceHtml = item.regular_price > item.final_price
      ? `<span class="price-old">${fmtNum(item.regular_price)}</span>`
      : '';

    const outDateHtml = item.out_date
      ? `<span class="out-date ${item.leaving_soon ? 'leaving-soon' : ''}">${escHtml(item.out_date)}</span>`
      : '';

    return `
      <article class="shop-card ${item.is_bundle ? 'is-bundle' : ''}" data-open-shop="${escHtml(item.id)}">
        <img src="${escHtml(imgSrc)}" alt="${escHtml(item.name)}" loading="lazy" decoding="async">
        <div class="card-shade"></div>
        ${tlBadges.length ? `<div class="card-badges-tl">${tlBadges.join('')}</div>` : ''}
        ${item.is_debut ? '<div class="ribbon-new">NEW!</div>' : ''}
        <div class="card-info">
          <div class="card-name">${escHtml(item.name)}</div>
          <div class="card-price-row">
            <span class="price-final"><span class="vbuck-dot">V</span>${fmtNum(item.final_price)}</span>
            ${oldPriceHtml}
            ${outDateHtml}
          </div>
        </div>
        <button class="card-quick-cart ${inCart ? 'in-cart' : ''}" type="button" data-quick-cart="${escHtml(item.id)}" title="Добавить в корзину">
          ${inCart ? '✓🛍' : '+🛍'}
        </button>
      </article>
    `;
  }

  function getFilteredShopItems() {
    if (!state.shopData || !state.shopData.items) return [];
    const q = state.shopSearch.trim().toLowerCase();
    return state.shopData.items.filter((it) => {
      if (!state.showExtras && it.is_extra) return false;
      if (state.newOnly && !it.is_debut && !(it.days_absent && it.days_absent >= 100)) return false;
      if (q) {
        const hay = `${it.name} ${it.en_name || ''} ${it.set || ''} ${it.section_name || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function sortCategoryItems(list) {
    return list.slice().sort((a, b) => {
      if (state.categorySort === 'price') {
        if (b.final_price !== a.final_price) return b.final_price - a.final_price;
        if (a.group_rank !== b.group_rank) return a.group_rank - b.group_rank;
        return a.name.localeCompare(b.name, 'ru');
      }
      // Strict default: (group_rank, -finalPrice, name)
      if (a.group_rank !== b.group_rank) return a.group_rank - b.group_rank;
      if (b.final_price !== a.final_price) return b.final_price - a.final_price;
      return a.name.localeCompare(b.name, 'ru');
    });
  }

  function renderShop() {
    const container = $('shopContainer');
    if (!container) return;

    if (!state.shopData || !state.shopData.items || !state.shopData.items.length) {
      container.innerHTML = '<div class="empty-state">Данные магазина ещё не собраны. Запустите GitHub Actions workflow «Daily Fortnite Shop Hub».</div>';
      return;
    }

    const filtered = getFilteredShopItems();
    const filteredIds = new Set(filtered.map((x) => x.id));

    if (!filtered.length) {
      container.innerHTML = '<div class="empty-state">Ничего не найдено по выбранным фильтрам.</div>';
      return;
    }

    if (state.shopMode === 'ingame') {
      const blocks = [];
      for (const sec of state.shopData.sections || []) {
        if (!state.showExtras && sec.is_extra) continue;
        const secItems = (sec.item_ids || [])
          .filter((id) => filteredIds.has(id))
          .map((id) => state.shopById.get(id))
          .filter(Boolean);
        if (!secItems.length) continue;

        const c1 = sec.c1 || '#1e3a6e';
        const c2 = sec.c2 || '#102040';
        blocks.push(`
          <section class="shop-section" style="background: linear-gradient(135deg, ${escHtml(c1)}, ${escHtml(c2)});">
            <div class="section-head">
              <h2 class="section-title">${escHtml(sec.name)}</h2>
              <span class="section-count">${secItems.length}</span>
            </div>
            <div class="shop-grid">
              ${secItems.map(renderShopCardHtml).join('')}
            </div>
          </section>
        `);
      }
      container.innerHTML = blocks.join('') || '<div class="empty-state">Нет активных секций.</div>';
      return;
    }

    // Category Mode
    const cat = state.activeCategory;
    if (cat === 'new') {
      // Split into 5 structured subsections
      const debuts = sortCategoryItems(filtered.filter((it) => it.is_debut));
      const legendaryReturns = sortCategoryItems(filtered.filter((it) => !it.is_debut && (it.days_absent || 0) >= 300));
      const rareReturns = sortCategoryItems(filtered.filter((it) => !it.is_debut && (it.days_absent || 0) >= 100 && (it.days_absent || 0) < 300));
      const freshBundles = sortCategoryItems(filtered.filter((it) => it.is_bundle));
      const discounts = sortCategoryItems(filtered.filter((it) => it.discount_v > 0));

      const subGroups = [
        { title: '★ Абсолютные новинки (Дебют)', list: debuts },
        { title: '⚡ Легендарные возвраты (300+ дн.)', list: legendaryReturns },
        { title: '🔥 Редкие возвраты (100–299 дн.)', list: rareReturns },
        { title: '📦 Наборы дня', list: freshBundles },
        { title: '💸 Выгодные скидки', list: discounts }
      ];

      const htmlParts = subGroups
        .filter((g) => g.list.length > 0)
        .map((g) => `
          <div class="cat-subsection">
            <h3 class="cat-sub-title">${g.title} <span class="section-count">${g.list.length}</span></h3>
            <div class="shop-grid">${g.list.map(renderShopCardHtml).join('')}</div>
          </div>
        `);

      container.innerHTML = htmlParts.join('') || '<div class="empty-state">В разделе новинок сегодня пусто.</div>';
      return;
    }

    let list = filtered;
    if (cat === 'bundle') list = filtered.filter((it) => it.is_bundle);
    else if (cat !== 'all') list = filtered.filter((it) => !it.is_bundle && it.type === cat);

    list = sortCategoryItems(list);
    if (!list.length) {
      container.innerHTML = '<div class="empty-state">В этой категории сегодня нет товаров.</div>';
      return;
    }

    container.innerHTML = `<div class="shop-grid">${list.map(renderShopCardHtml).join('')}</div>`;
  }

  // ---------------------------------------------------------------------------
  // Tab 2: Cart & DP Optimizer
  // ---------------------------------------------------------------------------

  function populateSellerDropdown() {
    const sel = $('cartSellerSelect');
    if (!sel) return;
    const sellers = getAllSellers();
    sel.innerHTML = sellers.map((s) => (
      `<option value="${escHtml(s.id)}" ${s.id === state.selectedSellerId ? 'selected' : ''}>${escHtml(s.name)}</option>`
    )).join('');
  }

  function renderCart() {
    populateSellerDropdown();
    const listEl = $('cartItemsList');
    const dpEl = $('dpResultBox');
    if (!listEl || !dpEl) return;

    $('cartBalance').value = state.cartBalance;
    $('cartOwnedDiscount').value = state.cartOwnedDiscount;
    $('cartIncludeCrew').checked = state.cartIncludeCrew;

    if (!state.cart.length) {
      listEl.innerHTML = '<div class="empty-state">Корзина пуста. Нажмите «+🛍» на любой карточке магазина.</div>';
      dpEl.innerHTML = '<div class="muted-line">Добавьте товары в корзину, чтобы рассчитать оптимальные паки V-Bucks.</div>';
      return;
    }

    const totalV = state.cart.reduce((sum, it) => sum + (Number(it.final_price) || 0), 0);

    listEl.innerHTML = state.cart.map((it) => `
      <div class="cart-row">
        <img src="${escHtml(it.tile || it.fallback_icon || '')}" alt="" loading="lazy">
        <div class="cart-row-info">
          <div class="cart-row-name">${escHtml(it.name)}</div>
          <div class="cart-row-price">${fmtNum(it.final_price)} V-Bucks</div>
        </div>
        <button class="btn btn-ghost" type="button" data-remove-cart="${escHtml(it.id)}">✕</button>
      </div>
    `).join('') + `<div class="muted-line" style="margin-top:8px;">Итого в корзине: <strong>${fmtNum(totalV)} V-Bucks</strong></div>`;

    const seller = getActiveSeller();
    const res = optimizeVBucksPurchase(
      totalV,
      state.cartBalance,
      state.cartOwnedDiscount,
      seller,
      state.cartIncludeCrew
    );

    const packLines = [];
    if (res.best.usedCrew) {
      packLines.push(`👑 Отряд Fortnite (+1 000 V) — ${fmtNum(res.best.crewRub)} ₽`);
    }
    for (const size of [13500, 5000, 2800, 1000]) {
      const cnt = res.best.counts[size];
      if (cnt > 0) {
        packLines.push(`💎 ${cnt} × ${fmtNum(size)} V`);
      }
    }

    const bestTry = rubToTry(res.best.totalRub);
    const giftTry = rubToTry(res.giftRub);

    dpEl.innerHTML = `
      <div class="dp-grid">
        <div class="stat-box">
          <div class="stat-box-label">Нужно докупить</div>
          <div class="stat-box-val">${fmtNum(res.neededV)} V</div>
        </div>
        <div class="stat-box">
          <div class="stat-box-label">Оптимально паками</div>
          <div class="stat-box-val">${fmtNum(res.best.totalRub)} ₽</div>
          <div class="stat-box-label">≈ ${fmtNum(bestTry)} ₺ • остаток ${fmtNum(res.best.leftoverV)} V</div>
        </div>
        <div class="stat-box">
          <div class="stat-box-label">Покупка подарком</div>
          <div class="stat-box-val">${fmtNum(res.giftRub)} ₽</div>
          <div class="stat-box-label">≈ ${fmtNum(giftTry)} ₺</div>
        </div>
      </div>
      <div class="muted-line" style="margin-bottom:6px;">
        <strong>Комбинация DP (${escHtml(seller.name)}):</strong>
        ${packLines.length ? packLines.join(' + ') : 'Докупка не требуется — хватает текущего баланса!'}
      </div>
      <div class="dp-verdict">
        ${res.neededV === 0
          ? '✅ Вашего текущего баланса полностью хватает на всю корзину!'
          : (res.packsBetter
            ? `🏆 <strong>Паки выгоднее подарка</strong> на <strong>${fmtNum(res.savingsRub)} ₽</strong> (≈ ${fmtNum(res.savingsTry)} ₺), плюс останется ${fmtNum(res.best.leftoverV)} V на балансе.`
            : `🎁 <strong>Подарок выгоднее паков</strong> на <strong>${fmtNum(res.savingsRub)} ₽</strong> (≈ ${fmtNum(res.savingsTry)} ₺).`)}
      </div>
    `;
  }

  function shareCartToTelegram() {
    if (!state.cart.length) {
      showToast('Корзина пуста');
      return;
    }
    const seller = getActiveSeller();
    const totalV = state.cart.reduce((s, x) => s + (Number(x.final_price) || 0), 0);
    const res = optimizeVBucksPurchase(totalV, state.cartBalance, state.cartOwnedDiscount, seller, state.cartIncludeCrew);
    const lines = [
      '🛍 Моя корзина Fortnite Hub:',
      ...state.cart.map((c) => `• ${c.name} — ${fmtNum(c.final_price)} V`),
      `Итого: ${fmtNum(totalV)} V (к докупке: ${fmtNum(res.neededV)} V)`,
      `Оптимально (${seller.name}): ${fmtNum(res.best.totalRub)} ₽ | Подарком: ${fmtNum(res.giftRub)} ₽`
    ];
    shareTextToTelegram(lines.join('\n'));
  }

  function shareTextToTelegram(text) {
    const shareUrl = `https://t.me/share/url?url=${encodeURIComponent(window.location.href.split('?')[0])}&text=${encodeURIComponent(text)}`;
    if (tg && typeof tg.openTelegramLink === 'function') {
      tg.openTelegramLink(shareUrl);
    } else if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => showToast('Скопировано в буфер обмена'));
    } else {
      window.open(shareUrl, '_blank');
    }
  }

  // ---------------------------------------------------------------------------
  // Tab 3: Safe Locker & Full Cosmetics Encyclopedia (IntersectionObserver 48-card chunks)
  // ---------------------------------------------------------------------------

  async function ensureCosmeticsLoaded() {
    if (state.cosmeticsIndex) return;
    const grid = $('lockerGrid');
    if (grid && !grid.innerHTML) {
      grid.innerHTML = '<div class="loading-state">Загружаем полную энциклопедию предметов...</div>';
    }
    try {
      const resp = await fetch('cosmetics_index.json');
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const data = await resp.json();
      state.cosmeticsIndex = data;
      state.cosmeticsById.clear();
      for (const item of data.items || []) {
        state.cosmeticsById.set(item.i, item);
        state.cosmeticsById.set(item.i.toLowerCase(), item);
      }
      populateBpSeasonSelect();
    } catch (_) {
      state.cosmeticsIndex = { items: [], sets: [], count: 0 };
      populateBpSeasonSelect();
    }
  }

  function populateBpSeasonSelect() {
    const sel = $('bpSeasonSelect');
    if (!sel) return;
    const bpCounts = new Map();
    for (const it of (state.cosmeticsIndex && state.cosmeticsIndex.items) || []) {
      if (it.src === 'bp' && it.se) {
        bpCounts.set(it.se, (bpCounts.get(it.se) || 0) + 1);
      }
    }
    const seasons = [...CANONICAL_BP_SEASONS];
    for (const s of bpCounts.keys()) {
      if (!seasons.includes(s)) seasons.push(s);
    }
    sel.innerHTML = seasons.map((se) => {
      const cnt = bpCounts.get(se) || 0;
      const suffix = cnt > 0 ? ` (${cnt} предм.)` : '';
      return `<option value="${escHtml(se)}">БП ${escHtml(se)}${suffix}</option>`;
    }).join('');
  }

  function getSellerRubPer100V(seller) {
    const p13500 = sellerPriceToRub(seller.packs[13500], seller.currency);
    const p1000 = sellerPriceToRub(seller.packs[1000], seller.currency);
    if (p13500 > 0) return p13500 / 135;
    if (p1000 > 0) return p1000 / 10;
    return 50;
  }

  function computeLockerValuation() {
    let totalOwned = 0;
    let shopVBucks = 0;
    let bpCount = 0;
    let crewCount = 0;
    let packCount = 0;
    let exclCount = 0;

    for (const cid of state.locker) {
      totalOwned++;
      const meta = state.cosmeticsById.get(cid) || state.cosmeticsById.get(cid.toLowerCase());
      if (!meta) continue;
      if (meta.src === 'bp') { bpCount++; continue; }
      if (meta.src === 'crew') { crewCount++; continue; }
      if (meta.src === 'pack') { packCount++; continue; }
      if (meta.src === 'excl') { exclCount++; continue; }

      const exactPrice = Number(meta.p) || 0;
      if (exactPrice > 0) {
        shopVBucks += exactPrice;
      } else {
        shopVBucks += RARITY_FALLBACK_PRICE[meta.r] || 800;
      }
    }

    const seller = getActiveSeller();
    const rubPer100 = getSellerRubPer100V(seller);
    const totalRub = (shopVBucks / 100) * rubPer100;
    const totalTry = rubToTry(totalRub);

    return {
      totalOwned,
      shopVBucks,
      totalRub,
      totalTry,
      bpCount,
      crewCount,
      packCount,
      exclCount,
      sellerName: seller.name
    };
  }

  function renderLockerSummary() {
    const box = $('lockerSummary');
    if (!box) return;
    const v = computeLockerValuation();
    box.innerHTML = `
      <div class="stat-box">
        <div class="stat-box-label">Предметов в шкафчике</div>
        <div class="stat-box-val">${fmtNum(v.totalOwned)}</div>
      </div>
      <div class="stat-box">
        <div class="stat-box-label">Магазинные (V-Bucks)</div>
        <div class="stat-box-val">${fmtNum(v.shopVBucks)} V</div>
      </div>
      <div class="stat-box">
        <div class="stat-box-label">Оценка в ₽ (${escHtml(v.sellerName)})</div>
        <div class="stat-box-val">${fmtNum(v.totalRub)} ₽</div>
      </div>
      <div class="stat-box">
        <div class="stat-box-label">Оценка в ₺ (TRY)</div>
        <div class="stat-box-val">${fmtNum(v.totalTry)} ₺</div>
      </div>
      <div class="stat-box">
        <div class="stat-box-label">Не из магазина (не накручивают цену)</div>
        <div class="stat-box-val" style="font-size:13px;">БП: ${v.bpCount} • Отряд: ${v.crewCount} • Паки: ${v.packCount} • Экскл: ${v.exclCount}</div>
      </div>
    `;
  }

  function filterLockerCatalog() {
    const items = (state.cosmeticsIndex && state.cosmeticsIndex.items) || [];
    const q = ($('lockerSearch')?.value || '').trim().toLowerCase();
    const t = $('lockerTypeFilter')?.value || 'all';
    const src = $('lockerSourceFilter')?.value || 'all';
    const rar = $('lockerRarityFilter')?.value || 'all';

    state.lockerFiltered = items.filter((it) => {
      if (state.lockerOnlyOwned && !isCosmeticOwned(it.i)) return false;
      if (t !== 'all' && it.t !== t) return false;
      if (src !== 'all' && it.src !== src) return false;
      if (rar !== 'all' && it.r !== rar) return false;
      if (q) {
        const hay = `${it.n} ${it.st || ''} ${it.se || ''} ${it.i}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const countLine = $('lockerCountLine');
    if (countLine) {
      countLine.textContent = `Найдено: ${fmtNum(state.lockerFiltered.length)} из ${fmtNum(items.length)} предметов`;
    }

    const grid = $('lockerGrid');
    if (grid) grid.innerHTML = '';
    state.lockerRenderedCount = 0;
    appendLockerChunk(48);
  }

  function createCatalogCardNode(it) {
    const owned = isCosmeticOwned(it.i);
    const card = document.createElement('article');
    card.className = 'cat-card' + (owned ? ' owned' : '');
    card.dataset.cosmeticId = it.i;

    const priceLabel = it.src === 'shop'
      ? (it.p > 0 ? `${fmtNum(it.p)} V` : 'Магазин')
      : (SRC_LABELS[it.src] || it.src);

    card.innerHTML = `
      <div class="cat-thumb">
        ${it.img ? `<img src="${escHtml(it.img)}" alt="${escHtml(it.n)}" loading="lazy" decoding="async">` : ''}
        ${owned ? '<div class="card-badges-tl"><span class="badge-owned">✓ Мой</span></div>' : ''}
      </div>
      <div class="cat-meta">
        <div class="cat-name">${escHtml(it.n)}</div>
        <div class="cat-sub">
          <span>${escHtml(priceLabel)}</span>
          <span class="src-pill ${escHtml(it.src)}">${escHtml(it.se || TYPE_LABELS[it.t] || it.t)}</span>
        </div>
      </div>
    `;
    return card;
  }

  function appendLockerChunk(batchSize) {
    const grid = $('lockerGrid');
    if (!grid) return;
    const total = state.lockerFiltered.length;
    if (total === 0) {
      grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1;">Предметы не найдены.</div>';
      return;
    }
    if (state.lockerRenderedCount >= total) return;

    const end = Math.min(total, state.lockerRenderedCount + batchSize);
    const frag = document.createDocumentFragment();
    for (let i = state.lockerRenderedCount; i < end; i++) {
      frag.appendChild(createCatalogCardNode(state.lockerFiltered[i]));
    }
    grid.appendChild(frag);
    state.lockerRenderedCount = end;
  }

  function initLockerObserver() {
    const sentinel = $('lockerSentinel');
    if (!sentinel || !('IntersectionObserver' in window)) return;
    if (state.lockerObserver) state.lockerObserver.disconnect();
    state.lockerObserver = new IntersectionObserver((entries) => {
      if (state.activeTab === 'locker' && entries.some((e) => e.isIntersecting)) {
        appendLockerChunk(48);
      }
    }, { rootMargin: '280px' });
    state.lockerObserver.observe(sentinel);
  }

  async function addFullBattlePassSeason() {
    await ensureCosmeticsLoaded();
    const season = $('bpSeasonSelect')?.value;
    if (!season) return;
    const items = (state.cosmeticsIndex && state.cosmeticsIndex.items) || [];
    const bpIds = items.filter((it) => it.src === 'bp' && it.se === season).map((it) => it.i);
    if (!bpIds.length) {
      showToast(`Нет предметов БП для ${season} в текущей базе`);
      return;
    }
    const added = toggleLockerIds(bpIds, true);
    renderLockerSummary();
    filterLockerCatalog();
    showToast(`Добавлен БП ${season}: +${added} новых (всего ${bpIds.length})`);
  }

  function addFullSetToLocker(setName) {
    if (!setName || !state.cosmeticsIndex) return;
    const ids = (state.cosmeticsIndex.items || [])
      .filter((it) => it.st === setName)
      .map((it) => it.i);
    if (!ids.length) {
      showToast('Комплект не найден в энциклопедии');
      return;
    }
    const added = toggleLockerIds(ids, true);
    renderLockerSummary();
    if (state.activeTab === 'shop') renderShop();
    if (state.activeTab === 'locker') filterLockerCatalog();
    showToast(`Комплект «${setName}»: +${added} в шкафчик (всего ${ids.length})`);
  }

  // ---------------------------------------------------------------------------
  // Tab 4: Wishlist Sniper
  // ---------------------------------------------------------------------------

  function renderWishlistTab() {
    const matchesBox = $('wishActiveMatches');
    const grid = $('wishlistGrid');
    if (!matchesBox || !grid) return;

    const hits = findWishlistShopMatches();
    if (hits.length) {
      matchesBox.innerHTML = `
        <div class="wish-banner" style="margin-bottom:14px;">
          <div class="wish-banner-title">🎯 СЕЙЧАС В ПРОДАЖЕ (${hits.length})</div>
          <div class="shop-grid" style="margin-top:8px;">
            ${hits.map(renderShopCardHtml).join('')}
          </div>
        </div>
      `;
    } else {
      matchesBox.innerHTML = '';
    }

    if (!state.wishlist.length) {
      grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1;">Вишлист пуст. Откройте любой предмет в магазине или энциклопедии и нажмите «⭐ В вишлист».</div>';
      return;
    }

    grid.innerHTML = state.wishlist.map((w) => `
      <article class="cat-card" data-open-wish="${escHtml(w.id)}">
        <div class="cat-thumb">
          ${w.image ? `<img src="${escHtml(w.image)}" alt="${escHtml(w.name)}" loading="lazy" decoding="async">` : ''}
        </div>
        <div class="cat-meta">
          <div class="cat-name">${escHtml(w.name)}</div>
          <div class="cat-sub">
            <span>${escHtml(w.id)}</span>
            <button class="btn btn-ghost" style="padding:2px 6px;font-size:11px;" type="button" data-remove-wish="${escHtml(w.id)}">✕</button>
          </div>
        </div>
      </article>
    `).join('');
  }

  function exportWishlistJson() {
    const payload = {
      items: state.wishlist.map((w) => ({ id: w.id, name: w.name }))
    };
    const jsonStr = JSON.stringify(payload, null, 2);
    downloadJsonFile('wishlist.json', jsonStr);
  }

  function downloadJsonFile(filename, jsonStr) {
    try {
      const blob = new Blob([jsonStr], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast(`Файл ${filename} сохранён`);
    } catch (_) {
      if (navigator.clipboard) {
        navigator.clipboard.writeText(jsonStr).then(() => showToast(`${filename} скопирован в буфер`));
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Tab 5: More (Upcoming, Archive, Live Player Stats, Sellers / Rates / Backup)
  // ---------------------------------------------------------------------------

  async function loadUpcoming() {
    if (!state.upcomingData) {
      try {
        const resp = await fetch('upcoming_data.json');
        if (resp.ok) state.upcomingData = await resp.json();
      } catch (_) {
        state.upcomingData = { items: [], build: '' };
      }
    }
    renderUpcoming();
  }

  function renderUpcoming() {
    const badge = $('upcomingBuildBadge');
    const grid = $('upcomingGrid');
    if (!grid) return;
    const data = state.upcomingData || { items: [], build: '' };
    if (badge) badge.textContent = data.build ? `Патч ${data.build} (${data.items.length})` : `Новинки (${data.items.length})`;

    const q = ($('upcomingSearch')?.value || '').trim().toLowerCase();
    const list = (data.items || []).filter((it) => !q || `${it.name} ${it.set || ''}`.toLowerCase().includes(q));
    if (!list.length) {
      grid.innerHTML = '<div class="empty-state" style="grid-column:1/-1;">Новинок патча пока нет.</div>';
      return;
    }

    grid.innerHTML = list.map((it) => `
      <article class="cat-card" data-open-upcoming="${escHtml(it.id)}">
        <div class="cat-thumb">
          ${it.image ? `<img src="${escHtml(it.image)}" alt="${escHtml(it.name)}" loading="lazy" decoding="async">` : ''}
        </div>
        <div class="cat-meta">
          <div class="cat-name">${escHtml(it.name)}</div>
          <div class="cat-sub">
            <span>${escHtml(TYPE_LABELS[it.type] || it.type_display || it.type)}</span>
            <span class="src-pill">${escHtml(it.rarity)}</span>
          </div>
        </div>
      </article>
    `).join('');
  }

  async function loadArchiveIndex(preferredDate) {
    if (!state.archiveDates.length) {
      try {
        const resp = await fetch('archive/index.json');
        if (resp.ok) {
          const data = await resp.json();
          state.archiveDates = data.dates || [];
        }
      } catch (_) {
        state.archiveDates = [];
      }
    }
    const bar = $('archiveDateBar');
    if (!bar) return;
    if (!state.archiveDates.length) {
      bar.innerHTML = '';
      $('archiveContent').innerHTML = '<div class="empty-state">Архив начнёт наполняться после первого ежедневного запуска.</div>';
      return;
    }

    const targetDate = preferredDate && state.archiveDates.includes(preferredDate)
      ? preferredDate
      : (state.activeArchiveDate || state.archiveDates[0]);

    state.activeArchiveDate = targetDate;
    bar.innerHTML = state.archiveDates.map((d) => `
      <button class="cat-pill ${d === targetDate ? 'active' : ''}" type="button" data-archive-date="${escHtml(d)}">${escHtml(d)}</button>
    `).join('');
    await renderArchiveDate(targetDate);
  }

  async function renderArchiveDate(dateStr) {
    const content = $('archiveContent');
    if (!content) return;
    content.innerHTML = '<div class="loading-state">Загружаем ротацию за ' + escHtml(dateStr) + '...</div>';

    let snap = state.archiveCache.get(dateStr);
    if (!snap) {
      try {
        const resp = await fetch(`archive/${dateStr}.json`);
        if (resp.ok) {
          snap = await resp.json();
          state.archiveCache.set(dateStr, snap);
        }
      } catch (_) {}
    }

    if (!snap || !snap.items || !snap.items.length) {
      content.innerHTML = '<div class="empty-state">Не удалось загрузить архив за ' + escHtml(dateStr) + '.</div>';
      return;
    }

    const st = snap.stats || {};
    content.innerHTML = `
      <div class="muted-line">Ротация <strong>${escHtml(dateStr)}</strong> • Предложений: ${st.main_total || snap.items.length} • Дебютов: ${st.debuts || 0} • Редких: ${st.rare_returns || 0}</div>
      <div class="catalog-grid">
        ${snap.items.filter((x) => !x.is_extra).map((it) => `
          <article class="cat-card" data-open-archive="${escHtml(dateStr)}|${escHtml(it.id)}">
            <div class="cat-thumb">
              ${it.image ? `<img src="${escHtml(it.image)}" alt="${escHtml(it.name)}" loading="lazy" decoding="async">` : ''}
              ${it.is_debut ? '<div class="ribbon-new">NEW!</div>' : ''}
            </div>
            <div class="cat-meta">
              <div class="cat-name">${escHtml(it.name)}</div>
              <div class="cat-sub">
                <span>${fmtNum(it.final_price)} V</span>
                <span>${it.days_absent ? `⚡ ${it.days_absent} дн.` : escHtml(it.section_name || '')}</span>
              </div>
            </div>
          </article>
        `).join('')}
      </div>
    `;
  }

  async function fetchLivePlayerStats(silent) {
    const box = $('statsResult');
    const nick = (state.statsConfig.nick || '').trim();
    const apiKey = (state.statsConfig.apiKey || '').trim();

    if ($('statsNickInput')) $('statsNickInput').value = nick;
    if ($('statsApiKeyInput')) $('statsApiKeyInput').value = apiKey;

    if (!nick || !apiKey) {
      if (box) {
        box.innerHTML = '<div class="empty-state">Укажите Epic Games ник и бесплатный ключ fortnite-api.com выше — они сохранятся в CloudStorage и будут загружаться автоматически.</div>';
      }
      return;
    }

    if (box && !silent) {
      box.innerHTML = '<div class="loading-state">Загружаем статистику ' + escHtml(nick) + '...</div>';
    }

    try {
      const url = `https://fortnite-api.com/v2/stats/br/v2?name=${encodeURIComponent(nick)}`;
      const resp = await fetch(url, {
        headers: { Authorization: apiKey }
      });
      const json = await resp.json();

      if (!resp.ok || !json.data) {
        let reason = json.error || `Ошибка HTTP ${resp.status}`;
        if (resp.status === 401) reason = 'Неверный API-ключ fortnite-api.com.';
        if (resp.status === 403) reason = 'Статистика аккаунта скрыта в настройках приватности Fortnite.';
        if (resp.status === 404) reason = 'Игрок с таким ником не найден.';
        if (box) box.innerHTML = `<div class="empty-state">⚠ ${escHtml(reason)}</div>`;
        return;
      }

      state.statsCache = json.data;
      renderPlayerStatsData(json.data);
    } catch (_) {
      if (box) box.innerHTML = '<div class="empty-state">Не удалось подключиться к fortnite-api.com.</div>';
    }
  }

  function renderPlayerStatsData(d) {
    const box = $('statsResult');
    if (!box || !d) return;
    const all = (d.stats && d.stats.all && d.stats.all.overall) || {};
    const bp = d.battlePass || {};
    const hours = Math.round((Number(all.minutesPlayed) || 0) / 60);

    const modes = [
      { key: 'solo', label: '👤 Solo' },
      { key: 'duo', label: '👥 Duo' },
      { key: 'squad', label: '👨‍👩‍👧‍👦 Squad' }
    ];

    box.innerHTML = `
      <div class="card-panel">
        <h3 class="sub-heading">🎮 ${escHtml((d.account && d.account.name) || state.statsConfig.nick)}</h3>
        <div class="dp-grid">
          <div class="stat-box"><div class="stat-box-label">Уровень БП</div><div class="stat-box-val">${fmtNum(bp.level || 0)}</div></div>
          <div class="stat-box"><div class="stat-box-label">Победы</div><div class="stat-box-val">${fmtNum(all.wins || 0)}</div></div>
          <div class="stat-box"><div class="stat-box-label">K/D</div><div class="stat-box-val">${Number(all.kd || 0).toFixed(2)}</div></div>
          <div class="stat-box"><div class="stat-box-label">Винрейт</div><div class="stat-box-val">${Number(all.winRate || 0).toFixed(1)}%</div></div>
          <div class="stat-box"><div class="stat-box-label">Часов в игре</div><div class="stat-box-val">${fmtNum(hours)} ч</div></div>
          <div class="stat-box"><div class="stat-box-label">Матчей / Киллов</div><div class="stat-box-val" style="font-size:14px;">${fmtNum(all.matches || 0)} / ${fmtNum(all.kills || 0)}</div></div>
        </div>
        <div class="stats-modes-grid">
          ${modes.map((m) => {
            const ms = (d.stats && d.stats.all && d.stats.all[m.key]) || {};
            return `
              <div class="stat-box">
                <div class="sub-heading" style="margin-bottom:6px;">${m.label}</div>
                <div class="muted-line" style="margin:0;">
                  Победы: <strong>${fmtNum(ms.wins || 0)}</strong> • K/D: <strong>${Number(ms.kd || 0).toFixed(2)}</strong><br>
                  Винрейт: <strong>${Number(ms.winRate || 0).toFixed(1)}%</strong> • Матчи: ${fmtNum(ms.matches || 0)}
                </div>
              </div>
            `;
          }).join('')}
        </div>
      </div>
    `;
  }

  function renderSettingsSubtab() {
    const ratesBox = $('ratesDisplay');
    if (ratesBox) {
      ratesBox.innerHTML = `
        <div class="stat-box"><div class="stat-box-label">USD → RUB</div><div class="stat-box-val">${Number(state.rates.USD_RUB).toFixed(2)} ₽</div></div>
        <div class="stat-box"><div class="stat-box-label">USD → TRY</div><div class="stat-box-val">${Number(state.rates.USD_TRY).toFixed(2)} ₺</div></div>
        <div class="stat-box"><div class="stat-box-label">TRY → RUB</div><div class="stat-box-val">${Number(state.rates.TRY_RUB).toFixed(2)} ₽</div></div>
      `;
    }

    const list = $('sellersList');
    if (list) {
      const sellers = getAllSellers();
      list.innerHTML = sellers.map((s) => {
        const cur = s.currency === 'TRY' ? '₺' : '₽';
        return `
          <div class="seller-item">
            <div>
              <strong>${escHtml(s.name)}</strong>
              <div class="panel-subtitle">1000V: ${s.packs[1000]}${cur} • 2800V: ${s.packs[2800]}${cur} • 5000V: ${s.packs[5000]}${cur} • 13500V: ${s.packs[13500]}${cur} • Подарок/100V: ${s.gift100}${cur}</div>
            </div>
            ${s.builtin ? '<span class="src-pill">Базовый</span>' : `<button class="btn btn-danger" type="button" data-del-seller="${escHtml(s.id)}">Удалить</button>`}
          </div>
        `;
      }).join('');
    }
  }

  function exportFullBackup() {
    const backup = {
      version: 1,
      exportedAt: new Date().toISOString(),
      locker: Array.from(state.locker),
      wishlist: state.wishlist,
      cart: state.cart,
      customSellers: state.customSellers,
      selectedSellerId: state.selectedSellerId,
      statsConfig: state.statsConfig
    };
    downloadJsonFile(`fortnite_hub_backup_${new Date().toISOString().slice(0, 10)}.json`, JSON.stringify(backup, null, 2));
  }

  function importFullBackup(file) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const data = JSON.parse(String(reader.result || '{}'));
        if (Array.isArray(data.locker)) state.locker = new Set(data.locker);
        if (Array.isArray(data.wishlist)) state.wishlist = data.wishlist;
        if (Array.isArray(data.cart)) state.cart = data.cart;
        if (Array.isArray(data.customSellers)) state.customSellers = data.customSellers;
        if (data.selectedSellerId) state.selectedSellerId = data.selectedSellerId;
        if (data.statsConfig && typeof data.statsConfig === 'object') state.statsConfig = data.statsConfig;
        saveUserState();
        updateBadges();
        renderShop();
        renderCart();
        renderLockerSummary();
        renderWishlistTab();
        renderSettingsSubtab();
        showToast('✅ Бэкап успешно восстановлен');
      } catch (_) {
        showToast('Ошибка: некорректный JSON-файл');
      }
    };
    reader.readAsText(file);
  }

  // ---------------------------------------------------------------------------
  // Item Detail Modal + Native HTML5 Video Preview (ZERO YouTube iframe!)
  // ---------------------------------------------------------------------------

  function closeModal() {
    const modal = $('itemModal');
    if (!modal) return;
    // Free any active video decoder immediately
    const vid = modal.querySelector('video');
    if (vid) {
      try {
        vid.pause();
        vid.removeAttribute('src');
        vid.innerHTML = '';
        vid.load();
      } catch (_) {}
    }
    modal.classList.add('hidden');
  }

  function openItemModal(opts) {
    const modal = $('itemModal');
    const body = $('modalBody');
    if (!modal || !body) return;

    const id = opts.cosmetic_id || opts.id;
    const ids = opts.cosmetic_ids && opts.cosmetic_ids.length ? opts.cosmetic_ids : [id];
    const owned = ids.every((cid) => isCosmeticOwned(cid));
    const wished = isInWishlist(id);
    const inShop = state.shopById.has(opts.id);
    const inCart = inShop && isInCart(opts.id);
    const fnggId = opts.fngg_id || '';
    const heroImg = opts.tile || opts.image || opts.fallback_icon || '';

    const historyLine = opts.is_debut
      ? '★ ДЕБЮТ (новинка)'
      : (opts.days_absent
        ? `⚡ Отсутствовал ${opts.days_absent} дн.`
        : (opts.last_seen ? `Посл. раз: ${opts.last_seen}` : '—'));

    const bundleHtml = opts.bundle_items && opts.bundle_items.length
      ? `
        <div class="mini-heading">Состав набора (${opts.bundle_items.length}):</div>
        <div class="bundle-children">
          ${opts.bundle_items.map((bi) => `
            <div class="bundle-child">
              ${bi.image ? `<img src="${escHtml(bi.image)}" alt="" loading="lazy">` : ''}
              <span>${escHtml(bi.name)}</span>
            </div>
          `).join('')}
        </div>
      `
      : '';

    body.innerHTML = `
      ${heroImg ? `<img class="modal-hero" src="${escHtml(heroImg)}" alt="${escHtml(opts.name)}">` : ''}
      <h2 class="panel-title" style="margin-bottom:4px;">${escHtml(opts.name)}</h2>
      ${opts.description ? `<p class="panel-subtitle" style="margin-bottom:10px;">${escHtml(opts.description)}</p>` : ''}

      <div id="modalVideoArea">
        ${fnggId ? `<button id="playVideoPreviewBtn" class="btn btn-primary" type="button" style="width:100%;margin-bottom:10px;">▶ Видео-обзор</button>` : ''}
      </div>

      <div class="modal-meta-grid">
        <div class="stat-box">
          <div class="stat-box-label">Цена</div>
          <div class="stat-box-val">${opts.final_price > 0 ? `${fmtNum(opts.final_price)} V` : (SRC_LABELS[opts.src] || '—')}</div>
        </div>
        <div class="stat-box">
          <div class="stat-box-label">История магазина</div>
          <div class="stat-box-val" style="font-size:14px;">${escHtml(historyLine)}</div>
        </div>
        <div class="stat-box">
          <div class="stat-box-label">Редкость / Серия</div>
          <div class="stat-box-val" style="font-size:14px;">${escHtml(opts.series || opts.rarity || '—')}</div>
        </div>
        <div class="stat-box">
          <div class="stat-box-label">Уходит / Появлений</div>
          <div class="stat-box-val" style="font-size:14px;">${opts.out_date ? `До ${escHtml(opts.out_date)}` : '—'} • ${opts.appearances || 1} раз</div>
        </div>
      </div>

      ${opts.set ? `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;background:var(--surface-2);padding:8px 10px;border-radius:9px;margin-bottom:10px;">
          <span style="font-size:12px;">Комплект: <strong>${escHtml(opts.set)}</strong></span>
          <button id="modalAddSetBtn" class="btn btn-accent" style="padding:5px 9px;font-size:11px;" type="button">+ Весь комплект в шкафчик</button>
        </div>
      ` : ''}

      ${bundleHtml}

      <div class="modal-actions">
        ${inShop ? `<button id="modalCartBtn" class="btn ${inCart ? 'btn-accent' : 'btn-primary'}" type="button">${inCart ? '✓ В корзине' : '+ В корзину'}</button>` : ''}
        <button id="modalLockerBtn" class="btn ${owned ? 'btn-accent' : 'btn-ghost'}" type="button">${owned ? '✓ В шкафчике' : '🎒 Добавить в шкафчик'}</button>
        <button id="modalWishBtn" class="btn ${wished ? 'btn-danger' : 'btn-ghost'}" type="button">${wished ? '★ Убрать из вишлиста' : '⭐ В вишлист'}</button>
      </div>
    `;

    // Bind lazy native HTML5 video preview (strictly fortnite.gg MP4/WebM, zero YouTube)
    const playBtn = $('playVideoPreviewBtn');
    if (playBtn && fnggId) {
      playBtn.addEventListener('click', () => {
        const area = $('modalVideoArea');
        if (!area) return;
        const mp4 = `https://fortnite.gg/img/items/${encodeURIComponent(fnggId)}/vid.mp4`;
        const webm = `https://fortnite.gg/img/items/${encodeURIComponent(fnggId)}/vid.webm`;

        area.innerHTML = '';
        const wrap = document.createElement('div');
        wrap.className = 'modal-video-wrap';
        const video = document.createElement('video');
        video.controls = true;
        video.playsInline = true;
        video.autoplay = true;
        video.loop = true;
        video.muted = false;
        video.setAttribute('referrerpolicy', 'no-referrer');

        const s1 = document.createElement('source');
        s1.src = mp4;
        s1.type = 'video/mp4';

        const s2 = document.createElement('source');
        s2.src = webm;
        s2.type = 'video/webm';

        // If last fallback source fails, cleanly hide video player — zero broken players!
        let videoFailed = false;
        const handleVideoUnavailable = () => {
          if (videoFailed) return;
          videoFailed = true;
          wrap.remove();
          showToast('Видео-превью для этого предмета отсутствует');
        };
        s2.addEventListener('error', handleVideoUnavailable);
        video.addEventListener('error', handleVideoUnavailable);

        video.appendChild(s1);
        video.appendChild(s2);
        wrap.appendChild(video);
        area.appendChild(wrap);

        const playPromise = video.play();
        if (playPromise && typeof playPromise.catch === 'function') {
          playPromise.catch(() => {
            video.muted = true;
            video.play().catch(() => {});
          });
        }
      });
    }

    const cartBtn = $('modalCartBtn');
    if (cartBtn && inShop) {
      cartBtn.addEventListener('click', () => {
        toggleCartItem(state.shopById.get(opts.id));
        const nowInCart = isInCart(opts.id);
        cartBtn.textContent = nowInCart ? '✓ В корзине' : '+ В корзину';
        cartBtn.className = 'btn ' + (nowInCart ? 'btn-accent' : 'btn-primary');
      });
    }

    const lockerBtn = $('modalLockerBtn');
    if (lockerBtn) {
      lockerBtn.addEventListener('click', () => {
        const currentlyOwned = ids.every((cid) => isCosmeticOwned(cid));
        toggleLockerIds(ids, !currentlyOwned);
        const nowOwned = !currentlyOwned;
        lockerBtn.textContent = nowOwned ? '✓ В шкафчике' : '🎒 Добавить в шкафчик';
        lockerBtn.className = 'btn ' + (nowOwned ? 'btn-accent' : 'btn-ghost');
        renderLockerSummary();
        if (state.activeTab === 'shop') renderShop();
        if (state.activeTab === 'locker') filterLockerCatalog();
        showToast(nowOwned ? 'Добавлено в шкафчик' : 'Убрано из шкафчика');
      });
    }

    const wishBtn = $('modalWishBtn');
    if (wishBtn) {
      wishBtn.addEventListener('click', () => {
        toggleWishlistItem({
          id,
          name: opts.name,
          image: opts.fallback_icon || opts.image || opts.tile || '',
          fngg_id: fnggId,
          rarity: opts.rarity
        });
        const nowWished = isInWishlist(id);
        wishBtn.textContent = nowWished ? '★ Убрать из вишлиста' : '⭐ В вишлист';
        wishBtn.className = 'btn ' + (nowWished ? 'btn-danger' : 'btn-ghost');
      });
    }

    const addSetBtn = $('modalAddSetBtn');
    if (addSetBtn && opts.set) {
      addSetBtn.addEventListener('click', async () => {
        await ensureCosmeticsLoaded();
        addFullSetToLocker(opts.set);
      });
    }

    modal.classList.remove('hidden');
  }

  // ---------------------------------------------------------------------------
  // Navigation & Global Event Binding
  // ---------------------------------------------------------------------------

  async function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll('.tab-panel').forEach((p) => {
      p.classList.toggle('active', p.id === `tab-${tabName}`);
    });
    document.querySelectorAll('[data-tab]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.tab === tabName);
    });

    if (tabName === 'shop') {
      renderShop();
    } else if (tabName === 'cart') {
      renderCart();
    } else if (tabName === 'locker') {
      await ensureCosmeticsLoaded();
      renderLockerSummary();
      filterLockerCatalog();
      initLockerObserver();
    } else if (tabName === 'wishlist') {
      renderWishlistTab();
    } else if (tabName === 'more') {
      renderSettingsSubtab();
      loadUpcoming();
    }
  }

  function switchMoreSubtab(sub) {
    document.querySelectorAll('[data-more-sub]').forEach((b) => {
      b.classList.toggle('active', b.dataset.moreSub === sub);
    });
    document.querySelectorAll('.more-panel').forEach((p) => {
      p.classList.toggle('active', p.id === `more-${sub}`);
    });
    if (sub === 'upcoming') loadUpcoming();
    if (sub === 'archive') loadArchiveIndex();
    if (sub === 'stats' && !state.statsCache) fetchLivePlayerStats(false);
    if (sub === 'settings') renderSettingsSubtab();
  }

  function bindEvents() {
    // Primary nav tabs (desktop + mobile)
    document.querySelectorAll('[data-tab]').forEach((btn) => {
      btn.addEventListener('click', () => switchTab(btn.dataset.tab));
    });

    // Shop mode switcher
    $('modeInGameBtn').addEventListener('click', () => {
      state.shopMode = 'ingame';
      $('modeInGameBtn').classList.add('active');
      $('modeCategoryBtn').classList.remove('active');
      $('categoryBar').classList.add('hidden');
      renderShop();
    });

    $('modeCategoryBtn').addEventListener('click', () => {
      state.shopMode = 'category';
      $('modeCategoryBtn').classList.add('active');
      $('modeInGameBtn').classList.remove('active');
      $('categoryBar').classList.remove('hidden');
      renderShop();
    });

    $('toggleNewOnly').addEventListener('change', (e) => {
      state.newOnly = e.target.checked;
      renderShop();
    });

    $('toggleExtras').addEventListener('change', (e) => {
      state.showExtras = e.target.checked;
      renderShop();
    });

    let shopSearchDebounce = null;
    $('shopSearch').addEventListener('input', (e) => {
      clearTimeout(shopSearchDebounce);
      shopSearchDebounce = setTimeout(() => {
        state.shopSearch = e.target.value;
        renderShop();
      }, 120);
    });

    $('categoryPills').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-cat]');
      if (!btn) return;
      state.activeCategory = btn.dataset.cat;
      document.querySelectorAll('#categoryPills .cat-pill').forEach((p) => {
        p.classList.toggle('active', p.dataset.cat === state.activeCategory);
      });
      renderShop();
    });

    $('categorySortBtn').addEventListener('click', () => {
      state.categorySort = state.categorySort === 'rarity' ? 'price' : 'rarity';
      $('categorySortBtn').textContent = state.categorySort === 'rarity' ? 'Редкость ↓' : 'Цена ↓';
      renderShop();
    });

    // Delegated clicks inside Shop, Wishlist, Archive, Upcoming, Locker
    document.addEventListener('click', (e) => {
      const quickCart = e.target.closest('[data-quick-cart]');
      if (quickCart) {
        e.stopPropagation();
        const item = state.shopById.get(quickCart.dataset.quickCart);
        if (item) toggleCartItem(item);
        return;
      }

      const openShop = e.target.closest('[data-open-shop]');
      if (openShop) {
        const item = state.shopById.get(openShop.dataset.openShop);
        if (item) openItemModal(item);
        return;
      }

      const remCart = e.target.closest('[data-remove-cart]');
      if (remCart) {
        const item = state.cart.find((c) => c.id === remCart.dataset.removeCart);
        if (item) toggleCartItem(item);
        return;
      }

      const remWish = e.target.closest('[data-remove-wish]');
      if (remWish) {
        e.stopPropagation();
        const w = state.wishlist.find((x) => x.id === remWish.dataset.removeWish);
        if (w) toggleWishlistItem(w);
        return;
      }

      const openWish = e.target.closest('[data-open-wish]');
      if (openWish) {
        const wid = openWish.dataset.openWish;
        const shopMatch = state.shopById.get(wid);
        if (shopMatch) { openItemModal(shopMatch); return; }
        const cos = state.cosmeticsById.get(wid) || state.cosmeticsById.get(wid.toLowerCase());
        if (cos) {
          openItemModal({
            id: cos.i, cosmetic_id: cos.i, name: cos.n, rarity: cos.r, set: cos.st,
            final_price: cos.p, src: cos.src, fngg_id: cos.fg, image: cos.img,
            last_seen: cos.ls, appearances: cos.c
          });
          return;
        }
        const w = state.wishlist.find((x) => x.id === wid);
        if (w) openItemModal({ id: w.id, name: w.name, image: w.image, fngg_id: w.fngg_id, rarity: w.rarity });
        return;
      }

      const cosCard = e.target.closest('#lockerGrid [data-cosmetic-id]');
      if (cosCard) {
        const cid = cosCard.dataset.cosmeticId;
        const cos = state.cosmeticsById.get(cid);
        if (!cos) return;
        if (state.lockerQuickMark) {
          const owned = isCosmeticOwned(cid);
          toggleLockerIds([cid], !owned);
          cosCard.classList.toggle('owned', !owned);
          const thumb = cosCard.querySelector('.cat-thumb');
          const badge = thumb && thumb.querySelector('.card-badges-tl');
          if (!owned && !badge && thumb) {
            thumb.insertAdjacentHTML('beforeend', '<div class="card-badges-tl"><span class="badge-owned">✓ Мой</span></div>');
          } else if (owned && badge) {
            badge.remove();
          }
          renderLockerSummary();
        } else {
          openItemModal({
            id: cos.i, cosmetic_id: cos.i, name: cos.n, rarity: cos.r, set: cos.st,
            final_price: cos.p, src: cos.src, fngg_id: cos.fg, image: cos.img,
            last_seen: cos.ls, appearances: cos.c
          });
        }
        return;
      }

      const upCard = e.target.closest('[data-open-upcoming]');
      if (upCard && state.upcomingData) {
        const it = (state.upcomingData.items || []).find((x) => x.id === upCard.dataset.openUpcoming);
        if (it) openItemModal(it);
        return;
      }

      const archDateBtn = e.target.closest('[data-archive-date]');
      if (archDateBtn) {
        const d = archDateBtn.dataset.archiveDate;
        state.activeArchiveDate = d;
        document.querySelectorAll('[data-archive-date]').forEach((b) => {
          b.classList.toggle('active', b.dataset.archiveDate === d);
        });
        renderArchiveDate(d);
        return;
      }

      const archCard = e.target.closest('[data-open-archive]');
      if (archCard) {
        const [dateStr, itemId] = archCard.dataset.openArchive.split('|');
        const snap = state.archiveCache.get(dateStr);
        const it = snap && (snap.items || []).find((x) => x.id === itemId);
        if (it) openItemModal(it);
        return;
      }

      const delSeller = e.target.closest('[data-del-seller]');
      if (delSeller) {
        const sid = delSeller.dataset.delSeller;
        state.customSellers = state.customSellers.filter((s) => s.id !== sid);
        if (state.selectedSellerId === sid) state.selectedSellerId = 'turkey_official';
        saveUserState();
        renderSettingsSubtab();
        populateSellerDropdown();
        showToast('Пресет удалён');
      }
    });

    // Cart controls
    $('cartBalance').addEventListener('input', (e) => {
      state.cartBalance = Math.max(0, Number(e.target.value) || 0);
      saveUserState();
      renderCart();
    });
    $('cartOwnedDiscount').addEventListener('input', (e) => {
      state.cartOwnedDiscount = Math.max(0, Number(e.target.value) || 0);
      saveUserState();
      renderCart();
    });
    $('cartIncludeCrew').addEventListener('change', (e) => {
      state.cartIncludeCrew = e.target.checked;
      saveUserState();
      renderCart();
    });
    $('cartSellerSelect').addEventListener('change', (e) => {
      state.selectedSellerId = e.target.value;
      saveUserState();
      renderCart();
      renderLockerSummary();
    });
    $('clearCartBtn').addEventListener('click', () => {
      state.cart = [];
      saveUserState();
      updateBadges();
      renderCart();
      renderShop();
      showToast('Корзина очищена');
    });
    $('shareCartBtn').addEventListener('click', shareCartToTelegram);

    // Locker controls
    $('addBpSeasonBtn').addEventListener('click', addFullBattlePassSeason);
    $('lockerQuickMarkBtn').addEventListener('click', () => {
      state.lockerQuickMark = !state.lockerQuickMark;
      const btn = $('lockerQuickMarkBtn');
      btn.textContent = `⚡ Быстрая отметка: ${state.lockerQuickMark ? 'ВКЛ' : 'ВЫКЛ'}`;
      btn.classList.toggle('active-toggle', state.lockerQuickMark);
    });
    $('lockerOnlyOwnedBtn').addEventListener('click', () => {
      state.lockerOnlyOwned = !state.lockerOnlyOwned;
      $('lockerOnlyOwnedBtn').classList.toggle('active-toggle', state.lockerOnlyOwned);
      filterLockerCatalog();
    });

    let lockerDebounce = null;
    $('lockerSearch').addEventListener('input', () => {
      clearTimeout(lockerDebounce);
      lockerDebounce = setTimeout(filterLockerCatalog, 150);
    });
    for (const fid of ['lockerTypeFilter', 'lockerSourceFilter', 'lockerRarityFilter']) {
      $(fid).addEventListener('change', filterLockerCatalog);
    }

    // Wishlist actions
    $('exportWishlistBtn').addEventListener('click', exportWishlistJson);
    $('shareWishlistBtn').addEventListener('click', () => {
      if (!state.wishlist.length) { showToast('Вишлист пуст'); return; }
      const txt = '⭐ Мой вишлист Fortnite Hub:\n' + state.wishlist.map((w) => `• ${w.name}`).join('\n');
      shareTextToTelegram(txt);
    });

    // More sub-tabs
    $('moreSubnav').addEventListener('click', (e) => {
      const btn = e.target.closest('[data-more-sub]');
      if (btn) switchMoreSubtab(btn.dataset.moreSub);
    });
    $('upcomingSearch').addEventListener('input', renderUpcoming);

    // Live Stats
    $('statsSaveBtn').addEventListener('click', () => {
      state.statsConfig = {
        nick: ($('statsNickInput').value || '').trim(),
        apiKey: ($('statsApiKeyInput').value || '').trim()
      };
      saveUserState();
      fetchLivePlayerStats(false);
    });
    $('statsRefreshBtn').addEventListener('click', () => fetchLivePlayerStats(false));

    // Sellers & Backup
    $('addSellerForm').addEventListener('submit', (e) => {
      e.preventDefault();
      const name = $('newSellerName').value.trim();
      if (!name) return;
      const preset = {
        id: 'custom_' + Date.now(),
        name,
        currency: $('newSellerCurrency').value,
        builtin: false,
        packs: {
          1000: Number($('newSeller1000').value) || 0,
          2800: Number($('newSeller2800').value) || 0,
          5000: Number($('newSeller5000').value) || 0,
          13500: Number($('newSeller13500').value) || 0
        },
        crew: Number($('newSellerCrew').value) || 0,
        gift100: Number($('newSellerGift100').value) || 0
      };
      state.customSellers.push(preset);
      state.selectedSellerId = preset.id;
      saveUserState();
      e.target.reset();
      renderSettingsSubtab();
      populateSellerDropdown();
      showToast(`Пресет «${name}» добавлен`);
    });

    $('exportBackupBtn').addEventListener('click', exportFullBackup);
    $('importBackupInput').addEventListener('change', (e) => {
      if (e.target.files && e.target.files[0]) {
        importFullBackup(e.target.files[0]);
        e.target.value = '';
      }
    });

    // Modal close
    $('modalCloseBtn').addEventListener('click', closeModal);
    $('modalBackdrop').addEventListener('click', closeModal);

    // Desktop Keyboard Shortcuts (RedmiBook 16 2024: /, Esc, 1-5)
    document.addEventListener('keydown', (e) => {
      const tag = (e.target && e.target.tagName || '').toLowerCase();
      const isTyping = tag === 'input' || tag === 'textarea' || tag === 'select';

      if (e.key === 'Escape') {
        if (!$('itemModal').classList.contains('hidden')) {
          closeModal();
        } else if (isTyping) {
          e.target.blur();
        }
        return;
      }

      if (isTyping || e.ctrlKey || e.metaKey || e.altKey) return;

      if (e.key === '/') {
        e.preventDefault();
        const searchId = state.activeTab === 'locker' ? 'lockerSearch' : 'shopSearch';
        const inp = $(searchId);
        if (inp) {
          inp.focus();
          inp.select();
        }
        return;
      }

      const tabMap = { '1': 'shop', '2': 'cart', '3': 'locker', '4': 'wishlist', '5': 'more' };
      if (tabMap[e.key]) {
        e.preventDefault();
        switchTab(tabMap[e.key]);
      }
    });
  }

  // ---------------------------------------------------------------------------
  // Bootstrap
  // ---------------------------------------------------------------------------

  async function init() {
    if (tg) {
      try {
        tg.ready();
        tg.expand();
        if (tg.setHeaderColor) tg.setHeaderColor('#0b1224');
        if (tg.setBackgroundColor) tg.setBackgroundColor('#080d1a');
      } catch (_) {}
    }

    startCountdownTimer();
    bindEvents();
    await loadUserState();

    // Load fresh rates & today's shop in parallel
    const [ratesRes, shopRes] = await Promise.allSettled([
      fetch('rates.json').then((r) => (r.ok ? r.json() : null)),
      fetch('shop_data.json').then((r) => (r.ok ? r.json() : null))
    ]);

    if (ratesRes.status === 'fulfilled' && ratesRes.value) {
      state.rates = { ...DEFAULT_RATES, ...ratesRes.value };
    }

    if (shopRes.status === 'fulfilled' && shopRes.value) {
      state.shopData = shopRes.value;
      state.shopById.clear();
      for (const it of state.shopData.items || []) {
        state.shopById.set(it.id, it);
      }
      if ($('shopDateBadge')) {
        $('shopDateBadge').textContent = state.shopData.date_ru || state.shopData.date || 'Сегодня';
      }
    } else if ($('shopDateBadge')) {
      $('shopDateBadge').textContent = 'Ожидает сборки';
    }

    updateBadges();
    renderWishlistMatchBanner();
    renderShop();
    populateSellerDropdown();

    // Handle Telegram startapp=YYYY-MM-DD or ?date=YYYY-MM-DD deep link
    const params = new URLSearchParams(window.location.search);
    const startDate = (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param) || params.get('date') || '';
    if (startDate && /^\d{4}-\d{2}-\d{2}$/.test(startDate) && state.shopData && startDate !== state.shopData.date) {
      switchTab('more');
      switchMoreSubtab('archive');
      loadArchiveIndex(startDate);
    }

    // Auto-load live player stats in background if saved once in CloudStorage
    if (state.statsConfig.nick && state.statsConfig.apiKey) {
      fetchLivePlayerStats(true);
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
