import { DEFAULT_SETTINGS } from '../shared/constants.js';

const ui = {
  statusDot: document.getElementById('statusDot'),
  openOptionsBtn: document.getElementById('openOptionsBtn'),
  apiWarning: document.getElementById('apiWarning'),
  commandForm: document.getElementById('commandForm'),
  commandInput: document.getElementById('commandInput'),
  runBtn: document.getElementById('runBtn'),
  stopCmdBtn: document.getElementById('stopCmdBtn'),
  confirmCard: document.getElementById('confirmCard'),
  confirmReason: document.getElementById('confirmReason'),
  confirmYesBtn: document.getElementById('confirmYesBtn'),
  confirmNoBtn: document.getElementById('confirmNoBtn'),
  summaryCard: document.getElementById('summaryCard'),
  summaryText: document.getElementById('summaryText'),
  closeSummaryBtn: document.getElementById('closeSummaryBtn'),
  clearLogBtn: document.getElementById('clearLogBtn'),
  logList: document.getElementById('logList'),
};

let settings = { ...DEFAULT_SETTINGS };
let isRunning = false;

function appendLog(text, kind = 'done') {
  const li = document.createElement('li');
  li.className = `log-item ${kind}`;
  const time = new Date().toLocaleTimeString('vi-VN', {
    hour12: false,
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
  li.textContent = `[${time}] ${text}`;
  ui.logList.prepend(li);
  while (ui.logList.children.length > 40) {
    ui.logList.removeChild(ui.logList.lastChild);
  }
}

function setRunningState(running, dotState = '') {
  isRunning = running;
  ui.runBtn.disabled = running;
  ui.runBtn.textContent = running ? 'Đang thực thi...' : '▶ Chạy tác vụ';
  ui.statusDot.className = 'dot';
  if (running) {
    ui.statusDot.classList.add('running');
  } else if (dotState === 'done') {
    ui.statusDot.classList.add('done');
  }
}

async function refreshSettings() {
  const res = await chrome.runtime.sendMessage({ type: 'GET_SETTINGS' });
  settings = { ...DEFAULT_SETTINGS, ...(res?.settings || {}) };
  ui.apiWarning.classList.toggle('hidden', Boolean(settings.geminiApiKey));
}

async function executeCommand(rawText) {
  const command = String(rawText || '').trim();
  if (!command || isRunning) return;

  await refreshSettings();
  setRunningState(true);
  ui.confirmCard.classList.add('hidden');
  appendLog(`Yêu cầu: "${command}"`, 'thinking');

  const commandId = `cmd_${Date.now()}`;
  try {
    await chrome.runtime.sendMessage({
      type: 'EXECUTE_COMMAND',
      command,
      commandId,
    });
  } catch (err) {
    appendLog(`Lỗi gửi lệnh: ${err.message}`, 'error');
    setRunningState(false);
  }
}

ui.openOptionsBtn.addEventListener('click', () => {
  chrome.runtime.openOptionsPage();
});

ui.commandForm.addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const text = ui.commandInput.value.trim();
  if (!text) return;
  ui.commandInput.value = '';
  await executeCommand(text);
});

ui.commandInput.addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter' && !ev.shiftKey) {
    ev.preventDefault();
    ui.commandForm.requestSubmit();
  }
});

ui.stopCmdBtn.addEventListener('click', async () => {
  await chrome.runtime.sendMessage({ type: 'CANCEL_COMMAND' });
  setRunningState(false);
  appendLog('Đã gửi yêu cầu dừng tác vụ.', 'done');
});

ui.confirmYesBtn.addEventListener('click', async () => {
  ui.confirmCard.classList.add('hidden');
  setRunningState(true);
  await chrome.runtime.sendMessage({ type: 'CONFIRM_PENDING_ACTION' });
});

ui.confirmNoBtn.addEventListener('click', async () => {
  ui.confirmCard.classList.add('hidden');
  await chrome.runtime.sendMessage({ type: 'REJECT_PENDING_ACTION' });
  setRunningState(false);
});

ui.closeSummaryBtn.addEventListener('click', () => {
  ui.summaryCard.classList.add('hidden');
});

ui.clearLogBtn.addEventListener('click', () => {
  ui.logList.innerHTML = '';
});

chrome.runtime.onMessage.addListener((message) => {
  switch (message?.type) {
    case 'COMMAND_STATUS':
      appendLog(
        message.message,
        message.status === 'error' ? 'error' : message.status === 'step_done' ? 'done' : 'thinking',
      );
      break;

    case 'CONFIRMATION_REQUIRED':
      ui.confirmReason.textContent =
        message.action?.confirmationReason || message.message;
      ui.confirmCard.classList.remove('hidden');
      setRunningState(false);
      appendLog(message.message, 'thinking');
      break;

    case 'COMMAND_RESULT':
      ui.confirmCard.classList.add('hidden');
      setRunningState(false, message.status === 'error' ? '' : 'done');
      if (message.summaryAnswer) {
        ui.summaryText.textContent = message.summaryAnswer;
        ui.summaryCard.classList.remove('hidden');
      }
      appendLog(
        message.message || 'Hoàn tất.',
        message.status === 'error' ? 'error' : 'done',
      );
      break;
  }
});

refreshSettings();
