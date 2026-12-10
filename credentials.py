"""Windows Credential Manager, using the logged-in user's generic credentials."""
import argparse
import ctypes
import getpass
import os
from ctypes import wintypes

class Credential(ctypes.Structure):
    _fields_=[("flags",wintypes.DWORD),("type",wintypes.DWORD),("name",wintypes.LPWSTR),
              ("comment",wintypes.LPWSTR),("written",wintypes.FILETIME),("size",wintypes.DWORD),
              ("blob",ctypes.c_void_p),("persist",wintypes.DWORD),("count",wintypes.DWORD),
              ("attrs",ctypes.c_void_p),("alias",wintypes.LPWSTR),("user",wintypes.LPWSTR)]

def secret(env,target):
    if value:=os.environ.get(env): return value
    if os.name!="nt" or os.environ.get("DZIP_DISABLE_VAULT")=="1": return None
    ptr=ctypes.POINTER(Credential)()
    lib=ctypes.windll.advapi32
    if not lib.CredReadW(target,1,0,ctypes.byref(ptr)): return None
    try:
        raw=ctypes.string_at(ptr.contents.blob,ptr.contents.size)
        return raw.decode("utf-16-le")
    finally:
        lib.CredFree(ptr)

def set_secret(target,value):
    raw=value.encode("utf-16-le")
    buf=ctypes.create_string_buffer(raw)
    item=Credential(type=1,name=target,size=len(raw),blob=ctypes.cast(buf,ctypes.c_void_p),persist=2,user="Dzip")
    if not ctypes.windll.advapi32.CredWriteW(ctypes.byref(item),0): raise ctypes.WinError()

if __name__=="__main__":
    arg=argparse.ArgumentParser()
    arg.add_argument("name",choices=["Qwen","PublicDataPortal","LawOpen","SkillKey"])
    name=arg.parse_args().name
    value=getpass.getpass("Enter "+name+" credential (hidden): ").strip()
    if not value: raise SystemExit("Empty input")
    set_secret("Dzip/"+name,value)
    print("Windows Credential Manager updated.",flush=True)
