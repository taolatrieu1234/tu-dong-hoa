export const GEMINI_MODELS = Object.freeze([
  'gemini-4-hydrogen',
  'gemini-3.8-flash',
  'gemini-3.6-flash',
  'gemini-3-flash-preview',
  'gemini-3.5-flash-lite',
]);

export const GEMINI_API_BASE =
  'https://generativelanguage.googleapis.com/v1beta/models';

export const MODEL_COOLDOWN_MS = 45_000;
export const MODEL_TIMEOUT_MS = 12_000;
export const DEFAULT_MAX_AGENT_STEPS = 8;

export const ACTIONS = Object.freeze({
  NAVIGATE: 'NAVIGATE',
  SEARCH_ON_SITE: 'SEARCH_ON_SITE',
  CLICK_TARGET: 'CLICK_TARGET',
  TYPE_TEXT: 'TYPE_TEXT',
  SCROLL: 'SCROLL',
  MEDIA_CONTROL: 'MEDIA_CONTROL',
  TAB_CONTROL: 'TAB_CONTROL',
  WAIT: 'WAIT',
  READ_PAGE: 'READ_PAGE',
  SUMMARIZE: 'SUMMARIZE',
  FINISH: 'FINISH',
  CANCEL: 'CANCEL',
  NOOP: 'NOOP',
});

export const STORAGE_KEYS = Object.freeze({
  SETTINGS: 'voicepilot_settings',
  MODEL_COOLDOWNS: 'voicepilot_model_cooldowns',
  PENDING_CONFIRMATION: 'voicepilot_pending_confirmation',
});

export const DEFAULT_SETTINGS = Object.freeze({
  geminiApiKey: '',
  safetyConfirmEnabled: true,
  maxAgentSteps: DEFAULT_MAX_AGENT_STEPS,
  modelCooldownMs: MODEL_COOLDOWN_MS,
  requestTimeoutMs: MODEL_TIMEOUT_MS,
});

export const DANGEROUS_KEYWORDS = Object.freeze([
  'xóa',
  'xoá',
  'gửi',
  'đăng xuất',
  'thoát tài khoản',
  'thanh toán',
  'đặt hàng',
  'mua ngay',
  'chuyển khoản',
  'xác nhận mua',
  'hủy đơn',
  'huỷ đơn',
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
]);

export const RESTRICTED_URL_PREFIXES = Object.freeze([
  'chrome://',
  'chrome-extension://',
  'edge://',
  'about:',
  'devtools://',
  'view-source:',
  'https://chrome.google.com/webstore',
  'https://chromewebstore.google.com',
]);

export const SITE_SEARCH_URLS = Object.freeze({
  youtube: 'https://www.youtube.com/results?search_query=',
  google: 'https://www.google.com/search?q=',
  wikipedia: 'https://vi.wikipedia.org/w/index.php?search=',
  github: 'https://github.com/search?q=',
});
