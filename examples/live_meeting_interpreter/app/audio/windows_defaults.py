"""Read and set Windows' default sound devices (what the VB-Cable installer changes).

The VB-Cable installer makes the cable both Windows defaults. Then the meeting hears your PC's
sound, you hear nothing, and the app refuses to subtitle. `fix_defaults` puts real devices back,
for every role (console, multimedia, communications), from the settings window, and only
when the user clicks its button.

Windows has no public API for *setting* the default device. This uses IPolicyConfig, the
undocumented COM interface behind the Sound control panel, which SoundVolumeView and EarTrumpet
also use; it has been stable since Windows 7. Reading uses the public IMMDeviceEnumerator.
Plain ctypes, so no extra dependency. Call from a worker thread, never the Tk thread.

The choice of devices (`fix_targets`) is pure logic, unit-tested without Windows.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from dataclasses import dataclass
from typing import Iterable, Optional

from app.audio.capture import is_virtual_cable

log = logging.getLogger(__name__)

RENDER, CAPTURE = 0, 1  # EDataFlow: outputs, inputs
CONSOLE = 0
ROLES = (CONSOLE, 1, 2)  # ERole: console, multimedia, communications


@dataclass(frozen=True)
class SoundDefaults:
    output: str  # friendly names, "" if there is none
    input: str


# ------------------------------------------------------------------ choosing devices (pure)

_OUTPUT_HINTS = ("headphone", "headset", "earphone", "speaker")
_INPUT_HINTS = ("microphone", "headset", "mic")


def match_name(wanted: str, names: Iterable[str]) -> Optional[str]:
    """The name in `names` that is `wanted` (exactly, else as a substring either way, case ignored).

    PortAudio's device names are Windows' friendly names, sometimes cut short."""
    names = list(names)
    w = wanted.lower()
    if not w:
        return None
    for n in names:
        if n.lower() == w:
            return n
    for n in names:
        if w in n.lower() or n.lower() in w:
            return n
    return None


def _real_choice(chosen: str, names: list[str], hints: tuple[str, ...]) -> Optional[str]:
    real = [n for n in names if not is_virtual_cable(n)]
    if chosen and not is_virtual_cable(chosen):
        found = match_name(chosen, real)
        if found:
            return found
    for hint in hints:
        for n in real:
            if hint in n.lower():
                return n
    return real[0] if real else None


def fix_targets(outputs: list[str], inputs: list[str], current: SoundDefaults,
                chosen_output: str = "", chosen_input: str = "") -> tuple[Optional[str], Optional[str]]:
    """(output, input) to make the Windows defaults, None for a default that needs no fix.

    Only a default that is VB-Cable (or missing) is changed. It becomes the device chosen in
    the settings window if that is a real one, else a real device that looks like speakers /
    headphones or a microphone, else the first real one.
    """
    out = inp = None
    if not current.output or is_virtual_cable(current.output):
        out = _real_choice(chosen_output, outputs, _OUTPUT_HINTS)
    if not current.input or is_virtual_cable(current.input):
        inp = _real_choice(chosen_input, inputs, _INPUT_HINTS)
    return out, inp


def needs_fix(current: SoundDefaults) -> bool:
    return is_virtual_cable(current.output) or is_virtual_cable(current.input)


# ------------------------------------------------------------------ COM (Windows only)

class _GUID(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16),
                ("d4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text: str) -> "_GUID":
        h = text.strip("{}").replace("-", "")
        return cls(int(h[0:8], 16), int(h[8:12], 16), int(h[12:16], 16),
                   (ctypes.c_ubyte * 8)(*bytes.fromhex(h[16:32])))


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("pwszVal", ctypes.c_void_p), ("pad", ctypes.c_void_p)]


CLSID_MMDeviceEnumerator = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_IMMDeviceEnumerator = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
CLSID_PolicyConfigClient = "{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}"
IID_IPolicyConfig = "{F8679F50-850A-41CF-9C72-430F290290C8}"
PKEY_Device_FriendlyName = ("{A45C254E-DF1C-4EFD-8020-67D146A850E0}", 14)
CLSCTX_ALL = 0x17
DEVICE_STATE_ACTIVE = 0x1
STGM_READ = 0
VT_LPWSTR = 31
RPC_E_CHANGED_MODE = 0x80010106

# vtable slots (IUnknown takes 0-2)
_RELEASE = 2
_ENUM_ENDPOINTS, _GET_DEFAULT = 3, 4                # IMMDeviceEnumerator
_COUNT, _ITEM = 3, 4                                # IMMDeviceCollection
_OPEN_PROPS, _GET_ID = 4, 5                         # IMMDevice
_GET_VALUE = 5                                      # IPropertyStore
_SET_DEFAULT_ENDPOINT = 13                          # IPolicyConfig (after 10 other methods)


class SoundDefaultsError(RuntimeError):
    pass


def _call(obj: ctypes.c_void_p, slot: int, *args: object, argtypes: tuple = ()) -> None:
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtable[slot])
    hr = fn(obj, *args) & 0xFFFFFFFF
    if hr & 0x80000000:
        raise SoundDefaultsError(f"Windows sound API failed (0x{hr:08X})")


def _release(obj: ctypes.c_void_p) -> None:
    if obj:
        vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[_RELEASE])(obj)


class _Com:
    """COM initialised for this thread, with the device enumerator open."""

    def __enter__(self) -> "_Com":
        if sys.platform != "win32":
            raise SoundDefaultsError("Windows sound defaults are only available on Windows")
        self.ole32 = ctypes.WinDLL("ole32")
        self.ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        self.ole32.PropVariantClear.argtypes = [ctypes.c_void_p]
        hr = self.ole32.CoInitializeEx(None, 0x2) & 0xFFFFFFFF  # apartment-threaded
        self._uninit = hr in (0, 1)  # S_OK / S_FALSE; RPC_E_CHANGED_MODE: someone else owns it
        if hr & 0x80000000 and hr != RPC_E_CHANGED_MODE:
            raise SoundDefaultsError(f"COM init failed (0x{hr:08X})")
        self.enumerator = self.create(CLSID_MMDeviceEnumerator, IID_IMMDeviceEnumerator)
        return self

    def __exit__(self, *exc: object) -> None:
        _release(self.enumerator)
        if self._uninit:
            self.ole32.CoUninitialize()

    def create(self, clsid: str, iid: str) -> ctypes.c_void_p:
        obj = ctypes.c_void_p()
        hr = self.ole32.CoCreateInstance(ctypes.byref(_GUID.parse(clsid)), None, CLSCTX_ALL,
                                         ctypes.byref(_GUID.parse(iid)), ctypes.byref(obj)) & 0xFFFFFFFF
        if hr & 0x80000000:
            raise SoundDefaultsError(f"Windows sound API unavailable (0x{hr:08X})")
        return obj

    def _id_and_name(self, device: ctypes.c_void_p) -> tuple[str, str]:
        raw = ctypes.c_void_p()
        _call(device, _GET_ID, ctypes.byref(raw), argtypes=(ctypes.c_void_p,))
        try:
            device_id = ctypes.wstring_at(raw.value)
        finally:
            self.ole32.CoTaskMemFree(raw)
        store = ctypes.c_void_p()
        _call(device, _OPEN_PROPS, STGM_READ, ctypes.byref(store), argtypes=(ctypes.c_uint32, ctypes.c_void_p))
        try:
            fmtid, pid = PKEY_Device_FriendlyName
            key = _PROPERTYKEY(_GUID.parse(fmtid), pid)
            value = _PROPVARIANT()
            _call(store, _GET_VALUE, ctypes.byref(key), ctypes.byref(value),
                  argtypes=(ctypes.c_void_p, ctypes.c_void_p))
            try:
                name = ctypes.wstring_at(value.pwszVal) if value.vt == VT_LPWSTR and value.pwszVal else ""
            finally:
                self.ole32.PropVariantClear(ctypes.byref(value))
        finally:
            _release(store)
        return device_id, name

    def endpoints(self, flow: int) -> list[tuple[str, str]]:
        """(id, friendly name) of every active endpoint."""
        coll = ctypes.c_void_p()
        _call(self.enumerator, _ENUM_ENDPOINTS, flow, DEVICE_STATE_ACTIVE, ctypes.byref(coll),
              argtypes=(ctypes.c_int, ctypes.c_uint32, ctypes.c_void_p))
        try:
            count = ctypes.c_uint32()
            _call(coll, _COUNT, ctypes.byref(count), argtypes=(ctypes.c_void_p,))
            out = []
            for i in range(count.value):
                device = ctypes.c_void_p()
                _call(coll, _ITEM, i, ctypes.byref(device), argtypes=(ctypes.c_uint32, ctypes.c_void_p))
                try:
                    out.append(self._id_and_name(device))
                finally:
                    _release(device)
            return out
        finally:
            _release(coll)

    def default(self, flow: int) -> Optional[tuple[str, str]]:
        device = ctypes.c_void_p()
        try:
            _call(self.enumerator, _GET_DEFAULT, flow, 0, ctypes.byref(device),
                  argtypes=(ctypes.c_int, ctypes.c_int, ctypes.c_void_p))
        except SoundDefaultsError:
            return None  # E_NOTFOUND: no device of that kind
        try:
            return self._id_and_name(device)
        finally:
            _release(device)

    def set_default(self, device_id: str) -> list[int]:
        """Make the device the default for each role it accepts; returns the roles it refused.

        Some devices accept only some roles: the ASUS "AI Noise-cancelling Output" refuses
        console and multimedia (E_FAIL) but takes communications (measured 2026-12-09)."""
        policy = self.create(CLSID_PolicyConfigClient, IID_IPolicyConfig)
        refused = []
        try:
            for role in ROLES:
                try:
                    _call(policy, _SET_DEFAULT_ENDPOINT, device_id, role, argtypes=(ctypes.c_wchar_p, ctypes.c_int))
                except SoundDefaultsError:
                    refused.append(role)
        finally:
            _release(policy)
        return refused


def current_defaults() -> SoundDefaults:
    """Windows' default output and input right now (PortAudio only sees them as they were when
    it started, so ask Windows)."""
    with _Com() as com:
        out, inp = com.default(RENDER), com.default(CAPTURE)
    return SoundDefaults(out[1] if out else "", inp[1] if inp else "")


def fix_defaults(output: Optional[str], input: Optional[str]) -> SoundDefaults:
    """Make `output` / `input` (device names; None = leave alone) the Windows defaults for every
    role. Returns the defaults afterwards."""
    with _Com() as com:
        for flow, wanted in ((RENDER, output), (CAPTURE, input)):
            if not wanted:
                continue
            endpoints = com.endpoints(flow)
            name = match_name(wanted, [n for _, n in endpoints])
            if name is None:
                raise SoundDefaultsError(f"{wanted!r} isn't connected any more")
            device_id = next(i for i, n in endpoints if n == name)
            kind = "output" if flow == RENDER else "input"
            refused = com.set_default(device_id)
            if CONSOLE in refused:  # the role apps and PortAudio use: the fix didn't happen
                raise SoundDefaultsError(f"Windows won't make {name} the default {kind}. "
                                         "Choose another device.")
            log.info("Windows default %s is now %s%s", kind, name,
                     f" (it refused roles {refused})" if refused else "")
        out, inp = com.default(RENDER), com.default(CAPTURE)
    return SoundDefaults(out[1] if out else "", inp[1] if inp else "")
