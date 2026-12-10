"""공개 사이트·관리자 콘솔이 읽는 문서 목록과 쪽 텍스트.

`DZIP_DATA_ROOT/active.json`이 있으면 그 세대(`g/<세대>/`)를 읽고,
없으면 `fixtures/`의 목업 데이터를 씁니다. 화면은 어느 쪽이든 같은 모양의
dict를 받으므로, 실제 세대 파일 형식이 달라지면 이 파일의 `_from_generation`
쪽만 고치면 됩니다.
"""

from __future__ import annotations

import html
import json
import os
import re
import threading
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
FIXTURES = APP_DIR / "fixtures"
DEFAULT_DATA_ROOT = APP_DIR.parent / "data"

LH_SOURCE = "https://apply.lh.or.kr/"


def data_root() -> Path:
    return Path(os.environ.get("DZIP_DATA_ROOT") or DEFAULT_DATA_ROOT)


def _read_json(path: Path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _first(row: dict, *keys, default=""):
    for key in keys:
        value = row.get(key) if isinstance(row, dict) else None
        if value not in (None, ""):
            return value
    return default


def _date(value: str) -> str:
    """YYYYMMDD / YYYY.MM.DD / YYYY-MM-DD → 화면 표기(마감은 점, 게시는 하이픈은 호출부에서)."""
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) >= 8:
        return f"{digits[:4]}.{digits[4:6]}.{digits[6:8]}"
    return str(value or "")


def _plain(text: str) -> str:
    """추출본(마크다운·HTML 표)을 화면에 그대로 읽히는 글로 바꿉니다. 표는 칸을 ' | '로 잇습니다."""
    text = re.sub(r"(?i)<br\s*/?>", " ", text)
    text = re.sub(r"(?i)</t[dh]>\s*", " | ", text)
    text = re.sub(r"(?i)</tr>\s*", "\n", text)
    text = re.sub(r"(?i)</?table[^>]*>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    text = re.sub(r"(?m)^[ \t]*\|?[ \t]*(.*?)[ \t]*\|?[ \t]*$", r"\1", text)
    text = re.sub(r"(?m)^#{1,6}\s+", "", text).replace("**", "")
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


class Library:
    """한 세대의 문서 목록. 세대가 바뀌면 `reload()`가 새로 읽습니다."""

    def __init__(self, root: Path | None = None):
        self.root = root or data_root()
        self._lock = threading.Lock()
        self._loaded_gen = None
        self.mock = True
        self.generation: dict = {}
        self.docs: list[dict] = []
        self._by_id: dict[str, dict] = {}
        self._pages: dict[str, list[dict]] = {}
        self.reload()

    # ---- 읽기 ----

    def reload(self) -> None:
        active = _read_json(self.root / "active.json")
        gen_id = (active or {}).get("generation")
        with self._lock:
            if gen_id and gen_id == self._loaded_gen:
                return
            if gen_id and (self.root / "g" / gen_id / "notices.json").exists():
                self._from_generation(gen_id)
            else:
                self._from_fixture()
            self._by_id = {d["id"]: d for d in self.docs}

    def maybe_reload(self) -> None:
        """active.json이 가리키는 세대가 바뀌었으면 다시 읽습니다."""
        active = _read_json(self.root / "active.json") or {}
        if active.get("generation") and active.get("generation") != self._loaded_gen:
            self.reload()

    def _from_fixture(self) -> None:
        data = _read_json(FIXTURES / "library.json", {})
        self.mock = True
        self._loaded_gen = None
        self.generation = dict(data.get("generation") or {}, mock=True)
        self.docs = [dict(d, hasText=True) for d in data.get("notices", [])]
        self.docs += [dict(d, hasText=False, files=[]) for d in data.get("laws", [])]
        pages = _read_json(FIXTURES / "pages.json", {})
        self._pages = {k: v for k, v in pages.items() if not k.startswith("_")}

    def _from_generation(self, gen_id: str) -> None:
        base = self.root / "g" / gen_id
        meta = _read_json(base / "notices.json", {})
        self.mock = False
        self._loaded_gen = gen_id
        self._pages = {}
        fetched = str(meta.get("fetchedAt") or "")
        self.generation = {
            "id": gen_id,
            "start": meta.get("start", ""),
            "end": meta.get("end", ""),
            "fetchedAt": fetched.replace("T", " ")[:16],
            "mock": False,
        }
        docs = []
        for n in meta.get("notices", []):
            rows = n.get("rows") or {}
            lh = rows.get("lh") or {}
            my = rows.get("myhome") or {}
            if isinstance(lh, list):
                lh = lh[0] if lh else {}
            if isinstance(my, list):
                my = my[0] if my else {}
            receipt = _read_json(base / "receipts" / f"{n['id']}-pages.json", {}) or {}
            total = receipt.get("pages") or receipt.get("total") or 0
            searchable = receipt.get("searchable") or receipt.get("searchablePages") or total
            sites = n.get("sites") or []
            source = _first(lh, "DTL_URL") or _first(my, "url", "pblancUrl") or (sites[0] if sites and isinstance(sites[0], str) else (sites[0].get("url") if sites and isinstance(sites[0], dict) else LH_SOURCE))
            docs.append({
                "id": n["id"],
                "category": "notice",
                "title": n.get("title", ""),
                "kind": _first(lh, "AIS_TP_CD_NM", "UPP_AIS_TP_NM") or _first(my, "houseTyNm", "suplyTyNm"),
                "region": _first(lh, "CNP_CD_NM") or _first(my, "brtcNm"),
                "status": _first(lh, "PAN_SS"),
                "deadline": _date(_first(lh, "CLSG_DT") or _first(my, "endDe")),
                "posted": str(n.get("posted", ""))[:10],
                "files": [
                    {"name": f.get("name") or f.get("filename"), "format": (Path(f.get("filename") or "x.pdf").suffix[1:] or "pdf").upper(), "bytes": f.get("bytes", 0), "filename": f.get("filename")}
                    for f in n.get("files", [])
                ],
                "source": source,
                "pages": {"total": total, "searchable": searchable},
                "hasText": True,
            })
        for law in self._laws(base):
            docs.append(law)
        self.docs = docs

    def _laws(self, base: Path) -> list[dict]:
        data = _read_json(base / "law" / "versions.json", [])
        items = (data.get("laws") or data.get("versions") or []) if isinstance(data, dict) else data
        out = []
        for law in items or []:
            if not isinstance(law, dict):
                continue
            lid = str(law.get("id") or law.get("lawId") or law.get("sequence") or law.get("mst") or "").strip()
            title = law.get("title") or law.get("name") or ""
            if not lid or not title:
                continue
            doc_id = lid if lid.startswith("law-") else f"law-{lid}"
            out.append({
                "id": doc_id,
                "category": "law",
                "title": title,
                "effective": str(law.get("effective") or law.get("effectiveDate") or "")[:10],
                "source": law.get("source") or law.get("url") or "https://www.law.go.kr/",
                "articles": law.get("articles") or 0,
                "hasText": True,
                "files": [],
            })
        return out

    def _law_bundle(self) -> str:
        """현재 시행 법령 조문이 든 pages/<묶음> 이름(periods.json의 가장 최근 값)."""
        periods = _read_json(self.root / "g" / self._loaded_gen / "law" / "periods.json", {}) or {}
        return periods[max(periods)] if periods else "laws"

    # ---- 조회 ----

    def counts(self) -> dict:
        notices = [d for d in self.docs if d["category"] == "notice"]
        return {
            "notices": len(notices),
            "laws": sum(1 for d in self.docs if d["category"] == "law"),
            "pages": sum((d.get("pages") or {}).get("searchable", 0) for d in notices),
            "files": sum(len(d.get("files") or []) for d in notices),
        }

    def list(self, category: str | None = None) -> list[dict]:
        docs = self.docs if not category else [d for d in self.docs if d["category"] == category]
        return [{k: v for k, v in d.items() if k != "filename"} for d in docs]

    def get(self, doc_id: str) -> dict | None:
        return self._by_id.get(doc_id)

    def pages(self, doc_id: str) -> list[dict]:
        doc = self.get(doc_id)
        if not doc or not doc.get("hasText"):
            return []
        if self.mock:
            pages = self._pages.get(doc_id)
            if pages:
                return pages
            return [{"page": 1, "text": f"{doc['title']}\n\n(목업) 서버 색인이 연결되면 이 공고문의 실제 쪽 텍스트가 여기에 보여요."}]
        base = self.root / "g" / self._loaded_gen / "pages"
        if doc["category"] == "law":
            title = doc["title"]
            target = self._law_bundle()
            items = [r for r in _read_json(base / target / "physical.json", []) or []
                     if isinstance(r, dict) and str(r.get("file", "")).startswith(title + " ")]
            return self._corpus_pages(base / target, items, law_title=title)
        items = _read_json(base / doc_id / "physical.json", [])
        if isinstance(items, dict):
            items = items.get("pages", [])
        return self._corpus_pages(base / doc_id, items or [], files=doc.get("files") or [])

    @staticmethod
    def _corpus_pages(folder: Path, items: list, files: list | None = None, law_title: str = "") -> list[dict]:
        corpus = (folder / "corpus").resolve()
        names = [f.get("filename") for f in files or []]
        out, order = [], []
        for i, p in enumerate(items, start=1):
            if isinstance(p, str):
                order.append((0, len(order)))
                out.append({"page": i, "text": p})
                continue
            if not isinstance(p, dict):
                continue
            text = p.get("text") or p.get("content") or ""
            name = p.get("filename") or ""
            if not text and name and not p.get("empty"):
                src = (corpus / name).resolve()
                if src.parent == corpus and src.is_file():
                    text = src.read_text(encoding="utf-8", errors="replace")
            page = p.get("page") or p.get("number") or i
            text = _plain(text)
            item = {"page": page, "text": text}
            if law_title:
                item["label"] = str(p.get("file", ""))[len(law_title):].strip() + (f" · {page}쪽" if p.get("page") else "")
            elif len(names) > 1 and p.get("file") in names:
                item["label"] = f"원본 {names.index(p['file']) + 1} · {page}쪽"
            order.append((names.index(p["file"]) if p.get("file") in names else 0, len(order)))
            out.append(item)
        if not law_title:  # 첨부가 여럿이면 원본 1부터 (각 원본 안에서는 원래 순서 유지)
            out = [item for _, item in sorted(zip(order, out), key=lambda pair: pair[0])]
        return out

    def raw_path(self, doc_id: str, index: int) -> Path | None:
        """원본 파일 경로. 목업이거나 파일이 없으면 None."""
        doc = self.get(doc_id)
        if self.mock or not doc:
            return None
        files = doc.get("files") or []
        if not 0 <= index < len(files):
            return None
        name = files[index].get("filename") or files[index].get("name")
        if not name or "/" in name or "\\" in name or name.startswith("."):
            return None
        path = self.root / "g" / self._loaded_gen / "originals" / doc_id / name
        return path if path.is_file() else None
