"""Check the existing Windows kit against the portable manifest without changing its paths."""
import hashlib
import json
import os
from pathlib import Path

if os.environ.get("DZIP_DEPLOY_ROOT"):
    root=Path(os.environ["DZIP_DEPLOY_ROOT"]).resolve()/"runtime"
    data=root/"data"
    sdk=root/"sdk"
else:
    root=Path(os.environ["DZIP_KIT"]).resolve()
    data=Path(os.environ.get("DZIP_DATA_ROOT") or root/"data").resolve()
    sdk=Path(os.environ["AUTORAG_CHECKOUT"]).resolve()
active=json.loads((data/"active.json").read_bytes())["generation"]
gen=data/"g"/active
format=json.loads((gen/"index-format.json").read_bytes())
def sha(file):
    with file.open("rb") as handle:
        return hashlib.file_digest(handle,"sha256").hexdigest()
def verify(file,digest):
    if sha(file)!=digest: raise ValueError("Digest mismatch "+str(file))
count=0
missing=[]
mismatches=[]
build_progress=[]
for line in (root/"SHA256SUMS.txt").read_text(encoding="utf-8-sig").splitlines():
    digest,name=line.split("  ",1)
    if name.startswith("data/"):
        file=data/name.removeprefix("data/")
        if name.endswith("/feeds.json") and not file.exists():
            file=root/"source-snapshot"/"feeds.json"
        if not file.exists(): missing.append(name)
        elif sha(file)!=digest:
            if file.name=="refresh-progress.json" and file.parent.name==".autorag" and json.loads(file.read_bytes()).get("state")=="success":
                build_progress.append(name)
            else:
                mismatches.append(name)
        else: count+=1
verify(sdk/"dist/index.js",format["sdk"])
verify(root/"tools/minsync.exe",format["minsync"])
print(json.dumps(dict(generation=active,verifiedFiles=count,SDK=True,minsync=True,missing=missing[:8],
                      mismatches=mismatches[:8],mismatchCount=len(mismatches),missingCount=len(missing),
                      buildProgressDifferences=len(build_progress))))
raise SystemExit(int(bool(missing or mismatches)))
