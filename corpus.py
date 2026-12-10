import html
import re
from datetime import date, datetime, time as day_time, timedelta
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from threading import RLock

from settings import DATA, KIT, KST, child, iso_date, read, sha

def clean(value):
    value = re.sub(r"<br\s*/?>", " ", value, flags=re.I)
    value = html.unescape(re.sub("<[^>]+>", " ", value))
    return " ".join(value.replace("\\", "").strip("#* ").split())

def schedule_window(value, reference):
    date_rx=r"(?<![\d.])(?:(20\d{2}|['’]\d{2})\s*[.년]\s*)?(\d{1,2})\s*[.월/]\s*(\d{1,2})(?!\d)"
    date_matches=list(re.finditer(date_rx,value))
    clocks=re.findall(r"(?<!\d)([0-2]?\d):([0-5]\d)",value.split("점심")[0])
    if not 1<=len(date_matches)<=2 or len(clocks)<2: return []
    try:
        dates=[date(int(m[1].strip("'’"))+(2000 if len(m[1].strip("'’"))==2 else 0) if m[1] else int(reference[:4]),
                    int(m[2]),int(m[3])) for m in date_matches]
        begin,end=dates[0],dates[-1]
        op,cl=(day_time(int(h),int(m)) for h,m in (clocks[0],clocks[1]))
        if end<begin or (end-begin).days>366: return []
        between=value[date_matches[0].end():date_matches[-1].start()]
        if len(dates)==2 and not re.search(r"\d:\d\d",between):
            return [(datetime.combine(begin+timedelta(days=i),op,KST),datetime.combine(begin+timedelta(days=i),cl,KST))
                    for i in range((end-begin).days+1)]
        return [(datetime.combine(begin,op,KST),datetime.combine(end,cl,KST))]
    except (TypeError,ValueError):
        return []

class Grid(HTMLParser):
    """Expand merged cells before associating values with the column headings."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.grid, self.cell = [], {}, None
        self.row = -1

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row += 1
            self.col = 0
        elif tag in ("th", "td"):
            self.cell = []
            props = dict(attrs)
            self.span = tuple(max(1, min(120, int(props.get(k) or 1))) for k in ("rowspan","colspan"))
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self.cell is not None:
            while (self.row, self.col) in self.grid:
                self.col += 1
            val = clean("".join(self.cell))
            for i in range(self.span[0]):
                for j in range(self.span[1]):
                    self.grid[self.row+i, self.col+j] = val
            self.col += self.span[1]
            self.cell = None
        elif tag == "tr":
            cols = [c for r,c in self.grid if r == self.row]
            self.rows.append([self.grid.get((self.row,c),"") for c in range(max(cols, default=-1)+1)])

@dataclass(frozen=True)
class Line:
    key: str
    text: str
    cells: tuple = ()
    heads: tuple = ()
    section: str = ""

def lines(raw, prefix):
    result, heads, section = [], [], ""
    def append(text,cells=(),headers=()):
        if text:
            result.append(Line(f"{prefix}.{len(result)+1}", text, tuple(cells), tuple(headers), section))
    def row(cells):
        paired = [f"{h} · {v}" for h,v in zip(heads,cells) if v and h != v]
        desc = " | ".join(paired if len(heads)==len(cells) and paired else dict.fromkeys(c for c in cells if c))
        append(desc, cells, heads)
    for block in re.split(r"(<table\b.*?</table>)", raw, flags=re.I|re.S):
        if block.lower().startswith("<table"):
            grid = Grid()
            grid.feed(block)
            for i, cells in enumerate(grid.rows):
                if i == 0 and not any(re.search(r"\d|[₩%]", c) for c in cells):
                    heads = cells
                else:
                    row(cells)
            heads = []
        else:
            contents = block.splitlines()
            for i, value in enumerate(contents):
                value = value.strip()
                if not value:
                    continue
                if value.startswith("|"):
                    if re.fullmatch(r"[|:\s-]+",value):
                        continue
                    cells = [clean(c) for c in value.strip("|").split("|")]
                    if i+1 < len(contents) and re.fullmatch(r"[|:\s-]+",contents[i+1]) and "|" in contents[i+1]:
                        heads = cells
                    else:
                        row(cells)
                else:
                    heads = []
                    val = clean(value)
                    if (value.startswith("#") or re.match(r"^\d+[.) ]",val)) and len(val)<80:
                        section = val
                    append(val)
    return result

@lru_cache(maxsize=4096)
def file_hash(path, modified, size):
    return sha(path)

def digest(path):
    stat = path.stat()
    return file_hash(path,stat.st_mtime_ns,stat.st_size)

def verified(path, expected):
    if not expected or digest(path) != expected:
        raise ValueError("자료 무결성 검사 실패")
    return path

@dataclass
class Page:
    target: str
    filename: str
    page: int | None
    attachment: int | None
    label: str
    url: str
    records: list
    source: str
    effective: str = ""

    def citation(self):
        return dict(label=self.label, url=self.url, page=self.page, attachment=self.attachment)

class Corpus:
    def __init__(self, gen):
        self.gen = gen
        data = read(gen/"notices.json")
        self.collected = str(data.get("fetchedAt") or data.get("end") or "")[:10]
        self.notices = {n["id"]:n for n in data["notices"]}
        self.periods = read(gen/"law/periods.json")
        self.manifest = {}
        manifest = gen/"SHA256SUMS.txt" if (gen/"SHA256SUMS.txt").is_file() else KIT/"SHA256SUMS.txt"
        for entry in manifest.read_text(encoding="utf8").splitlines():
            value, name = entry.split("  ",1)
            self.manifest[name.replace("\\","/")] = value
        self.bundles = OrderedDict()
        self.lock = RLock()

    def bundle(self, target):
        if target not in self.notices and target not in self.periods.values():
            raise ValueError("알 수 없는 자료")
        folder = self.gen/"pages"/target
        mapping = folder/"physical.json"
        law = target not in self.notices
        receipt = self.gen/"receipts"/(target+"-checksums.json")
        # Verify even when a bundle is already resident.
        map_digest = digest(mapping)
        if law:
            expected = self.manifest.get("data/g/"+self.gen.name+"/pages/"+target+"/physical.json")
            verified(mapping,expected)
        else:
            verified(mapping, self.proof(receipt,digest(receipt))["mapDigest"])
        key = (target,map_digest)
        with self.lock:
            if key not in self.bundles:
                entries = {item["filename"]:item for item in read(mapping)}
                self.bundles[key] = (entries,{})
                if len(self.bundles)>24:
                    self.bundles.popitem(last=False)
            self.bundles.move_to_end(key)
            return self.bundles[key]

    @staticmethod
    @lru_cache(maxsize=100)
    def proof(path, fingerprint):
        return read(path)

    def original(self, target, idx):
        files = self.notices[target]["files"]
        if not 1 <= idx <= len(files):
            raise KeyError("첨부 번호 오류")
        info = files[idx-1]
        return verified(child(self.gen/"originals"/target,info["filename"]), info["sha256"])

    def page(self,target,name):
        entries, cached = self.bundle(target)
        rec = entries[name]
        src = child(self.gen/"pages"/target/"corpus",name)
        if target in self.notices:
            n = self.notices[target]
            idx, info = next((i,v) for i,v in enumerate(n["files"],1) if v["filename"]==rec["file"] and v["sha256"]==rec["digest"])
            self.original(target,idx)
            receipt = self.gen/"receipts"/(target+"-checksums.json")
            expected = self.proof(receipt,digest(receipt))["pages"][name]
            url = f"/original/{target}/{idx}#page={rec['page']}"
            namepart = "공고문" if len(n["files"])==1 else info["name"]
            label = f"{n['title']} {namepart} {rec['page']}쪽"
        else:
            verified(child(self.gen, rec["original"]),rec["digest"])
            expected = self.manifest.get("data/g/"+self.gen.name+"/pages/"+target+"/corpus/"+name)
            idx, url, label = None, rec["sourceUrl"], rec["file"]
            if rec["page"]:
                url=url.split("#",1)[0]+f"#page={rec['page']}"
            label += f" · 시행 {rec['effective']}" + (f" · {rec['page']}쪽" if rec["page"] else "")
        verified(src,expected)
        with self.lock:
            if name not in cached or cached[name][0] != expected:
                items = lines(src.read_text(encoding="utf8"),target+"."+src.stem)
                cached[name] = (expected, Page(target,name,rec["page"],idx,label,url,items,str(src),rec.get("effective","")))
            return cached[name][1]

    def law_basis(self,n,asof):
        lh, rent, sale = (n["rows"].get(k,[]) for k in ("lh","rent","sale"))
        dates = {d for d in [*(iso_date(r.get("PAN_DT")) for r in lh),
                             *(iso_date(r.get("rcritPblancDe")) for r in rent+sale)] if d}
        if len(dates)==1:
            basis = dates.pop()
        elif len(dates)>1 or "정정" in n["title"]:
            basis = None
        else:
            basis = iso_date(n.get("posted"))
        version = self.periods.get(basis) if basis and basis<=asof.date().isoformat() else None
        return {"basis":basis, "posted":n["posted"], "version":version}

    @lru_cache(maxsize=24)
    def windows(self,nid,identity):
        from engine import select_stage
        found=set()
        n=self.notices[nid]
        for name,row in self.bundle(nid)[0].items():
            if row["empty"]: continue
            for _,_,when,_ in select_stage(self.page(nid,name),"신청"):
                found.update(schedule_window(when,n["posted"]))
        return sorted(found)

    def describe(self,n,asof):
        lh = n["rows"].get("lh",[])
        my = n["rows"].get("rent",[])+n["rows"].get("sale",[])
        begins = sorted(filter(None,(iso_date(r.get("beginDe")) for r in my)))
        ends = sorted(filter(None,(iso_date(r.get("endDe")) for r in my)))
        begin, end = begins[0] if begins else None, ends[-1] if ends else None
        deadline = max(filter(None,(iso_date(r.get("CLSG_DT")) for r in lh)), default=None)
        today = asof.date().isoformat()
        ranges = {(iso_date(r.get("beginDe")),iso_date(r.get("endDe"))) for r in my}
        if any(b and e and b<=today<=e for b,e in ranges):
            status = "접수 중"
        elif any(b and b>today for b,e in ranges):
            status = "접수 전"
        elif (end or deadline or "9999")<today:
            status = "마감"
        else:
            status = "일정 미확인"
        basis="기관 접수일 기준"
        if (not begin and status!="마감" or today in (begin,end)) and n["files"]:
            identity=tuple(digest(self.original(n["id"],i)) for i in range(1,len(n["files"])+1))
            windows=[(a,b) for a,b in self.windows(n["id"],identity) if
                     (not begin or a.date().isoformat()>=begin) and (not end or b.date().isoformat()<=end)]
            if windows:
                status=("접수 중" if any(a<=asof<b for a,b in windows) else
                        "접수 전" if any(a>asof for a,b in windows) else "마감")
                begin,end=windows[0][0].date().isoformat(),max(b for _,b in windows).date().isoformat()
                basis="공고문 접수표 기준"
        region = (lh[0].get("CNP_CD_NM") if lh else "") or (my[0].get("brtcNm") if my else "")
        kind = (lh[0].get("AIS_TP_CD_NM") if lh else "") or (my[0].get("suplyTyNm") if my else "")
        return dict(id=n["id"],title=n["title"],posted=n["posted"],status=status,begin=begin,end=end,
                    region=region,kind=kind,sites=n.get("sites",[]),dateBasis=basis,
                    districts=sorted({r.get("signguNm") for r in my if r.get("signguNm")}))

@lru_cache(maxsize=3)
def generation(name):
    return Corpus(child(DATA/"g",name))

def active():
    return generation(read(DATA/"active.json")["generation"])
