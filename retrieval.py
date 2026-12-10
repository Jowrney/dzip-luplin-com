import atexit
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from settings import DATA, HERE, KIT, SDK

def environment(temp, gen):
    keep = ["PATH", "SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"]
    env = {k: os.environ[k] for k in keep if k in os.environ}
    home = Path(temp) / "home"
    home.mkdir(exist_ok=True)
    env.update(AUTORAG_HOME=str(home), AUTORAG_CONFIG=str(home / "config.json"), AUTORAG_CHECKOUT=str(SDK),
               DZIP_DATA_ROOT=str(DATA), DZIP_GENERATION_PATH=str(gen), HF_HUB_OFFLINE="1",
               AUTORAG_AUTH_MODE="environment", INL_CACHE_DIR=str(KIT / "data/model-cache"),
               PI_CODING_AGENT_DIR=str(home / "pi"), PATH=str(KIT / "tools") + os.pathsep + env["PATH"],
               HOME=temp, USERPROFILE=temp, TMP=temp, TEMP=temp, LOCALAPPDATA=temp, APPDATA=temp)
    return env

class Worker:
    def __init__(self, gen):
        self.temp = tempfile.TemporaryDirectory(prefix="dzip-search-", ignore_cleanup_errors=True)
        self.env = environment(self.temp.name, gen)
        self.proc = None

    def start(self):
        self.proc = subprocess.Popen(["node", str(HERE / "worker.mjs")], env=self.env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.lines = queue.Queue()
        def receive(proc, lines):
            try:
                for line in proc.stdout:
                    if line.startswith("DZIP "):
                        lines.put(json.loads(line[5:]))
            finally:
                lines.put({"error": "worker stopped"})
        threading.Thread(target=receive, args=(self.proc, self.lines), daemon=True).start()
        if not self.lines.get(timeout=45).get("ready"):
            raise RuntimeError("AutoRAG SDK 시작 실패")

    def query(self, target, q, law):
        if not self.proc or self.proc.poll() is not None:
            self.start()
        try:
            self.proc.stdin.write(json.dumps(dict(target=target, query=q, law=law)) + "\n")
            self.proc.stdin.flush()
            result = self.lines.get(timeout=65)
            if "error" in result:
                raise RuntimeError("AutoRAG 조회 실패")
            return result["hits"]
        except (queue.Empty, BrokenPipeError):
            self.stop()
            raise RuntimeError("AutoRAG 시간 초과")

    def stop(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()
            self.proc = None

class Search:
    def __init__(self, gen):
        self.gen = gen
        self.workers = [Worker(gen), Worker(gen)]
        self.idle = queue.Queue()
        for worker in self.workers:
            self.idle.put(worker)
        self.executor = ThreadPoolExecutor(max_workers=2)
        self.limit = threading.BoundedSemaphore(2)
        atexit.register(self.close)

    def close(self):
        for worker in self.workers:
            worker.stop()
            worker.temp.cleanup()

    def warm(self):
        def load_sdk():
            worker=self.idle.get()
            try:
                if not worker.proc or worker.proc.poll() is not None:
                    worker.start()
            finally:
                self.idle.put(worker)
        tasks=[self.executor.submit(load_sdk) for _ in self.workers]
        for task in tasks:
            task.result()

    def query(self, target, query, mode="hybrid", timeout=12):
        start = time.perf_counter()
        fast = mode == "bm25"
        law = target.startswith("l")
        timed = max(0, timeout) if fast else 60
        if not self.limit.acquire(timeout=timed):
            raise TimeoutError("검색 대기 시간 초과")
        try:
            if fast:
                folder = self.gen / "page-index" / ("bm25" if law else "hybrid") / target / ".autorag/minsync"
                proc = subprocess.run([KIT / "tools/minsync.exe", "query", "--format", "json", "--mode", "bm25",
                                       "-k", "14", "--", query], cwd=folder, env=self.workers[0].env,
                                      capture_output=True, check=True, timeout=max(.01, timeout-(time.perf_counter()-start)),
                                      creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                hits = []
                for hit in json.loads(proc.stdout):
                    name = Path(hit["path"]).name.removesuffix(".md")
                    source = (self.gen / "pages" / target / "corpus" / name).resolve(strict=True)
                    hits.append(dict(file=name, source=str(source), method="minsync-bm25"))
            else:
                worker = self.idle.get()
                try:
                    hits = worker.query(target, query, law)
                finally:
                    self.idle.put(worker)
            folder = (self.gen / "pages" / target / "corpus").resolve()
            if any(Path(hit["source"]).resolve(strict=True).parent != folder for hit in hits):
                raise ValueError("검증되지 않은 검색 경로")
            methods = sorted(set(h["method"] for h in hits))
            return hits, {"methods": methods, "ms": round((time.perf_counter()-start)*1000, 1),
                          "fallback": mode == "hybrid" and not law and "minsync-hybrid" not in methods}
        finally:
            self.limit.release()
