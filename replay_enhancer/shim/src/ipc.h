#pragma once

#include <windows.h>
#include <cstdint>
#include <string>

#include "../../shared/replay_enhancer_ipc.h"

namespace ReplayEnhancer {

// Creates the shared-memory control block + ring and named events.
bool ipcInit();

// Releases IPC resources.
void ipcShutdown();

// Returns the control block (null when IPC is unavailable).
ReplayEnhancerControl* ipcControl();

// Appends one record to the ring. Thread-safe (single writer).
void ipcWriteRecord(uint32_t type, uint32_t tick, const void* payload, uint32_t size);

// Convenience: writes a snapshot record from the given arrays.
void ipcWriteSnapshot(uint32_t tick, const ReplayEnhancerPlayerSnap* players, uint32_t playerCount,
                      const ReplayEnhancerSquadSnap* squads, uint32_t squadCount);

// Writes a strategic point ownership snapshot (EV_POINTS).
void ipcWritePoints(uint32_t tick, const ReplayEnhancerPointSnap* points, uint32_t count);

// Writes a player-owned entity snapshot (EV_BUILDINGS).
void ipcWriteBuildings(uint32_t tick, const ReplayEnhancerBuildingSnap* buildings, uint32_t count);

// Sets the replay path in the control block.
void ipcSetReplayPath(const std::wstring& path);

// Signals the session event.
void ipcSignalSession();

} // namespace ReplayEnhancer
