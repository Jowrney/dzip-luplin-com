"""Administrative, opt-in collection and incremental staging for Dzip."""
import argparse
import contextlib
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

from credentials import secret
from retrieval import environment
from settings import HERE, KIT, SDK, child, now, read, sha
from update_sources import NAMES, LawAccessError, SourceError, feeds, fetch, probe_law, rows_and_count

HANDOFF_SHA="39d72409d38042d3c3d08d4167972a0f7a7662224de2904680422160cbc5a816"
HANDOFF_FILES=("dzip-settings.json","dzip_http.py","dzip_credentials.py","dzip_feed.py","dzip_law.py",
               "dzip_build.py","pilot_workspace.py","public_index.py","dzip-index.mjs","sol-library.mjs",
               "sol-evidence.mjs","dzip-laws.mjs","physical-pages.mjs")
SEED_DATA=KIT/"data"

def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name("."+uuid.uuid4().hex+".tmp")
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf8")
    os.replace(tmp,path)

def require(ok,message):
    if not ok: raise SourceError(message)

def owned(root,name):
    require(isinstance(name,str) and re.fullmatch("[a-f0-9]{10}",name),"세대 이름 오류")
    gen=child(root/"g",name)
    require(read(gen/"owner.json")=={"application":"dzip-feed","generation":name},"소유 세대 확인 실패")
    return gen

def verify_target(root):
    root=root.resolve()
    for p in (KIT.resolve(), (Path.home()/".autorag").resolve()):
        require(not(root.is_relative_to(p) or p.is_relative_to(root)),"키트·공용 설정과 분리된 개발 데이터 루트가 필요합니다")
    for name in ("g","active.json",".update.lock"):
        require((root/name).resolve()==root/name,"개발 루트의 관리 경로가 다른 위치를 가리킵니다")
    return root

@contextlib.contextmanager
def adapters(archive):
    require(archive.is_file() and sha(archive)==HANDOFF_SHA,"인계 ZIP 누락 또는 SHA-256 불일치")
    with tempfile.TemporaryDirectory(prefix="dzip-public-reader-") as td:
        folder=Path(td)
        with ZipFile(archive) as z:
            for name in HANDOFF_FILES:
                (folder/name).write_bytes(z.read("Dzip-handoff/Dzip/"+name))
        sys.path.insert(0,td)
        try:
            housing=importlib.import_module("dzip_feed")
            legal=importlib.import_module("dzip_law")
            build=importlib.import_module("dzip_build")
            housing.fetch=legal.fetch=fetch
            yield SimpleNamespace(folder=folder,housing=housing,legal=legal,build=build)
        finally:
            sys.path.remove(td)
            for name,mod in list(sys.modules.items()):
                path=getattr(mod,"__file__",None)
                if path and Path(path).is_relative_to(folder): sys.modules.pop(name,None)

def stamp(helper):
    # A standalone SDK checkout owns node_modules; the kit's npm install hoists kordoc.
    package=SDK/"node_modules/kordoc/package.json"
    if not package.is_file():
        package=SDK.parents[1]/"kordoc/package.json"
    return {"sdk":sha(SDK/"dist/index.js"),"kordoc":sha(package),
            "pages":sha(helper.folder/"physical-pages.mjs"),"library":sha(helper.folder/"sol-library.mjs"),
            "minsync":sha(KIT/"tools/minsync.exe")}

def credential_pair():
    return secret("DZIP_DATA_GO_KR_KEY","Dzip/PublicDataPortal"),secret("DZIP_LAW_OC","Dzip/LawOpen")

def check_access(start,end,portal,oc,get=fetch):
    states=[]
    for svc in ("lh","rent","sale"):
        if not portal: states.append(dict(service=svc,ok=False,error="포털 인증키 미설정")); continue
        try:
            rows,total=rows_and_count(svc,1,1,start,end,portal,get)
            states.append(dict(service=svc,ok=True,total=total,sampled=len(rows)))
        except (SourceError,KeyError,TypeError,ValueError) as exc:
            states.append(dict(service=svc,ok=False,error=str(exc) if isinstance(exc,SourceError) else "공고 API 형식 오류"))
    for name,target in NAMES:
        if not oc: states.append(dict(service=name,ok=False,list=None,body=None,error="법령 OC 미설정")); continue
        try: states.append(dict(service=name,ok=True,**probe_law(name,target,oc,get)))
        except LawAccessError as exc:
            states.append(dict(service=name,ok=False,list=exc.list_ok,body=False if exc.list_ok else None,
                               matches=exc.matches,error=str(exc)))
        except (SourceError,KeyError,TypeError,ValueError) as exc:
            states.append(dict(service=name,ok=False,error=str(exc) if isinstance(exc,SourceError) else "법령 API 형식 오류"))
    return states

def pages_identical(src,entry):
    target=entry["id"]
    for f in entry["files"]:
        require(sha(child(src/"originals"/target,f["filename"]))==f["sha256"],"이전 원본 PDF 해시 불일치")
    receipt=read(src/"receipts"/(target+"-checksums.json"))
    folder=src/"pages"/target
    require(sha(folder/"physical.json")==receipt["mapDigest"],"기존 쪽 대응표 해시 불일치")
    expected={p["filename"]:p for p in read(folder/"physical.json") if not p["empty"]}
    require(set(receipt["pages"])==set(expected),"쪽 영수증 목록 불일치")
    files={f["filename"]:f["sha256"] for f in entry["files"]}
    for name,h in receipt["pages"].items():
        item=expected[name]
        require(files.get(item["file"])==item["digest"] and sha(child(folder/"corpus",name))==h,"기존 쪽·첨부 해시 불일치")

def read_manifest(root,name):
    path=KIT/"SHA256SUMS.txt" if root==SEED_DATA else root/"g"/name/"SHA256SUMS.txt"
    prefix="data/g/"+name+"/"
    out={}
    for line in path.read_text("utf8").splitlines():
        digest,rel=line.split("  ",1)
        rel=rel.replace("\\","/")
        if rel.startswith(prefix): out[rel[len(prefix):]]=digest
    return out

def integrity(src,manifest,prefix):
    entries={name:value for name,value in manifest.items() if name.startswith(prefix+"/")}
    require(bool(entries),"이전 인덱스 해시 목록 누락")
    inventory={p.relative_to(src).as_posix() for p in child(src,prefix).rglob("*") if p.is_file()}
    dynamic=set()
    if src.parent.parent==SEED_DATA and prefix.startswith("page-index/"):
        dynamic={prefix+"/.autorag/.minsync-autorag-staging.json",prefix+"/.autorag/parsed/stage/snapshot.json"}
    require(inventory==set(entries)|dynamic,"인덱스 파일 목록 불일치")
    for rel,digest in entries.items(): require(sha(child(src,rel))==digest,"이전 인덱스 파일 해시 불일치")

def copy_index(src,dst,group,ident,manifest):
    prefix="page-index/"+group+"/"+ident
    integrity(src,manifest,prefix)
    source=child(src,prefix)
    target=child(dst,prefix)
    cur=source/".autorag/minsync/.minsync"
    receipt_name=ident+"-"+group+".json"
    receipt_path=src/"receipts"/receipt_name
    require(sha(receipt_path)==manifest.get("receipts/"+receipt_name),"기존 색인 영수증 불일치")
    receipt=read(receipt_path)
    require(receipt.get("notice")==ident and receipt.get("mode")==group and receipt.get("documents",0)>0,
            "기존 색인 대상·방식 영수증 오류")
    cursor=read(cur/"cursor.json")
    cfg=tomllib.loads((cur/"config.toml").read_text("utf8"))
    if group=="hybrid":
        embed=read(cur/"autorag-embedding-identity.json")
        require(embed.get("model")=="Qwen/Qwen3-Embedding-0.6B" and embed.get("dimension")==1024
                and cursor.get("embedder",{}).get("dimension")==1024 and cfg["embedder"]["id"]=="native:Qwen/Qwen3-Embedding-0.6B","이전 임베딩 설정 불일치")
    else: require(cursor.get("embedder_id")=="none","법령 인덱스 형식 불일치")
    shutil.copytree(source,target)
    def relocate(value):
        path=Path(value).resolve()
        require(path.is_relative_to(src) and path.is_file(),"이전 인덱스의 소스 경로 오류")
        current=child(dst,path.relative_to(src))
        require(current.is_file(),"신규 세대의 소스 경로 누락")
        return str(current)
    snapshot=target/".autorag/parsed/stage/snapshot.json"
    data=read(snapshot)
    for row in data["items"].values():
        version=json.loads(row["version"])
        version["sourcePath"]=relocate(version["sourcePath"])
        row["version"]=json.dumps(version,ensure_ascii=False,separators=(",",":"))
    save(snapshot,data)
    mapping=target/".autorag/.minsync-autorag-staging.json"
    data=read(mapping)
    for row in data["entries"].values(): row["outputPath"]=relocate(row["outputPath"])
    save(mapping,data)
    for p in (src/"receipts").glob(ident+"-*.json"):
        shutil.copy2(p,dst/"receipts"/p.name)

def runtask(helper,env,tmp,gen,ident,action,mode="hybrid",payload=None):
    cmd=["node",str(helper.folder/"dzip-index.mjs"),str(SDK),str(tmp),str(gen),ident,action,mode]
    safeenv={**env,"HOUSING_PUBLIC_INDEX":str(gen)}
    proc=subprocess.run(cmd,input=json.dumps(payload or {},ensure_ascii=False).encode(),capture_output=True,
                        cwd=tmp,env=safeenv,timeout=3600)
    require(proc.returncode==0,"로컬 색인 도구 실패 · "+ident+" "+action)
    return json.loads(proc.stdout.decode("utf8").splitlines()[-1])

def file_spec(record):
    return [(f["filename"],f["sha256"]) for f in record["files"]]

def notice_versions(entry,housing):
    # Preserve notice revisions sharing a provider identity; MyHome's several housing rows
    # may refer to different districts of one named application and stay together.
    parts={}
    def group(key):
        return parts.setdefault(key,{"lh":[],"rent":[],"sale":[]})
    for r in entry["rows"]["lh"]:
        key=(r["PAN_NM"],housing.normalized_date(r["PAN_NT_ST_DT"]),"lh")
        group(key)["lh"].append(r)
    official=list(parts)
    for svc in ("rent","sale"):
        for r in entry["rows"][svc]:
            title=r["pblancNm"]
            posted=housing.normalized_date(r["rcritPblancDe"])
            exact=[k for k in official if k[0]==title and k[1]==posted]
            name_match=[k for k in official if k[0]==title]
            candidates=exact or name_match
            key=candidates[0] if len(candidates)==1 else (title,posted,svc+"/"+str(r["pblancId"]))
            group(key)[svc].append(r)
    for (title,posted,provider),rows in sorted(parts.items(),key=lambda kv:(kv[0][1],kv[0][0],kv[0][2])):
        sites=list(dict.fromkeys(url for items in rows.values() for r in items
                                 for url in (r.get("DTL_URL"),r.get("url"),r.get("pcUrl")) if url))
        yield dict(entry,title=title,posted=posted,rows=rows,sites=sites,providerVersion=provider)

def collect_notices(helper,gen,previous,raw,start,end):
    old={n["id"]:n for n in read(previous/"notices.json")["notices"]}
    parsed=helper.housing.notices(raw,start,end)
    records=[n for entry in parsed for n in notice_versions(entry,helper.housing)]
    seen=old.copy()
    collected={}
    originals=gen/"originals"
    originals.mkdir()
    for n in records:
        previous_entry=seen.get(n["id"])
        if n["id"] in collected or (previous_entry and (previous_entry["title"],previous_entry["posted"])!=(n["title"],n["posted"])):
            version=[n["identity"],n["posted"],n["title"],n["providerVersion"]]
            n["id"]="n"+hashlib.sha256(json.dumps(version,ensure_ascii=False).encode()).hexdigest()[:12]
        ident=n["id"]
        require(ident not in collected,"공고 식별자 중복")
        seen[ident]=n
        result=helper.housing.download_notice(n,originals)
        require(bool(result["files"]) and not result["attachmentErrors"],"첨부 수집 불완전 · "+ident)
        require(all(f["filename"].lower().endswith(".pdf") for f in result["files"]),"PDF 물리 쪽 검증이 불가능한 신규 첨부 · "+ident)
        collected[ident]=result
    for ident,n in old.items():
        if ident not in collected and not start.isoformat()<=n["posted"]<=end.isoformat():
            shutil.copytree(previous/"originals"/ident,originals/ident)
            collected[ident]=n
    require(bool(collected),"확인할 공고가 없습니다")
    return old,sorted(collected.values(),key=lambda n:(n["posted"],n["title"]),reverse=True)

def legal_bundle(helper,gen,section,at,previous,manifest,reusable,run):
    helper.legal.collect(gen,section,at)
    rel="law" if section=="laws" else "law/history/"+section
    prior=previous/rel/"versions.json"
    legal=read(gen/rel/"versions.json")
    require(len(legal["versions"])==len(NAMES) and bool(legal["annexes"]),"법령판 또는 별표 누락")
    def signatures(obj):
        return ([(r["title"],r["sequence"],r["effective"],r["sha256"]) for r in obj["versions"]],obj["annexes"])
    if reusable and prior.is_file() and signatures(read(prior))==signatures(legal):
        require(sha(prior)==manifest.get(rel+"/versions.json"),"이전 법령 시행판 지문 불일치")
        integrity(previous,manifest,"pages/"+section)
        # Article-only draft is overwritten by the verified corpus including indexed annexes.
        shutil.copytree(previous/"pages"/section,gen/"pages"/section,dirs_exist_ok=True)
        copy_index(previous,gen,"bm25",section,manifest)
    else:
        annex=run(section,"law-pages","bm25")
        receipt=run(section,"index","bm25")
        require(receipt["documents"] and annex["pages"],"법령·별표 색인 누락")
        save(gen/"receipts"/(section+"-bm25.json"),dict(receipt,annexPages=annex["pages"]))
    folder=gen/"pages"/section
    digests={}
    for mapping in read(folder/"physical.json"):
        original=child(gen,mapping["original"])
        if original not in digests: digests[original]=sha(original)
        require(digests[original]==mapping["digest"],"법령 원문 해시 불일치")
        require(child(folder/"corpus",mapping["filename"]).is_file(),"법령 인용 쪽 누락")
    return max(v["effective"] for v in legal["versions"])

def build_generation(helper,gen,prev,start,end,portal,oc):
    access=check_access(start,end,portal,oc)
    require(all(r["ok"] for r in access),"수집 접근 실패 · "+", ".join(r["service"]+" "+r.get("error","") for r in access if not r["ok"]))
    manifest=read_manifest(prev.parent.parent,prev.name)
    require(sha(prev/"notices.json")==manifest.get("notices.json"),"이전 공고 목록 지문 불일치")
    raw=feeds(start,end,portal)
    old,records=collect_notices(helper,gen,prev,raw,start,end)
    catalog=gen/"pages/catalog/corpus"
    catalog.mkdir(parents=True)
    receipts=gen/"receipts"
    receipts.mkdir()
    save(gen/"feeds.json",raw)
    save(gen/"notices.json",dict(start=start.isoformat(),end=end.isoformat(),fetchedAt=now().isoformat(),notices=records,
                                 counts={k:len(v) for k,v in raw.items()}))
    build=stamp(helper)
    seed=owned(SEED_DATA,read(SEED_DATA/"active.json")["generation"])
    baseline=read(seed/"index-format.json")
    require(all(baseline[k]==build[k] for k in ("sdk","kordoc","minsync","pages")),"SDK·추출기·MinSync 키트 지문 불일치")
    require(sha(prev/"index-format.json")==manifest.get("index-format.json"),"이전 빌드 지문 훼손")
    # The kit's recorded library and the accompanying handoff library have different build
    # fingerprints. Both are independently pinned and use the same checked vector identity.
    previous_stamp=read(prev/"index-format.json")
    require(previous_stamp in (baseline,build),"알 수 없는 이전 인덱스 빌드 지문")
    require(read(prev/"index-origins.json")=={},"자체 완결형 기준 세대 필요")
    reused=[]
    with tempfile.TemporaryDirectory(prefix="dzip-admin-index-") as scratch:
        env=environment(scratch,gen)
        tmp=Path(scratch)
        run=lambda ident,action,mode="hybrid",payload=None:runtask(helper,env,tmp,gen,ident,action,mode,payload)
        for n in records:
            ident=n["id"]
            (catalog/(ident+".md")).write_text(helper.build.catalog_text(n),encoding="utf8")
            p=old.get(ident)
            if p and file_spec(p)==file_spec(n):
                receipt="receipts/"+ident+"-checksums.json"
                require(sha(prev/receipt)==manifest.get(receipt),"이전 쪽 영수증 지문 불일치")
                pages_identical(prev,p)
                shutil.copytree(prev/"pages"/ident,gen/"pages"/ident)
                copy_index(prev,gen,"hybrid",ident,manifest)
                reused.append(ident)
            else:
                save(receipts/(ident+"-pages.json"),run(ident,"pages"))
                save(receipts/(ident+"-checksums.json"),helper.build.page_hashes(gen,ident))
                save(receipts/(ident+"-hybrid.json"),run(ident,"index"))
            pages_identical(gen,n)
        effective=legal_bundle(helper,gen,"laws",None,prev,manifest,True,run)
        periods={}
        for at in sorted({helper.housing.notice_reference(n) for n in records}):
            name="laws" if at>=effective else "l"+at.replace("-","")
            if name!="laws":
                verified_at=legal_bundle(helper,gen,name,at,prev,manifest,True,run)
                require(verified_at<=at,"법령 시행일 불일치")
            periods[at]=name
        save(gen/"law/periods.json",periods)
        save(receipts/"catalog-hybrid.json",run("catalog","index"))
        # Check an actual vector hit and its mapped PDF in every copied or new workspace.
        for n in records:
            ident=n["id"]
            page_map={p["filename"]:p for p in read(gen/"pages"/ident/"physical.json") if not p["empty"]}
            hits=run(ident,"vector",payload={"question":"입주자 신청 자격과 접수 일정","limit":1})
            require(hits and hits[0]["file"] in page_map,"벡터 검색 검증 실패")
            hit=hits[0]
            mapped=page_map[hit["file"]]
            require(Path(hit["source"]).resolve()==gen/"pages"/ident/"corpus"/hit["file"] and mapped["page"] and
                    sha(child(gen/"originals"/ident,mapped["file"]))==mapped["digest"],"벡터 원본·쪽 확인 실패")
        hit=run("catalog","search",payload={"question":records[0]["title"],"limit":5})
        require(any(h["file"]==records[0]["id"]+".md" and h["method"]=="minsync-hybrid" for h in hit),"목록 하이브리드 검증 실패")
    save(gen/"index-origins.json",{})
    save(gen/"index-format.json",build)
    save(gen/"verification.json",dict(probes=access,notices=len(records),checkedVectorPaths=len(records),reused=reused,
                                     priorGeneration=prev.name,priorBuildFingerprint=previous_stamp,currentBuildFingerprint=build))
    lines=[sha(p)+"  data/g/"+gen.name+"/"+p.relative_to(gen).as_posix()+"\n" for p in sorted(gen.rglob("*")) if p.is_file()]
    (gen/"SHA256SUMS.txt").write_text("".join(lines),encoding="utf8")

def publish(root,builder):
    target=verify_target(root)
    target.mkdir(parents=True,exist_ok=True)
    pointer=target/"active.json"
    source=target if pointer.is_file() else SEED_DATA
    previous=owned(source,read(source/"active.json")["generation"])
    gen=child(target/"g",uuid.uuid4().hex[:10])
    gen.mkdir(parents=True)
    save(gen/"owner.json",{"application":"dzip-feed","generation":gen.name})
    # Absolute index paths are generated at this final, unique path. Readers only consult
    # active.json, whose replacement is the last operation after validation.
    builder(gen,previous)
    save(pointer,dict(generation=gen.name,previous=previous.name,activatedAt=now().isoformat()))
    return gen

def main():
    parser=argparse.ArgumentParser(description="될집 운영자 전용 공공 API 조회 및 증분 갱신")
    sub=parser.add_subparsers(dest="command",required=True)
    for cmd in ("check","refresh"):
        p=sub.add_parser(cmd)
        p.add_argument("--since",type=date.fromisoformat,required=True)
        p.add_argument("--until",type=date.fromisoformat,required=True)
        if cmd=="refresh":
            p.add_argument("--data-root",type=Path,required=True)
            p.add_argument("--handoff",type=Path,default=HERE.parent/"Dzip-developer-handoff-2026-12-08.zip")
    args=parser.parse_args()
    if args.since>args.until: parser.error("수집 기간을 확인해 주세요")
    portal,oc=credential_pair()
    if args.command=="check":
        result=check_access(args.since,args.until,portal,oc)
        print(json.dumps({"start":str(args.since),"end":str(args.until),"services":result},ensure_ascii=False,indent=2))
        return 0 if all(r["ok"] for r in result) else 1
    require(portal and oc,"공공데이터포털 및 법령 OC 설정 필요")
    root=verify_target(args.data_root)
    root.mkdir(parents=True,exist_ok=True)
    with adapters(args.handoff) as helper, helper.build.build_lock(root/".update.lock"):
        gen=publish(root,lambda gen,prev:build_generation(helper,gen,prev,args.since,args.until,portal,oc))
        print("검증 및 활성화 완료 ·",gen.name,flush=True)
    return 0

if __name__=="__main__":
    try: sys.exit(main())
    except Exception as exc:
        # Upstream parsers may include request fragments in unexpected errors.
        print(str(exc) if isinstance(exc,SourceError) else "공공 자료 형식·수집·검증 오류",file=sys.stderr)
        sys.exit(1)
