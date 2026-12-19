#include "ipc.h"

#include <atomic>
#include <cstring>
#include <mutex>
#include <string>

// Layout contract with the C# app (Ipc.cs). If these fail, bump REPLAY_ENHANCER_ABI
// and update both sides together.
static_assert(sizeof(ReplayEnhancerControl) == 600, "ReplayEnhancerControl layout changed");
static_assert(sizeof(ReplayEnhancerRecHdr) == 16, "ReplayEnhancerRecHdr layout changed");
static_assert(sizeof(ReplayEnhancerPlayerSnap) == 36, "ReplayEnhancerPlayerSnap layout changed");
static_assert(sizeof(ReplayEnhancerSquadSnap) == 36, "ReplayEnhancerSquadSnap layout changed");
static_assert(sizeof(ReplayEnhancerSnapshot) == 16, "ReplayEnhancerSnapshot layout changed");
static_assert(sizeof(ReplayEnhancerPointsHdr) == 8, "ReplayEnhancerPointsHdr layout changed");
static_assert(sizeof(ReplayEnhancerPointSnap) == 12, "ReplayEnhancerPointSnap layout changed");
static_assert(sizeof(ReplayEnhancerBuildingsHdr) == 8, "ReplayEnhancerBuildingsHdr layout changed");
static_assert(sizeof(ReplayEnhancerBuildingSnap) == 36, "ReplayEnhancerBuildingSnap layout changed");

namespace ReplayEnhancer {
namespace {

HANDLE mappingHandle{};
HANDLE sessionEvent{};
HANDLE heartbeatEvent{};
ReplayEnhancerControl* control{};
uint8_t* ring{};
std::mutex writeMutex;
std::atomic<uint32_t> writeTotal{0};
std::atomic<uint32_t> recordSeq{0};

std::wstring objectName(const wchar_t* suffix) {
    wchar_t buffer[128]{};
    swprintf_s(buffer, L"Local\\replay_enhancer.%lu.%s", GetCurrentProcessId(), suffix);
    return buffer;
}

} // namespace

bool ipcInit() {
    if (control) return true;
    const std::wstring name = objectName(L"shm");
    const size_t total = sizeof(ReplayEnhancerControl) + REPLAY_ENHANCER_RING_SIZE;
    mappingHandle = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE,
                                       0, static_cast<DWORD>(total), name.c_str());
    if (!mappingHandle) return false;
    void* view = MapViewOfFile(mappingHandle, FILE_MAP_ALL_ACCESS, 0, 0, total);
    if (!view) {
        CloseHandle(mappingHandle);
        mappingHandle = nullptr;
        return false;
    }
    control = static_cast<ReplayEnhancerControl*>(view);
    ring = static_cast<uint8_t*>(view) + sizeof(ReplayEnhancerControl);
    std::memset(control, 0, sizeof(ReplayEnhancerControl));
    control->abi = REPLAY_ENHANCER_ABI;
    control->struct_size = sizeof(ReplayEnhancerControl);
    control->status = REPLAY_ENHANCER_STATUS_ATTACHED;
    sessionEvent = CreateEventW(nullptr, FALSE, FALSE, objectName(L"session").c_str());
    heartbeatEvent = CreateEventW(nullptr, FALSE, FALSE, objectName(L"heartbeat").c_str());
    return true;
}

void ipcShutdown() {
    if (control) {
        UnmapViewOfFile(control);
        control = nullptr;
        ring = nullptr;
    }
    if (mappingHandle) { CloseHandle(mappingHandle); mappingHandle = nullptr; }
    if (sessionEvent) { CloseHandle(sessionEvent); sessionEvent = nullptr; }
    if (heartbeatEvent) { CloseHandle(heartbeatEvent); heartbeatEvent = nullptr; }
}

ReplayEnhancerControl* ipcControl() { return control; }

void ipcWriteRecord(uint32_t type, uint32_t tick, const void* payload, uint32_t size) {
    if (!control || !ring) return;
    if (size > REPLAY_ENHANCER_RING_SIZE / 4) return;
    std::lock_guard<std::mutex> lock(writeMutex);
    const uint32_t total = writeTotal.load();
    const uint32_t seq = recordSeq.fetch_add(1) + 1;
    const uint32_t recordSize = static_cast<uint32_t>(sizeof(ReplayEnhancerRecHdr)) + size;
    const uint32_t offset = total % REPLAY_ENHANCER_RING_SIZE;
    // If the record would wrap the ring, pad to the end so records stay contiguous.
    uint32_t writeOffset = offset;
    uint32_t advance = recordSize;
    if (offset + recordSize > REPLAY_ENHANCER_RING_SIZE) {
        writeOffset = 0;
        advance = recordSize + (REPLAY_ENHANCER_RING_SIZE - offset);
    }
    ReplayEnhancerRecHdr header{type, size, tick, seq};
    std::memcpy(ring + writeOffset, &header, sizeof(header));
    if (size && payload) std::memcpy(ring + writeOffset + sizeof(header), payload, size);
    const uint32_t newTotal = total + advance;
    writeTotal.store(newTotal);
    control->ring_write = newTotal;
    control->ring_seq = seq;
}

void ipcWriteSnapshot(uint32_t tick, const ReplayEnhancerPlayerSnap* players, uint32_t playerCount,
                      const ReplayEnhancerSquadSnap* squads, uint32_t squadCount) {
    const uint32_t size = static_cast<uint32_t>(
        sizeof(ReplayEnhancerSnapshot) + playerCount * sizeof(ReplayEnhancerPlayerSnap) +
        squadCount * sizeof(ReplayEnhancerSquadSnap));
    std::string buffer(size, '\0');
    auto* snap = reinterpret_cast<ReplayEnhancerSnapshot*>(buffer.data());
    snap->player_count = playerCount;
    snap->squad_count = squadCount;
    snap->tick = tick;
    snap->flags = 0;
    uint8_t* cursor = reinterpret_cast<uint8_t*>(buffer.data()) + sizeof(ReplayEnhancerSnapshot);
    if (playerCount && players) {
        std::memcpy(cursor, players, playerCount * sizeof(ReplayEnhancerPlayerSnap));
        cursor += playerCount * sizeof(ReplayEnhancerPlayerSnap);
    }
    if (squadCount && squads) {
        std::memcpy(cursor, squads, squadCount * sizeof(ReplayEnhancerSquadSnap));
    }
    ipcWriteRecord(EV_SNAPSHOT, tick, buffer.data(), size);
}

void ipcWritePoints(uint32_t tick, const ReplayEnhancerPointSnap* points, uint32_t count) {
    const uint32_t size = static_cast<uint32_t>(
        sizeof(ReplayEnhancerPointsHdr) + count * sizeof(ReplayEnhancerPointSnap));
    std::string buffer(size, '\0');
    auto* hdr = reinterpret_cast<ReplayEnhancerPointsHdr*>(buffer.data());
    hdr->count = count;
    hdr->tick = tick;
    if (count && points) {
        std::memcpy(buffer.data() + sizeof(ReplayEnhancerPointsHdr), points,
                    count * sizeof(ReplayEnhancerPointSnap));
    }
    ipcWriteRecord(EV_POINTS, tick, buffer.data(), size);
}

void ipcWriteBuildings(uint32_t tick, const ReplayEnhancerBuildingSnap* buildings, uint32_t count) {
    const uint32_t size = static_cast<uint32_t>(
        sizeof(ReplayEnhancerBuildingsHdr) + count * sizeof(ReplayEnhancerBuildingSnap));
    std::string buffer(size, '\0');
    auto* hdr = reinterpret_cast<ReplayEnhancerBuildingsHdr*>(buffer.data());
    hdr->count = count;
    hdr->tick = tick;
    if (count && buildings) {
        std::memcpy(buffer.data() + sizeof(ReplayEnhancerBuildingsHdr), buildings,
                    count * sizeof(ReplayEnhancerBuildingSnap));
    }
    ipcWriteRecord(EV_BUILDINGS, tick, buffer.data(), size);
}

void ipcSetReplayPath(const std::wstring& path) {
    if (!control) return;
    const size_t count = path.size() < REPLAY_ENHANCER_MAX_PATH - 1 ? path.size() : REPLAY_ENHANCER_MAX_PATH - 1;
    std::memcpy(control->replay_path, path.c_str(), count * sizeof(wchar_t));
    control->replay_path[count] = L'\0';
    control->replay_path_len = static_cast<uint32_t>(count);
}

void ipcSignalSession() {
    if (sessionEvent) SetEvent(sessionEvent);
}

} // namespace ReplayEnhancer
