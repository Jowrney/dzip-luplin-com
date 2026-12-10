"""Stage an immutable source release, reusing the already-installed verified kit on the deployment host."""
import hashlib
import json
import os
import re
import secrets
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from hostctl import connection, deployment_root, powershell

APP=Path(__file__).resolve().parents[1]

def stage():
    kit = Path(os.environ["DZIP_KIT"]).resolve()
    release="r"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")+secrets.token_hex(2)
    files = [APP / name for name in (
        "acceptance.py", "advice.py", "corpus.py", "credentials.py", "decision.py", "dialogue.py",
        "eligibility.py", "engine.py", "followups.py", "kakao_callback.py", "models.py", "profile.py", "retrieval.py", "server.py", "settings.py",
        "test_decision.py", "test_dialogue.py", "update.py", "update_sources.py", "update_test.py", "worker.mjs",
        "README.md", "README_UPDATE.md", "run.ps1", "static/app.js", "static/index.html",
        "static/style.css", "ops/hosted.py", "ops/public_gateway.py", "ops/Start-Native.ps1",
        "ops/server_check.py", "ops/deploy-config.ps1",
    )]
    # Public site and admin console (served by the Dzip-Site task behind DZIP_SITE_PORT).
    # Only the published app tree belongs in a release; a local checkout may also hold logs or credentials.
    if (APP / ".git").exists():
        output = subprocess.check_output(["git", "-C", str(APP), "ls-files", "-z", "--", "app"])
        paths = [APP / name for name in output.decode("utf8").split("\0") if name]
    else:
        patterns = ("dzip_*.py", "dzip-settings.json", "fixtures/library.json", "fixtures/pages.json",
                    "site/*.html", "site/*.svg", "site/assets/*.js", "site/assets/*.css",
                    "site/brand/*.png", "site/brand/*.svg")
        paths = [path for pattern in patterns for path in (APP / "app").glob(pattern)]
    if any(path.resolve() != path or not path.is_file() for path in paths):
        raise ValueError("Invalid public app file")
    required_site = {"app/dzip_site.py", "app/dzip_relay.py", "app/site/index.html", "app/site/admin.html"}
    if not required_site.issubset(path.relative_to(APP).as_posix() for path in paths):
        raise ValueError("Incomplete site or admin release")
    files += sorted(paths)
    with TemporaryDirectory(prefix="dzip-release-") as td, connection() as conn:
        remote = deployment_root(conn)
        packed=Path(td)/(release+".zip")
        with zipfile.ZipFile(packed,"w",compression=zipfile.ZIP_DEFLATED) as zipout:
            for file in files:
                zipout.write(file,file.relative_to(APP).as_posix())
        digest=hashlib.sha256(packed.read_bytes()).hexdigest()
        print(powershell(conn, f"""
$root=$env:DZIP_DEPLOY_ROOT
$kit=Join-Path $root 'runtime'
foreach($required in @('data/active.json','bin/minsync.exe','bin/node.exe','sdk/dist/index.js')){{
    if(!(Test-Path -LiteralPath (Join-Path $kit $required) -PathType Leaf)){{throw "Incomplete runtime: $required"}}
}}
foreach($p in @((Join-Path $kit 'tools'),(Join-Path $kit 'source-snapshot'),(Join-Path $root 'state'),(Join-Path $root 'releases'),(Join-Path $root 'ops'))){{ New-Item -ItemType Directory -Force -Path $p | Out-Null }}
$minsync=Join-Path $kit 'tools/minsync.exe'
if(!(Test-Path -LiteralPath $minsync)){{Copy-Item -LiteralPath (Join-Path $kit 'bin/minsync.exe') -Destination $minsync}}
if((Get-FileHash -LiteralPath $minsync).Hash -ne (Get-FileHash -LiteralPath (Join-Path $kit 'bin/minsync.exe')).Hash){{throw 'Runtime MinSync copies differ'}}
Write-Output 'Release folder prepared'
"""),flush=True)
        with conn.open_sftp() as channel:
            channel.put(str(packed),remote+"/"+packed.name)
            channel.put(str(kit/"SHA256SUMS.txt"),remote+"/runtime/SHA256SUMS.txt")
            generation=json.loads((kit/"data/active.json").read_bytes())["generation"]
            if not isinstance(generation, str) or not re.fullmatch(r"[a-f0-9]{10}", generation):
                raise ValueError("Invalid kit generation")
            channel.put(str(kit/"data/g"/generation/"feeds.json"),remote+"/runtime/source-snapshot/feeds.json")
            for name in ("deploy-config.ps1","install-engine.ps1","switch-ingress.ps1","activate-release.ps1","check-skill.ps1","server_check.py",
                         "migrate_runtime.py","move-tunnel.ps1","prepare_admin_kit.py"):
                source=APP/"ops"/name
                with channel.open(remote+"/ops/"+name,"wb") as dest:
                    dest.write(source.read_text(encoding="utf-8-sig").encode("utf-8-sig" if name.endswith(".ps1") else "utf8"))
        print(powershell(conn, f"""
$root=$env:DZIP_DEPLOY_ROOT
$zip=Join-Path $root '{packed.name}'
if((Get-FileHash -LiteralPath $zip).Hash -ne '{digest}'){{throw 'Release hash mismatch'}}
Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $root 'releases/{release}')
$candidate=Join-Path $root 'ops/Start-Native.candidate.ps1'
$tmp=Join-Path $root ('ops/launcher-'+[guid]::NewGuid()+'.tmp')
Copy-Item -LiteralPath (Join-Path $root 'releases/{release}/ops/Start-Native.ps1') -Destination $tmp
if(Test-Path -LiteralPath $candidate){{[IO.File]::Replace($tmp,$candidate,(Join-Path $root 'ops/previous-candidate.ps1'))}}else{{[IO.File]::Move($tmp,$candidate)}}
if(!(Test-Path -LiteralPath (Join-Path $root 'ops/Start-Native.ps1'))){{Copy-Item -LiteralPath (Join-Path $root 'releases/{release}/ops/Start-Native.ps1') -Destination (Join-Path $root 'ops/Start-Native.ps1')}}
if(!(Test-Path -LiteralPath (Join-Path $root 'current.txt'))){{[IO.File]::WriteAllText((Join-Path $root 'current.txt'),'{release}')}}
Write-Output 'Staged {release}'
"""),flush=True)
    print(release)

if __name__=="__main__":
    stage()
