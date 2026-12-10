"""OpenAI 호환 Chat Completions 호출 (Qwen · DashScope compatible-mode).

키는 RuntimeConfig에서만 읽고, 로그·응답·예외 메시지에 키를 남기지 않습니다.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

SYSTEM = ("당신은 공공임대주택 상담원 '될집'입니다. 주어진 공고문 근거 안에서만 한국어로 짧고 정확하게 답합니다. "
          "근거 쪽을 [n]으로 표시하고, 근거에 없는 내용은 '공고문에서 확인되지 않아요'라고 말합니다. "
          "카카오톡에 그대로 보이므로 마크다운(**, #, 표)을 쓰지 않습니다.")


class LLMError(RuntimeError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def chat(provider: dict, messages: list[dict], *, max_tokens: int | None = None, temperature: float | None = None,
         thinking: bool | None = None, timeout: int | None = None) -> dict:
    base, key = provider.get("baseUrl") or "", provider.get("apiKey") or ""
    if not base or not key:
        raise LLMError("Base URL과 API 키를 먼저 저장해 주세요.")
    p = urlsplit(base)
    if p.scheme != "https" or not p.hostname:
        raise LLMError("Base URL은 https 주소여야 해요.")
    body = {
        "model": provider.get("model") or "qwen4-max",
        "messages": messages,
        "max_tokens": int(max_tokens or provider.get("maxTokens") or 1200),
        "temperature": float(provider.get("temperature", 0.2) if temperature is None else temperature),
    }
    body["enable_thinking"] = bool(provider.get("thinking") if thinking is None else thinking)
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    start = time.perf_counter()
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=int(timeout or provider.get("timeout") or 60)) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            err = json.load(e)
            detail = str((err.get("error") or {}).get("message") or err.get("message") or "")[:160]
        except Exception:  # noqa: BLE001
            pass
        raise LLMError(f"HTTP {e.code}" + (f" · {detail}" if detail else "")) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LLMError(f"연결 실패 · {type(e).__name__}") from None
    try:
        choice = data["choices"][0]
        text = (choice["message"].get("content") or "").strip()
    except (KeyError, IndexError, TypeError):
        raise LLMError("응답 형식이 예상과 달라요.") from None
    usage = data.get("usage") or {}
    return {"text": text, "model": data.get("model") or body["model"], "finish": choice.get("finish_reason"),
            "inputTokens": usage.get("prompt_tokens"), "outputTokens": usage.get("completion_tokens"),
            "seconds": round(time.perf_counter() - start, 2)}


def ping(provider: dict) -> dict:
    """연결 확인: 아주 짧은 요청 1회(출력 8토큰, thinking 끔)."""
    out = chat(provider, [{"role": "user", "content": "한 단어로 답하세요: 연결"}], max_tokens=8, temperature=0, thinking=False, timeout=30)
    out["text"] = out["text"][:40]
    return out


def grounded(provider: dict, autorag: dict, question: str, title: str, pages: list[dict]) -> dict:
    """공고문 쪽 텍스트를 AutoRAG 프롬프트 설정대로 묶어 답을 만듭니다."""
    p = autorag["prompt"]
    budget, parts, cited = p["contextChars"], [], []
    for i, page in enumerate(pages[: p["contextPages"]], 1):
        chunk = f"[{i}] {title} {page['page']}쪽\n{page['text']}"
        if sum(len(x) for x in parts) + len(chunk) > budget:
            break
        parts.append(chunk)
        cited.append(f"[{i}] {title} {page['page']}쪽")
    prompt = p["template"].replace("{retrieved_contents}", "\n\n".join(parts) or "(근거 없음)").replace("{query}", question)
    g = autorag["generator"]
    out = chat(provider, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
               max_tokens=g["maxTokens"], temperature=g["temperature"])
    out["text"] = re.sub(r"\*\*(.+?)\*\*", r"\1", out["text"]).replace("**", "")
    out["citations"] = cited
    return out
