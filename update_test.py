"""Public API contract, atomic failure and real snapshot reuse tests. No external requests."""
import json
import hashlib
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import Request

import update
from retrieval import environment
from settings import HERE, KIT, SDK, read
from update_sources import LH, NAMES, OfficialRedirect, SourceError, feeds, paginate, probe_law, rows_and_count

START=date(2026,12,1)
END=date(2026,12,8)
TEST_PORTAL="fixture-decoded+key/="
TEST_OC="fixture-law"

def synthetic_pdf():
    content=b"BT /F1 14 Tf 36 750 Td (Public housing notice. Apply online. Income and eligibility.) Tj ET\n"
    objects=[b"<< /Type /Catalog /Pages 2 0 R >>",b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
             b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
             b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
             f"<< /Length {len(content)} >>\nstream\n".encode()+content+b"endstream"]
    pdf=bytearray(b"%PDF-1.4\n")
    offsets=[0]
    for i,obj in enumerate(objects,1):
        offsets.append(len(pdf))
        pdf.extend(f"{i} 0 obj\n".encode()+obj+b"\nendobj\n")
    xref=len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]: pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(pdf)

class Contracts(unittest.TestCase):
    def test_sampling_without_keys_does_not_fetch(self):
        def forbidden(*args,**kwargs): self.fail("네트워크 접근")
        statuses=update.check_access(START,END,None,None,forbidden)
        self.assertEqual(len(statuses),6)
        self.assertTrue(all(not v["ok"] for v in statuses))

    def test_paging_total_change_missing_and_repetition(self):
        with self.assertRaisesRegex(SourceError,"합계|건수"):
            paginate(lambda page,size: ([{"id":page}],2 if page==1 else 3),1)
        with self.assertRaisesRegex(SourceError,"누락"):
            paginate(lambda page,size: ([{"id":1}],3),2)
        with self.assertRaisesRegex(SourceError,"반복"):
            paginate(lambda page,size: ([{"id":1,"RNUM":page}],2),1)
        self.assertEqual(paginate(lambda page,size:([{"id":page}],2),1),[{"id":1},{"id":2}])

    def test_agency_parameters_original_date_filter(self):
        calls=[]
        def get(url,params,**_):
            calls.append((url,params))
            if url==LH:
                result=[{"resHeader":[{"SS_CODE":"Y"}]},{"dsList":[{"ALL_CNT":"1","PAN_NT_ST_DT":"2026.12.02"}]}]
            else:
                result={"response":{"header":{"resultCode":"00"},"body":{"totalCount":"2","item":[
                    {"rcritPblancDe":"20261203"},{"rcritPblancDe":"20261230"}]}}}
            return json.dumps(result).encode(),"application/json"
        got=feeds(START,END,TEST_PORTAL,get)
        self.assertEqual(list(map(len,got.values())),[1,1,1])
        self.assertEqual(calls[0][1],dict(ServiceKey=TEST_PORTAL,PAN_ST_DT="20261201",PAN_ED_DT="20261208",PAGE=1,PG_SZ=100))
        self.assertIn("rsdtRcritNtcList",calls[1][0])
        self.assertIn("ltRsdtRcritNtcList",calls[2][0])
        self.assertEqual(calls[1][1]["yearMtBegin"],"202612")
        self.assertEqual(calls[1][1]["serviceKey"],TEST_PORTAL)

    def test_unauthorized_200_does_not_echo_key(self):
        def denied(url,params,**_):
            return json.dumps([{"resHeader":[{"SS_CODE":"N","message":TEST_PORTAL}]}]).encode(),"application/json"
        with self.assertRaises(SourceError) as e: rows_and_count("lh",1,1,START,END,TEST_PORTAL,denied)
        self.assertNotIn(TEST_PORTAL,str(e.exception))
        def law_denied(url,params,**_): return b"<html><h2>access denied</h2></html>","text/html"
        with self.assertRaisesRegex(SourceError,"권한"):
            probe_law(NAMES[0][0],"law",TEST_OC,law_denied)

    def test_separate_list_and_body_access_for_all_laws(self):
        for name,target in NAMES:
            law=target=="law"
            tag="법령명한글" if law else "행정규칙명"
            ident="법령일련번호" if law else "행정규칙일련번호"
            calls=[]
            def get(url,params,**_):
                calls.append((url,params))
                result=(f"<result><totalCnt>1</totalCnt><record><{tag}>{name}</{tag}><{ident}>123</{ident}></record></result>"
                    if "lawSearch" in url else f"<body><{tag}>{name}</{tag}><조문내용>제1조</조문내용></body>")
                return result.encode(),"application/xml"
            self.assertTrue(probe_law(name,target,TEST_OC,get)["body"])
            self.assertEqual(calls[1][1]["MST" if law else "ID"],"123")
            def limited(url,params,**kw):
                return get(url,params,**kw) if "lawSearch" in url else (b"<html/>","text/html")
            with self.assertRaises(SourceError): probe_law(name,target,TEST_OC,limited)

    def test_redirect_and_safe_roots(self):
        with self.assertRaises(SourceError):
            OfficialRedirect().redirect_request(Request(LH+"?ServiceKey="+TEST_PORTAL),None,302,"",{},"https://www.law.go.kr/a")
        with self.assertRaises(SourceError): update.verify_target(KIT/"data"/"trial")
        with self.assertRaises(SourceError): update.verify_target(KIT.parent)

    def test_revisions_and_apartments(self):
        housing=SimpleNamespace(normalized_date=lambda v:date.fromisoformat(v).isoformat())
        records={"lh":[{"PAN_NM":"1단지 1차","PAN_NT_ST_DT":"20261202"},{"PAN_NM":"1단지 2차 정정","PAN_NT_ST_DT":"20261206"}],
                 "rent":[{"pblancNm":"1단지 1차","pblancId":"100","rcritPblancDe":"20261202","hsmpNm":"A"},
                         {"pblancNm":"1단지 1차","pblancId":"100","rcritPblancDe":"20261202","hsmpNm":"B"},
                         {"pblancNm":"별개 2단지","pblancId":"101","rcritPblancDe":"20261202","hsmpNm":"C"}],
                 "sale":[]}
        out=list(update.notice_versions({"rows":records},housing))
        self.assertEqual(len(out),3)
        self.assertEqual(sum(len(n["rows"]["rent"]) for n in out),3)
        self.assertEqual(len(next(n for n in out if n["title"]=="1단지 1차")["rows"]["rent"]),2)

    def test_failed_collection_never_replaces_active(self):
        with tempfile.TemporaryDirectory(prefix="dzip-update-atomic-") as td:
            root=Path(td)/"updates"
            existing=root/"g"/"abcdef1234"
            update.save(existing/"owner.json",dict(application="dzip-feed",generation=existing.name))
            update.save(existing/"notices.json",{"notices":["기존"]})
            update.save(root/"active.json",{"generation":existing.name})
            original=(root/"active.json").read_bytes()
            def failed(gen,prev):
                self.assertEqual(prev,existing)
                update.save(gen/"notices.json",{"notices":["부분 수집"]})
                raise SourceError("권한 오류 모의")
            with self.assertRaises(SourceError): update.publish(root,failed)
            self.assertEqual((root/"active.json").read_bytes(),original)
            pointer=read(root/"active.json")
            self.assertEqual(read(update.owned(root,pointer["generation"])/"notices.json")["notices"],["기존"])

    def test_existing_document_index_in_new_path_serves_verified_pdf(self):
        seed=update.owned(update.SEED_DATA,read(update.SEED_DATA/"active.json")["generation"])
        toolkit=HERE.parent/"Dzip-developer-handoff-2026-12-08.zip"
        if not toolkit.exists(): self.skipTest("인계 ZIP이 필요한 이동 검증")
        n=next(n for n in read(seed/"notices.json")["notices"] if "청년 매입임대" in n["title"])
        ident=n["id"]
        with tempfile.TemporaryDirectory(prefix="dzip-update-sdk-") as td, update.adapters(toolkit) as adapter:
            work=Path(td)
            gen=work/"new-data"/"g"/"1234567890"
            (gen/"receipts").mkdir(parents=True)
            shutil.copytree(seed/"originals"/ident,gen/"originals"/ident)
            shutil.copytree(seed/"pages"/ident,gen/"pages"/ident)
            manifest=update.read_manifest(update.SEED_DATA,seed.name)
            update.pages_identical(seed,n)
            update.copy_index(seed,gen,"hybrid",ident,manifest)
            update.pages_identical(gen,n)
            env=environment(td,gen)
            query="청약 접수 시작과 마감 시각, 신청 방법"
            hits=update.runtask(adapter,env,work,gen,ident,"search",payload=dict(question=query,limit=10))
            selected=next(h for h in hits if h["file"]=="N005.md")
            self.assertEqual(selected["method"],"minsync-hybrid")
            self.assertTrue(Path(selected["source"]).is_relative_to(gen/"pages"/ident/"corpus"))
            vector=update.runtask(adapter,env,work,gen,ident,"vector",payload=dict(question=query,limit=1))
            self.assertTrue(vector and Path(vector[0]["source"]).is_file())
            print("재사용 검색",selected["method"],"물리 쪽 5, 벡터 단독 검색 성공")

    def test_snapshot_backed_update_activates_complete_new_generation(self):
        seed=update.owned(update.SEED_DATA,read(update.SEED_DATA/"active.json")["generation"])
        toolkit=HERE.parent/"Dzip-developer-handoff-2026-12-08.zip"
        if not toolkit.exists(): self.skipTest("증분 통합 검수에 필요한 인계 ZIP")
        notice=next(n for n in read(seed/"notices.json")["notices"] if "청년 매입임대" in n["title"])
        ident=notice["id"]
        synthetic=dict(notice["rows"]["lh"][0],PAN_ID="fixture-public-update",PAN_NM="테스트용 신규 공급 공고")
        raw={**notice["rows"],"lh":[*notice["rows"]["lh"],synthetic]}
        with tempfile.TemporaryDirectory(prefix="dzip-admin-integration-") as td, update.adapters(toolkit) as helper:
            def captured_pdf(n,output):
                if n["id"]==ident:
                    shutil.copytree(seed/"originals"/ident,output/ident)
                    return {**n,**{k:notice[k] for k in ("files","attachmentLinks","attachmentErrors")}}
                blob=synthetic_pdf()
                folder=output/n["id"]
                folder.mkdir()
                filename=n["id"]+".pdf"
                (folder/filename).write_bytes(blob)
                record=dict(filename=filename,bytes=len(blob),sha256=hashlib.sha256(blob).hexdigest(),
                            name="합성 신규 공고.pdf",url="https://apply.lh.or.kr/fixture.pdf")
                return {**n,"files":[record],"attachmentLinks":[],"attachmentErrors":[]}
            def captured_law(gen,section,at):
                self.assertEqual((section,at),("laws",None))
                source=seed/"law"
                (gen/"law").mkdir()
                for p in source.glob("*.html"): shutil.copy2(p,gen/"law"/p.name)
                shutil.copy2(source/"versions.json",gen/"law/versions.json")
                shutil.copytree(source/"pdf",gen/"law/pdf")
            root=Path(td)/"dev-data"
            with patch.object(update,"check_access",return_value=[{"ok":True,"service":"captured"}]), \
                 patch.object(update,"feeds",return_value=raw), \
                 patch.object(helper.housing,"download_notice",side_effect=captured_pdf), \
                 patch.object(helper.legal,"collect",side_effect=captured_law):
                gen=update.publish(root,lambda gen,prev:update.build_generation(helper,gen,prev,START,END,TEST_PORTAL,TEST_OC))
            self.assertEqual(read(root/"active.json")["generation"],gen.name)
            self.assertEqual(read(gen/"verification.json")["reused"],[ident])
            self.assertEqual(read(gen/"verification.json")["checkedVectorPaths"],2)
            new_notice=next(n for n in read(gen/"notices.json")["notices"] if n["id"]!=ident)
            self.assertEqual(read(gen/"pages"/new_notice["id"]/"physical.json")[0]["page"],1)
            self.assertEqual(read(gen/"index-origins.json"),{})
            self.assertTrue((gen/"SHA256SUMS.txt").is_file())
            self.assertEqual(read(gen/"law/periods.json")[notice["posted"]],"laws")
            self.assertTrue((gen/"page-index/bm25/laws/.autorag/minsync/.minsync/cursor.json").is_file())
            from corpus import Corpus
            app_data=Corpus(gen)
            pdf_page=app_data.page(new_notice["id"],"N001.md")
            self.assertEqual((pdf_page.attachment,pdf_page.page),(1,1))
            article=app_data.page("laws",read(gen/"pages/laws/physical.json")[0]["filename"])
            self.assertTrue(article.records and article.effective)
            print("가상 수집 → 기존 색인 재사용 1건 · 합성 PDF 신규 색인 1건 → 새 목록 빌드 → 벡터·법령 검증 → 개발 세대 전환")

if __name__=="__main__":
    unittest.main(verbosity=2)
