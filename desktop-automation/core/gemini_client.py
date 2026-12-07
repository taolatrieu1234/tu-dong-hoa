import base64
import json
import mimetypes
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

GEMINI_MODELS = (
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
)

# Uu tien ban Lite (500 RPD, 250K TPM) cho buoc Vision thuong de de danh 20 RPD cac ban manh
GEMINI_FREE_VISION_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_TEXT_MODELS = (
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
)
GROQ_VISION_MODELS = ("qwen/qwen3.8-27b",)


class GeminiClientError(Exception):
    def __init__(self, code: str, message: str, attempts=None):
        super().__init__(message)
        self.code = code
        self.attempts = attempts or []


def _default_urlopen(req, timeout=38):
    return urllib.request.urlopen(req, timeout=timeout)


def _is_invalid_key_error(status: int, message: str) -> bool:
    lower = (message or "").lower()
    if status == 401:
        return True
    if status in (400, 403) and ("api key" in lower or "api_key_invalid" in lower or "invalid_api_key" in lower):
        return True
    return False


def _is_daily_quota_error(status: int, message: str) -> bool:
    if status != 429:
        return False
    low = (message or "").lower()
    return any(
        kw in low
        for kw in ("per day", "perday", "daily", "rpd", "requests per day", "tpd")
    )


def _strip_think_blocks(text: str) -> str:
    cleaned = re.sub(r"(?is)<think>.*?</think>", "", text or "").strip()
    return cleaned or (text or "").strip()


def _summarize_attempts(attempts: list[dict]) -> str:
    parts = []
    for a in attempts[-6:]:
        label = f"{a.get('provider', 'gemini')}:{a.get('model', '?')}"
        reason = a.get("reason", "ERR")
        parts.append(f"{label}={reason}")
    return ", ".join(parts)


class GeminiFallbackClient:
    """
    Client da nha cung cap thong minh (Gemini + Groq Free Tier):
    - Smart Tiering (text_fast / vision_standard / vision_hard / default)
    - Pacing giu nhip 15 RPM cho Gemini Flash Lite
    - Auto-Wait Retry khi dinh 429/503 + phan biet cooldown RPM vs RPD/404
    - In chi tiet ma loi tung model trong thong bao loi
    """

    def __init__(
        self,
        cooldown_s: float = 40.0,
        timeout_s: float = 38.0,
        urlopen_fn=None,
        now_fn=None,
        sleep_fn=None,
        groq_api_key: str = "",
        max_rate_limit_retries: int = 1,
    ):
        self.cooldown_s = cooldown_s
        self.timeout_s = timeout_s
        self._urlopen = urlopen_fn or _default_urlopen
        self._now = now_fn or time.time
        self._sleep = sleep_fn or time.sleep
        self.groq_api_key = (groq_api_key or "").strip()
        self.max_rate_limit_retries = max(0, int(max_rate_limit_retries))
        self._cooldowns: dict[tuple[str, str], float] = {}
        self._long_cooldown_keys: set[tuple[str, str]] = set()
        self._call_timestamps: dict[tuple[str, str], list[float]] = {}

    def set_groq_api_key(self, key: str):
        self.groq_api_key = (key or "").strip()

    def _build_route(self, task_tier: str, has_images: bool, has_gemini: bool, has_groq: bool) -> list[tuple[str, str]]:
        tier = (task_tier or "default").lower()
        route: list[tuple[str, str]] = []

        if tier == "text_fast" and not has_images:
            if has_groq:
                route.extend(("groq", m) for m in GROQ_TEXT_MODELS)
            if has_gemini:
                route.extend(("gemini", m) for m in ("gemini-3.5-flash-lite", "gemini-3-flash-preview", "gemini-3.6-flash"))
        elif tier == "vision_standard":
            if has_gemini:
                route.append(("gemini", "gemini-3.5-flash-lite"))
            if has_groq:
                route.extend(("groq", m) for m in GROQ_VISION_MODELS)
            if has_gemini:
                route.extend(("gemini", m) for m in ("gemini-3-flash-preview", "gemini-3.6-flash", "gemini-3.8-flash", "gemini-4-hydrogen"))
        elif tier == "vision_hard":
            if has_gemini:
                route.extend(("gemini", m) for m in GEMINI_MODELS)
            if has_groq:
                g_models = GROQ_VISION_MODELS if has_images else GROQ_TEXT_MODELS
                route.extend(("groq", m) for m in g_models)
        else:
            # 'default': giu dung thu tu GEMINI_MODELS cho tuong thich nguoc
            if has_gemini:
                route.extend(("gemini", m) for m in GEMINI_MODELS)
            if has_groq:
                g_models = GROQ_VISION_MODELS if has_images else GROQ_TEXT_MODELS
                route.extend(("groq", m) for m in g_models)

        # Deduplicate giu thu tu
        seen = set()
        uniq = []
        for item in route:
            if item not in seen:
                seen.add(item)
                uniq.append(item)
        return uniq

    def _interruptible_sleep(
        self,
        seconds: float,
        stop_event: threading.Event | None = None,
        status_fn=None,
        reason: str = "",
    ):
        rem = max(0.0, seconds)
        while rem > 0:
            if stop_event and stop_event.is_set():
                return
            if status_fn:
                status_fn(f"{reason} ({int(round(rem))}s)...")
            chunk = min(0.5, rem)
            self._sleep(chunk)
            rem -= chunk

    def _pace_before_call(
        self,
        provider: str,
        model: str,
        stop_event: threading.Event | None = None,
        status_fn=None,
    ):
        """Giu nhip tranh vuot 15 RPM cho gemini-3.5-flash-lite va 30 RPM cho Groq."""
        key = (provider, model)
        now = self._now()
        window = [ts for ts in self._call_timestamps.get(key, []) if now - ts < 60.0]
        self._call_timestamps[key] = window

        rpm_limit = None
        if provider == "gemini" and model == "gemini-3.5-flash-lite":
            rpm_limit = 13  # Margin an toan duoi tran 15 RPM
        elif provider == "groq":
            rpm_limit = 26

        if rpm_limit and len(window) >= rpm_limit:
            oldest = window[0]
            wait_s = min(20.0, max(0.5, 60.5 - (now - oldest)))
            if wait_s >= 1.0:
                self._interruptible_sleep(
                    wait_s,
                    stop_event=stop_event,
                    status_fn=status_fn,
                    reason=f"Giãn nhịp tránh giới hạn RPM ({model})",
                )
        self._call_timestamps.setdefault(key, []).append(self._now())

    def _load_encoded_images(self, image_paths: list[str] | None) -> list[tuple[str, str]]:
        out = []
        for path in image_paths or []:
            if path and os.path.isfile(path):
                mime, _ = mimetypes.guess_type(path)
                with open(path, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode("ascii")
                out.append((mime or "image/png", b64))
        return out

    def _call_gemini(
        self,
        api_key: str,
        model: str,
        user_prompt: str,
        system_prompt: str,
        encoded_images: list[tuple[str, str]],
        response_schema: dict | None,
    ) -> str:
        parts: list[dict] = [{"text": user_prompt}]
        for mime, b64 in encoded_images:
            parts.append({"inlineData": {"mimeType": mime, "data": b64}})

        payload: dict = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.15},
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        if response_schema:
            payload["generationConfig"]["responseMimeType"] = "application/json"
            payload["generationConfig"]["responseSchema"] = response_schema

        url = f"{GEMINI_API_BASE}/{urllib.parse.quote(model, safe='')}:generateContent"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "DesktopStudio/2.0",
                "x-goog-api-key": api_key,
            },
        )
        with self._urlopen(req, timeout=self.timeout_s) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw)
        text_parts = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [])
        )
        return "".join(
            p.get("text", "") for p in text_parts if isinstance(p, dict)
        ).strip()

    def _call_groq(
        self,
        groq_key: str,
        model: str,
        user_prompt: str,
        system_prompt: str,
        encoded_images: list[tuple[str, str]],
        response_schema: dict | None,
    ) -> str:
        messages = []
        sys_txt = system_prompt or ""
        if response_schema:
            schema_txt = json.dumps(response_schema, ensure_ascii=False)
            sys_txt = (
                f"{sys_txt}\n\n"
                "ĐẦU RA BẮT BUỘC LÀ ĐÚNG 1 ĐỐI TƯỢNG JSON HỢP LỆ (không kèm văn bản ngoài JSON) "
                f"tuân thủ cấu trúc sau:\n{schema_txt[:3500]}"
            ).strip()
        if sys_txt:
            messages.append({"role": "system", "content": sys_txt})

        if encoded_images:
            user_content: list[dict] = [{"type": "text", "text": user_prompt}]
            for mime, b64 in encoded_images[:3]:
                user_content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{b64}"},
                    }
                )
            messages.append({"role": "user", "content": user_content})
        else:
            messages.append({"role": "user", "content": user_prompt})

        payload: dict = {
            "model": model,
            "messages": messages,
            "temperature": 0.15,
            "max_completion_tokens": 3072,
        }
        if model.startswith("openai/gpt-oss-"):
            payload["reasoning_effort"] = "low"
        if response_schema:
            payload["response_format"] = {"type": "json_object"}

        req = urllib.request.Request(
            GROQ_API_URL,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "DesktopStudio/2.0",
                "Authorization": f"Bearer {groq_key}",
            },
        )
        with self._urlopen(req, timeout=self.timeout_s) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw)
        content = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        return _strip_think_blocks(str(content))

    def generate(
        self,
        api_key: str,
        user_prompt: str,
        system_prompt: str = "",
        image_paths: list[str] | None = None,
        response_schema: dict | None = None,
        groq_api_key: str | None = None,
        task_tier: str = "default",
        stop_event: threading.Event | None = None,
        status_fn=None,
    ) -> dict:
        clean_gemini = (api_key or "").strip()
        clean_groq = (self.groq_api_key if groq_api_key is None else groq_api_key or "").strip()
        if not clean_gemini and not clean_groq:
            raise GeminiClientError("MISSING_API_KEY", "Chưa nhập Gemini API Key hoặc Groq API Key.")

        encoded_images = self._load_encoded_images(image_paths)
        route = self._build_route(
            task_tier=task_tier,
            has_images=bool(encoded_images),
            has_gemini=bool(clean_gemini),
            has_groq=bool(clean_groq),
        )
        if not route:
            raise GeminiClientError("MISSING_API_KEY", "Không có model khả dụng cho cấu hình API Key hiện tại.")

        attempts: list[dict] = []
        retries_left = self.max_rate_limit_retries if task_tier != "default" else 0

        while True:
            now = self._now()
            active_route = [pm for pm in route if self._cooldowns.get(pm, 0.0) <= now]
            if not active_route:
                active_route = sorted(route, key=lambda pm: self._cooldowns.get(pm, 0.0))

            retry_after_hint = 0.0
            saw_transient = False

            for provider, model in active_route:
                if stop_event and stop_event.is_set():
                    raise GeminiClientError("CANCELLED", "Người dùng đã dừng.", attempts)

                if task_tier != "default":
                    self._pace_before_call(provider, model, stop_event=stop_event, status_fn=status_fn)

                try:
                    if provider == "groq":
                        text = self._call_groq(
                            clean_groq, model, user_prompt, system_prompt, encoded_images, response_schema
                        )
                    else:
                        text = self._call_gemini(
                            clean_gemini, model, user_prompt, system_prompt, encoded_images, response_schema
                        )
                    if not text:
                        attempts.append({"provider": provider, "model": model, "ok": False, "reason": "EMPTY"})
                        continue

                    self._cooldowns.pop((provider, model), None)
                    self._long_cooldown_keys.discard((provider, model))
                    attempts.append({"provider": provider, "model": model, "ok": True})
                    model_tag = f"groq:{model}" if provider == "groq" else model
                    return {
                        "text": text,
                        "model_used": model_tag,
                        "provider": provider,
                        "used_fallback": (provider, model) != route[0],
                        "attempts": attempts,
                    }
                except urllib.error.HTTPError as err:
                    err_body = ""
                    ra_header = ""
                    try:
                        err_body = err.read().decode("utf-8", errors="ignore")
                        if err.headers:
                            ra_header = str(err.headers.get("Retry-After") or "")
                    except Exception:
                        pass
                    finally:
                        try:
                            err.close()
                        except Exception:
                            pass
                    try:
                        msg = json.loads(err_body).get("error", {}).get("message", err_body)
                    except Exception:
                        msg = err_body or str(err)

                    if _is_invalid_key_error(err.code, msg):
                        attempts.append(
                            {"provider": provider, "model": model, "ok": False, "status": err.code, "reason": "INVALID_API_KEY"}
                        )
                        # Chi raise ngay neu khong con nha cung cap khac trong route
                        other_providers = {p for p, _ in active_route if p != provider}
                        if not other_providers:
                            raise GeminiClientError(
                                "INVALID_API_KEY",
                                f"{provider.upper()} API Key không hợp lệ: {msg}",
                                attempts,
                            )
                        self._cooldowns[(provider, model)] = self._now() + 900.0
                        self._long_cooldown_keys.add((provider, model))
                        continue

                    if err.code == 400 and provider == "gemini" and task_tier == "default":
                        attempts.append(
                            {"provider": provider, "model": model, "ok": False, "status": 400, "reason": "BAD_REQUEST"}
                        )
                        raise GeminiClientError(
                            "BAD_REQUEST",
                            f"Yêu cầu Gemini không hợp lệ (400): {msg}",
                            attempts,
                        )

                    if err.code == 400:
                        attempts.append(
                            {"provider": provider, "model": model, "ok": False, "status": 400, "reason": f"BAD_REQUEST:{msg[:60]}"}
                        )
                        if provider == "gemini":
                            raise GeminiClientError("BAD_REQUEST", f"Yêu cầu Gemini không hợp lệ (400): {msg}", attempts)
                        # Neu Groq bao 400 (VD schema/image), cooldown ngan de fallback sang Gemini
                        self._cooldowns[(provider, model)] = self._now() + 60.0
                        continue

                    if err.code == 404:
                        self._cooldowns[(provider, model)] = self._now() + 900.0
                        self._long_cooldown_keys.add((provider, model))
                        attempts.append(
                            {"provider": provider, "model": model, "ok": False, "status": 404, "reason": "HTTP_404"}
                        )
                        continue

                    if err.code in (401, 403):
                        self._cooldowns[(provider, model)] = self._now() + 600.0
                        self._long_cooldown_keys.add((provider, model))
                        short_msg = re.sub(r"\s+", " ", (msg or "").strip())[:60]
                        tag = f"HTTP_{err.code}:{short_msg}" if short_msg else f"HTTP_{err.code}"
                        attempts.append(
                            {"provider": provider, "model": model, "ok": False, "status": err.code, "reason": tag}
                        )
                        continue

                    is_daily = _is_daily_quota_error(err.code, msg)
                    cd = 600.0 if is_daily else self.cooldown_s
                    self._cooldowns[(provider, model)] = self._now() + cd
                    if is_daily:
                        self._long_cooldown_keys.add((provider, model))
                    else:
                        saw_transient = True
                    try:
                        if ra_header:
                            retry_after_hint = max(retry_after_hint, float(ra_header))
                    except Exception:
                        pass

                    tag = "HTTP_429_RPD" if is_daily else f"HTTP_{err.code}"
                    attempts.append(
                        {"provider": provider, "model": model, "ok": False, "status": err.code, "reason": tag}
                    )
                except Exception as exc:
                    saw_transient = True
                    self._cooldowns[(provider, model)] = self._now() + self.cooldown_s
                    attempts.append(
                        {"provider": provider, "model": model, "ok": False, "reason": type(exc).__name__, "message": str(exc)}
                    )

            if saw_transient and retries_left > 0 and not (stop_event and stop_event.is_set()):
                retries_left -= 1
                wait_s = min(22.0, max(8.0, retry_after_hint or 14.0))
                self._interruptible_sleep(
                    wait_s,
                    stop_event=stop_event,
                    status_fn=status_fn,
                    reason="Chạm giới hạn RPM/quá tải — tự đợi hồi quota rồi thử lại",
                )
                # Giai phong cooldown ngan han (giu nguyen 404/RPD)
                for pm in list(self._cooldowns.keys()):
                    if pm not in self._long_cooldown_keys:
                        self._cooldowns.pop(pm, None)
                continue
            break

        detail = _summarize_attempts(attempts)
        raise GeminiClientError(
            "ALL_MODELS_FAILED",
            f"Tất cả model đều đang quá tải hoặc lỗi ({detail}).",
            attempts,
        )

    def test_connection(self, api_key: str, lightweight: bool = False) -> dict:
        return self.generate(
            api_key=api_key,
            user_prompt="Trả lời đúng một từ: OK",
            task_tier="text_fast" if lightweight else "default",
            groq_api_key="",
        )

    def test_groq_connection(self, groq_api_key: str) -> dict:
        return self.generate(
            api_key="",
            groq_api_key=groq_api_key,
            user_prompt="Trả lời đúng một từ: OK",
            task_tier="text_fast",
        )

    def check_groq_models(self, groq_api_key: str, models: tuple[str, ...] | None = None) -> dict:
        clean_groq = (groq_api_key or "").strip()
        if not clean_groq:
            raise GeminiClientError("MISSING_API_KEY", "Chưa nhập Groq API Key.")
        targets = models or GROQ_TEXT_MODELS
        results = []
        for m in targets:
            try:
                txt = self._call_groq(
                    groq_key=clean_groq,
                    model=m,
                    user_prompt="Trả lời đúng một từ: OK",
                    system_prompt="",
                    encoded_images=[],
                    response_schema=None,
                )
                if txt:
                    results.append({"model": m, "ok": True, "detail": txt[:40]})
                else:
                    results.append({"model": m, "ok": False, "detail": "EMPTY"})
            except urllib.error.HTTPError as err:
                err_body = ""
                try:
                    err_body = err.read().decode("utf-8", errors="ignore")
                except Exception:
                    pass
                finally:
                    try:
                        err.close()
                    except Exception:
                        pass
                try:
                    msg = json.loads(err_body).get("error", {}).get("message", err_body)
                except Exception:
                    msg = err_body or str(err)
                short_msg = re.sub(r"\s+", " ", (msg or "").strip())[:90]
                results.append({"model": m, "ok": False, "detail": f"HTTP_{err.code}: {short_msg}"})
            except Exception as exc:
                results.append({"model": m, "ok": False, "detail": f"{type(exc).__name__}: {exc}"})
        ok_count = sum(1 for r in results if r["ok"])
        return {"ok_count": ok_count, "total": len(results), "results": results}
