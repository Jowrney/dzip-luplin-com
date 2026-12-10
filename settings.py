import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
KIT = Path(os.environ.get("DZIP_KIT") or next(HERE.parent.glob("*/DzipKit"), HERE.parent / "DzipKit")).resolve()
DATA = Path(os.environ.get("DZIP_DATA_ROOT") or KIT / "data").resolve()
SDK = Path(os.environ.get("AUTORAG_CHECKOUT") or
           (HERE / "runtime-sdk" if (HERE / "runtime-sdk/node_modules").exists() else KIT / "work")
           / "node_modules/@autorag/librarian").resolve()
RUNTIME = Path(os.environ.get("DZIP_STATE") or HERE / ".runtime").resolve()

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def now():
    return datetime.now(KST)

def iso_date(value):
    digits = re.sub(r"\D", "", str(value or ""))
    try:
        return datetime.strptime(digits, "%Y%m%d").date().isoformat()
    except ValueError:
        return None

def child(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or path == root.resolve():
        raise ValueError("자료 경로 오류")
    return path
