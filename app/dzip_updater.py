"""공고·법령 매일 자동 갱신 스케줄러.

관리자 콘솔의 ‘자동 갱신’에서 켜면, 정한 한국 시각마다 팀원의 `update.py`를
`refresh --since (오늘-N일) --until 오늘 --data-root ...`로 실행합니다. `update.py`가 검증을 마친 뒤에만
`active.json`을 바꾸므로, 실패해도 서비스 중인 세대는 그대로입니다.

- 공공데이터포털 키·법령 OC는 runtime.json에서 읽어 자식 프로세스 환경 변수로만 넘깁니다.
- 실행 기록(최근 20건)은 ../private/update-log.json에 남깁니다. 출력은 끝 2,000자만 보관합니다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dzip_config import RuntimeConfig

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent
LOG_KEEP = 20


def log_file() -> Path:
    return Path(os.environ.get("DZIP_UPDATE_LOG") or ROOT / "private" / "update-log.json")


class Updater:
    def __init__(self, config: RuntimeConfig, on_done=None):
        self.config = config
        self.on_done = on_done
        self._lock = threading.Lock()
        self.running: dict | None = None
        self._last_slot = ""
        self._stop = threading.Event()

    # ---- 기록 ----

    def history(self) -> list[dict]:
        try:
            return json.loads(log_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _record(self, item: dict) -> None:
        items = [item, *self.history()][:LOG_KEEP]
        path = log_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")

    def status(self) -> dict:
        u = self.config.get()["updates"]
        return {"running": self.running, "next": self.next_run(u), "history": self.history(),
                "updateScript": (ROOT / "update.py").exists()}

    @staticmethod
    def next_run(u: dict) -> str | None:
        if not u["enabled"]:
            return None
        now = datetime.now(KST)
        hh, mm = map(int, u["time"].split(":"))
        at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if at <= now:
            at += timedelta(days=1)
        return at.strftime("%Y-%m-%d %H:%M")

    # ---- 실행 ----

    def command(self, u: dict) -> tuple[list[str], dict]:
        today = datetime.now(KST).date()
        since = today - timedelta(days=int(u["lookbackDays"]))
        cmd = [sys.executable, "-B", "-X", "utf8", str(ROOT / "update.py"), u["mode"],
               "--since", since.isoformat(), "--until", today.isoformat()]
        if u["mode"] == "refresh":
            root = u["dataRoot"] or os.environ.get("DZIP_DATA_ROOT") or ""
            if not root:
                raise ValueError("데이터 루트(--data-root)를 먼저 정해 주세요.")
            cmd += ["--data-root", root]
            if u["handoff"]:
                cmd += ["--handoff", u["handoff"]]
        env = dict(os.environ)
        if u["dataGoKrKey"]:
            env["DZIP_DATA_GO_KR_KEY"] = u["dataGoKrKey"]
        if u["lawOc"]:
            env["DZIP_LAW_OC"] = u["lawOc"]
        return cmd, env

    def run_now(self, trigger: str = "manual") -> tuple[bool, str]:
        with self._lock:
            if self.running:
                return False, "이미 갱신을 실행하고 있어요."
            u = self.config.get()["updates"]
            try:
                cmd, env = self.command(u)
            except ValueError as e:
                return False, str(e)
            self.running = {"startedAt": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), "trigger": trigger, "mode": u["mode"],
                            "since": cmd[cmd.index("--since") + 1], "until": cmd[cmd.index("--until") + 1]}
        threading.Thread(target=self._run, args=(cmd, env), daemon=True).start()
        return True, "갱신을 시작했어요."

    def _run(self, cmd: list[str], env: dict) -> None:
        start = time.time()
        info = dict(self.running or {})
        try:
            p = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=6 * 3600)
            ok, out = p.returncode == 0, (p.stdout + ("\n" + p.stderr if p.stderr else "")).strip()
        except subprocess.TimeoutExpired:
            ok, out = False, "6시간 안에 끝나지 않아 중단했어요."
        except OSError as e:
            ok, out = False, f"실행 실패 · {type(e).__name__}"
        info.update(ok=ok, seconds=round(time.time() - start, 1), output=out[-2000:])
        self._record(info)
        with self._lock:
            self.running = None
        if ok and self.on_done:
            try:
                self.on_done()
            except Exception:  # noqa: BLE001
                pass

    # ---- 스케줄 ----

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while not self._stop.wait(30):
            u = self.config.get()["updates"]
            if not u["enabled"]:
                continue
            now = datetime.now(KST)
            slot = now.strftime("%Y-%m-%d ") + u["time"]
            if now.strftime("%H:%M") == u["time"] and slot != self._last_slot:
                self._last_slot = slot
                self.run_now("schedule")
