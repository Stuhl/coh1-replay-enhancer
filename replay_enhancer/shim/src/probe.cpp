#include "probe.h"
#include "shim.h"

#include <fstream>
#include <sstream>
#include <string>

namespace ReplayEnhancer {
namespace {

const char* kExpressions[] = {
    "World_GetGameTime()",
    "Game_CurrentSystemTime()",
    "Game_GetMode()",
    "Stats_TotalDuration()",
    "Game_GetRenderFrameCount()",
    "World_GetPlayerCount()",
    "Game_GetLocalPlayer() ~= nil",
    "World_IsGameOver()",
    "Taskbar_IsVisible()",
    "UI_IsTacticalMapShown()",
    "Misc_IsSelectionInputEnabled()",
    "Game_IsLetterboxed()",
    "Misc_AreDefaultCommandsEnabled()",
    "Player_GetResource(Game_GetLocalPlayer(), RT_Manpower)",
    "Player_GetResource(Game_GetLocalPlayer(), RT_Munition)",
    "Player_GetResource(Game_GetLocalPlayer(), RT_Fuel)",
    "Player_GetResource(Game_GetLocalPlayer(), RT_Command)",
    "Player_GetCurrentPopulation(Game_GetLocalPlayer(), CT_Personnel)",
    "Player_GetMaxPopulation(Game_GetLocalPlayer(), CT_Personnel)",
    "SGroup_CountSpawned(Player_GetSquads(Game_GetLocalPlayer()))",
    "Squad_GetHealthPercentage(SGroup_GetSpawnedSquadAt(Player_GetSquads(Game_GetLocalPlayer()),1))",
    "Squad_GetVeterancyRank(SGroup_GetSpawnedSquadAt(Player_GetSquads(Game_GetLocalPlayer()),1))",
    "Squad_GetGameID(SGroup_GetSpawnedSquadAt(Player_GetSquads(Game_GetLocalPlayer()),1))",
    "BP_GetName(Squad_GetBlueprint(SGroup_GetSpawnedSquadAt(Player_GetSquads(Game_GetLocalPlayer()),1)))",
    "World_GetPlayerAt(1) ~= nil",
    "Player_GetRaceName(World_GetPlayerAt(1))",
    "Game_GetReplayTime()",
    "Replay_GetTime()",
    "Game_GetPlaybackRate()",
    "Game_IsPaused()",
    "type(Scar_DoString)",
};

std::string formatResult(bool ok, const std::string& value, const std::string& error) {
    if (!ok) return "ERR(" + error + ")";
    if (value.empty()) return "<nil>";
    return value;
}

std::string probeOne(void* state, const std::string& expression) {
    std::string value, error;
    const bool ok = evalInState(state, expression, false, value, error);
    return formatResult(ok, value, error);
}

std::string enumerateGlobals(void* state) {
    std::string value, error;
    const std::string expr =
        "(function() local t={} for k,v in pairs(_G) do "
        "if type(k)=='string' and (string.find(k,'Time') or string.find(k,'Replay') "
        "or string.find(k,'Pause') or string.find(k,'Speed')) then t[#t+1]=k end end "
        "table.sort(t) return table.concat(t,',') end)()";
    if (!evalInState(state, expr, false, value, error)) return "ERR(" + error + ")";
    return value;
}

} // namespace

std::string runProbe() {
    void* sim = simState();
    void* global = globalState();
    std::ostringstream out;
    out << "Replay Enhancer probe\n";
    out << "sim_state=" << (sim ? "yes" : "no")
        << " global_state=" << (global ? "yes" : "no") << "\n";
    out << "sim==global: " << (sim == global ? "yes" : "no") << "\n";
    out << "sim_globals: " << enumerateGlobals(sim) << "\n";
    out << "global_globals: " << enumerateGlobals(global) << "\n\n";
    out << "expression | sim_raw | global_raw\n";
    for (const char* expression : kExpressions) {
        out << expression << " | "
            << probeOne(sim, expression) << " | "
            << probeOne(global, expression) << "\n";
    }
    return out.str();
}

void writeProbeReport(const std::string& report, const std::filesystem::path& path) {
    std::ofstream file(path, std::ios::binary | std::ios::trunc);
    if (file) file << report;
}

} // namespace ReplayEnhancer
