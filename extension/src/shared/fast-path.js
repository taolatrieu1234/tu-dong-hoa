import { ACTIONS } from './constants.js';

/**
 * Chuẩn hóa chuỗi lệnh văn bản để khớp Fast Path ổn định.
 */
export function normalizeCommandText(rawText) {
  if (typeof rawText !== 'string') return '';
  return rawText
    .trim()
    .replace(/[.?!,;:]+$/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * Khớp câu trả lời xác nhận bằng văn bản khi đang chờ Safety Gate.
 */
export function matchConfirmationReply(rawText) {
  const text = normalizeCommandText(rawText).toLowerCase();
  if (!text) return null;

  if (
    /^(xác nhận|đồng ý|chắc chắn|tiếp tục|thực hiện( đi)?|có|ok|okay|yes|confirm|proceed)$/i.test(
      text,
    )
  ) {
    return 'confirm';
  }
  if (
    /^(hủy|huỷ|hủy bỏ|huỷ bỏ|không|đừng|thôi|dừng|cancel|no|abort|stop)$/i.test(
      text,
    )
  ) {
    return 'cancel';
  }
  return null;
}

const FAST_PATH_RULES = [
  {
    pattern: /^(dừng lại|hủy lệnh|huỷ lệnh|ngừng lại|stop|cancel|abort)$/i,
    build: () => ({
      action: ACTIONS.CANCEL,
      reply: 'Đã dừng lệnh.',
    }),
  },
  {
    pattern: /^(cuộn xuống|kéo xuống|lướt xuống|xuống dưới|scroll down)$/i,
    build: () => ({
      action: ACTIONS.SCROLL,
      direction: 'down',
      amount: 'page',
      reply: 'Đã cuộn xuống.',
    }),
  },
  {
    pattern: /^(cuộn lên|kéo lên|lướt lên|lên trên|scroll up)$/i,
    build: () => ({
      action: ACTIONS.SCROLL,
      direction: 'up',
      amount: 'page',
      reply: 'Đã cuộn lên.',
    }),
  },
  {
    pattern: /^(lên đầu trang|về đầu trang|đầu trang|scroll to top|go to top)$/i,
    build: () => ({
      action: ACTIONS.SCROLL,
      direction: 'top',
      amount: 'end',
      reply: 'Đã lên đầu trang.',
    }),
  },
  {
    pattern: /^(xuống cuối trang|về cuối trang|cuối trang|scroll to bottom|go to bottom)$/i,
    build: () => ({
      action: ACTIONS.SCROLL,
      direction: 'bottom',
      amount: 'end',
      reply: 'Đã xuống cuối trang.',
    }),
  },
  {
    pattern: /^(đóng tab( này)?|tắt tab( này)?|close tab)$/i,
    build: () => ({
      action: ACTIONS.TAB_CONTROL,
      tabCommand: 'close',
      reply: 'Đã đóng tab.',
    }),
  },
  {
    pattern: /^(mở tab mới|tạo tab mới|tab mới|new tab)$/i,
    build: () => ({
      action: ACTIONS.TAB_CONTROL,
      tabCommand: 'new',
      reply: 'Đã mở tab mới.',
    }),
  },
  {
    pattern: /^(tab tiếp( theo)?|chuyển tab( sau| tiếp)?|sang tab sau|next tab)$/i,
    build: () => ({
      action: ACTIONS.TAB_CONTROL,
      tabCommand: 'next',
      reply: 'Đã chuyển sang tab tiếp theo.',
    }),
  },
  {
    pattern: /^(tab trước|chuyển tab trước|quay lại tab trước|previous tab|prev tab)$/i,
    build: () => ({
      action: ACTIONS.TAB_CONTROL,
      tabCommand: 'prev',
      reply: 'Đã chuyển về tab trước.',
    }),
  },
  {
    pattern: /^(tải lại( trang)?|làm mới( trang)?|reload( page)?|refresh( page)?)$/i,
    build: () => ({
      action: ACTIONS.TAB_CONTROL,
      tabCommand: 'reload',
      reply: 'Đang tải lại trang.',
    }),
  },
  {
    pattern: /^(quay lại|trở lại|lùi lại|go back|back)$/i,
    build: () => ({
      action: ACTIONS.TAB_CONTROL,
      tabCommand: 'back',
      reply: 'Đang quay lại trang trước.',
    }),
  },
  {
    pattern: /^(tiến tới|đi tiếp|trang tiếp|go forward|forward)$/i,
    build: () => ({
      action: ACTIONS.TAB_CONTROL,
      tabCommand: 'forward',
      reply: 'Đang đi tới trang sau.',
    }),
  },
  {
    pattern: /^(tạm dừng( video| nhạc)?|dừng( video| nhạc)?|pause( video)?)$/i,
    build: () => ({
      action: ACTIONS.MEDIA_CONTROL,
      mediaCommand: 'pause',
      reply: 'Đã tạm dừng phát.',
    }),
  },
  {
    pattern: /^(phát tiếp|chạy tiếp|tiếp tục phát|bật tiếp|play( video)?|resume)$/i,
    build: () => ({
      action: ACTIONS.MEDIA_CONTROL,
      mediaCommand: 'play',
      reply: 'Đang phát tiếp.',
    }),
  },
  {
    pattern: /^(tắt tiếng|tắt âm|im lặng|mute)$/i,
    build: () => ({
      action: ACTIONS.MEDIA_CONTROL,
      mediaCommand: 'mute',
      reply: 'Đã tắt tiếng.',
    }),
  },
  {
    pattern: /^(bật tiếng|mở tiếng|bỏ tắt tiếng|unmute)$/i,
    build: () => ({
      action: ACTIONS.MEDIA_CONTROL,
      mediaCommand: 'unmute',
      reply: 'Đã bật tiếng.',
    }),
  },
  {
    pattern: /^(toàn màn hình|phóng to video|fullscreen)$/i,
    build: () => ({
      action: ACTIONS.MEDIA_CONTROL,
      mediaCommand: 'fullscreen',
      reply: 'Đã bật toàn màn hình.',
    }),
  },
];

/**
 * Tầng Fast Path (0ms): chỉ khớp lệnh đơn lẻ cố định; các lệnh ghép nhiều bước tự động đi qua Gemini Agent Loop.
 */
export function matchFastPath(rawText) {
  const cleaned = normalizeCommandText(rawText);
  if (!cleaned) return null;

  for (const rule of FAST_PATH_RULES) {
    const match = cleaned.match(rule.pattern);
    if (match) {
      return {
        ...rule.build(match),
        source: 'fast-path',
        requiresConfirmation: false,
      };
    }
  }
  return null;
}
