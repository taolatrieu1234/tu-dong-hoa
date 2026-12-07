import { DEFAULT_SETTINGS } from '../shared/constants.js';

const el = {
  geminiApiKey: document.getElementById('geminiApiKey'),
  toggleKeyBtn: document.getElementById('toggleKeyBtn'),
  modelCooldownMs: document.getElementById('modelCooldownMs'),
  requestTimeoutMs: document.getElementById('requestTimeoutMs'),
  testApiBtn: document.getElementById('testApiBtn'),
  testApiStatus: document.getElementById('testApiStatus'),
  maxAgentSteps: document.getElementById('maxAgentSteps'),
  safetyConfirmEnabled: document.getElementById('safetyConfirmEnabled'),
  saveBtn: document.getElementById('saveBtn'),
  resetBtn: document.getElementById('resetBtn'),
  saveStatus: document.getElementById('saveStatus'),
};

function applyForm(settings) {
  el.geminiApiKey.value = settings.geminiApiKey || '';
  el.modelCooldownMs.value =
    settings.modelCooldownMs ?? DEFAULT_SETTINGS.modelCooldownMs;
  el.requestTimeoutMs.value =
    settings.requestTimeoutMs ?? DEFAULT_SETTINGS.requestTimeoutMs;
  el.maxAgentSteps.value =
    settings.maxAgentSteps ?? DEFAULT_SETTINGS.maxAgentSteps;
  el.safetyConfirmEnabled.checked = settings.safetyConfirmEnabled !== false;
}

function readForm() {
  const stepsRaw = Number(el.maxAgentSteps.value) || DEFAULT_SETTINGS.maxAgentSteps;
  return {
    geminiApiKey: el.geminiApiKey.value.trim(),
    modelCooldownMs: Math.max(
      5000,
      Number(el.modelCooldownMs.value) || DEFAULT_SETTINGS.modelCooldownMs,
    ),
    requestTimeoutMs: Math.max(
      3000,
      Number(el.requestTimeoutMs.value) || DEFAULT_SETTINGS.requestTimeoutMs,
    ),
    maxAgentSteps: Math.min(15, Math.max(1, Math.trunc(stepsRaw))),
    safetyConfirmEnabled: el.safetyConfirmEnabled.checked,
  };
}

function setStatus(target, text, kind = '') {
  target.textContent = text;
  target.className = `status-inline ${kind}`.trim();
}

async function loadSettings() {
  const res = await chrome.runtime.sendMessage({ type: 'GET_SETTINGS' });
  applyForm(res?.settings || DEFAULT_SETTINGS);
}

el.toggleKeyBtn.addEventListener('click', () => {
  const isPassword = el.geminiApiKey.type === 'password';
  el.geminiApiKey.type = isPassword ? 'text' : 'password';
  el.toggleKeyBtn.textContent = isPassword ? 'Ẩn' : 'Hiện';
});

el.testApiBtn.addEventListener('click', async () => {
  const apiKey = el.geminiApiKey.value.trim();
  if (!apiKey) {
    setStatus(el.testApiStatus, 'Vui lòng nhập Gemini API Key trước.', 'err');
    return;
  }
  setStatus(el.testApiStatus, 'Đang kiểm tra kết nối Gemini...');
  const res = await chrome.runtime.sendMessage({
    type: 'TEST_GEMINI_CONNECTION',
    apiKey,
  });
  if (res?.ok) {
    setStatus(el.testApiStatus, 'Kết nối Gemini API thành công.', 'ok');
  } else {
    setStatus(el.testApiStatus, res?.error || 'Kết nối thất bại.', 'err');
  }
});

el.saveBtn.addEventListener('click', async () => {
  const settings = readForm();
  await chrome.runtime.sendMessage({ type: 'SAVE_SETTINGS', settings });
  setStatus(el.saveStatus, 'Đã lưu cấu hình.', 'ok');
  setTimeout(() => setStatus(el.saveStatus, ''), 2500);
});

el.resetBtn.addEventListener('click', async () => {
  applyForm(DEFAULT_SETTINGS);
  await chrome.runtime.sendMessage({
    type: 'SAVE_SETTINGS',
    settings: DEFAULT_SETTINGS,
  });
  setStatus(el.saveStatus, 'Đã khôi phục mặc định.', 'ok');
});

loadSettings();
