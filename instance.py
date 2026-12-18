"""Acquire a session-local Windows mutex before importing the application."""
import ctypes
from ctypes import wintypes

MUTEX_NAME = r"Local\GeminiVoiceInput_SingleInstance_v1"


class Instance:
    def __init__(self, name=MUTEX_NAME):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.close_handle = kernel.CloseHandle
        self.close_handle.argtypes = [wintypes.HANDLE]
        self.close_handle.restype = wintypes.BOOL
        create = kernel.CreateMutexW
        create.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        create.restype = wintypes.HANDLE
        ctypes.set_last_error(0)
        self.handle = create(None, False, name)
        error = ctypes.get_last_error()
        if not self.handle:
            raise ctypes.WinError(error)
        self.first = error != 183
        if not self.first:
            self.close()

    def close(self):
        if self.handle:
            self.close_handle(self.handle)
            self.handle = None
