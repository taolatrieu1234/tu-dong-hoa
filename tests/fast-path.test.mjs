import test from 'node:test';
import assert from 'node:assert/strict';
import {
  matchConfirmationReply,
  matchFastPath,
  normalizeCommandText,
} from '../extension/src/shared/fast-path.js';
import { ACTIONS } from '../extension/src/shared/constants.js';

test('normalizeCommandText trims whitespace and trailing punctuation', () => {
  assert.equal(normalizeCommandText('  cuộn xuống!  '), 'cuộn xuống');
  assert.equal(normalizeCommandText('mở   tab mới?'), 'mở tab mới');
});

test('matchConfirmationReply detects confirm and cancel inputs', () => {
  assert.equal(matchConfirmationReply('Xác nhận!'), 'confirm');
  assert.equal(matchConfirmationReply('đồng ý'), 'confirm');
  assert.equal(matchConfirmationReply('Hủy bỏ'), 'cancel');
  assert.equal(matchConfirmationReply('không'), 'cancel');
  assert.equal(matchConfirmationReply('mở trang khác'), null);
});

test('matchFastPath matches simple single-step browser commands', () => {
  assert.equal(matchFastPath('cuộn xuống')?.action, ACTIONS.SCROLL);
  assert.equal(matchFastPath('lên đầu trang')?.direction, 'top');
  assert.equal(matchFastPath('đóng tab này')?.tabCommand, 'close');
  assert.equal(matchFastPath('tab tiếp theo')?.tabCommand, 'next');
  assert.equal(matchFastPath('tạm dừng video')?.mediaCommand, 'pause');
  assert.equal(matchFastPath('bật tiếng')?.mediaCommand, 'unmute');
  assert.equal(matchFastPath('Dừng lại')?.action, ACTIONS.CANCEL);
});

test('matchFastPath routes compound multi-step commands to AI Agent instead of Fast Path', () => {
  assert.equal(matchFastPath('cuộn xuống rồi tóm tắt trang này'), null);
  assert.equal(matchFastPath('Mở YouTube, tìm kênh MixiGaming rồi vào tab Video'), null);
  assert.equal(matchFastPath('Bấm vào video thứ hai'), null);
});
