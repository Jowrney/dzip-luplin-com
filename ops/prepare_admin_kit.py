"""Build an independent byte-verified portable seed using the configured local snapshot."""
import hashlib
import json
import shutil
import os
import zipfile
from pathlib import Path

project=Path(os.environ["DZIP_DEPLOY_ROOT"]).resolve()
root=project/"admin/DzipKit"
runtime=project/"runtime"
data=(runtime/"data").resolve(strict=True)
minsync=(runtime/"bin/minsync.exe").resolve(strict=True)
if not data.is_relative_to(runtime) or not minsync.is_relative_to(runtime):
    raise ValueError("Expected a project-local runtime")
if data.is_relative_to(root) or root.is_relative_to(data):
    raise ValueError("Administrative seed must be separate from the active data")
if not project.exists() or root.resolve()!=root:
    raise ValueError("Unrecognized destination")
root.mkdir(parents=True,exist_ok=True)
with zipfile.ZipFile(project/"admin-support.zip") as support:
    for item in support.infolist():
        output=(root/item.filename).resolve()
        if not output.is_relative_to(root): raise ValueError("Path outside kit")
        output.parent.mkdir(parents=True,exist_ok=True)
        with support.open(item) as src,output.open("wb") as dst:
            shutil.copyfileobj(src,dst)
copied=0
for line in (root/"SHA256SUMS.txt").read_text(encoding="utf8").splitlines():
    digest,rel=line.split("  ",1)
    dest=(root/rel).resolve()
    if not dest.is_relative_to(root): raise ValueError("Path outside seed")
    if dest.is_file():
        with dest.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()==digest: continue
    if rel=="tools/minsync.exe":
        source=minsync
    elif rel.startswith("data/"):
        source=(data/rel.removeprefix("data/")).resolve()
        if not source.is_relative_to(data): raise ValueError("Invalid existing source")
    else:
        raise ValueError("Missing or invalid support file "+rel)
    with source.open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=digest:
            raise ValueError("Snapshot digest mismatch "+rel)
    dest.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(source,dest)
    copied+=1
print(json.dumps({"preparedKit":str(root),"copiedServerFiles":copied}))
