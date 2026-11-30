(() => {
  'use strict';

  // Telegram WebApp SDK integration
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  if (tg) {
    try {
      tg.ready();
      tg.expand();
      if (typeof tg.setHeaderColor === 'function') tg.setHeaderColor('#0B0D14');
      if (typeof tg.setBackgroundColor === 'function') tg.setBackgroundColor('#0B0D14');
    } catch (_) {
      // Ignore outside Telegram WebView
    }
  }

  function hapticSelection() {
    try {
      if (tg && tg.HapticFeedback) tg.HapticFeedback.selectionChanged();
    } catch (_) {}
  }

  function hapticImpact(style = 'light') {
    try {
      if (tg && tg.HapticFeedback) tg.HapticFeedback.impactOccurred(style);
    } catch (_) {}
  }

  const VBUCK_ICON = 'https://fortnite-api.com/images/vbuck.png';

  const TAB_DEFINITIONS = [
    { key: 'new_today', label: '🔥 Новинки', isNewTab: true },
    { key: 'bundles', label: '📦 Наборы' },
    { key: 'outfits', label: '👕 Скины' },
    { key: 'emotes', label: '💃 Эмоции' },
    { key: 'pickaxes', label: '⛏ Кирки' },
    { key: 'gliders', label: '🪂 Дельтапланы' },
    { key: 'all', label: '🌐 Все подряд' },
  ];

  const CATEGORY_SECTIONS = [
    { key: 'bundles', label: '📦 Наборы' },
    { key: 'outfits', label: '👕 Скины' },
    { key: 'emotes', label: '💃 Эмоции' },
    { key: 'pickaxes', label: '⛏ Кирки' },
    { key: 'gliders', label: '🪂 Дельтапланы' },
  ];

  // App state
  const state = {
    data: null,
    activeTab: 'new_today',
    searchQuery: '',
    onlyNew: false,
    grid2x: false,
    openItem: null,
  };

  // DOM elements
  const els = {
    shopDate: document.getElementById('shop-date'),
    totalBadge: document.getElementById('total-badge'),
    gridToggleBtn: document.getElementById('grid-toggle-btn'),
    searchInput: document.getElementById('search-input'),
    searchClear: document.getElementById('search-clear'),
    onlyNewCheckbox: document.getElementById('only-new-checkbox'),
    tabsScroll: document.getElementById('tabs-scroll'),
    loadingState: document.getElementById('loading-state'),
    errorState: document.getElementById('error-state'),
    errorMessage: document.getElementById('error-message'),
    retryBtn: document.getElementById('retry-btn'),
    emptyState: document.getElementById('empty-state'),
    catalogRoot: document.getElementById('catalog-root'),
    // Modal
    modal: document.getElementById('item-modal'),
    modalBackdrop: document.getElementById('modal-backdrop'),
    modalClose: document.getElementById('modal-close'),
    modalArtWrap: document.getElementById('modal-art-wrap'),
    modalShader: document.getElementById('modal-shader'),
    modalImg: document.getElementById('modal-img'),
    modalBadge: document.getElementById('modal-badge'),
    modalRarityPill: document.getElementById('modal-rarity-pill'),
    modalCategoryPill: document.getElementById('modal-category-pill'),
    modalTitle: document.getElementById('modal-title'),
    modalTitleEn: document.getElementById('modal-title-en'),
    modalSet: document.getElementById('modal-set'),
    modalPrice: document.getElementById('modal-price'),
    modalRegularPrice: document.getElementById('modal-regular-price'),
    modalStatusLabel: document.getElementById('modal-status-label'),
    modalDescRu: document.getElementById('modal-desc-ru'),
    modalDescEn: document.getElementById('modal-desc-en'),
    modalFirstRelease: document.getElementById('modal-first-release'),
    modalDaysAbsent: document.getElementById('modal-days-absent'),
    modalDaysRow: document.getElementById('modal-days-row'),
    modalAppearances: document.getElementById('modal-appearances'),
    modalInsideSection: document.getElementById('modal-inside-section'),
    modalInsideList: document.getElementById('modal-inside-list'),
  };

  function formatPrice(num) {
    return String(num || 0).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  }

  function formatDateRu(isoDate) {
    if (!isoDate) return '—';
    const parts = isoDate.slice(0, 10).split('-');
    if (parts.length !== 3) return isoDate;
    return `${parts[2]}.${parts[1]}.${parts[0]}`;
  }

  function pluralDays(n) {
    const abs = Math.abs(n);
    const mod100 = abs % 100;
    const mod10 = abs % 10;
    if (mod100 >= 11 && mod100 <= 14) return `${n} дн.`;
    if (mod10 === 1) return `${n} день`;
    if (mod10 >= 2 && mod10 <= 4) return `${n} дня`;
    return `${n} дн.`;
  }

  function matchesSearch(item, q) {
    if (!q) return true;
    const haystack = [
      item.name,
      item.name_en,
      item.series_name,
      item.rarity_name,
      item.set_name,
      item.set_name_en,
      item.description,
      ...(item.items_inside || []).map((s) => `${s.name} ${s.name_en || ''}`),
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase();
    return haystack.includes(q);
  }

  function filterItems(items) {
    const q = state.searchQuery.trim().toLowerCase();
    return items.filter((item) => {
      if (state.onlyNew && !item.is_new) return false;
      if (q && !matchesSearch(item, q)) return false;
      return true;
    });
  }

  function getTabCount(tabKey) {
    if (!state.data) return 0;
    const cats = state.data.categories || {};
    if (tabKey === 'new_today') return (state.data.new_today || []).length;
    if (tabKey === 'all') return (state.data.counts && state.data.counts.total) || 0;
    return (cats[tabKey] || []).length;
  }

  function renderTabs() {
    els.tabsScroll.innerHTML = '';
    const fragment = document.createDocumentFragment();

    for (const tab of TAB_DEFINITIONS) {
      const count = getTabCount(tab.key);
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.role = 'tab';
      btn.className = 'tab-btn' + (tab.isNewTab ? ' tab-new' : '') + (state.activeTab === tab.key ? ' active' : '');
      btn.setAttribute('aria-selected', state.activeTab === tab.key ? 'true' : 'false');
      btn.dataset.tab = tab.key;

      const labelSpan = document.createElement('span');
      labelSpan.textContent = tab.label;

      const countSpan = document.createElement('span');
      countSpan.className = 'tab-count';
      countSpan.textContent = String(count);

      btn.appendChild(labelSpan);
      btn.appendChild(countSpan);

      btn.addEventListener('click', () => {
        if (state.activeTab === tab.key) return;
        state.activeTab = tab.key;
        hapticSelection();
        renderTabs();
        renderCatalog();
        btn.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' });
      });

      fragment.appendChild(btn);
    }

    els.tabsScroll.appendChild(fragment);
  }

  function createTileElement(item) {
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'item-card' + (item.is_new ? ' is-new' : '');
    const colors = item.colors || {};
    card.style.setProperty('--c1', colors.color1 || '#2E8CE6');
    card.style.setProperty('--c2', colors.color2 || '#164E94');
    card.style.setProperty('--c3', colors.color3 || '#0A2247');

    // If no fortnite.gg bg.jpg exists, immediately enable CSS shader fallback
    const usesBgJpg = Boolean(item.img && item.img.includes('fortnite.gg/img/items/'));
    if (!usesBgJpg) {
      card.classList.add('is-fallback');
    }

    const visual = document.createElement('div');
    visual.className = 'tile-visual';

    const shader = document.createElement('div');
    shader.className = 'tile-shader';
    if (item.series_bg) {
      const sbg = document.createElement('div');
      sbg.className = 'tile-shader-bg';
      sbg.style.backgroundImage = `url("${item.series_bg}")`;
      shader.appendChild(sbg);
    }
    visual.appendChild(shader);

    const img = document.createElement('img');
    img.className = 'tile-img';
    img.alt = item.name;
    img.loading = 'lazy';
    img.decoding = 'async';
    img.referrerPolicy = 'no-referrer';
    img.src = item.img || item.fallback_img || VBUCK_ICON;

    // Ironclad onerror handler: fallback from fortnite.gg bg.jpg -> fortnite-api render + CSS shader
    img.addEventListener('error', () => {
      if (img.dataset.fallbackStage === 'done') return;
      if (img.dataset.fallbackStage !== 'api' && item.fallback_img && img.src !== item.fallback_img) {
        img.dataset.fallbackStage = 'api';
        card.classList.add('is-fallback');
        img.src = item.fallback_img;
      } else {
        img.dataset.fallbackStage = 'done';
        card.classList.add('is-fallback');
        img.src = VBUCK_ICON;
      }
    });
    visual.appendChild(img);

    if (item.is_bundle && item.items_inside && item.items_inside.length > 0) {
      const chip = document.createElement('span');
      chip.className = 'bundle-chip';
      chip.textContent = `${item.items_inside.length} предм.`;
      visual.appendChild(chip);
    }

    const namePlate = document.createElement('div');
    namePlate.className = 'tile-name-plate';
    const nameEl = document.createElement('span');
    nameEl.className = 'tile-name';
    nameEl.textContent = item.name;
    namePlate.appendChild(nameEl);
    visual.appendChild(namePlate);

    const bar = document.createElement('div');
    bar.className = 'tile-bar';

    const badge = document.createElement('span');
    badge.className = `tile-badge badge-${item.badge_type || 'staying'}`;
    badge.textContent = item.badge_text || '';
    bar.appendChild(badge);

    const priceWrap = document.createElement('span');
    priceWrap.className = 'tile-price';

    const priceText = document.createElement('span');
    priceText.textContent = formatPrice(item.price);

    const vbuck = document.createElement('img');
    vbuck.className = 'vbuck-icon';
    vbuck.src = VBUCK_ICON;
    vbuck.alt = 'V';
    vbuck.loading = 'lazy';
    vbuck.referrerPolicy = 'no-referrer';

    priceWrap.appendChild(priceText);
    priceWrap.appendChild(vbuck);
    bar.appendChild(priceWrap);

    card.appendChild(visual);
    card.appendChild(bar);

    card.addEventListener('click', () => openModal(item));
    return card;
  }

  function renderGrid(items) {
    const grid = document.createElement('div');
    grid.className = 'shop-grid';
    const fragment = document.createDocumentFragment();
    for (const item of items) {
      fragment.appendChild(createTileElement(item));
    }
    grid.appendChild(fragment);
    return grid;
  }

  function renderCatalog() {
    if (!state.data) return;
    els.catalogRoot.innerHTML = '';

    const cats = state.data.categories || {};
    let totalRendered = 0;

    if (state.activeTab === 'all') {
      const fragment = document.createDocumentFragment();
      for (const sec of CATEGORY_SECTIONS) {
        const filtered = filterItems(cats[sec.key] || []);
        if (!filtered.length) continue;
        totalRendered += filtered.length;

        const block = document.createElement('section');
        block.className = 'section-block';

        const header = document.createElement('div');
        header.className = 'section-header';

        const title = document.createElement('h2');
        title.className = 'section-title';
        title.textContent = sec.label;

        const count = document.createElement('span');
        count.className = 'section-count';
        count.textContent = `${filtered.length} шт.`;

        header.appendChild(title);
        header.appendChild(count);
        block.appendChild(header);
        block.appendChild(renderGrid(filtered));
        fragment.appendChild(block);
      }
      els.catalogRoot.appendChild(fragment);
    } else {
      const source =
        state.activeTab === 'new_today'
          ? state.data.new_today || []
          : cats[state.activeTab] || [];
      const filtered = filterItems(source);
      totalRendered = filtered.length;
      if (filtered.length > 0) {
        els.catalogRoot.appendChild(renderGrid(filtered));
      }
    }

    els.emptyState.classList.toggle('hidden', totalRendered > 0);
  }

  // Modal logic
  function openModal(item) {
    state.openItem = item;
    hapticImpact('light');

    const colors = item.colors || {};
    els.modalArtWrap.style.setProperty('--c1', colors.color1 || '#2E8CE6');
    els.modalArtWrap.style.setProperty('--c2', colors.color2 || '#164E94');
    els.modalArtWrap.style.setProperty('--c3', colors.color3 || '#0A2247');

    // Artwork with fallback
    els.modalImg.dataset.fallbackStage = '';
    els.modalImg.alt = item.name;
    els.modalImg.src = item.fallback_img || item.img || VBUCK_ICON;
    els.modalImg.onerror = () => {
      if (els.modalImg.dataset.fallbackStage === 'done') return;
      if (els.modalImg.dataset.fallbackStage !== 'primary' && item.img && els.modalImg.src !== item.img) {
        els.modalImg.dataset.fallbackStage = 'primary';
        els.modalImg.src = item.img;
      } else {
        els.modalImg.dataset.fallbackStage = 'done';
        els.modalImg.src = VBUCK_ICON;
      }
    };

    els.modalBadge.className = `modal-badge badge-${item.badge_type || 'staying'}`;
    els.modalBadge.textContent = item.badge_full || item.badge_text || '';

    const seriesOrRarity = item.series_name || item.rarity_name || 'Обычный';
    els.modalRarityPill.textContent = seriesOrRarity;
    els.modalRarityPill.style.borderColor = colors.color1 || '';
    els.modalCategoryPill.textContent = item.category_label || '';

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

    els.modalPrice.textContent = formatPrice(item.price);
    if (item.regular_price && item.regular_price > item.price) {
      els.modalRegularPrice.textContent = formatPrice(item.regular_price);
      els.modalRegularPrice.classList.remove('hidden');
    } else {
      els.modalRegularPrice.classList.add('hidden');
    }

    els.modalStatusLabel.textContent = item.is_new ? 'Новинка сегодняшней ротации' : 'Остаётся в магазине';

    els.modalDescRu.textContent = item.description || 'Описание отсутствует.';
    if (item.description_en && item.description_en.toLowerCase() !== (item.description || '').toLowerCase()) {
      els.modalDescEn.textContent = item.description_en;
      els.modalDescEn.classList.remove('hidden');
    } else {
      els.modalDescEn.classList.add('hidden');
    }

    els.modalFirstRelease.textContent = formatDateRu(item.first_release);
    if (item.badge_type === 'debut') {
      els.modalDaysAbsent.textContent = 'Дебют в игре!';
    } else if (item.days_absent > 0) {
      els.modalDaysAbsent.textContent = `${pluralDays(item.days_absent)} назад`;
    } else {
      els.modalDaysAbsent.textContent = 'Недавно';
    }
    els.modalDaysRow.textContent = pluralDays(item.days_in_row || 1);
    els.modalAppearances.textContent = `${item.appearances || 1} раз`;

    // Bundle contents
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
        icon.onerror = () => {
          icon.src = VBUCK_ICON;
        };

        const info = document.createElement('div');
        info.className = 'inside-info';

        const sName = document.createElement('div');
        sName.className = 'inside-name';
        sName.textContent = sub.name || 'Предмет';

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

    if (tg && tg.BackButton) {
      try {
        tg.BackButton.show();
      } catch (_) {}
    }
  }

  function closeModal() {
    if (!state.openItem) return;
    state.openItem = null;
    els.modal.classList.add('hidden');
    document.body.style.overflow = '';

    if (tg && tg.BackButton) {
      try {
        tg.BackButton.hide();
      } catch (_) {}
    }
  }

  if (tg && tg.BackButton) {
    try {
      tg.BackButton.onClick(closeModal);
    } catch (_) {}
  }

  // Event listeners
  els.modalBackdrop.addEventListener('click', closeModal);
  els.modalClose.addEventListener('click', closeModal);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeModal();
  });

  els.gridToggleBtn.addEventListener('click', () => {
    state.grid2x = !state.grid2x;
    document.body.classList.toggle('grid-2x', state.grid2x);
    els.gridToggleBtn.classList.toggle('active', state.grid2x);
    els.gridToggleBtn.querySelector('.grid-toggle-label').textContent = state.grid2x ? '2×' : '3×';
    hapticSelection();
  });

  let searchTimer = null;
  els.searchInput.addEventListener('input', (e) => {
    state.searchQuery = e.target.value;
    els.searchClear.classList.toggle('hidden', !state.searchQuery);
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => renderCatalog(), 80);
  });

  els.searchClear.addEventListener('click', () => {
    state.searchQuery = '';
    els.searchInput.value = '';
    els.searchClear.classList.add('hidden');
    els.searchInput.focus();
    renderCatalog();
  });

  els.onlyNewCheckbox.addEventListener('change', (e) => {
    state.onlyNew = e.target.checked;
    hapticSelection();
    renderCatalog();
  });

  els.retryBtn.addEventListener('click', loadShopData);

  // Fetch shop_data.json with cache-busting query param
  async function loadShopData() {
    els.loadingState.classList.remove('hidden');
    els.errorState.classList.add('hidden');
    els.emptyState.classList.add('hidden');
    els.catalogRoot.innerHTML = '';

    try {
      const resp = await fetch(`./shop_data.json?v=${Date.now()}`, {
        cache: 'no-store',
      });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const data = await resp.json();
      state.data = data;

      els.shopDate.textContent = data.date_formatted
        ? `Обновлено: ${data.date_formatted}`
        : `Дата: ${data.date || '—'}`;
      els.totalBadge.textContent = String((data.counts && data.counts.total) || 0);

      // Default tab: "🔥 Новинки" if today has new items, otherwise "📦 Наборы" / "🌐 Все подряд"
      const hasNewToday = Array.isArray(data.new_today) && data.new_today.length > 0;
      state.activeTab = hasNewToday ? 'new_today' : 'bundles';

      els.loadingState.classList.add('hidden');
      renderTabs();
      renderCatalog();
    } catch (err) {
      els.loadingState.classList.add('hidden');
      els.errorMessage.textContent = `Ошибка: ${err.message}`;
      els.errorState.classList.remove('hidden');
    }
  }

  loadShopData();
})();
