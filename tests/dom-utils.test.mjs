import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const domUtilsSource = fs.readFileSync(
  new URL('../extension/src/content/dom-utils.js', import.meta.url),
  'utf8',
);
const sandbox = { globalThis: {} };
sandbox.globalThis = sandbox;
vm.runInNewContext(domUtilsSource, sandbox);
const domUtils = sandbox.__VoiceDomUtils;

function createMockElement({
  tagName = 'DIV',
  attrs = {},
  text = '',
  visible = true,
  type = '',
  value = '',
  children = [],
  shadowRoot = null,
  closestMatch = null,
} = {}) {
  const attrMap = new Map(Object.entries(attrs));
  const dispatched = [];
  const el = {
    nodeType: 1,
    tagName,
    type,
    value,
    innerText: text,
    textContent: text,
    children,
    childNodes: children,
    shadowRoot,
    disabled: Boolean(attrs.disabled),
    isConnected: true,
    dispatched,
    focused: false,
    focus() {
      this.focused = true;
    },
    hasAttribute(k) {
      return attrMap.has(k);
    },
    getAttribute(k) {
      return attrMap.has(k) ? attrMap.get(k) : null;
    },
    setAttribute(k, v) {
      attrMap.set(k, String(v));
    },
    closest(selector) {
      if (typeof closestMatch === 'function') return closestMatch(selector);
      return null;
    },
    querySelector() {
      return null;
    },
    getBoundingClientRect() {
      return visible
        ? { top: 100, bottom: 140, width: 120, height: 40 }
        : { top: 0, bottom: 0, width: 0, height: 0 };
    },
    dispatchEvent(ev) {
      dispatched.push(ev);
      return true;
    },
  };
  return el;
}

const mockWindow = {
  innerHeight: 900,
  getComputedStyle: () => ({
    display: 'block',
    visibility: 'visible',
    opacity: '1',
  }),
  Event: class {
    constructor(type, init) {
      this.type = type;
      Object.assign(this, init);
    }
  },
  InputEvent: class {
    constructor(type, init) {
      this.type = type;
      Object.assign(this, init);
    }
  },
  KeyboardEvent: class {
    constructor(type, init) {
      this.type = type;
      Object.assign(this, init);
    }
  },
};

test('collectInteractiveElements finds visible elements including Shadow DOM and stamps data-voice-id', () => {
  const shadowBtn = createMockElement({
    tagName: 'BUTTON',
    text: 'Nút trong Shadow DOM',
  });
  const hostEl = createMockElement({
    tagName: 'YTD-MASTHEAD',
    shadowRoot: { children: [shadowBtn], childNodes: [shadowBtn] },
  });
  const hiddenLink = createMockElement({
    tagName: 'A',
    attrs: { href: '/hidden' },
    text: 'Link ẩn',
    visible: false,
  });
  const deleteBtn = createMockElement({
    tagName: 'DIV',
    attrs: { role: 'button' },
    text: 'Xóa bài viết',
  });
  const passwordInput = createMockElement({
    tagName: 'INPUT',
    attrs: { type: 'password', placeholder: 'Nhập mật khẩu' },
    type: 'password',
    value: 'super-secret-value',
  });

  const body = createMockElement({
    tagName: 'BODY',
    children: [hostEl, hiddenLink, deleteBtn, passwordInput],
  });
  const doc = { body, defaultView: mockWindow };

  const { elements, elementMap } = domUtils.collectInteractiveElements(doc, {
    win: mockWindow,
  });

  assert.equal(elements.length, 3);

  // Ô input được ưu tiên lên đầu (không rò rỉ value của ô password)
  assert.equal(elements[0].inputType, 'password');
  assert.equal(elements[0].label, 'Nhập mật khẩu');
  assert.equal(elements[0].id, 1);

  assert.equal(elements[1].label, 'Nút trong Shadow DOM');
  assert.equal(elements[1].id, 2);
  assert.equal(shadowBtn.getAttribute('data-voice-id'), '2');
  assert.equal(elementMap.get(2), shadowBtn);

  assert.equal(elements[2].label, 'Xóa bài viết');
  assert.equal(elements[2].dangerous, true);
});

test('findFirstOrganicYouTubeVideo skips ads and Shorts', () => {
  const adVideo = createMockElement({
    tagName: 'A',
    attrs: { id: 'video-title', href: '/watch?v=ad123' },
    text: 'Quảng cáo',
    closestMatch: (sel) => (sel.includes('ytd-ad-slot-renderer') ? {} : null),
  });
  const shortsVideo = createMockElement({
    tagName: 'A',
    attrs: { id: 'video-title', href: '/shorts/abc' },
    text: 'Shorts',
  });
  const realVideo = createMockElement({
    tagName: 'A',
    attrs: { id: 'video-title', href: '/watch?v=real999' },
    text: 'Bài hát thật',
  });

  const doc = {
    querySelectorAll: () => [adVideo, shortsVideo, realVideo],
  };

  const found = domUtils.findFirstOrganicYouTubeVideo(doc, mockWindow);
  assert.equal(found, realVideo);
});

test('fillInputElement refuses password fields and dispatches input/change/submit events', () => {
  const pwd = createMockElement({
    tagName: 'INPUT',
    attrs: { type: 'password' },
    type: 'password',
  });
  const pwdRes = domUtils.fillInputElement(pwd, '123456');
  assert.equal(pwdRes.ok, false);

  const searchInput = createMockElement({
    tagName: 'INPUT',
    attrs: { type: 'text' },
    type: 'text',
  });
  searchInput.ownerDocument = { defaultView: mockWindow };

  const res = domUtils.fillInputElement(searchInput, 'Sơn Tùng', { submit: true });
  assert.equal(res.ok, true);
  assert.equal(searchInput.focused, true);
  assert.equal(searchInput.value, 'Sơn Tùng');
  assert.ok(searchInput.dispatched.some((e) => e.type === 'input'));
  assert.ok(searchInput.dispatched.some((e) => e.type === 'change'));
  assert.ok(searchInput.dispatched.some((e) => e.type === 'keydown' && e.key === 'Enter'));
});

test('extractReadableContent skips script/nav/footer and joins article text', () => {
  const doc = {
    querySelector: (sel) => {
      if (sel === 'article') {
        return {
          nodeType: 1,
          tagName: 'ARTICLE',
          getAttribute: () => null,
          childNodes: [
            { nodeType: 1, tagName: 'NAV', getAttribute: () => null, childNodes: [{ nodeType: 3, nodeValue: 'Menu' }] },
            { nodeType: 1, tagName: 'SCRIPT', getAttribute: () => null, childNodes: [{ nodeType: 3, nodeValue: 'alert(1)' }] },
            { nodeType: 1, tagName: 'P', getAttribute: () => null, childNodes: [{ nodeType: 3, nodeValue: 'Đoạn văn chính.' }] },
          ],
        };
      }
      return null;
    },
  };

  assert.equal(domUtils.extractReadableContent(doc), 'Đoạn văn chính.');
});

test('collectInteractiveElements prioritizes searchbox and main channel cards over sidebar', () => {
  const sidebarLink = createMockElement({
    tagName: 'A',
    attrs: { href: '/feed/subscriptions' },
    text: 'Kênh đăng ký',
  });
  const sidebar = createMockElement({
    tagName: 'YTD-MINI-GUIDE-RENDERER',
    children: [sidebarLink],
  });
  const searchInput = createMockElement({
    tagName: 'INPUT',
    attrs: { name: 'search_query', role: 'combobox', placeholder: 'Tìm kiếm' },
    type: 'text',
  });
  const channelLink = createMockElement({
    tagName: 'A',
    attrs: { id: 'main-link', href: '/@MixiGaming' },
    text: 'MixiGaming Official',
  });
  const mainArea = createMockElement({
    tagName: 'YTD-PAGE-MANAGER',
    children: [channelLink],
  });

  const body = createMockElement({
    tagName: 'BODY',
    children: [sidebar, mainArea, searchInput],
  });
  const doc = { body, defaultView: mockWindow };

  const { elements } = domUtils.collectInteractiveElements(doc, {
    win: mockWindow,
  });

  assert.equal(elements.length, 3);
  assert.equal(elements[0].name, 'search_query');
  assert.equal(elements[0].hint, 'searchbox');
  assert.equal(elements[1].label, 'MixiGaming Official');
  assert.equal(elements[1].hint, 'channel');
  assert.equal(elements[2].label, 'Kênh đăng ký');
});

test('findBestYouTubeChannelLink matches Vietnamese channel query and skips ads', () => {
  const adChannel = createMockElement({
    tagName: 'A',
    attrs: { id: 'main-link', href: '/@AdChannel' },
    text: 'Quảng cáo Sơn Tùng',
    closestMatch: (sel) => (sel.includes('ytd-ad-slot-renderer') ? {} : null),
  });
  const otherChannel = createMockElement({
    tagName: 'A',
    attrs: { id: 'main-link', href: '/@OtherMusic' },
    text: 'Fanpage Tổng Hợp',
  });
  const targetChannel = createMockElement({
    tagName: 'A',
    attrs: { id: 'main-link', href: '/@SonTungMTPOfficial' },
    text: 'Sơn Tùng M-TP Official',
  });

  const doc = {
    querySelectorAll: (sel) =>
      sel.includes('ytd-channel-renderer')
        ? [adChannel, otherChannel, targetChannel]
        : [],
  };

  const found = domUtils.findBestYouTubeChannelLink(doc, 'sơn tùng', mockWindow);
  assert.equal(found, targetChannel);
});

test('fillInputElement clicks outer yt-searchbox search button when sibling outside form', () => {
  let buttonClicked = false;
  const searchButton = createMockElement({
    tagName: 'BUTTON',
    attrs: { 'aria-label': 'Tìm kiếm', class: 'ytSearchboxComponentSearchButton' },
  });
  searchButton.click = () => {
    buttonClicked = true;
  };
  const ytSearchbox = {
    querySelectorAll: () => [searchButton],
    querySelector: () => searchButton,
  };
  const input = createMockElement({
    tagName: 'INPUT',
    attrs: { name: 'search_query', type: 'text' },
    type: 'text',
    closestMatch: (sel) =>
      sel.includes('yt-searchbox') ? ytSearchbox : null,
  });
  input.ownerDocument = { defaultView: mockWindow };

  const res = domUtils.fillInputElement(input, 'MixiGaming', { submit: true });
  assert.equal(res.ok, true);
  assert.equal(buttonClicked, true);
});

test('collectInteractiveElements skips noisy YouTube timestamp thumbnails and preserves tab-title & href', () => {
  const noisyThumb = createMockElement({
    tagName: 'A',
    attrs: { id: 'thumbnail', href: '/watch?v=abc' },
    text: '12:34',
  });
  const videoTitle = createMockElement({
    tagName: 'A',
    attrs: { id: 'video-title', href: '/watch?v=abc' },
    text: 'Video mới nhất của kênh',
  });
  const videoTab = createMockElement({
    tagName: 'YT-TAB-SHAPE',
    attrs: { role: 'tab', 'tab-title': 'Video' },
    text: '',
  });
  const body = createMockElement({
    tagName: 'BODY',
    children: [noisyThumb, videoTitle, videoTab],
  });

  const { elements } = domUtils.collectInteractiveElements(
    { body, defaultView: mockWindow },
    { win: mockWindow },
  );

  assert.equal(elements.length, 2);
  assert.equal(elements[0].label, 'Video mới nhất của kênh');
  assert.equal(elements[0].href, '/watch?v=abc');
  assert.equal(elements[1].label, 'Video');
  assert.equal(elements[1].hint, 'tab');
});
