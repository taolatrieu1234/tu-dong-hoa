(function () {
  if (globalThis.__VoiceContentScriptLoaded) return;
  globalThis.__VoiceContentScriptLoaded = true;

  const utils = globalThis.__VoiceDomUtils;
  let currentElementMap = new Map();

  function resolveTargetElement(targetId) {
    const id = Number(targetId);
    const mapped = currentElementMap.get(id);
    if (mapped && mapped.isConnected) {
      return mapped;
    }
    return document.querySelector(`[data-voice-id="${id}"]`);
  }

  function handleScroll(direction, amount) {
    const step =
      amount === 'half' ? window.innerHeight * 0.5 : window.innerHeight * 0.85;
    switch (direction) {
      case 'top':
        window.scrollTo({ top: 0, behavior: 'smooth' });
        return { ok: true, message: 'Đã cuộn lên đầu trang.' };
      case 'bottom':
        window.scrollTo({
          top: document.documentElement.scrollHeight,
          behavior: 'smooth',
        });
        return { ok: true, message: 'Đã cuộn xuống cuối trang.' };
      case 'up':
        window.scrollBy({ top: -step, behavior: 'smooth' });
        return { ok: true, message: 'Đã cuộn lên.' };
      case 'down':
      default:
        window.scrollBy({ top: step, behavior: 'smooth' });
        return { ok: true, message: 'Đã cuộn xuống.' };
    }
  }

  async function handleMediaControl(mediaCommand) {
    const mediaList = Array.from(document.querySelectorAll('video, audio'));
    const activeMedia =
      mediaList.find((m) => !m.paused) ||
      mediaList.find((m) => utils.isElementVisible(m, window)) ||
      mediaList[0];

    if (!activeMedia) {
      return {
        ok: false,
        message: 'Không tìm thấy trình phát video hoặc âm thanh trên trang này.',
      };
    }

    switch (mediaCommand) {
      case 'play':
        try {
          await activeMedia.play();
          return { ok: true, message: 'Đang phát tiếp.' };
        } catch (err) {
          return {
            ok: false,
            message: `Trình duyệt chặn tự phát media: ${err.message}`,
          };
        }
      case 'pause':
        activeMedia.pause();
        return { ok: true, message: 'Đã tạm dừng.' };
      case 'toggle':
        if (activeMedia.paused) {
          try {
            await activeMedia.play();
            return { ok: true, message: 'Đang phát tiếp.' };
          } catch (err) {
            return { ok: false, message: err.message };
          }
        } else {
          activeMedia.pause();
          return { ok: true, message: 'Đã tạm dừng.' };
        }
      case 'mute':
        activeMedia.muted = true;
        return { ok: true, message: 'Đã tắt tiếng.' };
      case 'unmute':
        activeMedia.muted = false;
        return { ok: true, message: 'Đã bật tiếng.' };
      case 'fullscreen': {
        const ytFsBtn = document.querySelector('.ytp-fullscreen-button');
        if (ytFsBtn) {
          ytFsBtn.click();
          return { ok: true, message: 'Đã chuyển chế độ toàn màn hình.' };
        }
        try {
          if (document.fullscreenElement) {
            await document.exitFullscreen();
            return { ok: true, message: 'Đã thoát toàn màn hình.' };
          }
          await activeMedia.requestFullscreen();
          return { ok: true, message: 'Đã bật toàn màn hình.' };
        } catch (err) {
          return {
            ok: false,
            message: `Trình duyệt yêu cầu thao tác trực tiếp để bật toàn màn hình: ${err.message}`,
          };
        }
      }
      default:
        return { ok: false, message: `Lệnh media không hỗ trợ: ${mediaCommand}` };
    }
  }

  function waitForPageReady(maxWaitMs = 2400) {
    return new Promise((resolve) => {
      let settled = false;
      let observer = null;
      let settleTimer = null;
      let maxTimer = null;

      function done() {
        if (settled) return;
        settled = true;
        observer?.disconnect();
        clearTimeout(settleTimer);
        clearTimeout(maxTimer);
        resolve({ ok: true });
      }

      function scheduleSettle() {
        clearTimeout(settleTimer);
        settleTimer = setTimeout(() => {
          if (document.readyState === 'complete') {
            done();
          }
        }, 380);
      }

      maxTimer = setTimeout(done, maxWaitMs);

      if (document.body) {
        observer = new MutationObserver(() => {
          scheduleSettle();
        });
        observer.observe(document.body, { childList: true, subtree: true });
      }

      if (document.readyState !== 'complete') {
        window.addEventListener('load', scheduleSettle, { once: true });
      }
      scheduleSettle();
    });
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    (async () => {
      switch (message?.type) {
        case 'WAIT_FOR_PAGE_READY': {
          const result = await waitForPageReady(2400);
          sendResponse(result);
          break;
        }

        case 'GET_PAGE_CONTEXT': {
          const { elements, elementMap } = utils.collectInteractiveElements(
            document,
            { win: window, maxItems: 150 },
          );
          currentElementMap = elementMap;

          const maxChars = Number(message.maxArticleChars) || 7000;
          const articleText = message.includeArticle
            ? utils.extractReadableContent(document, maxChars)
            : '';

          sendResponse({
            ok: true,
            elements,
            articleText,
          });
          break;
        }

        case 'EXECUTE_DOM_ACTION': {
          const action = message.action || {};
          switch (action.action) {
            case 'CLICK_TARGET': {
              const target = resolveTargetElement(action.targetId);
              if (!target) {
                sendResponse({
                  ok: false,
                  message: `Không tìm thấy phần tử #${action.targetId} trên trang.`,
                });
                break;
              }
              target.scrollIntoView({ behavior: 'smooth', block: 'center' });
              target.focus?.();
              target.click();
              sendResponse({
                ok: true,
                message:
                  action.note ||
                  `Đã bấm vào "${action.targetLabel || target.textContent?.trim() || '#' + action.targetId}".`,
              });
              break;
            }

            case 'TYPE_TEXT': {
              const target = resolveTargetElement(action.targetId);
              const res = utils.fillInputElement(target, action.text || '', {
                submit: Boolean(action.submit),
              });
              sendResponse(res);
              break;
            }

            case 'SCROLL': {
              sendResponse(handleScroll(action.direction, action.amount));
              break;
            }

            case 'MEDIA_CONTROL': {
              sendResponse(await handleMediaControl(action.mediaCommand));
              break;
            }

            default:
              sendResponse({
                ok: false,
                message: `Content Script không xử lý hành động: ${action.action}`,
              });
          }
          break;
        }

        default:
          sendResponse({ ok: false, message: 'Unknown content message' });
      }
    })();

    return true;
  });
})();
