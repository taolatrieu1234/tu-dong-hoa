(function (root) {
  const DANGEROUS_TEXT_PATTERNS = [
    'xóa',
    'xoá',
    'gửi',
    'đăng xuất',
    'thoát tài khoản',
    'thanh toán',
    'đặt hàng',
    'mua ngay',
    'chuyển khoản',
    'delete',
    'remove',
    'destroy',
    'send',
    'logout',
    'log out',
    'sign out',
    'checkout',
    'purchase',
    'pay now',
    'transfer',
    'submit order',
  ];

  function stripVietnameseDiacritics(str) {
    return String(str || '')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .replace(/đ/g, 'd')
      .replace(/Đ/g, 'D')
      .toLowerCase()
      .trim();
  }

  function isDangerousLabel(label) {
    if (typeof label !== 'string' || !label.trim()) return false;
    const lower = label.toLowerCase();
    return DANGEROUS_TEXT_PATTERNS.some((kw) => lower.includes(kw));
  }

  function cleanText(text, maxLen = 80) {
    const normalized = String(text || '')
      .replace(/\s+/g, ' ')
      .trim();
    if (normalized.length <= maxLen) return normalized;
    return `${normalized.slice(0, maxLen - 1)}…`;
  }

  function getEffectiveRect(el) {
    if (typeof el.getBoundingClientRect !== 'function') return null;
    const rect = el.getBoundingClientRect();
    if (rect.width >= 2 && rect.height >= 2) return rect;
    if (el.firstElementChild && typeof el.firstElementChild.getBoundingClientRect === 'function') {
      return el.firstElementChild.getBoundingClientRect();
    }
    return rect;
  }

  function isElementVisible(el, win = globalThis) {
    if (!el || el.nodeType !== 1) return false;
    if (typeof el.closest === 'function') {
      if (el.closest('[hidden], [aria-hidden="true"]')) return false;
    }

    const style =
      typeof win?.getComputedStyle === 'function'
        ? win.getComputedStyle(el)
        : null;
    if (style) {
      if (
        style.display === 'none' ||
        style.visibility === 'hidden' ||
        Number(style.opacity) === 0
      ) {
        return false;
      }
    }

    const rect = getEffectiveRect(el);
    if (rect) {
      if (rect.width < 2 || rect.height < 2) return false;
      const vh = win?.innerHeight || 900;
      if (rect.bottom < -250 || rect.top > vh * 2.5) return false;
    }

    return true;
  }

  function isInteractiveElement(el) {
    if (!el || el.nodeType !== 1) return false;
    if (el.disabled || el.getAttribute?.('aria-disabled') === 'true') {
      return false;
    }

    const tag = (el.tagName || '').toLowerCase();
    const role = (el.getAttribute?.('role') || '').toLowerCase();

    if (tag === 'a' && el.hasAttribute?.('href')) return true;
    if (tag === 'button' || tag === 'textarea' || tag === 'select') return true;
    if (tag === 'input') {
      const type = (el.getAttribute?.('type') || 'text').toLowerCase();
      return type !== 'hidden';
    }
    if (
      role === 'button' ||
      role === 'link' ||
      role === 'menuitem' ||
      role === 'tab' ||
      role === 'searchbox' ||
      role === 'combobox'
    ) {
      return true;
    }
    if (el.isContentEditable || el.getAttribute?.('contenteditable') === 'true') {
      return true;
    }

    const tabIndex = el.getAttribute?.('tabindex');
    if (tabIndex !== null && tabIndex !== undefined && tabIndex !== '-1') {
      return true;
    }

    return false;
  }

  function classifyElementHint(el) {
    const tag = (el.tagName || '').toLowerCase();
    const role = (el.getAttribute?.('role') || '').toLowerCase();
    const name = (el.getAttribute?.('name') || '').toLowerCase();
    const type = (el.getAttribute?.('type') || el.type || '').toLowerCase();
    const href = String(el.getAttribute?.('href') || '');

    if (
      name === 'search_query' ||
      role === 'searchbox' ||
      role === 'combobox' ||
      type === 'search' ||
      el.closest?.('yt-searchbox, ytd-searchbox, [role="search"]')
    ) {
      if (tag === 'input' || tag === 'textarea' || role === 'searchbox' || role === 'combobox') {
        return 'searchbox';
      }
      return 'search_button';
    }

    if (tag === 'a') {
      if (
        /^\/(@|channel\/|c\/|user\/)/.test(href) ||
        el.closest?.('ytd-channel-renderer, ytd-channel-name')
      ) {
        return 'channel';
      }
      if (
        el.id === 'video-title' ||
        /^\/watch/.test(href) ||
        el.closest?.('ytd-video-renderer')
      ) {
        return 'video';
      }
    }

    if (role === 'tab') return 'tab';
    return '';
  }

  function getElementPriority(el, hint, treeContext = {}) {
    const tag = (el.tagName || '').toLowerCase();
    const role = (el.getAttribute?.('role') || '').toLowerCase();

    if (
      hint === 'searchbox' ||
      hint === 'search_button' ||
      tag === 'input' ||
      tag === 'textarea' ||
      tag === 'select' ||
      role === 'combobox' ||
      role === 'searchbox'
    ) {
      return 0;
    }

    if (treeContext.inMain && !treeContext.inSidebar) {
      return 1;
    }

    if (typeof el.closest === 'function') {
      const inSidebar = el.closest(
        'ytd-mini-guide-renderer, ytd-guide-renderer, tp-yt-app-drawer, nav',
      );
      const inMain = el.closest(
        'ytd-page-manager, main, [role="main"], article, #primary, #contents',
      );
      if (inMain && !inSidebar) return 1;
    }

    return 2;
  }

  function extractElementLabel(el) {
    const tag = (el.tagName || '').toLowerCase();
    const inputType =
      tag === 'input'
        ? (el.getAttribute?.('type') || el.type || 'text').toLowerCase()
        : '';

    const ariaLabel = el.getAttribute?.('aria-label');
    if (ariaLabel) return cleanText(ariaLabel);

    const tabTitle = el.getAttribute?.('tab-title');
    if (tabTitle) return cleanText(tabTitle);

    const title = el.getAttribute?.('title');
    const placeholder = el.getAttribute?.('placeholder');
    const name = el.getAttribute?.('name');
    const textContent = el.innerText || el.textContent || '';

    if (tag === 'input' || tag === 'textarea' || tag === 'select') {
      if (inputType === 'password') {
        return cleanText(placeholder || title || 'Ô mật khẩu');
      }
      if (inputType === 'submit' || inputType === 'button') {
        return cleanText(el.value || title || placeholder || 'Nút');
      }
      return cleanText(placeholder || title || name || 'Ô nhập liệu');
    }

    if (textContent.trim()) return cleanText(textContent);
    if (title) return cleanText(title);

    const imgAlt = el.querySelector?.('img[alt]')?.getAttribute?.('alt');
    if (imgAlt) return cleanText(imgAlt);

    return cleanText(placeholder || el.id || tag);
  }

  function isNoisyThumbnailLink(el, label) {
    if ((el.tagName || '').toLowerCase() !== 'a') return false;
    const id = el.id || el.getAttribute?.('id') || '';
    if (id !== 'thumbnail' && !el.classList?.contains?.('ytd-thumbnail')) {
      return false;
    }
    const trimmed = String(label || '').trim();
    return (
      !trimmed ||
      /^(?:\d{1,2}:)?\d{1,2}:\d{2}$/.test(trimmed) ||
      /^(shorts|live|trực tiếp|đang phát)$/i.test(trimmed)
    );
  }

  function formatCompactHref(el) {
    if ((el.tagName || '').toLowerCase() !== 'a') return '';
    const raw = String(el.getAttribute?.('href') || '').trim();
    if (!raw || raw.startsWith('javascript:') || raw === '#') return '';
    return cleanText(raw, 50);
  }

  const MAIN_CONTAINER_TAGS = new Set([
    'YTD-PAGE-MANAGER',
    'MAIN',
    'ARTICLE',
  ]);
  const SIDEBAR_CONTAINER_TAGS = new Set([
    'YTD-MINI-GUIDE-RENDERER',
    'YTD-GUIDE-RENDERER',
    'TP-YT-APP-DRAWER',
    'NAV',
  ]);

  function nextTreeContext(node, currentCtx) {
    if (!node || node.nodeType !== 1) return currentCtx;
    const tag = (node.tagName || '').toUpperCase();
    const role = (node.getAttribute?.('role') || '').toLowerCase();
    const id = node.id || '';
    const inMain =
      currentCtx.inMain ||
      MAIN_CONTAINER_TAGS.has(tag) ||
      role === 'main' ||
      id === 'primary' ||
      id === 'contents';
    const inSidebar =
      currentCtx.inSidebar || SIDEBAR_CONTAINER_TAGS.has(tag);
    if (inMain === currentCtx.inMain && inSidebar === currentCtx.inSidebar) {
      return currentCtx;
    }
    return { inMain, inSidebar };
  }

  function traverseInteractiveRoots(
    node,
    visitor,
    treeContext = { inMain: false, inSidebar: false },
  ) {
    if (!node) return;
    const nextCtx = nextTreeContext(node, treeContext);
    if (node.nodeType === 1) {
      visitor(node, nextCtx);
      if (node.shadowRoot) {
        traverseInteractiveRoots(node.shadowRoot, visitor, nextCtx);
      }
      if ((node.tagName || '').toLowerCase() === 'iframe') {
        try {
          if (node.contentDocument?.body) {
            traverseInteractiveRoots(node.contentDocument.body, visitor, nextCtx);
          }
        } catch {
          // Bỏ qua cross-origin iframe
        }
      }
    }

    const children = node.children || node.childNodes || [];
    for (let i = 0; i < children.length; i++) {
      traverseInteractiveRoots(children[i], visitor, nextCtx);
    }
  }

  /**
   * Thu thập các phần tử tương tác theo độ ưu tiên (ô tìm kiếm -> nội dung chính -> điều hướng),
   * gắn data-voice-id tạm thời và trả về elementMap.
   */
  function collectInteractiveElements(rootDoc, options = {}) {
    const maxItems = Number(options.maxItems) || 150;
    const win = options.win || rootDoc?.defaultView || globalThis;
    const seen = new Set();
    const buckets = [[], [], []];

    const startNode = rootDoc?.body || rootDoc?.documentElement || rootDoc;
    if (!startNode) return { elements: [], elementMap: new Map() };

    const scanCap = maxItems * 3;
    let scannedCount = 0;

    traverseInteractiveRoots(startNode, (el, treeCtx) => {
      if (scannedCount >= scanCap) return;
      if (seen.has(el)) return;
      if (!isInteractiveElement(el)) return;
      if (!isElementVisible(el, win)) return;

      seen.add(el);
      const tag = (el.tagName || '').toLowerCase();
      const role = (el.getAttribute?.('role') || '').toLowerCase() || tag;
      const inputType =
        tag === 'input'
          ? (el.getAttribute?.('type') || el.type || 'text').toLowerCase()
          : '';
      const name = cleanText(el.getAttribute?.('name') || '', 40);
      const placeholder = cleanText(el.getAttribute?.('placeholder') || '', 40);
      const label = extractElementLabel(el);

      if (!label && tag !== 'input' && tag !== 'textarea') {
        return;
      }
      if (isNoisyThumbnailLink(el, label)) {
        return;
      }

      const hint = classifyElementHint(el);
      const priority = getElementPriority(el, hint, treeCtx);
      const href = formatCompactHref(el);
      scannedCount++;

      buckets[priority].push({
        el,
        tag,
        role,
        inputType,
        name,
        hint,
        href,
        placeholder,
        label,
        dangerous: isDangerousLabel(label),
      });
    });

    const ordered = [...buckets[0], ...buckets[1], ...buckets[2]].slice(0, maxItems);
    const items = [];
    const elementMap = new Map();

    for (let i = 0; i < ordered.length; i++) {
      const entry = ordered[i];
      const id = i + 1;
      try {
        entry.el.setAttribute?.('data-voice-id', String(id));
      } catch {
        // Bỏ qua nếu DOM node read-only
      }
      elementMap.set(id, entry.el);
      items.push({
        id,
        tag: entry.tag,
        role: entry.role,
        inputType: entry.inputType,
        name: entry.name,
        hint: entry.hint,
        href: entry.href,
        placeholder: entry.placeholder,
        label: entry.label,
        dangerous: entry.dangerous,
      });
    }

    return { elements: items, elementMap };
  }

  /**
   * Trích xuất nội dung văn bản chính của bài viết để phục vụ lệnh Tóm tắt.
   */
  function extractReadableContent(rootDoc, maxChars = 7000) {
    if (!rootDoc) return '';
    const mainEl =
      rootDoc.querySelector?.('article') ||
      rootDoc.querySelector?.('main') ||
      rootDoc.querySelector?.('[role="main"]') ||
      rootDoc.querySelector?.('#mw-content-text') ||
      rootDoc.body;

    if (!mainEl) return '';

    const chunks = [];
    const skipTags = new Set([
      'SCRIPT',
      'STYLE',
      'NOSCRIPT',
      'NAV',
      'FOOTER',
      'ASIDE',
      'SVG',
      'IFRAME',
    ]);

    function walkText(node) {
      if (!node) return;
      if (node.nodeType === 3) {
        const text = String(node.nodeValue || '')
          .replace(/\s+/g, ' ')
          .trim();
        if (text) chunks.push(text);
        return;
      }
      if (node.nodeType !== 1) return;
      if (skipTags.has((node.tagName || '').toUpperCase())) return;
      if (node.getAttribute?.('aria-hidden') === 'true') return;

      const children = node.childNodes || [];
      for (let i = 0; i < children.length; i++) {
        walkText(children[i]);
      }
    }

    walkText(mainEl);
    const joined = chunks.join(' ').replace(/\s+/g, ' ').trim();
    if (joined.length <= maxChars) return joined;
    return `${joined.slice(0, maxChars)}…`;
  }

  function isYouTubeAdOrShorts(linkEl) {
    if (!linkEl) return true;
    if (typeof linkEl.closest === 'function') {
      const adOrShortsContainer = linkEl.closest(
        'ytd-ad-slot-renderer, ytd-promoted-sparkles-web-renderer, ytd-display-ad-renderer, ytd-reel-shelf-renderer, ytd-rich-shelf-renderer, #fulfilled-layout, [data-ad-impressions]',
      );
      if (adOrShortsContainer) return true;
    }

    const href = String(linkEl.getAttribute?.('href') || linkEl.href || '');
    if (
      href.includes('/shorts/') ||
      href.includes('googleadservices.com') ||
      href.includes('doubleclick.net')
    ) {
      return true;
    }
    return false;
  }

  function findFirstOrganicYouTubeVideo(rootDoc, win = globalThis) {
    if (!rootDoc?.querySelectorAll) return null;
    const candidates = rootDoc.querySelectorAll(
      'ytd-video-renderer a#video-title, ytd-video-renderer a#thumbnail, a#video-title',
    );
    for (let i = 0; i < candidates.length; i++) {
      const candidate = candidates[i];
      if (isYouTubeAdOrShorts(candidate)) continue;
      if (!isElementVisible(candidate, win)) continue;
      return candidate;
    }
    return null;
  }

  function scoreChannelMatch(linkEl, normalizedQuery) {
    if (!normalizedQuery) return 1;
    const card = linkEl.closest?.('ytd-channel-renderer, ytd-video-renderer');
    const text = stripVietnameseDiacritics(
      `${linkEl.innerText || linkEl.textContent || ''} ${linkEl.getAttribute?.('href') || ''} ${card?.textContent || ''}`,
    );
    const compactQuery = normalizedQuery.replace(/\s+/g, '');
    const compactText = text.replace(/\s+/g, '');

    if (text.includes(normalizedQuery) || compactText.includes(compactQuery)) {
      return 100;
    }
    const tokens = normalizedQuery.split(/\s+/).filter((t) => t.length >= 2);
    if (tokens.length === 0) return 1;
    const matchedTokens = tokens.filter((t) => text.includes(t)).length;
    return matchedTokens > 0 ? 10 + matchedTokens * 10 : 1;
  }

  /**
   * Tìm link kênh YouTube phù hợp nhất trên trang kết quả (ưu tiên ytd-channel-renderer, fallback sang kênh của video).
   */
  function findBestYouTubeChannelLink(rootDoc, query = '', win = globalThis) {
    if (!rootDoc?.querySelectorAll) return null;
    const normalizedQuery = stripVietnameseDiacritics(query);

    const primarySelectors =
      'ytd-channel-renderer a#main-link, ytd-channel-renderer a.channel-link, ytd-channel-renderer a[href^="/@"], ytd-channel-renderer a[href^="/channel/"], ytd-channel-renderer a[href^="/c/"]';
    const fallbackSelectors =
      'ytd-video-renderer ytd-channel-name a, #channel-info #channel-name a, ytd-channel-name a, a[href^="/@"]';

    const passes = [
      rootDoc.querySelectorAll(primarySelectors),
      rootDoc.querySelectorAll(fallbackSelectors),
    ];

    for (let p = 0; p < passes.length; p++) {
      const list = passes[p];
      let best = null;
      let bestScore = -1;

      for (let i = 0; i < list.length; i++) {
        const candidate = list[i];
        if (isYouTubeAdOrShorts(candidate)) continue;
        if (!isElementVisible(candidate, win)) continue;
        const score = scoreChannelMatch(candidate, normalizedQuery);
        if (score > bestScore) {
          bestScore = score;
          best = candidate;
        }
      }

      if (best) return best;
    }

    return null;
  }

  function findSearchSubmitButton(el, win = globalThis) {
    const searchRoot =
      typeof el.closest === 'function'
        ? el.closest('yt-searchbox, ytd-searchbox, [role="search"]') ||
          el.closest('form')
        : null;
    const container = searchRoot || el.parentElement;
    if (!container?.querySelector) return null;

    const candidates = container.querySelectorAll
      ? container.querySelectorAll(
          '#search-icon-legacy, button.ytSearchboxComponentSearchButton, button[type="submit"], input[type="submit"], button[aria-label*="Search" i], button[aria-label*="Tìm" i]',
        )
      : [
          container.querySelector(
            '#search-icon-legacy, button.ytSearchboxComponentSearchButton, button[type="submit"], input[type="submit"]',
          ),
        ].filter(Boolean);

    for (let i = 0; i < candidates.length; i++) {
      const btn = candidates[i];
      if (!btn || btn === el) continue;
      if (isElementVisible(btn, win)) return btn;
    }
    return null;
  }

  /**
   * Điền giá trị chuẩn cho React/Polymer bằng native prototype setter và mô phỏng sự kiện thật.
   */
  function fillInputElement(el, text, options = {}) {
    if (!el) {
      return { ok: false, message: 'Không tìm thấy phần tử nhập liệu.' };
    }

    const tag = (el.tagName || '').toLowerCase();
    const inputType = (el.getAttribute?.('type') || el.type || '').toLowerCase();
    if (tag === 'input' && inputType === 'password') {
      return {
        ok: false,
        message: 'Vì lý do bảo mật, từ chối tự động nhập vào ô mật khẩu.',
      };
    }

    el.focus?.();

    const win = el.ownerDocument?.defaultView || globalThis;
    if (tag === 'input' && win.HTMLInputElement?.prototype) {
      const descriptor = Object.getOwnPropertyDescriptor(
        win.HTMLInputElement.prototype,
        'value',
      );
      if (descriptor?.set) {
        descriptor.set.call(el, text);
      } else {
        el.value = text;
      }
    } else if (tag === 'textarea' && win.HTMLTextAreaElement?.prototype) {
      const descriptor = Object.getOwnPropertyDescriptor(
        win.HTMLTextAreaElement.prototype,
        'value',
      );
      if (descriptor?.set) {
        descriptor.set.call(el, text);
      } else {
        el.value = text;
      }
    } else if (el.isContentEditable) {
      el.textContent = text;
    } else {
      el.value = text;
    }

    const InputEventCtor = win.InputEvent || win.Event;
    if (InputEventCtor && typeof el.dispatchEvent === 'function') {
      el.dispatchEvent(
        new InputEventCtor('input', {
          bubbles: true,
          cancelable: true,
          data: text,
          inputType: 'insertText',
        }),
      );
    }
    if (win.Event && typeof el.dispatchEvent === 'function') {
      el.dispatchEvent(new win.Event('change', { bubbles: true }));
    }

    if (options.submit) {
      const submitBtn = findSearchSubmitButton(el, win);
      const form = typeof el.closest === 'function' ? el.closest('form') : null;

      if (submitBtn && typeof submitBtn.click === 'function') {
        submitBtn.click();
      } else if (form && typeof form.requestSubmit === 'function') {
        form.requestSubmit();
      } else if (win.KeyboardEvent && typeof el.dispatchEvent === 'function') {
        const keyInit = {
          key: 'Enter',
          code: 'Enter',
          keyCode: 13,
          which: 13,
          bubbles: true,
          cancelable: true,
        };
        el.dispatchEvent(new win.KeyboardEvent('keydown', keyInit));
        el.dispatchEvent(new win.KeyboardEvent('keypress', keyInit));
        el.dispatchEvent(new win.KeyboardEvent('keyup', keyInit));
      }
    }

    return { ok: true, message: `Đã nhập "${text}".` };
  }

  const exported = {
    DANGEROUS_TEXT_PATTERNS,
    stripVietnameseDiacritics,
    isDangerousLabel,
    isElementVisible,
    isInteractiveElement,
    extractElementLabel,
    collectInteractiveElements,
    extractReadableContent,
    isYouTubeAdOrShorts,
    findFirstOrganicYouTubeVideo,
    findBestYouTubeChannelLink,
    fillInputElement,
  };

  root.__VoiceDomUtils = exported;
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = exported;
  }
})(globalThis);
