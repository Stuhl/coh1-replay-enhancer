#include "shim.h"

#include <windows.h>
#include <mmsystem.h>
#include <dsound.h>
#include <filesystem>

namespace {
HMODULE realDsound{};

template <typename Function>
Function systemFunction(const char* name) {
    return realDsound ? reinterpret_cast<Function>(GetProcAddress(realDsound, name)) : nullptr;
}

bool loadRealDsound() {
    wchar_t systemDirectory[MAX_PATH]{};
    if (!GetSystemDirectoryW(systemDirectory, MAX_PATH)) return false;
    const auto path = std::filesystem::path(systemDirectory) / L"dsound.dll";
    realDsound = LoadLibraryW(path.c_str());
    return realDsound != nullptr;
}
} // namespace

extern "C" HRESULT WINAPI DirectSoundCreate8(LPCGUID deviceGuid, LPDIRECTSOUND8* output, LPUNKNOWN outer) {
    using Function = HRESULT(WINAPI*)(LPCGUID, LPDIRECTSOUND8*, LPUNKNOWN);
    const auto function = systemFunction<Function>("DirectSoundCreate8");
    return function ? function(deviceGuid, output, outer) : DSERR_GENERIC;
}

extern "C" HRESULT WINAPI DirectSoundCreate(LPCGUID deviceGuid, LPDIRECTSOUND* output, LPUNKNOWN outer) {
    using Function = HRESULT(WINAPI*)(LPCGUID, LPDIRECTSOUND*, LPUNKNOWN);
    const auto function = systemFunction<Function>("DirectSoundCreate");
    return function ? function(deviceGuid, output, outer) : DSERR_GENERIC;
}

extern "C" HRESULT WINAPI DirectSoundEnumerateA(LPDSENUMCALLBACKA callback, LPVOID context) {
    using Function = HRESULT(WINAPI*)(LPDSENUMCALLBACKA, LPVOID);
    const auto function = systemFunction<Function>("DirectSoundEnumerateA");
    return function ? function(callback, context) : DSERR_GENERIC;
}

extern "C" HRESULT WINAPI DirectSoundEnumerateW(LPDSENUMCALLBACKW callback, LPVOID context) {
    using Function = HRESULT(WINAPI*)(LPDSENUMCALLBACKW, LPVOID);
    const auto function = systemFunction<Function>("DirectSoundEnumerateW");
    return function ? function(callback, context) : DSERR_GENERIC;
}

extern "C" HRESULT WINAPI DirectSoundCaptureCreate(LPCGUID deviceGuid, LPDIRECTSOUNDCAPTURE* output, LPUNKNOWN outer) {
    using Function = HRESULT(WINAPI*)(LPCGUID, LPDIRECTSOUNDCAPTURE*, LPUNKNOWN);
    const auto function = systemFunction<Function>("DirectSoundCaptureCreate");
    return function ? function(deviceGuid, output, outer) : DSERR_GENERIC;
}

extern "C" HRESULT WINAPI DirectSoundCaptureCreate8(LPCGUID deviceGuid, LPDIRECTSOUNDCAPTURE8* output, LPUNKNOWN outer) {
    using Function = HRESULT(WINAPI*)(LPCGUID, LPDIRECTSOUNDCAPTURE8*, LPUNKNOWN);
    const auto function = systemFunction<Function>("DirectSoundCaptureCreate8");
    return function ? function(deviceGuid, output, outer) : DSERR_GENERIC;
}

extern "C" HRESULT WINAPI DirectSoundCaptureEnumerateA(LPDSENUMCALLBACKA callback, LPVOID context) {
    using Function = HRESULT(WINAPI*)(LPDSENUMCALLBACKA, LPVOID);
    const auto function = systemFunction<Function>("DirectSoundCaptureEnumerateA");
    return function ? function(callback, context) : DSERR_GENERIC;
}

extern "C" HRESULT WINAPI DirectSoundCaptureEnumerateW(LPDSENUMCALLBACKW callback, LPVOID context) {
    using Function = HRESULT(WINAPI*)(LPDSENUMCALLBACKW, LPVOID);
    const auto function = systemFunction<Function>("DirectSoundCaptureEnumerateW");
    return function ? function(callback, context) : DSERR_GENERIC;
}

extern "C" HRESULT WINAPI DirectSoundFullDuplexCreate(LPCGUID captureGuid, LPCGUID renderGuid, LPCDSCBUFFERDESC captureDescription,
    LPCDSBUFFERDESC renderDescription, HWND window, DWORD level, LPDIRECTSOUNDFULLDUPLEX* duplex,
    LPDIRECTSOUNDCAPTUREBUFFER8* captureBuffer, LPDIRECTSOUNDBUFFER8* renderBuffer, LPUNKNOWN outer) {
    using Function = HRESULT(WINAPI*)(LPCGUID, LPCGUID, LPCDSCBUFFERDESC, LPCDSBUFFERDESC, HWND, DWORD,
        LPDIRECTSOUNDFULLDUPLEX*, LPDIRECTSOUNDCAPTUREBUFFER8*, LPDIRECTSOUNDBUFFER8*, LPUNKNOWN);
    const auto function = systemFunction<Function>("DirectSoundFullDuplexCreate");
    return function ? function(captureGuid, renderGuid, captureDescription, renderDescription, window, level, duplex, captureBuffer, renderBuffer, outer) : DSERR_GENERIC;
}

extern "C" HRESULT WINAPI GetDeviceID(LPCGUID source, LPGUID destination) {
    using Function = HRESULT(WINAPI*)(LPCGUID, LPGUID);
    const auto function = systemFunction<Function>("GetDeviceID");
    return function ? function(source, destination) : DSERR_GENERIC;
}

extern "C" HRESULT WINAPI DllCanUnloadNow() {
    using Function = HRESULT(WINAPI*)();
    const auto function = systemFunction<Function>("DllCanUnloadNow");
    return function ? function() : S_FALSE;
}

extern "C" HRESULT WINAPI DllGetClassObject(REFCLSID classId, REFIID interfaceId, LPVOID* output) {
    using Function = HRESULT(WINAPI*)(REFCLSID, REFIID, LPVOID*);
    const auto function = systemFunction<Function>("DllGetClassObject");
    return function ? function(classId, interfaceId, output) : CLASS_E_CLASSNOTAVAILABLE;
}

extern "C" HRESULT WINAPI DllRegisterServer() {
    using Function = HRESULT(WINAPI*)();
    const auto function = systemFunction<Function>("DllRegisterServer");
    return function ? function() : E_NOTIMPL;
}

extern "C" HRESULT WINAPI DllUnregisterServer() {
    using Function = HRESULT(WINAPI*)();
    const auto function = systemFunction<Function>("DllUnregisterServer");
    return function ? function() : E_NOTIMPL;
}

BOOL WINAPI DllMain(HINSTANCE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(module);
        if (!loadRealDsound()) return FALSE;
        ReplayEnhancer::startShim(module);
    }
    return TRUE;
}
