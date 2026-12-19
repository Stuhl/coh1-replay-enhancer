#pragma once

// Replay Enhancer shared-memory contract between the 32-bit in-game shim and the
// 64-bit app. Keep this header C-compatible: the app mirrors these layouts
// in C# with explicit StructLayout / FieldOffset.

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define REPLAY_ENHANCER_ABI 2u
#define REPLAY_ENHANCER_RING_SIZE (8u * 1024u * 1024u)
#define REPLAY_ENHANCER_MAX_PATH 260u

// Status bitmask in ReplayEnhancerControl.status.
enum ReplayEnhancerStatus : uint32_t {
    REPLAY_ENHANCER_STATUS_ATTACHED      = 1u << 0,
    REPLAY_ENHANCER_STATUS_HOOKS_OK      = 1u << 1,
    REPLAY_ENHANCER_STATUS_REPLAY_ACTIVE = 1u << 2,
    REPLAY_ENHANCER_STATUS_PAUSED        = 1u << 3,
    REPLAY_ENHANCER_STATUS_ENDED         = 1u << 4,
    REPLAY_ENHANCER_STATUS_SIM_STATE     = 1u << 5,
};

// Record types in the ring.
enum ReplayEnhancerRecType : uint32_t {
    EV_SESSION_START = 1,
    EV_SESSION_END   = 2,
    EV_REPLAY_STATE  = 3,
    EV_SNAPSHOT      = 4,
    EV_SQUAD_SPAWN   = 5,
    EV_SQUAD_DEATH   = 6,
    EV_DAMAGE        = 7,
    EV_RESOURCE      = 8,
    EV_COMMAND       = 9,
    EV_UPGRADE       = 10,
    EV_BLUEPRINT     = 11,
    EV_POINTS        = 12,
    EV_BUILDINGS     = 13,
};

// Fixed-size control block, single writer (shim), polled by the app.
// Layout is explicit: do not reorder without bumping REPLAY_ENHANCER_ABI.
#pragma pack(push, 8)
typedef struct ReplayEnhancerControl {
    uint32_t abi;                 // REPLAY_ENHANCER_ABI
    uint32_t struct_size;         // sizeof(ReplayEnhancerControl)
    uint64_t shim_git;            // shim build id
    uint64_t profile_hash;        // build profile hash
    uint32_t game_build;          // PE timestamp / build id
    uint32_t status;              // ReplayEnhancerStatus bitmask
    uint32_t error_code;          // last error
    uint32_t error_hook;          // hook id that failed
    uint32_t tick;                // sim tick (8 Hz)
    uint32_t session_seq;         // increments on every replay session
    uint32_t tick_ms;             // GetTickCount at last tick
    uint32_t replay_path_len;     // wchar count in replay_path
    wchar_t  replay_path[REPLAY_ENHANCER_MAX_PATH];
    uint32_t ring_write;          // total bytes written (monotonic)
    uint32_t ring_seq;            // total records written (monotonic)
    uint32_t ring_read_hint;      // app's last read total (diagnostic)
    uint32_t frame_count;         // game-thread frames observed
    uint32_t sim_time_ms;         // raw sim time if available
    uint32_t flags;               // reserved
} ReplayEnhancerControl;
#pragma pack(pop)

// Record header at the start of every ring record.
#pragma pack(push, 4)
typedef struct ReplayEnhancerRecHdr {
    uint32_t type;   // ReplayEnhancerRecType
    uint32_t size;   // payload bytes following this header
    uint32_t tick;   // sim tick
    uint32_t seq;    // monotonic record sequence
} ReplayEnhancerRecHdr;
#pragma pack(pop)

// Snapshot payload (EV_SNAPSHOT), 10 Hz.
// Followed by player_count ReplayEnhancerPlayerSnap and squad_count ReplayEnhancerSquadSnap.
#pragma pack(push, 4)
typedef struct ReplayEnhancerPlayerSnap {
    uint32_t player_id;
    float    manpower;
    float    munitions;
    float    fuel;
    float    pop;
    float    pop_cap;
    float    command_points;
    float    victory_points;
    uint32_t flags;
} ReplayEnhancerPlayerSnap;

typedef struct ReplayEnhancerSquadSnap {
    uint32_t runtime_id;
    uint32_t blueprint_id;
    uint32_t owner_id;
    float    x, y, z;
    float    health_fraction;
    uint32_t veterancy;
    uint32_t flags;
} ReplayEnhancerSquadSnap;

typedef struct ReplayEnhancerSnapshot {
    uint32_t player_count;
    uint32_t squad_count;
    uint32_t tick;
    uint32_t flags;
} ReplayEnhancerSnapshot;

// Blueprint name record (EV_BLUEPRINT): maps a stable 31-bit hash of the
// blueprint path to its name. Emitted once per new blueprint.
#define REPLAY_ENHANCER_MAX_BLUEPRINT 128u
typedef struct ReplayEnhancerBlueprint {
    uint32_t hash;
    char     name[REPLAY_ENHANCER_MAX_BLUEPRINT];
} ReplayEnhancerBlueprint;

// Strategic point ownership snapshot (EV_POINTS).
// Followed by count ReplayEnhancerPointSnap entries.
typedef struct ReplayEnhancerPointsHdr {
    uint32_t count;
    uint32_t tick;
} ReplayEnhancerPointsHdr;

typedef struct ReplayEnhancerPointSnap {
    uint32_t entity_id;   // Entity_GetGameID, matches replay capture point IDs
    uint32_t owner_id;    // Player_GetID of the owner, 0 = neutral
    uint32_t flags;
} ReplayEnhancerPointSnap;

// Player-owned world entities (EV_BUILDINGS). The replay only records building
// placement orders, not construction progress or completion, so the production
// panel reads live health from the simulation to know whether a building is
// still under construction, finished, or gone.
typedef struct ReplayEnhancerBuildingsHdr {
    uint32_t count;
    uint32_t tick;
} ReplayEnhancerBuildingsHdr;

typedef struct ReplayEnhancerBuildingSnap {
    uint32_t entity_id;    // Entity_GetGameID
    uint32_t owner_id;     // Player_GetID of the owner
    uint32_t blueprint_id; // hash of the blueprint path (see EV_BLUEPRINT)
    float    health;       // Entity_GetHealth
    float    health_max;   // Entity_GetHealthMax
    float    x, y, z;      // Entity_GetPosition
    uint32_t flags;
} ReplayEnhancerBuildingSnap;
#pragma pack(pop)

#ifdef __cplusplus
}
#endif
