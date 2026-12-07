import {
  ACTIONS,
  DEFAULT_MAX_AGENT_STEPS,
  DEFAULT_SETTINGS,
  RESTRICTED_URL_PREFIXES,
  SITE_SEARCH_URLS,
  STORAGE_KEYS,
} from '../shared/constants.js';
import { matchConfirmationReply, matchFastPath } from '../shared/fast-path.js';
import {
  GeminiRouterError,
  callGeminiWithFallback,
  createChromeSessionCooldownStore,
} from '../shared/gemini-router.js';

const activeControllers = new Map();

async function getSettings() {
  const stored = await chrome.storage.local.get(STORAGE_KEYS.SETTINGS);
  return { ...DEFAULT_SETTINGS, ...(stored?.[STORAGE_KEYS.SETTINGS] || {}) };
}

async function saveSettings(partial) {
  const current = await getSettings();
  const next = { ...current, ...partial };
  await chrome.storage.local.set({ [STORAGE_KEYS.SETTINGS]: next });
  return next;
}

function isRestrictedUrl(url = '') {
  if (!url) return true;
  return RESTRICTED_URL_PREFIXES.some((prefix) => url.startsWith(prefix));
}

function broadcastToUi(payload) {
  chrome.runtime.sendMessage(payload).catch(() => {
    // Side Panel / Options có thể chưa mở
  });
}

function abortableSleep(ms, signal) {
  if (ms <= 0) return Promise.resolve();
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new Error('Cancelled'));
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new Error('Cancelled'));
    };
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

async function getActiveTab() {
  const [tab] = await chrome.tabs.query({
    active: true,
    lastFocusedWindow: true,
  });
  return tab || null;
}

async function getWorkingTab(tabId) {
  if (tabId) {
    const tab = await chrome.tabs.get(tabId).catch(() => null);
    if (tab) return tab;
  }
  return await getActiveTab();
}

async function sendToTabWithAutoInject(tabId, message) {
  try {
    return await chrome.tabs.sendMessage(tabId, message);
  } catch {
    const tab = await chrome.tabs.get(tabId).catch(() => null);
    if (!tab || isRestrictedUrl(tab.url)) {
      throw new Error(
        'Không thể chạy trên trang hệ thống của trình duyệt hoặc tab không hợp lệ.',
      );
    }

    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ['src/content/dom-utils.js', 'src/content/content-script.js'],
      });
    } catch (injectErr) {
      if (tab.url?.startsWith('file://')) {
        throw new Error(
          'Trang file:// mặc định bị khóa. Hãy bật "Allow access to file URLs" trong cài đặt Extension.',
        );
      }
      throw new Error(`Không thể kết nối vào trang web: ${injectErr.message}`);
    }

    return await chrome.tabs.sendMessage(tabId, message);
  }
}

async function waitForTabAndSpaReady(tabId, signal) {
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    if (signal?.aborted) throw new Error('Cancelled');
    const tab = await chrome.tabs.get(tabId).catch(() => null);
    if (!tab) return null;
    if (tab.status === 'complete') break;
    await abortableSleep(150, signal);
  }

  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (!tab || isRestrictedUrl(tab.url)) return tab;

  try {
    await sendToTabWithAutoInject(tabId, { type: 'WAIT_FOR_PAGE_READY' });
  } catch {
    // Bỏ qua nếu trang vừa chuyển hướng tiếp
  }
  return await chrome.tabs.get(tabId).catch(() => tab);
}

async function getPageContext(tab, goal, forceIncludeArticle = false) {
  if (!tab || !tab.id || isRestrictedUrl(tab.url)) {
    return {
      url: tab?.url || '',
      title: tab?.title || '',
      restricted: true,
      elements: [],
      articleText: '',
    };
  }

  const goalHintsArticle =
    /(tóm tắt|nội dung|bài báo|bài viết|đọc trang|trang này nói gì|giải thích|thông tin|bao nhiêu|là gì|summarize|summary|article|read|explain)/i.test(
      goal,
    );

  const includeArticle = forceIncludeArticle || goalHintsArticle;

  try {
    const response = await sendToTabWithAutoInject(tab.id, {
      type: 'GET_PAGE_CONTEXT',
      includeElements: true,
      includeArticle,
      maxArticleChars: forceIncludeArticle ? 8000 : 3500,
    });
    return {
      url: tab.url || '',
      title: tab.title || '',
      restricted: false,
      elements: Array.isArray(response?.elements) ? response.elements : [],
      articleText:
        typeof response?.articleText === 'string' ? response.articleText : '',
    };
  } catch {
    return {
      url: tab.url || '',
      title: tab.title || '',
      restricted: true,
      elements: [],
      articleText: '',
    };
  }
}

async function savePendingConfirmation(entry) {
  await chrome.storage.session.set({
    [STORAGE_KEYS.PENDING_CONFIRMATION]: entry,
  });
}

async function getPendingConfirmation() {
  const data = await chrome.storage.session.get(
    STORAGE_KEYS.PENDING_CONFIRMATION,
  );
  return data?.[STORAGE_KEYS.PENDING_CONFIRMATION] || null;
}

async function clearPendingConfirmation() {
  await chrome.storage.session.remove(STORAGE_KEYS.PENDING_CONFIRMATION);
}

function buildSearchUrl(site, query) {
  const baseUrl = SITE_SEARCH_URLS[site] || SITE_SEARCH_URLS.google;
  return `${baseUrl}${encodeURIComponent(query || '')}`;
}

async function openOrNavigateTab(url, activeTab) {
  const canReuseActive =
    activeTab &&
    activeTab.id &&
    (!activeTab.url ||
      activeTab.url.startsWith('chrome://newtab') ||
      activeTab.url === 'about:blank' ||
      !isRestrictedUrl(activeTab.url));

  if (canReuseActive) {
    return await chrome.tabs.update(activeTab.id, { url, active: true });
  }
  return await chrome.tabs.create({ url, active: true });
}

async function executeTabControl(tabCommand, activeTab) {
  switch (tabCommand) {
    case 'new': {
      const created = await chrome.tabs.create({ active: true });
      return { ok: true, message: 'Đã mở tab mới.', tabId: created?.id };
    }
    case 'close': {
      if (!activeTab?.id) return { ok: false, message: 'Không tìm thấy tab.' };
      await chrome.tabs.remove(activeTab.id);
      const nextActive = await getActiveTab();
      return {
        ok: true,
        message: 'Đã đóng tab hiện tại.',
        tabId: nextActive?.id,
      };
    }
    case 'reload':
      if (!activeTab?.id) return { ok: false, message: 'Không tìm thấy tab.' };
      await chrome.tabs.reload(activeTab.id);
      return {
        ok: true,
        message: 'Đang tải lại trang.',
        tabId: activeTab.id,
      };
    case 'back':
      if (!activeTab?.id) return { ok: false, message: 'Không tìm thấy tab.' };
      await chrome.tabs.goBack(activeTab.id);
      return {
        ok: true,
        message: 'Đã quay lại trang trước.',
        tabId: activeTab.id,
      };
    case 'forward':
      if (!activeTab?.id) return { ok: false, message: 'Không tìm thấy tab.' };
      await chrome.tabs.goForward(activeTab.id);
      return {
        ok: true,
        message: 'Đã đi tới trang sau.',
        tabId: activeTab.id,
      };
    case 'next':
    case 'prev': {
      const tabs = await chrome.tabs.query({ currentWindow: true });
      if (tabs.length <= 1) {
        return { ok: false, message: 'Chỉ có một tab trong cửa sổ hiện tại.' };
      }
      const idx = tabs.findIndex((t) => t.id === activeTab?.id);
      const offset = tabCommand === 'next' ? 1 : -1;
      const nextIdx = (Math.max(0, idx) + offset + tabs.length) % tabs.length;
      const updated = await chrome.tabs.update(tabs[nextIdx].id, {
        active: true,
      });
      return {
        ok: true,
        message:
          tabCommand === 'next'
            ? 'Đã chuyển sang tab tiếp theo.'
            : 'Đã chuyển về tab trước.',
        tabId: updated?.id || tabs[nextIdx].id,
      };
    }
    default:
      return { ok: false, message: `Lệnh tab không hỗ trợ: ${tabCommand}` };
  }
}

async function executeSingleAction(action, activeTab, signal) {
  switch (action.action) {
    case ACTIONS.NAVIGATE: {
      const targetTab = await openOrNavigateTab(action.url, activeTab);
      return {
        ok: true,
        navigated: true,
        message: action.note || `Đang mở ${action.url}`,
        tabId: targetTab?.id,
      };
    }

    case ACTIONS.SEARCH_ON_SITE: {
      const site = action.site || 'youtube';
      const targetUrl = buildSearchUrl(site, action.query);
      const targetTab = await openOrNavigateTab(targetUrl, activeTab);
      return {
        ok: true,
        navigated: true,
        message: action.note || `Đang tìm "${action.query}" trên ${site}.`,
        tabId: targetTab?.id,
      };
    }

    case ACTIONS.TAB_CONTROL: {
      const res = await executeTabControl(action.tabCommand, activeTab);
      return { ...res, navigated: true };
    }

    case ACTIONS.CLICK_TARGET:
    case ACTIONS.TYPE_TEXT:
    case ACTIONS.SCROLL:
    case ACTIONS.MEDIA_CONTROL: {
      if (!activeTab?.id) {
        return { ok: false, message: 'Không có tab đang mở.' };
      }
      if (isRestrictedUrl(activeTab.url)) {
        return {
          ok: false,
          message:
            'Không thể thao tác trên trang hệ thống (chrome://, Chrome Web Store...).',
        };
      }

      const result = await sendToTabWithAutoInject(activeTab.id, {
        type: 'EXECUTE_DOM_ACTION',
        action,
      });

      const mayNavigate =
        action.action === ACTIONS.CLICK_TARGET ||
        (action.action === ACTIONS.TYPE_TEXT && Boolean(action.submit));

      return {
        ok: Boolean(result?.ok),
        navigated: mayNavigate && Boolean(result?.ok),
        message: result?.message || action.note || 'Đã thực hiện thao tác.',
        tabId: activeTab.id,
      };
    }

    case ACTIONS.WAIT: {
      await abortableSleep(action.waitMs || 800, signal);
      return {
        ok: true,
        navigated: true,
        message: `Đã chờ ${action.waitMs || 800}ms để trang ổn định.`,
        tabId: activeTab?.id,
      };
    }

    case ACTIONS.READ_PAGE: {
      return {
        ok: true,
        requestFullArticle: true,
        message: 'Đang đọc toàn bộ nội dung trang hiện tại.',
        tabId: activeTab?.id,
      };
    }

    case ACTIONS.SUMMARIZE:
    case ACTIONS.FINISH: {
      return {
        ok: true,
        message: action.note || 'Đã hoàn thành mục tiêu.',
        tabId: activeTab?.id,
      };
    }

    case ACTIONS.NOOP:
    default: {
      return {
        ok: false,
        message:
          action.note || 'Không thể thực hiện thêm hành động phù hợp.',
        tabId: activeTab?.id,
      };
    }
  }
}

function describeActionForHistory(action, execResult) {
  const base = (() => {
    switch (action.action) {
      case ACTIONS.NAVIGATE:
        return `NAVIGATE(${action.url})`;
      case ACTIONS.SEARCH_ON_SITE:
        return `SEARCH_ON_SITE(${action.site}, "${action.query}")`;
      case ACTIONS.CLICK_TARGET:
        return `CLICK_TARGET(#${action.targetId} "${action.targetLabel || ''}")`;
      case ACTIONS.TYPE_TEXT:
        return `TYPE_TEXT(#${action.targetId}, "${action.text}", submit=${Boolean(action.submit)})`;
      case ACTIONS.SCROLL:
        return `SCROLL(${action.direction})`;
      case ACTIONS.TAB_CONTROL:
        return `TAB_CONTROL(${action.tabCommand})`;
      case ACTIONS.MEDIA_CONTROL:
        return `MEDIA_CONTROL(${action.mediaCommand})`;
      case ACTIONS.WAIT:
        return `WAIT(${action.waitMs}ms)`;
      case ACTIONS.READ_PAGE:
        return 'READ_PAGE';
      default:
        return action.action;
    }
  })();
  return `${base} -> ${execResult.message}`;
}

function buildActionSignature(action, currentUrl) {
  return [
    action.action,
    action.targetId ?? '',
    action.url || '',
    action.site || '',
    action.query || '',
    action.text || '',
    action.tabCommand || '',
    action.direction || '',
    currentUrl || '',
  ].join('|');
}

async function runAgentLoop({
  goal,
  commandId,
  settings,
  initialTabId = null,
  initialHistory = [],
  startStep = 1,
  resumedPlan = null,
}) {
  const maxSteps = Math.min(
    15,
    Math.max(1, Number(settings.maxAgentSteps) || DEFAULT_MAX_AGENT_STEPS),
  );
  const controller = new AbortController();
  activeControllers.set(commandId, controller);

  const history = [...initialHistory];
  let workingTabId = initialTabId;
  let forceIncludeArticle = false;
  let needsPageReadyWait = false;
  let lastSig = '';
  let repeatCount = 0;

  try {
    const cooldownStore = createChromeSessionCooldownStore();

    for (let step = startStep; step <= maxSteps; step++) {
      if (controller.signal.aborted) {
        throw new GeminiRouterError('CANCELLED', 'Lệnh đã bị hủy bởi người dùng.');
      }

      let currentTab = await getWorkingTab(workingTabId);
      workingTabId = currentTab?.id || null;

      if (needsPageReadyWait && workingTabId) {
        broadcastToUi({
          type: 'COMMAND_STATUS',
          commandId,
          status: 'thinking',
          message: `Bước ${step}/${maxSteps}: Đang chờ trang ổn định...`,
        });
        currentTab = await waitForTabAndSpaReady(workingTabId, controller.signal);
        needsPageReadyWait = false;
      }

      let plan;
      let modelUsed = 'confirmed';

      if (resumedPlan && step === startStep) {
        plan = resumedPlan;
        resumedPlan = null;
      } else {
        broadcastToUi({
          type: 'COMMAND_STATUS',
          commandId,
          status: 'thinking',
          message: `Bước ${step}/${maxSteps}: AI đang phân tích trang...`,
        });

        const pageContext = await getPageContext(
          currentTab,
          goal,
          forceIncludeArticle,
        );
        forceIncludeArticle = false;

        const routed = await callGeminiWithFallback({
          apiKey: settings.geminiApiKey,
          goal,
          pageContext,
          agentState: { step, maxSteps, history },
          settings,
          cooldownStore,
          signal: controller.signal,
        });
        plan = routed.plan;
        modelUsed = routed.modelUsed;
      }

      if (plan.thought) {
        broadcastToUi({
          type: 'COMMAND_STATUS',
          commandId,
          status: 'thinking',
          message: `Bước ${step}/${maxSteps}: ${plan.thought}`,
        });
      }

      let breakLoop = false;
      let batchSummary = plan.summaryAnswer || '';

      for (let i = 0; i < plan.actions.length; i++) {
        if (controller.signal.aborted) {
          throw new GeminiRouterError('CANCELLED', 'Lệnh đã bị hủy bởi người dùng.');
        }

        const act = plan.actions[i];

        if (act.action === ACTIONS.FINISH) {
          breakLoop = true;
          break;
        }

        if (act.action === ACTIONS.SUMMARIZE) {
          batchSummary = plan.summaryAnswer || act.note || plan.finalReply;
          breakLoop = true;
          break;
        }

        if (act.action === ACTIONS.NOOP) {
          const msg = act.note || plan.finalReply;
          broadcastToUi({
            type: 'COMMAND_RESULT',
            commandId,
            status: 'error',
            message: msg,
          });
          return { ok: false, message: msg };
        }

        if (act.requiresConfirmation) {
          const remainingActions = plan.actions.slice(i).map((item, idx) =>
            idx === 0 ? { ...item, requiresConfirmation: false } : item,
          );
          await savePendingConfirmation({
            commandId,
            goal,
            workingTabId,
            history,
            step,
            resumedPlan: {
              ...plan,
              actions: remainingActions,
            },
            action: act,
            modelUsed,
          });

          const confirmPrompt = `Cần xác nhận ở bước ${step}: ${act.confirmationReason}`;
          broadcastToUi({
            type: 'CONFIRMATION_REQUIRED',
            commandId,
            action: act,
            message: confirmPrompt,
          });
          return { ok: true, waitingConfirmation: true, message: confirmPrompt };
        }

        const sig = buildActionSignature(act, currentTab?.url);
        if (sig === lastSig) {
          repeatCount++;
          if (repeatCount >= 2) {
            const stuckMsg =
              'AI lặp lại cùng một thao tác không có tiến triển, đã tự động dừng.';
            broadcastToUi({
              type: 'COMMAND_RESULT',
              commandId,
              status: 'error',
              message: stuckMsg,
            });
            return { ok: false, message: stuckMsg };
          }
        } else {
          lastSig = sig;
          repeatCount = 0;
        }

        const execResult = await executeSingleAction(
          act,
          currentTab,
          controller.signal,
        );

        if (execResult.tabId) {
          workingTabId = execResult.tabId;
          currentTab = await getWorkingTab(workingTabId);
        }

        const stepMsg = describeActionForHistory(act, execResult);
        history.push({
          ok: execResult.ok,
          summary: stepMsg,
          urlAfter: currentTab?.url || '',
        });

        broadcastToUi({
          type: 'COMMAND_STATUS',
          commandId,
          status: execResult.ok ? 'step_done' : 'error',
          message: `Bước ${step}: ${execResult.message}`,
        });

        if (execResult.requestFullArticle) {
          forceIncludeArticle = true;
          plan.done = false;
          break;
        }

        if (execResult.navigated) {
          needsPageReadyWait = true;
          const hasMoreInBatch = i < plan.actions.length - 1;
          if (!plan.done || hasMoreInBatch) {
            await abortableSleep(450, controller.signal);
          }
          if (hasMoreInBatch) {
            // Dừng batch hiện tại để quan sát lại DOM mới ở bước kế tiếp
            plan.done = false;
            break;
          }
        }
      }

      if (breakLoop || plan.done) {
        broadcastToUi({
          type: 'COMMAND_RESULT',
          commandId,
          status: 'done',
          message: plan.finalReply || 'Đã hoàn thành chuỗi thao tác.',
          summaryAnswer: batchSummary,
        });
        return {
          ok: true,
          message: plan.finalReply,
          summaryAnswer: batchSummary,
          stepsExecuted: history.length,
        };
      }
    }

    const maxReachedMsg = `Đã thực hiện tối đa ${maxSteps} bước liên tiếp.`;
    broadcastToUi({
      type: 'COMMAND_RESULT',
      commandId,
      status: 'done',
      message: maxReachedMsg,
    });
    return { ok: true, message: maxReachedMsg, stepsExecuted: history.length };
  } catch (err) {
    const isCancelled =
      err?.code === 'CANCELLED' ||
      err?.message === 'Cancelled' ||
      controller.signal.aborted;
    const errorMsg = isCancelled
      ? 'Đã dừng tác vụ đang chạy.'
      : err instanceof GeminiRouterError
        ? err.message
        : `Lỗi xử lý tác vụ: ${err.message}`;

    broadcastToUi({
      type: 'COMMAND_RESULT',
      commandId,
      status: isCancelled ? 'cancelled' : 'error',
      message: errorMsg,
    });
    return { ok: false, error: errorMsg };
  } finally {
    activeControllers.delete(commandId);
  }
}

async function handleExecuteCommand(rawCommand, commandId) {
  const settings = await getSettings();
  const command = String(rawCommand || '').trim();
  if (!command) {
    return { ok: false, message: 'Vui lòng nhập yêu cầu.' };
  }

  // Kiểm tra xác nhận Safety Gate đang chờ
  const pendingConfirm = await getPendingConfirmation();
  if (pendingConfirm) {
    const reply = matchConfirmationReply(command);
    if (reply === 'confirm') {
      await clearPendingConfirmation();
      return await runAgentLoop({
        goal: pendingConfirm.goal,
        commandId,
        settings,
        initialTabId: pendingConfirm.workingTabId,
        initialHistory: pendingConfirm.history || [],
        startStep: pendingConfirm.step || 1,
        resumedPlan: pendingConfirm.resumedPlan,
      });
    }
    if (reply === 'cancel') {
      await clearPendingConfirmation();
      const msg = 'Đã hủy thao tác nhạy cảm.';
      broadcastToUi({
        type: 'COMMAND_RESULT',
        commandId,
        status: 'cancelled',
        message: msg,
      });
      return { ok: true, message: msg };
    }
    await clearPendingConfirmation();
  }

  // 1. Tầng Fast Path (chỉ áp dụng cho lệnh đơn lẻ cố định)
  const fastAction = matchFastPath(command);
  if (fastAction) {
    if (fastAction.action === ACTIONS.CANCEL) {
      for (const [id, ctrl] of activeControllers.entries()) {
        ctrl.abort(new Error('Cancelled'));
        activeControllers.delete(id);
      }
      await clearPendingConfirmation();
      broadcastToUi({
        type: 'COMMAND_RESULT',
        commandId,
        status: 'cancelled',
        message: fastAction.reply,
      });
      return { ok: true, message: fastAction.reply };
    }

    const activeTab = await getActiveTab();
    const execResult = await executeSingleAction(fastAction, activeTab, null);
    broadcastToUi({
      type: 'COMMAND_RESULT',
      commandId,
      status: execResult.ok ? 'done' : 'error',
      message: execResult.message,
    });
    return { ok: execResult.ok, message: execResult.message };
  }

  // 2. Multi-Step AI Agent Loop
  const activeTab = await getActiveTab();
  return await runAgentLoop({
    goal: command,
    commandId,
    settings,
    initialTabId: activeTab?.id || null,
  });
}

chrome.runtime.onInstalled.addListener(async () => {
  try {
    await chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
  } catch {
    // Bỏ qua nếu trình duyệt không hỗ trợ
  }
  const existing = await chrome.storage.local.get(STORAGE_KEYS.SETTINGS);
  if (!existing?.[STORAGE_KEYS.SETTINGS]) {
    await chrome.storage.local.set({
      [STORAGE_KEYS.SETTINGS]: DEFAULT_SETTINGS,
    });
  }
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  (async () => {
    switch (message?.type) {
      case 'EXECUTE_COMMAND': {
        const commandId =
          message.commandId ||
          `cmd_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
        const result = await handleExecuteCommand(
          message.command || message.transcript || '',
          commandId,
        );
        sendResponse(result);
        break;
      }

      case 'CANCEL_COMMAND': {
        for (const [id, ctrl] of activeControllers.entries()) {
          if (!message.commandId || message.commandId === id) {
            ctrl.abort(new Error('Cancelled by user'));
            activeControllers.delete(id);
          }
        }
        sendResponse({ ok: true });
        break;
      }

      case 'CONFIRM_PENDING_ACTION': {
        const settings = await getSettings();
        const pending = await getPendingConfirmation();
        if (!pending) {
          sendResponse({
            ok: false,
            message: 'Không có thao tác nào đang chờ xác nhận.',
          });
          break;
        }
        await clearPendingConfirmation();
        const result = await runAgentLoop({
          goal: pending.goal,
          commandId: pending.commandId || `cmd_${Date.now()}`,
          settings,
          initialTabId: pending.workingTabId,
          initialHistory: pending.history || [],
          startStep: pending.step || 1,
          resumedPlan: pending.resumedPlan,
        });
        sendResponse(result);
        break;
      }

      case 'REJECT_PENDING_ACTION': {
        await clearPendingConfirmation();
        const msg = 'Đã hủy thao tác.';
        broadcastToUi({
          type: 'COMMAND_RESULT',
          status: 'cancelled',
          message: msg,
        });
        sendResponse({ ok: true, message: msg });
        break;
      }

      case 'GET_SETTINGS': {
        sendResponse({ ok: true, settings: await getSettings() });
        break;
      }

      case 'SAVE_SETTINGS': {
        const settings = await saveSettings(message.settings || {});
        sendResponse({ ok: true, settings });
        break;
      }

      case 'TEST_GEMINI_CONNECTION': {
        const settings = await getSettings();
        const apiKey = message.apiKey || settings.geminiApiKey;
        try {
          const routed = await callGeminiWithFallback({
            apiKey,
            goal: 'cuộn xuống',
            pageContext: {
              url: 'https://example.com',
              title: 'Test',
              elements: [],
            },
            settings: { ...settings, modelCooldownMs: 1000 },
            cooldownStore: createChromeSessionCooldownStore(),
          });
          sendResponse({
            ok: true,
            modelUsed: routed.modelUsed,
          });
        } catch (err) {
          sendResponse({
            ok: false,
            error: err.message,
          });
        }
        break;
      }

      default:
        sendResponse({ ok: false, error: 'Unknown message type' });
    }
  })();

  return true;
});
