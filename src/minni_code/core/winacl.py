"""Owner-only folders on Windows, through the Windows API.

Removing three named groups with icacls (Users, Authenticated Users, Everyone) leaves any other
grant in place: another program's sandbox accounts (`CodexSandboxUsers`, for one) could read
MinniCode's home, its sessions and memory included. Here the folder's access list is rebuilt
from nothing:
the person, SYSTEM and Administrators, full control, inherited by everything inside, nothing
inherited from above. `foreign_grants` says who else may read or change a folder, so a launch can
check the home and fix it (`config.ensure_user_home`)."""

import ctypes
import sys
from ctypes import wintypes

SYSTEM = "S-1-5-18"
ADMINISTRATORS = "S-1-5-32-544"
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x4
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_TOKEN_QUERY = 0x8
_TOKEN_USER = 1
# Every ACE type that grants access (allowed, allowed-object, allowed-callback, -callback-object).
_ALLOWING = (0x0, 0x5, 0x9, 0xB)


class AclError(Exception):
    pass


def _api():
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    return advapi, kernel


def _sid_text(advapi, kernel, sid) -> str:
    text = wintypes.LPWSTR()
    if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise AclError(f"ConvertSidToStringSidW failed ({ctypes.get_last_error()})")
    try:
        return text.value
    finally:
        kernel.LocalFree(text)


def user_sid() -> str:
    """The SID of the account this process runs as."""
    advapi, kernel = _api()
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    advapi.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        raise AclError(f"OpenProcessToken failed ({ctypes.get_last_error()})")
    try:
        size = wintypes.DWORD()
        advapi.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(token, _TOKEN_USER, buf, size, ctypes.byref(size)):
            raise AclError(f"GetTokenInformation failed ({ctypes.get_last_error()})")
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]  # TOKEN_USER.User.Sid
        return _sid_text(advapi, kernel, ctypes.c_void_p(sid))
    finally:
        kernel.CloseHandle(token)


def allowed() -> set:
    return {user_sid(), SYSTEM, ADMINISTRATORS}


def grants(path) -> list:
    """(SID, type) of every ACE on the folder that grants access, inherited ones included."""
    advapi, kernel = _api()
    dacl, sd = ctypes.c_void_p(), ctypes.c_void_p()
    code = advapi.GetNamedSecurityInfoW(
        str(path),
        _SE_FILE_OBJECT,
        _DACL_SECURITY_INFORMATION,
        None,
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(sd),
    )
    if code != 0:
        raise AclError(f"GetNamedSecurityInfoW failed ({code})")
    try:
        if not dacl.value:
            return [("S-1-1-0", 0)]  # no access list at all: everyone has full access

        class SizeInfo(ctypes.Structure):
            _fields_ = [
                ("count", wintypes.DWORD),
                ("used", wintypes.DWORD),
                ("free", wintypes.DWORD),
            ]

        info = SizeInfo()
        if not advapi.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info), 2):
            raise AclError(f"GetAclInformation failed ({ctypes.get_last_error()})")
        found = []
        for i in range(info.count):
            ace = ctypes.c_void_p()
            if not advapi.GetAce(dacl, i, ctypes.byref(ace)):
                raise AclError(f"GetAce failed ({ctypes.get_last_error()})")
            kind = ctypes.cast(ace, ctypes.POINTER(ctypes.c_ubyte))[0]
            if kind not in _ALLOWING:
                continue
            if kind in (0x0, 0x9):
                sid = ace.value + 8  # header (4) + mask (4)
            else:
                # Object ACEs: header, mask, flags, then up to two GUIDs before the SID.
                flags = ctypes.cast(ace.value + 8, ctypes.POINTER(wintypes.DWORD))[0]
                sid = ace.value + 12 + (16 if flags & 1 else 0) + (16 if flags & 2 else 0)
            found.append((_sid_text(advapi, kernel, ctypes.c_void_p(sid)), kind))
        return found
    finally:
        kernel.LocalFree(sd)


def foreign_grants(path) -> list:
    """The SIDs that may use the folder besides the person, SYSTEM and Administrators."""
    mine = allowed()
    return sorted({sid for sid, _ in grants(path) if sid not in mine})


def make_owner_only(path) -> None:
    """Replace the folder's access list: the person, SYSTEM and Administrators, full control,
    inherited by everything inside; nothing from the parent. Children's inherited entries are
    rewritten by Windows; their own explicit entries are not touched."""
    advapi, kernel = _api()
    sddl = f"D:P(A;OICI;FA;;;{user_sid()})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
    sd = ctypes.c_void_p()
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, 1, ctypes.byref(sd), None
    ):
        raise AclError(f"bad security descriptor ({ctypes.get_last_error()})")
    try:
        present, defaulted, dacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        if not advapi.GetSecurityDescriptorDacl(
            sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
        ):
            raise AclError(f"GetSecurityDescriptorDacl failed ({ctypes.get_last_error()})")
        code = advapi.SetNamedSecurityInfoW(
            str(path),
            _SE_FILE_OBJECT,
            _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            dacl,
            None,
        )
        if code != 0:
            raise AclError(f"SetNamedSecurityInfoW failed ({code})")
    finally:
        kernel.LocalFree(sd)


def keep_owner_only(path) -> bool:
    """At a launch: make the folder owner-only again when anyone else may use it. True when
    it is owner-only afterwards. Never raises: a check that fails leaves the folder as it was."""
    if sys.platform != "win32":
        return True
    try:
        if not foreign_grants(path):
            return True
        make_owner_only(path)
        return not foreign_grants(path)
    except (AclError, OSError, AttributeError):
        return False
