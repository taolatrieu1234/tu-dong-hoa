import test from 'node:test';
import assert from 'node:assert/strict';
import { parseAndValidateActionPlan } from '../extension/src/shared/action-schema.js';
import { ACTIONS } from '../extension/src/shared/constants.js';

const sampleContext = {
  url: 'https://example.com',
  title: 'Example',
  elements: [
    { id: 1, tag: 'input', role: 'input', inputType: 'text', label: 'Tìm kiếm', dangerous: false },
    { id: 2, tag: 'input', role: 'input', inputType: 'password', label: 'Mật khẩu', dangerous: false },
    { id: 3, tag: 'button', role: 'button', inputType: '', label: 'Xóa tài khoản', dangerous: true },
    { id: 4, tag: 'button', role: 'button', inputType: '', label: 'Xem chi tiết', dangerous: false },
    { id: 5, tag: 'input', role: 'input', inputType: 'text', label: 'Email', dangerous: false },
  ],
};

test('parseAndValidateActionPlan parses multi-step batch on same page', () => {
  const raw = JSON.stringify({
    thought: 'Điền ô tìm kiếm và ô email rồi bấm Xem chi tiết',
    done: false,
    finalReply: 'Đã điền thông tin.',
    actions: [
      { action: 'TYPE_TEXT', targetId: 1, text: 'MixiGaming', submit: false },
      { action: 'TYPE_TEXT', targetId: 5, text: 'a@b.com', submit: false },
      { action: 'CLICK_TARGET', targetId: 4 },
    ],
  });
  const plan = parseAndValidateActionPlan(raw, sampleContext);
  assert.equal(plan.done, false);
  assert.equal(plan.actions.length, 3);
  assert.equal(plan.actions[0].action, ACTIONS.TYPE_TEXT);
  assert.equal(plan.actions[1].targetId, 5);
  assert.equal(plan.actions[2].action, ACTIONS.CLICK_TARGET);
});

test('parseAndValidateActionPlan parses markdown fences and legacy single-action fallback', () => {
  const raw = '```json\n{"action":"CLICK_TARGET","targetId":4,"done":true,"finalReply":"Đã bấm."}\n```';
  const plan = parseAndValidateActionPlan(raw, sampleContext);
  assert.equal(plan.done, true);
  assert.equal(plan.actions[0].action, ACTIONS.CLICK_TARGET);
  assert.equal(plan.actions[0].targetId, 4);
});

test('parseAndValidateActionPlan blocks unsafe javascript: URLs', () => {
  const raw = JSON.stringify({
    thought: 'Bad url',
    done: true,
    finalReply: 'Blocked',
    actions: [{ action: 'NAVIGATE', url: 'javascript:alert(1)' }],
  });
  const plan = parseAndValidateActionPlan(raw, sampleContext);
  assert.equal(plan.actions[0].action, ACTIONS.NOOP);
});

test('parseAndValidateActionPlan rejects missing targetId and password typing', () => {
  const raw = JSON.stringify({
    thought: 'Invalid',
    done: false,
    finalReply: 'Try',
    actions: [
      { action: 'CLICK_TARGET', targetId: 999 },
      { action: 'TYPE_TEXT', targetId: 2, text: 'secret123' },
    ],
  });
  const plan = parseAndValidateActionPlan(raw, sampleContext);
  assert.equal(plan.actions[0].action, ACTIONS.NOOP);
  assert.equal(plan.actions[1].action, ACTIONS.NOOP);
});

test('parseAndValidateActionPlan enforces Safety Gate on dangerous labels', () => {
  const raw = JSON.stringify({
    thought: 'Click delete',
    done: true,
    finalReply: 'Đang xóa',
    actions: [{ action: 'CLICK_TARGET', targetId: 3, requiresConfirmation: false }],
  });
  const plan = parseAndValidateActionPlan(raw, sampleContext, {
    safetyConfirmEnabled: true,
  });
  assert.equal(plan.actions[0].action, ACTIONS.CLICK_TARGET);
  assert.equal(plan.actions[0].requiresConfirmation, true);
  assert.match(plan.actions[0].confirmationReason, /Xóa tài khoản/);
});
