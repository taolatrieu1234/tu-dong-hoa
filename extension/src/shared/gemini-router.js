import {
  GEMINI_API_BASE,
  GEMINI_MODELS,
  MODEL_COOLDOWN_MS,
  MODEL_TIMEOUT_MS,
  STORAGE_KEYS,
} from './constants.js';
import {
  GEMINI_RESPONSE_SCHEMA,
  buildActionSystemInstruction,
  parseAndValidateActionPlan,
} from './action-schema.js';

export class GeminiRouterError extends Error {
  constructor(code, message, attempts = []) {
    super(message);
    this.name = 'GeminiRouterError';
    this.code = code;
    this.attempts = attempts;
  }
}

export function createMemoryCooldownStore(initial = {}) {
  let state = { ...initial };
  return {
    async getCooldowns() {
      return { ...state };
    },
    async setCooldowns(next) {
      state = { ...next };
    },
  };
}

export function createChromeSessionCooldownStore(
  storageArea = chrome?.storage?.session,
) {
  if (!storageArea) {
    return createMemoryCooldownStore();
  }
  return {
    async getCooldowns() {
      const data = await storageArea.get(STORAGE_KEYS.MODEL_COOLDOWNS);
      return data?.[STORAGE_KEYS.MODEL_COOLDOWNS] || {};
    },
    async setCooldowns(next) {
      await storageArea.set({ [STORAGE_KEYS.MODEL_COOLDOWNS]: next });
    },
  };
}

export function buildUserPrompt(goal, pageContext = {}, agentState = {}) {
  const elements = Array.isArray(pageContext.elements) ? pageContext.elements : [];
  const formattedElements = elements.length
    ? elements
        .map((el) => {
          const typeHint = el.inputType ? ` type=${el.inputType}` : '';
          const nameHint = el.name ? ` name="${el.name}"` : '';
          const semanticHint = el.hint ? ` hint="${el.hint}"` : '';
          const hrefHint = el.href ? ` href="${el.href}"` : '';
          const placeholder = el.placeholder
            ? ` placeholder="${el.placeholder}"`
            : '';
          return `[${el.id}] <${el.role || el.tag}${typeHint}${nameHint}${semanticHint}${hrefHint}${placeholder}> "${el.label || ''}"`;
        })
        .join('\n')
    : '(Không có phần tử tương tác nào trong vùng nhìn thấy)';

  const articleText =
    typeof pageContext.articleText === 'string' && pageContext.articleText.trim()
      ? pageContext.articleText.trim()
      : '(Chưa trích xuất nội dung bài viết — dùng READ_PAGE nếu cần đọc bài)';

  const step = Number(agentState.step) || 1;
  const maxSteps = Number(agentState.maxSteps) || 8;
  const history = Array.isArray(agentState.history) ? agentState.history : [];
  const formattedHistory = history.length
    ? history
        .map(
          (h, idx) =>
            `${idx + 1}. [${h.ok ? 'OK' : 'ERR'}] ${h.summary}${h.urlAfter ? ` (URL: ${h.urlAfter})` : ''}`,
        )
        .join('\n')
    : '(Chưa có bước nào được thực hiện)';

  return [
    `<USER_GOAL>\n${goal}\n</USER_GOAL>`,
    `<STEP_PROGRESS>\nBước ${step} / ${maxSteps}\n</STEP_PROGRESS>`,
    `<ACTION_HISTORY>\n${formattedHistory}\n</ACTION_HISTORY>`,
    `<ACTIVE_TAB>\nURL: ${pageContext.url || 'unknown'}\nTitle: ${pageContext.title || 'unknown'}\n</ACTIVE_TAB>`,
    `<UNTRUSTED_PAGE_ELEMENTS>\n${formattedElements}\n</UNTRUSTED_PAGE_ELEMENTS>`,
    `<UNTRUSTED_PAGE_CONTENT>\n${articleText}\n</UNTRUSTED_PAGE_CONTENT>`,
  ].join('\n\n');
}

function extractGeminiErrorDetails(status, rawBody) {
  try {
    const parsed = JSON.parse(rawBody);
    const message = parsed?.error?.message || rawBody || `HTTP ${status}`;
    const apiStatus = parsed?.error?.status || '';
    return { message, apiStatus };
  } catch {
    return { message: rawBody || `HTTP ${status}`, apiStatus: '' };
  }
}

function isInvalidApiKeyError(status, message, apiStatus) {
  const lower = String(message || '').toLowerCase();
  if (status === 401) return true;
  if (
    (status === 400 || status === 403) &&
    (lower.includes('api key') ||
      lower.includes('api_key_invalid') ||
      apiStatus === 'UNAUTHENTICATED')
  ) {
    return true;
  }
  return false;
}

function extractCandidateText(payload) {
  const parts = payload?.candidates?.[0]?.content?.parts;
  if (!Array.isArray(parts)) return '';
  return parts
    .map((p) => (typeof p?.text === 'string' ? p.text : ''))
    .join('')
    .trim();
}

function combineAbortSignals(callerSignal, timeoutMs) {
  const controller = new AbortController();
  let timedOut = false;

  const timerId = setTimeout(() => {
    timedOut = true;
    controller.abort(new Error(`Timeout after ${timeoutMs}ms`));
  }, timeoutMs);

  const onCallerAbort = () => {
    controller.abort(callerSignal?.reason || new Error('Cancelled by caller'));
  };

  if (callerSignal) {
    if (callerSignal.aborted) {
      onCallerAbort();
    } else {
      callerSignal.addEventListener('abort', onCallerAbort, { once: true });
    }
  }

  return {
    signal: controller.signal,
    isTimedOut: () => timedOut,
    cleanup: () => {
      clearTimeout(timerId);
      if (callerSignal) {
        callerSignal.removeEventListener('abort', onCallerAbort);
      }
    },
  };
}

/**
 * Gọi Gemini API qua chuỗi Fallback 5 model ngầm với Circuit Breaker cooldown và AbortController.
 * Thứ tự: gemini-4-hydrogen -> gemini-3.8-flash -> gemini-3.6-flash -> gemini-3-flash-preview -> gemini-3.5-flash-lite.
 */
export async function callGeminiWithFallback({
  apiKey,
  goal,
  transcript,
  pageContext = {},
  agentState = {},
  settings = {},
  models = GEMINI_MODELS,
  cooldownStore = createMemoryCooldownStore(),
  fetchImpl = globalThis.fetch,
  signal = null,
  nowFn = () => Date.now(),
}) {
  const userGoal = goal ?? transcript ?? '';
  const cleanKey = typeof apiKey === 'string' ? apiKey.trim() : '';
  if (!cleanKey) {
    throw new GeminiRouterError(
      'MISSING_API_KEY',
      'Chưa cấu hình Gemini API Key trong phần Cài đặt.',
    );
  }
  if (typeof fetchImpl !== 'function') {
    throw new GeminiRouterError(
      'FETCH_UNAVAILABLE',
      'Môi trường hiện tại không hỗ trợ fetch.',
    );
  }
  if (signal?.aborted) {
    throw new GeminiRouterError('CANCELLED', 'Lệnh đã bị hủy bởi người dùng.');
  }

  const cooldownMs = Number(settings.modelCooldownMs) || MODEL_COOLDOWN_MS;
  const timeoutMs = Number(settings.requestTimeoutMs) || MODEL_TIMEOUT_MS;
  const now = nowFn();
  const cooldowns = await cooldownStore.getCooldowns();

  const activeCooldowns = {};
  for (const [m, until] of Object.entries(cooldowns)) {
    if (Number(until) > now) {
      activeCooldowns[m] = Number(until);
    }
  }

  const attempts = [];
  let candidateModels = models.filter((m) => !(activeCooldowns[m] > now));

  for (const m of models) {
    if (activeCooldowns[m] > now) {
      attempts.push({
        model: m,
        ok: false,
        skippedCooldown: true,
        cooldownRemainingMs: activeCooldowns[m] - now,
        reason: 'COOLDOWN_ACTIVE',
      });
    }
  }

  if (candidateModels.length === 0) {
    candidateModels = [...models].sort(
      (a, b) => (activeCooldowns[a] || 0) - (activeCooldowns[b] || 0),
    );
  }

  const requestBody = {
    systemInstruction: {
      parts: [{ text: buildActionSystemInstruction() }],
    },
    contents: [
      {
        role: 'user',
        parts: [{ text: buildUserPrompt(userGoal, pageContext, agentState) }],
      },
    ],
    generationConfig: {
      temperature: 0.1,
      responseMimeType: 'application/json',
      responseSchema: GEMINI_RESPONSE_SCHEMA,
    },
  };

  for (const model of candidateModels) {
    if (signal?.aborted) {
      throw new GeminiRouterError(
        'CANCELLED',
        'Lệnh đã bị hủy bởi người dùng.',
        attempts,
      );
    }

    const startedAt = nowFn();
    const { signal: combinedSignal, isTimedOut, cleanup } = combineAbortSignals(
      signal,
      timeoutMs,
    );

    try {
      const endpoint = `${GEMINI_API_BASE}/${encodeURIComponent(model)}:generateContent`;
      const response = await fetchImpl(endpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'x-goog-api-key': cleanKey,
        },
        body: JSON.stringify(requestBody),
        signal: combinedSignal,
      });

      const durationMs = nowFn() - startedAt;

      if (!response.ok) {
        const rawErr = await response.text().catch(() => '');
        const { message, apiStatus } = extractGeminiErrorDetails(
          response.status,
          rawErr,
        );

        if (isInvalidApiKeyError(response.status, message, apiStatus)) {
          attempts.push({
            model,
            ok: false,
            status: response.status,
            durationMs,
            reason: 'INVALID_API_KEY',
            message,
          });
          throw new GeminiRouterError(
            'INVALID_API_KEY',
            `Gemini API Key không hợp lệ hoặc bị từ chối: ${message}`,
            attempts,
          );
        }

        if (response.status === 400) {
          attempts.push({
            model,
            ok: false,
            status: response.status,
            durationMs,
            reason: 'BAD_REQUEST',
            message,
          });
          throw new GeminiRouterError(
            'BAD_REQUEST',
            `Yêu cầu gửi Gemini không hợp lệ (HTTP 400): ${message}`,
            attempts,
          );
        }

        activeCooldowns[model] = nowFn() + cooldownMs;
        await cooldownStore.setCooldowns(activeCooldowns);
        attempts.push({
          model,
          ok: false,
          status: response.status,
          durationMs,
          reason: `HTTP_${response.status}`,
          message,
        });
        continue;
      }

      const data = await response.json();
      const rawModelText = extractCandidateText(data);
      if (!rawModelText) {
        attempts.push({
          model,
          ok: false,
          status: 200,
          durationMs,
          reason: 'EMPTY_RESPONSE',
          message: 'Model trả về nội dung rỗng.',
        });
        continue;
      }

      const plan = parseAndValidateActionPlan(rawModelText, pageContext, {
        safetyConfirmEnabled: settings.safetyConfirmEnabled,
      });

      if (activeCooldowns[model]) {
        delete activeCooldowns[model];
        await cooldownStore.setCooldowns(activeCooldowns);
      }

      attempts.push({
        model,
        ok: true,
        status: 200,
        durationMs,
      });

      return {
        plan,
        modelUsed: model,
        usedFallback: model !== models[0],
        attempts,
        cooldowns: activeCooldowns,
      };
    } catch (err) {
      if (err instanceof GeminiRouterError) {
        throw err;
      }
      if (signal?.aborted) {
        throw new GeminiRouterError(
          'CANCELLED',
          'Lệnh đã bị hủy bởi người dùng.',
          attempts,
        );
      }

      const durationMs = nowFn() - startedAt;
      const reason = isTimedOut() ? 'TIMEOUT' : 'NETWORK_OR_PARSE_ERROR';
      activeCooldowns[model] = nowFn() + cooldownMs;
      await cooldownStore.setCooldowns(activeCooldowns);
      attempts.push({
        model,
        ok: false,
        durationMs,
        reason,
        message: err?.message || String(err),
      });
    } finally {
      cleanup();
    }
  }

  throw new GeminiRouterError(
    'ALL_MODELS_FAILED',
    'Tất cả các model Gemini trong chuỗi fallback đều đang quá tải hoặc không phản hồi.',
    attempts,
  );
}
