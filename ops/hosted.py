"""Dzip native engine entrypoint for the dedicated server scheduled task."""
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from credentials import secret
from corpus import active
from engine import searcher
from server import serve

def warm():
    corpus = active()
    engine = searcher(corpus.gen)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(engine.query, "catalog", query)
                   for query in ("지역별 공공주택 청년 예비입주자 모집", "국민임대주택 신청 접수 일정")]
        for job in futures:
            rows, stats = job.result()
            if not rows or "minsync-hybrid" not in stats["methods"]:
                raise RuntimeError("Could not warm AutoRAG hybrid worker")
    print("Hybrid workers ready.", flush=True)

if __name__=="__main__":
    if "--skill-key-stdin" in sys.argv:
        key = sys.stdin.buffer.readline().strip().decode("ascii")
    else:
        key = secret("DZIP_SKILL_KEY", "Dzip/SkillKey")
        if not key and not sys.stdin.isatty():
            key = sys.stdin.buffer.readline().strip().decode("ascii")
    if not key or not os.environ.get("DZIP_BOT_ID"):
        raise RuntimeError("Configure the channel skill key and DZIP_BOT_ID")
    os.environ["DZIP_SKILL_KEY"] = key
    threading.Thread(target=warm, daemon=True).start()
    serve(int(os.environ.get("DZIP_PORT", "18766")))
