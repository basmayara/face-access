"""Remember the Gmail App Password between runs, encrypted by Windows.

The file is encrypted with Windows DPAPI: only the same Windows account on the
same PC can read it. It lives in the user's home folder, outside the project,
so zipping or sharing the project never includes it.
"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

SECRET_PATH = Path.home() / ".face_access" / "smtp_password.bin"
_UI_FORBIDDEN = 0x1     # CRYPTPROTECT_UI_FORBIDDEN: never open a Windows dialog


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(function_name: str, data: bytes) -> bytes:
    if sys.platform != "win32":
        raise OSError("Saving the email password requires Windows.")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = getattr(crypt32, function_name)
    function.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_uint32, ctypes.POINTER(_Blob)]
    function.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    buffer = ctypes.create_string_buffer(data, len(data))
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    result = _Blob()
    if not function(ctypes.byref(source), None, None, None, None,
                    _UI_FORBIDDEN, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)


def clean_app_password(value: str) -> str:
    """Return the 16 letters without spaces, or "" if it is not an App Password."""
    clean = "".join(value.split())
    return clean if len(clean) == 16 and clean.isalpha() else ""


def save_password(password: str) -> None:
    encrypted = _dpapi("CryptProtectData", password.encode("utf-8"))
    SECRET_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = SECRET_PATH.with_suffix(".tmp")
    temporary.write_bytes(encrypted)
    os.replace(temporary, SECRET_PATH)


def load_password() -> str:
    """Return the saved password, or "" when none is saved or readable."""
    try:
        data = SECRET_PATH.read_bytes()
        return clean_app_password(
            _dpapi("CryptUnprotectData", data).decode("utf-8"))
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError) as exc:
        print(f"The saved email password could not be read: {exc}")
        return ""


def load_into_environment() -> str:
    """Make the saved password available to this process and return it.

    The saved file wins over an SMTP_PASSWORD Windows variable, which is only
    used when it looks like a real App Password.
    """
    from_windows = os.environ.get("SMTP_PASSWORD", "")
    password = load_password() or clean_app_password(from_windows)
    if password:
        os.environ["SMTP_PASSWORD"] = password
    elif from_windows:
        print("Ignoring the SMTP_PASSWORD Windows variable: "
              "it is not a 16-letter Gmail App Password.")
        os.environ.pop("SMTP_PASSWORD", None)
    return password
