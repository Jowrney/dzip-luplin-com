"""Stage only public seed metadata, build tools and the owner-supplied handoff archive."""
import hashlib
import os
import tempfile
import zipfile
from pathlib import Path
from hostctl import connection, deployment_root, powershell

APP=Path(__file__).resolve().parents[1]
def stage():
    kit = Path(os.environ["DZIP_KIT"]).resolve()
    archive = Path(os.environ.get("DZIP_HANDOFF") or APP.parent / "Dzip-developer-handoff-2026-12-08.zip")
    if hashlib.sha256(archive.read_bytes()).hexdigest()!="39d72409d38042d3c3d08d4167972a0f7a7662224de2904680422160cbc5a816":
        raise ValueError("Handoff hash mismatch")
    with tempfile.TemporaryDirectory(prefix="dzip-admin-support-") as td,connection() as client:
        remote = deployment_root(client)
        pack=Path(td)/"admin-support.zip"
        names=["SHA256SUMS.txt","START-HERE.md","START-HERE.html"]
        for line in (kit/"SHA256SUMS.txt").read_text("utf8").splitlines():
            rel=line.split("  ",1)[1]
            if (not rel.startswith("data/") and rel!="tools/minsync.exe") or rel.endswith(("/refresh-progress.json","/feeds.json")):
                names.append(rel)
        with zipfile.ZipFile(pack,"w",zipfile.ZIP_DEFLATED) as z:
            for name in names:
                source=(kit/name).resolve()
                if not source.is_relative_to(kit) or not source.is_file():
                    raise ValueError("Invalid kit manifest path")
                z.write(source,name)
        with client.open_sftp() as ch:
            ch.put(str(pack),remote+"/admin-support.zip")
            ch.put(str(archive),remote+"/releases/Dzip-developer-handoff-2026-12-08.zip")
            ch.put(str(APP/"ops/prepare_admin_kit.py"),remote+"/ops/prepare_admin_kit.py")
        print(powershell(client, """
    $py=if($env:DZIP_PYTHON){$env:DZIP_PYTHON}else{(Get-Command python.exe).Source}
    $root=$env:DZIP_DEPLOY_ROOT
    & $py -B -X utf8 "$root/ops/prepare_admin_kit.py"
    if($LASTEXITCODE -ne 0){throw 'Seed copy failed'}
    & $py -B -X utf8 "$root/admin/DzipKit/prepare.py"
    if($LASTEXITCODE -ne 0){throw 'Portable admin seed verification failed'}
    """,timeout=420),flush=True)

if __name__ == "__main__":
    stage()
