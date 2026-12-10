"""Project credentials from process settings or Windows protected storage."""
import argparse
import ctypes
import getpass
import os
from ctypes import wintypes
from pathlib import Path


class Credential(ctypes.Structure):
    _fields_=[("flags",wintypes.DWORD),("type",wintypes.DWORD),("name",wintypes.LPWSTR),
              ("comment",wintypes.LPWSTR),("written",wintypes.FILETIME),("size",wintypes.DWORD),
              ("blob",ctypes.c_void_p),("persist",wintypes.DWORD),("count",wintypes.DWORD),
              ("attrs",ctypes.c_void_p),("alias",wintypes.LPWSTR),("user",wintypes.LPWSTR)]

class DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def protected_provider(directory, target):
    filename = {"Dzip/OpenAI": "openai.dpapi", "Dzip/Qwen": "qwen.dpapi"}.get(target)
    if not filename:
        return None
    try:
        ciphertext = (Path(directory) / filename).read_bytes()
    except OSError:
        return None
    if not 0 < len(ciphertext) <= 16384:
        return None
    encrypted = ctypes.create_string_buffer(ciphertext)
    source = DataBlob(len(ciphertext), ctypes.cast(encrypted, ctypes.c_void_p))
    clear = DataBlob()
    # CRYPTPROTECT_UI_FORBIDDEN keeps the unattended engine independent of a desktop.
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(source), None, None, None, None, 1, ctypes.byref(clear)):
        return None
    try:
        return ctypes.string_at(clear.data, clear.size).decode("utf-8")
    except UnicodeError:
        return None
    finally:
        ctypes.memset(clear.data, 0, clear.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(clear.data))


def secret(env,target):
    if value:=os.environ.get(env): return value
    if os.name!="nt" or os.environ.get("DZIP_DISABLE_VAULT")=="1": return None
    directory = os.environ.get("DZIP_PROVIDER_KEYS_DIR")
    if directory and target in ("Dzip/OpenAI", "Dzip/Qwen"):
        return protected_provider(directory, target)
    ptr=ctypes.POINTER(Credential)()
    lib=ctypes.windll.advapi32
    if not lib.CredReadW(target,1,0,ctypes.byref(ptr)): return None
    try:
        raw=ctypes.string_at(ptr.contents.blob,ptr.contents.size)
        return raw.decode("utf-16-le")
    finally:
        lib.CredFree(ptr)

def qwen_endpoint():
    endpoint = os.environ.get("DZIP_QWEN_ENDPOINT", "").strip()
    if endpoint:
        return endpoint
    base = os.environ.get("DZIP_QWEN_BASE_URL", "").strip().rstrip("/")
    if base:
        return base + "/chat/completions"
    return secret("DZIP_QWEN_ENDPOINT", "Dzip/QwenEndpoint") or ""

def set_secret(target,value):
    raw=value.encode("utf-16-le")
    buf=ctypes.create_string_buffer(raw)
    item=Credential(type=1,name=target,size=len(raw),blob=ctypes.cast(buf,ctypes.c_void_p),persist=2,user="Dzip")
    if not ctypes.windll.advapi32.CredWriteW(ctypes.byref(item),0): raise ctypes.WinError()

if __name__=="__main__":
    arg=argparse.ArgumentParser()
    arg.add_argument("name",choices=["OpenAI","Qwen","QwenEndpoint","PublicDataPortal","LawOpen","SkillKey"])
    name=arg.parse_args().name
    value=getpass.getpass("Enter "+name+" credential (hidden): ").strip()
    if not value: raise SystemExit("Empty input")
    set_secret("Dzip/"+name,value)
    print("Windows Credential Manager updated.",flush=True)
