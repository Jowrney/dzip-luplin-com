"""관리자 콘솔에서 바꾸는 런타임 설정: AI 모델 · AutoRAG · 자동 갱신.

- 저장 위치: `DZIP_RUNTIME_FILE`(기본 ../private/runtime.json). `private/`는 깃에 올리지 않습니다.
- API 키는 이 파일에만 두고, 관리자 API는 끝 4자리만 보여 줍니다(쓰기 전용).
- 상담 서버(server.py · models.py)는 환경 변수로 모델을 읽으므로 `apply_env()`로 같은 값을 넘깁니다.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
from pathlib import Path
from urllib.parse import urlsplit

APP_DIR = Path(__file__).resolve().parent

PROVIDERS = ("sol", "qwen")
CHANNEL_MODES = ("sol", "qwen", "compare", "off")
QWEN_MODELS = ("qwen4-max", "qwen-max", "qwen-plus", "qwen-turbo")

DEFAULTS: dict = {
    "llm": {
        "providers": {
            "sol": {"model": "gpt-6.2-sol", "effort": "high"},
            "qwen": {"baseUrl": "", "apiKey": "", "model": "qwen4-max", "thinking": True,
                     "temperature": 0.2, "maxTokens": 1200, "timeout": 60, "budgetUsd": 200},
        },
        "channels": {"kakao": "sol", "web": "qwen"},
    },
    "autorag": {
        "retrieval": {"mode": "hybrid", "topK": 14, "hybridMethod": "rrf", "rrfK": 60, "weight": 0.5,
                      "bm25Tokenizer": "ko_kiwi", "embedding": "Qwen/Qwen3-Embedding-0.6B", "dimension": 1024},
        "rerank": {"enabled": False, "module": "upr", "topK": 5},
        "prompt": {"template": ("다음은 공공임대 공고문과 법령에서 찾은 근거입니다.\n\n{retrieved_contents}\n\n"
                                "질문: {query}\n\n근거에 있는 내용만으로 답하고, 쓴 근거의 쪽을 [n]으로 표시하세요. "
                                "근거가 없으면 확인이 필요하다고 답하세요."),
                   "contextPages": 6, "contextChars": 9000},
        "generator": {"temperature": 0.2, "maxTokens": 1200},
        "evaluation": {"retrievalMetrics": ["retrieval_f1", "retrieval_recall", "retrieval_ndcg"],
                       "generationMetrics": ["bleu", "rouge", "meteor"], "strategy": "mean"},
    },
    "updates": {"enabled": False, "time": "06:30", "lookbackDays": 7, "mode": "refresh",
                "dataRoot": "", "handoff": "", "dataGoKrKey": "", "lawOc": ""},
}

RETRIEVAL_MODES = ("hybrid", "bm25", "vector")
HYBRID_METHODS = ("rrf", "cc")
TOKENIZERS = ("ko_kiwi", "ko_okt", "ko_kkma", "space")
RERANKERS = ("upr", "monot5", "flag_embedding_reranker", "cohere_reranker")
RETRIEVAL_METRICS = ("retrieval_f1", "retrieval_recall", "retrieval_precision", "retrieval_ndcg", "retrieval_map", "retrieval_mrr")
GENERATION_METRICS = ("bleu", "rouge", "meteor", "sem_score", "g_eval", "bert_score")


def runtime_file() -> Path:
    return Path(os.environ.get("DZIP_RUNTIME_FILE") or APP_DIR.parent / "private" / "runtime.json")


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif k in out:
            out[k] = v
    return out


def mask(key: str) -> str:
    return f"••••{key[-4:]}" if key else ""


class ConfigError(ValueError):
    pass


def _num(v, lo, hi, cast=float):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ConfigError("숫자 값을 확인해 주세요.")
    v = cast(v)
    if not lo <= v <= hi:
        raise ConfigError(f"{lo}~{hi} 사이로 넣어 주세요.")
    return v


def _pick(v, options):
    if v not in options:
        raise ConfigError("선택 항목을 확인해 주세요.")
    return v


def _https(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url:
        return ""
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise ConfigError("Base URL은 https:// 주소여야 해요.")
    return url


class RuntimeConfig:
    def __init__(self, path: Path | None = None):
        self.path = path or runtime_file()
        self._lock = threading.Lock()
        self.data = self._load()

    def _load(self) -> dict:
        try:
            return _merge(DEFAULTS, json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return copy.deepcopy(DEFAULTS)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def get(self) -> dict:
        with self._lock:
            return copy.deepcopy(self.data)

    # ---- 관리자 화면용 (키 가림) ----

    def public(self) -> dict:
        d = self.get()
        q = d["llm"]["providers"]["qwen"]
        q["apiKeySet"] = bool(q["apiKey"])
        q["apiKey"] = mask(q["apiKey"])
        u = d["updates"]
        for k in ("dataGoKrKey", "lawOc"):
            u[k + "Set"] = bool(u[k])
            u[k] = mask(u[k])
        d["options"] = {
            "channelModes": CHANNEL_MODES, "qwenModels": QWEN_MODELS, "retrievalModes": RETRIEVAL_MODES,
            "hybridMethods": HYBRID_METHODS, "tokenizers": TOKENIZERS, "rerankers": RERANKERS,
            "retrievalMetrics": RETRIEVAL_METRICS, "generationMetrics": GENERATION_METRICS,
        }
        return d

    # ---- 저장 (검증 후 일부만 갱신) ----

    def update_llm(self, body: dict) -> None:
        with self._lock:
            llm = copy.deepcopy(self.data["llm"])
            q_in = (body.get("providers") or {}).get("qwen") or {}
            q = llm["providers"]["qwen"]
            if "baseUrl" in q_in:
                q["baseUrl"] = _https(str(q_in["baseUrl"]))
            if "apiKey" in q_in:  # 빈 문자열은 '그대로 두기', clearKey는 삭제
                key = str(q_in["apiKey"] or "").strip()
                if key:
                    if len(key) > 400 or not re.fullmatch(r"[\x21-\x7e]+", key):
                        raise ConfigError("API 키 형식을 확인해 주세요.")
                    q["apiKey"] = key
            if q_in.get("clearKey") is True:
                q["apiKey"] = ""
            if "model" in q_in:
                m = str(q_in["model"]).strip()
                if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,80}", m):
                    raise ConfigError("모델 이름을 확인해 주세요.")
                q["model"] = m
            if "thinking" in q_in:
                q["thinking"] = bool(q_in["thinking"])
            for k, lo, hi, cast in (("temperature", 0, 2, float), ("maxTokens", 64, 8192, int),
                                    ("timeout", 5, 300, int), ("budgetUsd", 0, 100000, float)):
                if k in q_in:
                    q[k] = _num(q_in[k], lo, hi, cast)
            s_in = (body.get("providers") or {}).get("sol") or {}
            if "effort" in s_in:
                llm["providers"]["sol"]["effort"] = _pick(s_in["effort"], ("low", "medium", "high"))
            for ch, mode in (body.get("channels") or {}).items():
                if ch in ("kakao", "web"):
                    llm["channels"][ch] = _pick(mode, CHANNEL_MODES)
            self.data["llm"] = llm
            self._save()

    def update_autorag(self, body: dict) -> None:
        with self._lock:
            a = copy.deepcopy(self.data["autorag"])
            r_in, r = body.get("retrieval") or {}, a["retrieval"]
            if "mode" in r_in: r["mode"] = _pick(r_in["mode"], RETRIEVAL_MODES)
            if "hybridMethod" in r_in: r["hybridMethod"] = _pick(r_in["hybridMethod"], HYBRID_METHODS)
            if "bm25Tokenizer" in r_in: r["bm25Tokenizer"] = _pick(r_in["bm25Tokenizer"], TOKENIZERS)
            if "topK" in r_in: r["topK"] = _num(r_in["topK"], 1, 50, int)
            if "rrfK" in r_in: r["rrfK"] = _num(r_in["rrfK"], 1, 200, int)
            if "weight" in r_in: r["weight"] = round(_num(r_in["weight"], 0, 1), 2)
            k_in, k = body.get("rerank") or {}, a["rerank"]
            if "enabled" in k_in: k["enabled"] = bool(k_in["enabled"])
            if "module" in k_in: k["module"] = _pick(k_in["module"], RERANKERS)
            if "topK" in k_in: k["topK"] = _num(k_in["topK"], 1, 20, int)
            p_in, p = body.get("prompt") or {}, a["prompt"]
            if "template" in p_in:
                t = str(p_in["template"])
                if not 20 <= len(t) <= 4000 or "{query}" not in t or "{retrieved_contents}" not in t:
                    raise ConfigError("프롬프트에는 {query}와 {retrieved_contents}가 모두 있어야 해요.")
                p["template"] = t
            if "contextPages" in p_in: p["contextPages"] = _num(p_in["contextPages"], 1, 30, int)
            if "contextChars" in p_in: p["contextChars"] = _num(p_in["contextChars"], 1000, 60000, int)
            g_in, g = body.get("generator") or {}, a["generator"]
            if "temperature" in g_in: g["temperature"] = _num(g_in["temperature"], 0, 2)
            if "maxTokens" in g_in: g["maxTokens"] = _num(g_in["maxTokens"], 64, 8192, int)
            e_in, e = body.get("evaluation") or {}, a["evaluation"]
            if "retrievalMetrics" in e_in:
                e["retrievalMetrics"] = [_pick(m, RETRIEVAL_METRICS) for m in e_in["retrievalMetrics"]] or ["retrieval_f1"]
            if "generationMetrics" in e_in:
                e["generationMetrics"] = [_pick(m, GENERATION_METRICS) for m in e_in["generationMetrics"]] or ["rouge"]
            self.data["autorag"] = a
            self._save()

    def update_updates(self, body: dict) -> None:
        with self._lock:
            u = copy.deepcopy(self.data["updates"])
            if "enabled" in body: u["enabled"] = bool(body["enabled"])
            if "time" in body:
                t = str(body["time"])
                if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
                    raise ConfigError("시각은 HH:MM(24시간)으로 넣어 주세요.")
                u["time"] = t
            if "lookbackDays" in body: u["lookbackDays"] = _num(body["lookbackDays"], 1, 60, int)
            if "mode" in body: u["mode"] = _pick(body["mode"], ("refresh", "check"))
            for k in ("dataRoot", "handoff"):
                if k in body:
                    v = str(body[k] or "").strip()
                    if v and (len(v) > 400 or not Path(v).is_absolute()):
                        raise ConfigError("경로는 절대 경로로 넣어 주세요.")
                    u[k] = v
            for k in ("dataGoKrKey", "lawOc"):  # 쓰기 전용: 빈 값은 그대로 두기
                v = str(body.get(k) or "").strip()
                if v:
                    if len(v) > 400 or not re.fullmatch(r"[\x21-\x7e]+", v):
                        raise ConfigError("키 형식을 확인해 주세요.")
                    u[k] = v
            self.data["updates"] = u
            self._save()

    # ---- 다른 모듈과 연결 ----

    def qwen(self) -> dict:
        return self.get()["llm"]["providers"]["qwen"]

    def channel_mode(self, channel: str) -> str:
        return self.get()["llm"]["channels"].get(channel, "off")

    def apply_env(self, env: dict | None = None) -> dict:
        """팀원 models.py(Qwen 클래스)가 읽는 환경 변수 이름으로 넘깁니다. 이미 있는 값은 덮지 않음."""
        env = os.environ if env is None else env
        q = self.qwen()
        if q["baseUrl"] and q["apiKey"]:
            env.setdefault("DZIP_QWEN_ENDPOINT", q["baseUrl"] + "/chat/completions")
            env.setdefault("QWEN_API_KEY", q["apiKey"])
            env.setdefault("DZIP_QWEN_MODEL", q["model"])
            env.setdefault("DZIP_QWEN_THINKING", "1" if q["thinking"] else "0")
        return env

    def autorag_yaml(self) -> str:
        """AutoRAG 0.3 평가용 config YAML (config/ 아래에 저장해 `autorag evaluate`로 실행)."""
        a = self.get()["autorag"]
        r, g, p, e = a["retrieval"], a["generator"], a["prompt"], a["evaluation"]
        q = self.qwen()
        lines = ["vectordb:", "  - name: dzip_chroma", "    db_type: chroma", "    client_type: persistent",
                 "    embedding_model: openai_embed_3_small", "    collection_name: dzip",
                 "    path: ${PROJECT_DIR}/resources/chroma", "", "node_lines:", "  - node_line_name: retrieve_node_line", "    nodes:"]
        metrics = ", ".join(e["retrievalMetrics"])
        if r["mode"] in ("bm25", "hybrid"):
            lines += ["      - node_type: lexical_retrieval", "        strategy:", f"          metrics: [{metrics}]",
                      f"        top_k: {r['topK']}", "        modules:", "          - module_type: bm25",
                      f"            bm25_tokenizer: {r['bm25Tokenizer']}"]
        if r["mode"] in ("vector", "hybrid"):
            lines += ["      - node_type: semantic_retrieval", "        strategy:", f"          metrics: [{metrics}]",
                      f"        top_k: {r['topK']}", "        modules:", "          - module_type: vectordb",
                      "            vectordb: dzip_chroma"]
        if r["mode"] == "hybrid":
            lines += ["      - node_type: hybrid_retrieval", "        strategy:", f"          metrics: [{metrics}]",
                      f"        top_k: {r['topK']}", "        modules:"]
            if r["hybridMethod"] == "rrf":
                lines += ["          - module_type: hybrid_rrf", f"            weight_range: ({r['rrfK']}, {r['rrfK']})"]
            else:
                lines += ["          - module_type: hybrid_cc", "            normalize_method: [mm, tmm, z]",
                          f"            weight_range: ({r['weight']}, {r['weight']})", "            test_weight_size: 1"]
        if a["rerank"]["enabled"]:
            lines += ["      - node_type: passage_reranker", "        strategy:", f"          metrics: [{metrics}]",
                      f"        top_k: {a['rerank']['topK']}", "        modules:", f"          - module_type: {a['rerank']['module']}"]
        tpl = p["template"].replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        gmetrics = ", ".join("{ metric_name: %s }" % m for m in e["generationMetrics"])
        api_base = q["baseUrl"] or "https://api.openai.com/v1"
        lines += ["  - node_line_name: post_retrieve_node_line", "    nodes:",
                  "      - node_type: prompt_maker", "        strategy:", f"          metrics: [{gmetrics}]",
                  "        modules:", "          - module_type: fstring", f'            prompt: ["{tpl}"]',
                  "      - node_type: generator", "        strategy:", f"          metrics: [{gmetrics}]", "        modules:",
                  "          - module_type: openai_llm", f"            llm: {q['model']}", f"            api_base: {api_base}",
                  "            api_key: ${QWEN_API_KEY}",
                  f"            temperature: {g['temperature']}", f"            max_tokens: {g['maxTokens']}", ""]
        return "\n".join(lines)
