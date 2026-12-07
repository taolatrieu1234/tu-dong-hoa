import test from 'node:test';
import assert from 'node:assert/strict';
import { GEMINI_MODELS } from '../extension/src/shared/constants.js';
import {
  GeminiRouterError,
  buildUserPrompt,
  callGeminiWithFallback,
  createMemoryCooldownStore,
} from '../extension/src/shared/gemini-router.js';

function makeJsonResponse(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    async json() {
      return body;
    },
    async text() {
      return JSON.stringify(body);
    },
  };
}

function makeGeminiPlanSuccess(planObj) {
  return makeJsonResponse(200, {
    candidates: [
      {
        content: {
          parts: [{ text: JSON.stringify(planObj) }],
        },
      },
    ],
  });
}

test('GEMINI_MODELS keeps the 5-model fallback chain', () => {
  assert.deepEqual(GEMINI_MODELS, [
    'gemini-4-hydrogen',
    'gemini-3.8-flash',
    'gemini-3.6-flash',
    'gemini-3-flash-preview',
    'gemini-3.5-flash-lite',
  ]);
});

test('callGeminiWithFallback returns multi-step plan from gemini-4-hydrogen when healthy', async () => {
  const calledUrls = [];
  const fetchMock = async (url) => {
    calledUrls.push(url);
    return makeGeminiPlanSuccess({
      thought: 'Tìm MixiGaming trên YouTube trước',
      done: false,
      finalReply: 'Đang tìm kiếm trên YouTube.',
      actions: [
        { action: 'SEARCH_ON_SITE', site: 'youtube', query: 'MixiGaming' },
      ],
    });
  };

  const result = await callGeminiWithFallback({
    apiKey: 'test-key',
    goal: 'Mở YouTube tìm kênh MixiGaming rồi bấm tab Video',
    fetchImpl: fetchMock,
  });

  assert.equal(result.modelUsed, 'gemini-4-hydrogen');
  assert.equal(result.usedFallback, false);
  assert.equal(result.plan.done, false);
  assert.equal(result.plan.actions[0].action, 'SEARCH_ON_SITE');
  assert.equal(result.plan.actions[0].query, 'MixiGaming');
});

test('callGeminiWithFallback cascades through all 5 models on 429/503/500/504 overload', async () => {
  const calledModels = [];
  const statusMap = {
    'gemini-4-hydrogen': 429,
    'gemini-3.8-flash': 503,
    'gemini-3.6-flash': 500,
    'gemini-3-flash-preview': 504,
  };

  const fetchMock = async (url) => {
    const model = decodeURIComponent(
      url.split('/models/')[1].split(':generateContent')[0],
    );
    calledModels.push(model);
    if (statusMap[model]) {
      return makeJsonResponse(statusMap[model], {
        error: { message: 'Overloaded' },
      });
    }
    return makeGeminiPlanSuccess({
      thought: 'Tóm tắt trang',
      done: true,
      finalReply: 'Đây là tóm tắt.',
      summaryAnswer: 'Tóm tắt ngắn gọn.',
      actions: [{ action: 'SUMMARIZE' }],
    });
  };

  const cooldownStore = createMemoryCooldownStore();
  const result = await callGeminiWithFallback({
    apiKey: 'test-key',
    goal: 'Tóm tắt bài viết này',
    cooldownStore,
    fetchImpl: fetchMock,
    nowFn: () => 10_000,
  });

  assert.deepEqual(calledModels, GEMINI_MODELS);
  assert.equal(result.modelUsed, 'gemini-3.5-flash-lite');
  assert.equal(result.usedFallback, true);
  assert.equal(result.plan.summaryAnswer, 'Tóm tắt ngắn gọn.');
});

test('callGeminiWithFallback skips models in cooldown and recovers after cooldown expires', async () => {
  let now = 1_000_000;
  const called = [];
  const cooldownStore = createMemoryCooldownStore();

  const fetchMock = async (url) => {
    const model = decodeURIComponent(
      url.split('/models/')[1].split(':generateContent')[0],
    );
    called.push(model);
    if (model === 'gemini-4-hydrogen' && now < 1_040_000) {
      return makeJsonResponse(429, { error: { message: 'Rate limited' } });
    }
    return makeGeminiPlanSuccess({
      thought: 'Cuộn xuống',
      done: true,
      finalReply: 'Đã cuộn.',
      actions: [{ action: 'SCROLL', direction: 'down' }],
    });
  };

  const r1 = await callGeminiWithFallback({
    apiKey: 'test-key',
    goal: 'kéo xuống nhẹ chút',
    cooldownStore,
    settings: { modelCooldownMs: 45_000 },
    fetchImpl: fetchMock,
    nowFn: () => now,
  });
  assert.equal(r1.modelUsed, 'gemini-3.8-flash');

  now += 10_000;
  called.length = 0;
  const r2 = await callGeminiWithFallback({
    apiKey: 'test-key',
    goal: 'kéo xuống nữa',
    cooldownStore,
    settings: { modelCooldownMs: 45_000 },
    fetchImpl: fetchMock,
    nowFn: () => now,
  });
  assert.equal(r2.modelUsed, 'gemini-3.8-flash');
  assert.deepEqual(called, ['gemini-3.8-flash']);

  now += 40_000;
  called.length = 0;
  const r3 = await callGeminiWithFallback({
    apiKey: 'test-key',
    goal: 'kéo xuống nữa',
    cooldownStore,
    settings: { modelCooldownMs: 45_000 },
    fetchImpl: fetchMock,
    nowFn: () => now,
  });
  assert.equal(r3.modelUsed, 'gemini-4-hydrogen');
  assert.deepEqual(called, ['gemini-4-hydrogen']);
});

test('callGeminiWithFallback stops immediately on invalid API key', async () => {
  const called = [];
  const fetchMock = async (url) => {
    called.push(url);
    return makeJsonResponse(400, {
      error: { message: 'API key not valid. Please pass a valid API key.' },
    });
  };

  await assert.rejects(
    () =>
      callGeminiWithFallback({
        apiKey: 'bad-key',
        goal: 'mở google',
        fetchImpl: fetchMock,
      }),
    (err) => err instanceof GeminiRouterError && err.code === 'INVALID_API_KEY',
  );
  assert.equal(called.length, 1);
});

test('callGeminiWithFallback respects caller AbortSignal cancellation', async () => {
  const controller = new AbortController();
  controller.abort();

  await assert.rejects(
    () =>
      callGeminiWithFallback({
        apiKey: 'test-key',
        goal: 'mở youtube',
        signal: controller.signal,
        fetchImpl: async () =>
          makeGeminiPlanSuccess({
            thought: 'x',
            done: true,
            finalReply: 'x',
            actions: [{ action: 'FINISH' }],
          }),
      }),
    (err) => err instanceof GeminiRouterError && err.code === 'CANCELLED',
  );
});

test('callGeminiWithFallback falls back on request timeout', async () => {
  const called = [];
  const fetchMock = (url, opts) => {
    const model = decodeURIComponent(
      url.split('/models/')[1].split(':generateContent')[0],
    );
    called.push(model);
    if (model === 'gemini-4-hydrogen') {
      return new Promise((_resolve, reject) => {
        opts.signal.addEventListener('abort', () => {
          reject(opts.signal.reason || new Error('Aborted'));
        });
      });
    }
    return Promise.resolve(
      makeGeminiPlanSuccess({
        thought: 'Mở Google',
        done: true,
        finalReply: 'Đang mở Google.',
        actions: [{ action: 'NAVIGATE', url: 'https://google.com' }],
      }),
    );
  };

  const result = await callGeminiWithFallback({
    apiKey: 'test-key',
    goal: 'mở google',
    settings: { requestTimeoutMs: 30, modelCooldownMs: 5000 },
    fetchImpl: fetchMock,
  });

  assert.deepEqual(called, ['gemini-4-hydrogen', 'gemini-3.8-flash']);
  assert.equal(result.modelUsed, 'gemini-3.8-flash');
  assert.equal(result.attempts[0].reason, 'TIMEOUT');
});

test('buildUserPrompt includes STEP_PROGRESS, ACTION_HISTORY, and untrusted page tags', () => {
  const prompt = buildUserPrompt(
    'vào kênh rồi bấm tab Video',
    {
      url: 'https://www.youtube.com/results?search_query=MixiGaming',
      title: 'MixiGaming - YouTube',
      elements: [
        {
          id: 12,
          tag: 'a',
          role: 'a',
          hint: 'channel',
          href: '/@MixiGaming',
          label: 'MixiGaming Official',
        },
      ],
    },
    {
      step: 2,
      maxSteps: 8,
      history: [
        {
          ok: true,
          summary: 'SEARCH_ON_SITE(youtube, "MixiGaming") -> OK',
          urlAfter: 'https://www.youtube.com/results?search_query=MixiGaming',
        },
      ],
    },
  );
  assert.match(prompt, /<USER_GOAL>\nvào kênh rồi bấm tab Video\n<\/USER_GOAL>/);
  assert.match(prompt, /<STEP_PROGRESS>\nBước 2 \/ 8\n<\/STEP_PROGRESS>/);
  assert.match(prompt, /<ACTION_HISTORY>\n1\. \[OK\] SEARCH_ON_SITE/);
  assert.match(prompt, /\[12\] <a hint="channel" href="\/@MixiGaming"> "MixiGaming Official"/);
});
