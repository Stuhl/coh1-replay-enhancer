#include "shim.h"
#include "ipc.h"
#include "probe.h"

#include <MinHook.h>

#include <atomic>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace ReplayEnhancer {
namespace {

using ScarGetStateFunction = void*(__thiscall*)(void*);
using GetGlobalStateFunction = void*(__stdcall*)();
using RunStringFunction = bool(__thiscall*)(void*, const char*, bool);
using GetStringFunction = bool(__thiscall*)(void*, const char*, char*, unsigned int);
using PollFunction = void(__stdcall*)();
using CreateFileWFunction = HANDLE(WINAPI*)(LPCWSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES,
                                            DWORD, DWORD, HANDLE);
using ReadFileFunction = BOOL(WINAPI*)(HANDLE, LPVOID, DWORD, LPDWORD, LPOVERLAPPED);
using CloseHandleFunction = BOOL(WINAPI*)(HANDLE);

ScarGetStateFunction originalScarGetState{};
void* scarGetStateTarget{};
std::atomic<void*> scarLuaState{};
std::atomic<bool> loggedCapture{false};

GetGlobalStateFunction getGlobalState{};
RunStringFunction runString{};
GetStringFunction getString{};
PollFunction originalPoll{};
void* pollTarget{};
CreateFileWFunction originalCreateFileW{};
void* createFileWTarget{};
ReadFileFunction originalReadFile{};
void* readFileTarget{};
CloseHandleFunction originalCloseHandle{};
void* closeHandleTarget{};

std::atomic<bool> pollHooked{false};
std::atomic<bool> scarHooked{false};
std::atomic<bool> fileHooked{false};
std::atomic<bool> readHooked{false};
std::atomic<bool> closeHooked{false};
std::atomic<uint64_t> frameCount{0};
std::atomic<uint64_t> lastSampleFrame{0};
std::atomic<uint64_t> lastTickFrame{0};
std::atomic<uint64_t> lastProbeFrame{0};
std::atomic<uint32_t> lastTick{0};
std::atomic<uint32_t> lastTickMs{0};
std::atomic<bool> replayActive{false};
std::atomic<bool> pausedState{false};
std::atomic<uint32_t> simFailures{0};
std::atomic<uint32_t> stateChangedAt{0};
std::atomic<uint32_t> pointSampleCounter{0};
std::atomic<uint32_t> buildingSampleCounter{0};
std::mutex probeMutex;
std::mutex logMutex;
std::mutex replayMutex;
std::mutex blueprintMutex;
std::mutex controlMutex;
std::wstring replayCandidate;
std::wstring activeReplayPath;
std::unordered_map<HANDLE, std::wstring> handlePaths;
std::unordered_map<std::wstring, uint64_t> bytesReadByPath;
std::unordered_set<uint32_t> knownBlueprints;

// FNV-1a 32-bit hash of a blueprint path. Mirrored in the app.
uint32_t hashBlueprint(const std::string& text) {
    uint32_t hash = 2166136261u;
    for (unsigned char c : text) {
        hash ^= c;
        hash *= 16777619u;
    }
    return hash;
}

void emitBlueprint(uint32_t hash, const std::string& name) {
    {
        std::lock_guard<std::mutex> lock(blueprintMutex);
        if (!knownBlueprints.insert(hash).second) return;
    }
    ReplayEnhancerBlueprint record{};
    record.hash = hash;
    const size_t count = name.size() < REPLAY_ENHANCER_MAX_BLUEPRINT - 1 ? name.size() : REPLAY_ENHANCER_MAX_BLUEPRINT - 1;
    std::memcpy(record.name, name.c_str(), count);
    record.name[count] = '\0';
    ipcWriteRecord(EV_BLUEPRINT, lastTick.load(), &record, sizeof(record));
}

std::filesystem::path probePath;
std::filesystem::path logPath;

void logLine(const std::string& line) {
    std::lock_guard<std::mutex> lock(logMutex);
    std::ofstream file(logPath, std::ios::binary | std::ios::app);
    if (file) file << line << "\n";
}

bool ensureMinHook() {
    static std::once_flag flag;
    static bool ok = false;
    std::call_once(flag, [] {
        const MH_STATUS status = MH_Initialize();
        ok = (status == MH_OK || status == MH_ERROR_ALREADY_INITIALIZED);
    });
    return ok;
}

void* __fastcall scarGetStateDetour(void* scar, void*) {
    void* state = originalScarGetState ? originalScarGetState(scar) : nullptr;
    if (state) {
        void* previous = scarLuaState.exchange(state);
        if (previous != state) {
            // The simulation Lua state can be recreated (e.g. when the replay
            // speed changes). Log the transition so a stale pointer can be
            // diagnosed, and let the new state settle before sampling it.
            simFailures.store(0);
            stateChangedAt.store(GetTickCount());
            if (!loggedCapture.exchange(true)) logLine("captured Scar LuaConfig state");
            else logLine("scar state changed");
        }
    }
    return state;
}

void __stdcall pollDetour() {
    if (originalPoll) originalPoll();
    onGameFrame();
}

bool isReplayFile(const wchar_t* path) {
    if (!path) return false;
    const size_t length = wcslen(path);
    if (length < 4) return false;
    return _wcsicmp(path + length - 4, L".rec") == 0;
}

bool isTempReplay(const wchar_t* path) {
    if (!path) return false;
    const wchar_t* leaf = path;
    for (const wchar_t* p = path; *p && (p - path) < 1024; ++p) {
        if (*p == L'\\' || *p == L'/') leaf = p + 1;
    }
    return _wcsicmp(leaf, L"temp.rec") == 0;
}

std::string narrowPath(const wchar_t* path) {
    if (!path) return {};
    const int size = WideCharToMultiByte(CP_UTF8, 0, path, -1, nullptr, 0, nullptr, nullptr);
    if (size <= 1) return {};
    std::string out(static_cast<size_t>(size - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, path, -1, out.data(), size, nullptr, nullptr);
    return out;
}

HANDLE WINAPI createFileWDetour(LPCWSTR name, DWORD access, DWORD share,
                                LPSECURITY_ATTRIBUTES security, DWORD disposition,
                                DWORD flags, HANDLE templateFile) {
    const bool replay = isReplayFile(name);
    HANDLE handle = originalCreateFileW ? originalCreateFileW(name, access, share, security,
                                                              disposition, flags, templateFile)
                                        : INVALID_HANDLE_VALUE;
    if (replay && handle != INVALID_HANDLE_VALUE) {
        // The game scans the playback folder (opening every .rec to list them),
        // then opens the chosen replay. The scan only reads each file's header;
        // the chosen replay is read fully. Track bytes read per path so the
        // chosen replay can be told apart from the scan.
        std::lock_guard<std::mutex> lock(replayMutex);
        handlePaths[handle] = name;
        if (bytesReadByPath.find(name) == bytesReadByPath.end()) bytesReadByPath[name] = 0;
    }
    return handle;
}

BOOL WINAPI readFileDetour(HANDLE handle, LPVOID buffer, DWORD toRead,
                           LPDWORD read, LPOVERLAPPED overlapped) {
    const BOOL result = originalReadFile
        ? originalReadFile(handle, buffer, toRead, read, overlapped)
        : FALSE;
    if (result && read && *read > 0) {
        // try_lock: ReadFile is called constantly by the game; never block it.
        std::unique_lock<std::mutex> lock(replayMutex, std::try_to_lock);
        if (lock.owns_lock()) {
            const auto found = handlePaths.find(handle);
            if (found != handlePaths.end()) bytesReadByPath[found->second] += *read;
        }
    }
    return result;
}

BOOL WINAPI closeHandleDetour(HANDLE handle) {
    {
        // try_lock: CloseHandle is called constantly by the game; never block it.
        std::unique_lock<std::mutex> lock(replayMutex, std::try_to_lock);
        if (lock.owns_lock()) handlePaths.erase(handle);
    }
    return originalCloseHandle ? originalCloseHandle(handle) : FALSE;
}

bool resolveExports() {
    if (getGlobalState && runString && getString) return true;
    HMODULE luaConfig = GetModuleHandleW(L"LuaConfig.dll");
    if (!luaConfig) return false;
    getGlobalState = reinterpret_cast<GetGlobalStateFunction>(
        GetProcAddress(luaConfig, "?GetState@GlobalLua@@SGPAVLuaConfig@@XZ"));
    runString = reinterpret_cast<RunStringFunction>(
        GetProcAddress(luaConfig, "?RunString@LuaConfig@@QAE_NPBD_N@Z"));
    getString = reinterpret_cast<GetStringFunction>(
        GetProcAddress(luaConfig, "?GetString@LuaConfig@@QAE_NPBDPADI@Z"));
    if (getGlobalState && runString && getString) {
        logLine("resolved LuaConfig exports");
        return true;
    }
    return false;
}

bool installPollHook() {
    if (pollHooked.load()) return true;
    if (!ensureMinHook()) return false;
    HMODULE platform = GetModuleHandleW(L"Platform.dll");
    if (!platform) return false;
    pollTarget = reinterpret_cast<void*>(
        GetProcAddress(platform, "?Poll@Input@Plat@@YGXXZ"));
    if (!pollTarget) return false;
    if (MH_CreateHook(pollTarget, reinterpret_cast<void*>(pollDetour),
                      reinterpret_cast<void**>(&originalPoll)) != MH_OK) return false;
    if (MH_EnableHook(pollTarget) != MH_OK) {
        MH_RemoveHook(pollTarget);
        pollTarget = nullptr;
        return false;
    }
    pollHooked.store(true);
    logLine("installed Plat::Input::Poll hook");
    return true;
}

bool installScarHook() {
    if (scarHooked.load()) return true;
    if (!ensureMinHook()) return false;
    HMODULE simEngine = GetModuleHandleW(L"SimEngine.dll");
    if (!simEngine) return false;
    scarGetStateTarget = reinterpret_cast<void*>(
        GetProcAddress(simEngine, "?GetState@Scar@@QAEPAVLuaConfig@@XZ"));
    if (!scarGetStateTarget) return false;
    if (MH_CreateHook(scarGetStateTarget, reinterpret_cast<void*>(scarGetStateDetour),
                      reinterpret_cast<void**>(&originalScarGetState)) != MH_OK) return false;
    if (MH_EnableHook(scarGetStateTarget) != MH_OK) {
        MH_RemoveHook(scarGetStateTarget);
        scarGetStateTarget = nullptr;
        return false;
    }
    scarHooked.store(true);
    logLine("installed Scar::GetState hook");
    return true;
}

bool installFileHook() {
    if (fileHooked.load()) return true;
    if (!ensureMinHook()) return false;
    // On modern Windows kernel32!CreateFileW is a forwarder to kernelbase;
    // hook the real implementation so the detour actually fires.
    HMODULE kernelBase = GetModuleHandleW(L"kernelbase.dll");
    HMODULE kernel = GetModuleHandleW(L"kernel32.dll");
    createFileWTarget = kernelBase
        ? reinterpret_cast<void*>(GetProcAddress(kernelBase, "CreateFileW"))
        : nullptr;
    if (!createFileWTarget && kernel)
        createFileWTarget = reinterpret_cast<void*>(GetProcAddress(kernel, "CreateFileW"));
    if (!createFileWTarget) return false;
    if (MH_CreateHook(createFileWTarget, reinterpret_cast<void*>(createFileWDetour),
                      reinterpret_cast<void**>(&originalCreateFileW)) != MH_OK) return false;
    if (MH_EnableHook(createFileWTarget) != MH_OK) {
        MH_RemoveHook(createFileWTarget);
        createFileWTarget = nullptr;
        return false;
    }
    fileHooked.store(true);
    logLine("installed CreateFileW hook");

    // ReadFile is used to read the replay body; tracking bytes per path tells
    // the chosen replay apart from the folder scan.
    readFileTarget = kernelBase
        ? reinterpret_cast<void*>(GetProcAddress(kernelBase, "ReadFile"))
        : nullptr;
    if (!readFileTarget && kernel)
        readFileTarget = reinterpret_cast<void*>(GetProcAddress(kernel, "ReadFile"));
    if (readFileTarget &&
        MH_CreateHook(readFileTarget, reinterpret_cast<void*>(readFileDetour),
                      reinterpret_cast<void**>(&originalReadFile)) == MH_OK &&
        MH_EnableHook(readFileTarget) == MH_OK) {
        readHooked.store(true);
        logLine("installed ReadFile hook");
    }

    // CloseHandle tells us which replay handle the game keeps open for
    // playback (the scan closes each file after reading its header).
    closeHandleTarget = kernelBase
        ? reinterpret_cast<void*>(GetProcAddress(kernelBase, "CloseHandle"))
        : nullptr;
    if (!closeHandleTarget && kernel)
        closeHandleTarget = reinterpret_cast<void*>(GetProcAddress(kernel, "CloseHandle"));
    if (closeHandleTarget &&
        MH_CreateHook(closeHandleTarget, reinterpret_cast<void*>(closeHandleDetour),
                      reinterpret_cast<void**>(&originalCloseHandle)) == MH_OK &&
        MH_EnableHook(closeHandleTarget) == MH_OK) {
        closeHooked.store(true);
        logLine("installed CloseHandle hook");
    }
    return true;
}

std::string scarInvocation(const std::string& code) {
    std::string equals;
    while (code.find("]" + equals + "]") != std::string::npos) equals += "=";
    return "Scar_DoString([" + equals + "[" + code + "]" + equals + "])";
}

bool readSim(const std::string& expression, std::string& value) {
    void* state = scarLuaState.load();
    if (!state) return false;
    std::string error;
    return evalInState(state, expression, false, value, error);
}

bool readSimNumber(const std::string& expression, double& out) {
    std::string value;
    if (!readSim(expression, value)) return false;
    if (value.empty()) return false;
    try {
        out = std::stod(value);
        return true;
    } catch (...) {
        return false;
    }
}

// Updates the shared control block's tick/pause fields from a sim time in
// seconds. Kept separate from sampleState() so the tick can be refreshed on a
// much shorter cadence than the full player/squad/point snapshot.
void updateTick(double simSeconds) {
    auto* control = ipcControl();
    if (!control) return;
    uint32_t tick = lastTick.load();
    if (simSeconds >= 0.0) {
        tick = static_cast<uint32_t>(simSeconds * 8.0);
    }
    const uint32_t nowMs = GetTickCount();
    const uint32_t previousTick = lastTick.exchange(tick);
    const uint32_t previousMs = lastTickMs.exchange(nowMs);
    const bool advancing = tick != previousTick;
    const bool stalled = !advancing && previousMs != 0 && (nowMs - previousMs) > 2000;
    pausedState.store(stalled);

    control->tick = tick;
    control->tick_ms = nowMs;
    control->sim_time_ms = static_cast<uint32_t>(simSeconds * 1000.0);
    control->frame_count = static_cast<uint32_t>(frameCount.load());
    {
        std::lock_guard<std::mutex> lock(controlMutex);
        control->status |= REPLAY_ENHANCER_STATUS_SIM_STATE;
        if (stalled) control->status |= REPLAY_ENHANCER_STATUS_PAUSED;
        else control->status &= ~REPLAY_ENHANCER_STATUS_PAUSED;
    }
}

// Cheap tick-only sample: one World_GetGameTime() read, no snapshot.
void sampleTick() {
    if (!ipcControl()) return;
    if (!scarLuaState.load()) return;
    const uint32_t changedAt = stateChangedAt.load();
    if (changedAt != 0 && (GetTickCount() - changedAt) < 1500) return;
    double simSeconds = 0.0;
    if (!readSimNumber("World_GetGameTime()", simSeconds)) return;
    updateTick(simSeconds);
}

void sampleState() {
    auto* control = ipcControl();
    if (!control) return;
    if (!scarLuaState.load()) return;
    // After the simulation Lua state is recreated (e.g. a replay speed change)
    // give the game a moment to settle before calling into it.
    const uint32_t changedAt = stateChangedAt.load();
    if (changedAt != 0 && (GetTickCount() - changedAt) < 1500) return;

    // World_GetGameTime() returns the simulation position in seconds.
    double simSeconds = 0.0;
    const bool hasTime = readSimNumber("World_GetGameTime()", simSeconds);
    if (!hasTime) {
        // The simulation state is gone (replay closed / returned to front end).
        if (simFailures.fetch_add(1) + 1 >= 5 && replayActive.exchange(false)) {
            {
                std::lock_guard<std::mutex> lock(replayMutex);
                replayCandidate.clear();
                activeReplayPath.clear();
            }
            {
                std::lock_guard<std::mutex> lock(controlMutex);
                control->status &= ~(REPLAY_ENHANCER_STATUS_REPLAY_ACTIVE | REPLAY_ENHANCER_STATUS_PAUSED);
                control->status |= REPLAY_ENHANCER_STATUS_ENDED;
            }
            ipcSignalSession();
            logLine("replay ended (sim state lost)");
        }
        return;
    }
    simFailures.store(0);

    // Start (or restart) a replay session when the simulation is actually
    // running. The chosen replay is the file the game read the most bytes
    // from; the folder scan only reads each file's header. A fresh replay
    // always starts near sim time 0, which keeps a scan during playback from
    // being mistaken for a replay switch.
    {
        std::wstring candidate;
        std::wstring active;
        uint64_t bestBytes = 0;
        {
            std::lock_guard<std::mutex> lock(replayMutex);
            // The chosen replay is the one whose handle the game keeps open
            // for playback; the folder scan closes each file after reading its
            // header. Prefer a still-open handle, then the most bytes read.
            for (const auto& [handle, path] : handlePaths) {
                const uint64_t bytes = bytesReadByPath[path];
                if (bytes > bestBytes) {
                    bestBytes = bytes;
                    candidate = path;
                }
            }
            if (candidate.empty()) {
                for (const auto& [path, bytes] : bytesReadByPath) {
                    if (bytes > bestBytes) {
                        bestBytes = bytes;
                        candidate = path;
                    }
                }
            }
            if (candidate.empty()) candidate = replayCandidate;
            active = activeReplayPath;
        }
        const bool fresh = simSeconds < 5.0;
        const bool switched = fresh && !candidate.empty() && candidate != active;
        if (switched) {
            replayActive.store(true);
            {
                std::lock_guard<std::mutex> lock(replayMutex);
                activeReplayPath = candidate;
                bytesReadByPath.clear();
                replayCandidate.clear();
            }
            {
                std::lock_guard<std::mutex> lock(blueprintMutex);
                knownBlueprints.clear();
            }
            {
                std::lock_guard<std::mutex> lock(controlMutex);
                ipcSetReplayPath(candidate);
                control->status |= REPLAY_ENHANCER_STATUS_REPLAY_ACTIVE;
                control->status &= ~REPLAY_ENHANCER_STATUS_ENDED;
                control->session_seq += 1;
            }
            ipcSignalSession();
            logLine("replay session started: " + narrowPath(candidate.c_str()) +
                    " (" + std::to_string(bestBytes) + " bytes)");
            // Diagnostic: show the top candidates by bytes read so a wrong pick
            // can be diagnosed from the log.
            std::vector<std::pair<uint64_t, std::wstring>> ranked;
            {
                std::lock_guard<std::mutex> lock(replayMutex);
                for (const auto& [path, bytes] : bytesReadByPath)
                    ranked.emplace_back(bytes, path);
            }
            std::sort(ranked.begin(), ranked.end(),
                      [](const auto& a, const auto& b) { return a.first > b.first; });
            for (size_t i = 0; i < ranked.size() && i < 5; ++i) {
                logLine("  candidate " + std::to_string(i + 1) + ": " +
                        narrowPath(ranked[i].second.c_str()) + " (" +
                        std::to_string(ranked[i].first) + " bytes)");
            }
        }
    }

    updateTick(simSeconds);
    const uint32_t tick = lastTick.load();

    std::string players;
    const std::string playerExpr =
        "(function() local t={} for i=1,World_GetPlayerCount() do "
        "local p=World_GetPlayerAt(i) if p then "
        "local id=Player_GetID and Player_GetID(p) or i "
        "local mp=Player_GetResource(p,RT_Manpower) or 0 "
        "local mu=Player_GetResource(p,RT_Munition) or 0 "
        "local fu=Player_GetResource(p,RT_Fuel) or 0 "
        "local pop=Player_GetCurrentPopulation(p,CT_Personnel) or 0 "
        "local cap=Player_GetMaxPopulation(p,CT_Personnel) or 0 "
        "local cp=Player_GetResource(p,RT_Command) or 0 "
        "t[#t+1]=string.format('%d,%.1f,%.1f,%.1f,%.1f,%.1f,%.1f',id,mp,mu,fu,pop,cap,cp) "
        "end end return table.concat(t,';') end)()";
    std::vector<ReplayEnhancerPlayerSnap> playerSnaps;
    if (readSim(playerExpr, players) && !players.empty()) {
        size_t start = 0;
        while (start < players.size()) {
            const size_t end = players.find(';', start);
            const std::string row = players.substr(start, end == std::string::npos ? std::string::npos : end - start);
            ReplayEnhancerPlayerSnap snap{};
            if (sscanf_s(row.c_str(), "%u,%f,%f,%f,%f,%f,%f",
                         &snap.player_id, &snap.manpower, &snap.munitions, &snap.fuel,
                         &snap.pop, &snap.pop_cap, &snap.command_points) == 7) {
                playerSnaps.push_back(snap);
            }
            if (end == std::string::npos) break;
            start = end + 1;
        }
    }

    std::string squads;
    const std::string squadExpr =
        "(function() local t={} for i=1,World_GetPlayerCount() do "
        "local p=World_GetPlayerAt(i) if p then "
        "local pid=Player_GetID and Player_GetID(p) or i "
        "local g=Player_GetSquads(p) "
        "if g then local n=SGroup_CountSpawned(g) "
        "for j=1,n do local s=SGroup_GetSpawnedSquadAt(g,j) "
        "if s then local pos=Squad_GetPosition(s) "
        "local hp=Squad_GetHealthPercentage(s) or 0 "
        "local vet=Squad_GetVeterancyRank(s) or 0 "
        "local bp=Squad_GetBlueprint(s) "
        "local name=bp and BP_GetName(bp) or '' "
        "t[#t+1]=string.format('%d,%d,%.2f,%.2f,%.2f,%.3f,%d,%s',pid,Squad_GetGameID(s) or 0,pos.x or 0,pos.y or 0,pos.z or 0,hp,vet,name) "
        "end end end end end return table.concat(t,';') end)()";
    std::vector<ReplayEnhancerSquadSnap> squadSnaps;
    if (readSim(squadExpr, squads) && !squads.empty()) {
        size_t start = 0;
        while (start < squads.size()) {
            const size_t end = squads.find(';', start);
            const std::string row = squads.substr(start, end == std::string::npos ? std::string::npos : end - start);
            ReplayEnhancerSquadSnap snap{};
            char blueprint[REPLAY_ENHANCER_MAX_BLUEPRINT]{};
            if (sscanf_s(row.c_str(), "%u,%u,%f,%f,%f,%f,%u,%127[^,]",
                         &snap.owner_id, &snap.runtime_id, &snap.x, &snap.y, &snap.z,
                         &snap.health_fraction, &snap.veterancy,
                         blueprint, static_cast<unsigned>(sizeof(blueprint))) >= 7) {
                if (blueprint[0] != '\0') {
                    const uint32_t hash = hashBlueprint(blueprint);
                    snap.blueprint_id = hash;
                    emitBlueprint(hash, blueprint);
                }
                squadSnaps.push_back(snap);
            }
            if (end == std::string::npos) break;
            start = end + 1;
        }
    }

    ipcWriteSnapshot(tick, playerSnaps.data(), static_cast<uint32_t>(playerSnaps.size()),
                     squadSnaps.data(), static_cast<uint32_t>(squadSnaps.size()));

    // Strategic point ownership from the simulation: the replay only records
    // capture orders, so live ownership is read from the world entities.
    // Sampled less often than squads because it walks every world entity.
    if (pointSampleCounter.fetch_add(1) % 5 == 0) {
        std::string points;
        const std::string pointExpr =
            "(function() local t={} local n=World_GetNumEntities() "
            "for i=0,n-1 do local e=World_GetEntity(i) "
            "if e and Entity_IsStrategicPoint(e) then "
            "local id=Entity_GetGameID(e) or 0 "
            "local o=Entity_GetPlayerOwner(e) "
            "local oid=o and Player_GetID(o) or 0 "
            "t[#t+1]=string.format('%d,%d',id,oid) end end "
            "return table.concat(t,';') end)()";
        std::vector<ReplayEnhancerPointSnap> pointSnaps;
        if (readSim(pointExpr, points) && !points.empty()) {
            size_t start = 0;
            while (start < points.size()) {
                const size_t end = points.find(';', start);
                const std::string row = points.substr(start, end == std::string::npos ? std::string::npos : end - start);
                ReplayEnhancerPointSnap snap{};
                if (sscanf_s(row.c_str(), "%u,%u", &snap.entity_id, &snap.owner_id) == 2) {
                    pointSnaps.push_back(snap);
                }
                if (end == std::string::npos) break;
                start = end + 1;
            }
        }
        if (!pointSnaps.empty()) {
            ipcWritePoints(tick, pointSnaps.data(), static_cast<uint32_t>(pointSnaps.size()));
        }
    }

    // Player-owned buildings from the simulation: the replay only records
    // placement orders, so live health tells us whether a building is still
    // under construction, finished, or gone. Same cadence as the point walk.
    if (buildingSampleCounter.fetch_add(1) % 5 == 0) {
        std::string buildings;
        const std::string buildingExpr =
            "(function() local t={} local n=World_GetNumEntities() "
            "for i=0,n-1 do local e=World_GetEntity(i) "
            "if e then local bp=Entity_GetBlueprint(e) "
            "local name=bp and BP_GetName(bp) or '' "
            "if string.find(name,'/buildings/') or string.find(name,'/mines/') then "
            "local id=Entity_GetGameID(e) or 0 "
            "local o=Entity_GetPlayerOwner(e) "
            "local oid=o and Player_GetID(o) or 0 "
            "local hp=Entity_GetHealth(e) or 0 "
            "local hpm=Entity_GetHealthMax(e) or 0 "
            "local pos=Entity_GetPosition(e) "
            "t[#t+1]=string.format('%d,%d,%.2f,%.2f,%.2f,%.2f,%.2f,%.2f,%s',"
            "id,oid,hp,hpm,pos.x or 0,pos.y or 0,pos.z or 0,0,name) "
            "end end end return table.concat(t,';') end)()";
        std::vector<ReplayEnhancerBuildingSnap> buildingSnaps;
        if (readSim(buildingExpr, buildings) && !buildings.empty()) {
            size_t start = 0;
            while (start < buildings.size()) {
                const size_t end = buildings.find(';', start);
                const std::string row = buildings.substr(start, end == std::string::npos ? std::string::npos : end - start);
                ReplayEnhancerBuildingSnap snap{};
                char blueprint[REPLAY_ENHANCER_MAX_BLUEPRINT]{};
                if (sscanf_s(row.c_str(), "%u,%u,%f,%f,%f,%f,%f,%u,%127[^,;]",
                             &snap.entity_id, &snap.owner_id, &snap.health, &snap.health_max,
                             &snap.x, &snap.y, &snap.z, &snap.flags,
                             blueprint, static_cast<unsigned>(sizeof(blueprint))) >= 8) {
                    if (blueprint[0] != '\0') {
                        const uint32_t hash = hashBlueprint(blueprint);
                        snap.blueprint_id = hash;
                        emitBlueprint(hash, blueprint);
                    }
                    buildingSnaps.push_back(snap);
                }
                if (end == std::string::npos) break;
                start = end + 1;
            }
        }
        if (!buildingSnaps.empty()) {
            ipcWriteBuildings(tick, buildingSnaps.data(), static_cast<uint32_t>(buildingSnaps.size()));
        }
    }
}

DWORD WINAPI shimThread(void*) {
    logLine("shim thread started");
    ipcInit();
    for (int attempt = 0; attempt < 600; ++attempt) {
        if (resolveExports() && installPollHook()) break;
        Sleep(100);
    }
    installFileHook();
    return 0;
}

} // namespace

void* simState() { return scarLuaState.load(); }

void* globalState() {
    return getGlobalState ? getGlobalState() : nullptr;
}

namespace {

// SEH-guarded raw calls. Kept free of C++ objects so MSVC allows __try.
bool guardedRunString(void* state, const char* code) {
    __try {
        return runString(state, code, false);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

bool guardedGetString(void* state, const char* name, char* buffer, unsigned int size) {
    __try {
        return getString(state, name, buffer, size);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

} // namespace

bool evalInState(void* luaConfig, const std::string& expression, bool scarWrapper,
                 std::string& value, std::string& error) {
    if (!luaConfig) { error = "no lua state"; return false; }
    if (!runString || !getString) { error = "lua exports unavailable"; return false; }
    // Scar_DoString only exists in the global Lua state. In the simulation
    // state it is nil, and calling it raises a fatal SCAR error that exits the
    // game. Always evaluate raw Lua there.
    const std::string code =
        "REPLAY_ENHANCER_Value=\"\";"
        "local ok,result=pcall(function() return " + expression + " end);"
        "if ok and result~=nil then REPLAY_ENHANCER_Value=tostring(result) end";
    const std::string invocation = (scarWrapper && luaConfig == globalState())
        ? scarInvocation(code) : code;
    if (!guardedRunString(luaConfig, invocation.c_str())) {
        error = "RunString failed";
        return false;
    }
    char buffer[4096]{};
    if (!guardedGetString(luaConfig, "REPLAY_ENHANCER_Value", buffer, sizeof(buffer))) {
        error = "GetString failed";
        return false;
    }
    value = buffer;
    return true;
}

void onGameFrame() {
    const uint64_t frame = frameCount.fetch_add(1) + 1;
    if (!resolveExports()) return;
    if (!installScarHook()) return;
    if (!scarLuaState.load()) return;

    if (frame - lastSampleFrame.load() >= 12) {
        lastSampleFrame.store(frame);
        lastTickFrame.store(frame);
        sampleState();
    } else if (frame - lastTickFrame.load() >= 4) {
        // Refresh the replay position every few frames so the overlay's
        // time-based pages (build order, production) do not lag behind the
        // game while the heavier snapshot runs at the 12-frame cadence.
        // 4 frames is well under the 8 Hz tick resolution at normal frame
        // rates and keeps the extra Lua read cheap on the game thread.
        lastTickFrame.store(frame);
        sampleTick();
    }

    // The probe is a diagnostic tool, not a runtime feature. Running it
    // periodically touched the global Lua state from the game thread and
    // destabilised the game after a couple of minutes, so it is disabled.
    (void)lastProbeFrame;
}

void startShim(HMODULE module) {
    wchar_t modulePath[MAX_PATH]{};
    GetModuleFileNameW(module, modulePath, MAX_PATH);
    const std::filesystem::path base = std::filesystem::path(modulePath).parent_path();
    probePath = base / L"replay_enhancer_probe.txt";
    logPath = base / L"replay_enhancer_shim.log";
    logLine("shim loaded");
    if (HANDLE thread = CreateThread(nullptr, 0, shimThread, nullptr, 0, nullptr)) {
        CloseHandle(thread);
    }
}

} // namespace ReplayEnhancer
