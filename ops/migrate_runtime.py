"""Verify the server-local copy and rebind existing index metadata without rebuilding indexes."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid

# Both trees must already exist on the same Windows host. No credentials are exported.
SOURCE = Path(os.environ["DZIP_LEGACY_ROOT"])
RUNTIME = Path(os.environ["DZIP_DEPLOY_ROOT"]) / "runtime"
LOG = Path("logs/tunnel/cloudflared.log")
CONFIG = Path("private/tunnel/config.yml")


def copied_path(relative, *, exists=True):
    candidate = RUNTIME / relative
    if candidate.resolve(strict=exists) != candidate:
        raise ValueError("Unexpected link in the copied runtime")
    return candidate


def inventory():
    files, links = [], []
    def inaccessible(error):
        raise error

    for folder, dirs, names in os.walk(SOURCE, onerror=inaccessible, followlinks=False):
        for name in dirs + names:
            path = Path(folder) / name
            relative = path.relative_to(SOURCE)
            if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                links.append((relative, path.resolve(strict=True).relative_to(SOURCE)))
                if name in dirs:
                    dirs.remove(name)
            elif name in names:
                files.append(relative)
    return files, links


def ensure_links(links, prepare):
    import _winapi
    for relative, target in links:
        dest = RUNTIME / relative
        if not dest.parent.resolve(strict=True).is_relative_to(RUNTIME):
            raise ValueError("Link parent is outside runtime")
        wanted = copied_path(target)
        if not os.path.lexists(dest) and prepare:
            if wanted.is_dir():
                _winapi.CreateJunction(str(wanted), str(dest))
            else:
                os.symlink(wanted, dest)
        if dest.resolve(strict=True) != wanted.resolve(strict=True):
            raise ValueError("Copied link does not resolve inside the copy: " + str(relative))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def rebind_metadata(relative, gen):
    data = json.loads((SOURCE / relative).read_bytes())
    old_gen = SOURCE / "data/g" / gen
    new_gen = RUNTIME / "data/g" / gen
    def convert(path):
        suffix = Path(path).relative_to(old_gen)
        new = (new_gen / suffix).resolve(strict=True)
        if not new.is_file() or not new.is_relative_to(new_gen):
            raise ValueError("External index pointer")
        return str(new)
    if relative.name == "snapshot.json":
        entries = data["items"]
        for item in entries.values():
            info = json.loads(item["version"])
            info["sourcePath"] = convert(info["sourcePath"])
            item["version"] = json.dumps(info, ensure_ascii=False, separators=(",", ":"))
    else:
        entries = data["entries"]
        for item in entries.values():
            item["outputPath"] = convert(item["outputPath"])
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(), len(entries)


def tunnel_config(raw):
    # cloudflared accepts native paths, forward slashes and YAML-escaped backslashes.
    text = raw.decode("utf-8")
    count = 0
    for sep in ("/", "\\", "\\\\"):
        old = SOURCE.as_posix().replace("/", sep) + sep
        new = RUNTIME.as_posix().replace("/", sep) + sep
        text, n = re.subn(re.escape(old), lambda _: new, text, flags=re.IGNORECASE)
        count += n
    if not count:
        raise ValueError("Expected a tunnel configuration referring to the legacy root")
    return text.encode("utf-8"), count


def verify(prepare):
    if SOURCE.resolve(strict=True) != SOURCE or RUNTIME.resolve(strict=True) != RUNTIME:
        raise ValueError("Unexpected source or destination")
    if (SOURCE.parent == SOURCE or RUNTIME.is_relative_to(SOURCE) or
            SOURCE.is_relative_to(RUNTIME) or not SOURCE.is_dir() or not RUNTIME.is_dir()):
        raise ValueError("Select separate legacy and runtime directories")
    gen = json.loads((SOURCE / "data/active.json").read_bytes())["generation"]
    if not isinstance(gen, str) or not re.fullmatch(r"[a-f0-9]{10}", gen):
        raise ValueError("Invalid active generation")
    index = Path("data/g") / gen / "page-index"
    files, links = inventory()
    if not {CONFIG, LOG}.issubset(files):
        raise ValueError("Expected regular tunnel config and archive log in the legacy runtime")
    ensure_links(links, prepare)
    metadata = {f for f in files if f.is_relative_to(index) and (
        f.parts[-4:] == (".autorag", "parsed", "stage", "snapshot.json") or
        f.parts[-2:] == (".autorag", ".minsync-autorag-staging.json"))}
    if len(metadata) != 48:
        raise ValueError("Expected 48 persisted index metadata files")
    immutable = [p for p in files if p not in metadata and p not in (LOG, CONFIG)]
    def check(relative):
        src, dst = SOURCE / relative, copied_path(relative)
        if digest(src) != digest(dst):
            raise ValueError("Copied file differs: " + str(relative))
        return src.stat().st_size
    with ThreadPoolExecutor(max_workers=8) as pool:
        sizes = pool.map(check, immutable)
        byte_count = sum(sizes)
    references = Counter()
    for rel in sorted(metadata):
        dest = copied_path(rel)
        expected, count = rebind_metadata(rel, gen)
        references[rel.name] += count
        if dest.read_bytes() != expected:
            if not prepare or digest(dest) != digest(SOURCE / rel):
                raise ValueError("Unexpected index metadata: " + str(rel))
            tmp = dest.with_name("." + uuid.uuid4().hex + ".tmp")
            tmp.write_bytes(expected)
            os.replace(tmp, dest)
        if dest.read_bytes() != expected:
            raise ValueError("Metadata write failed")
    raw = (SOURCE / CONFIG).read_bytes()
    new, count = tunnel_config(raw)
    target = copied_path(CONFIG)
    if target.stat().st_nlink != 1:
        raise ValueError("Expected an independent tunnel configuration copy")
    if target.read_bytes() != new:
        if not prepare or target.read_bytes() != raw:
            raise ValueError("Unexpected tunnel configuration")
        # ReplaceFileW retains the destination DACL and avoids a partial in-place write.
        import ctypes
        from ctypes import wintypes
        replace = ctypes.WinDLL("kernel32", use_last_error=True).ReplaceFileW
        replace.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                            wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID)
        replace.restype = wintypes.BOOL
        # Create the replacement inside the protected config directory (same volume).
        tmp = target.with_name("." + uuid.uuid4().hex + ".tmp")
        try:
            tmp.write_bytes(new)
            if not replace(str(target), str(tmp), None, 0, None, None):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            tmp.unlink(missing_ok=True)
    if target.read_bytes() != new:
        raise ValueError("Tunnel rebind failed")
    log_matches = digest(SOURCE / LOG) == digest(copied_path(LOG))
    print(json.dumps(dict(generation=gen, sourceFiles=len(files), identicalFiles=len(immutable),
                          identicalBytes=byte_count, cacheLinks=len(links), indexFiles=len(metadata),
                          references=dict(references), tunnelPaths=count, mutableLogMatches=log_matches)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare", action="store_true", help="Rebind only validated copies")
    verify(parser.parse_args().prepare)
