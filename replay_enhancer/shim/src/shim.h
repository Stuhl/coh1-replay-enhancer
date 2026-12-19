#pragma once

#include <windows.h>
#include <string>

namespace ReplayEnhancer {

// Starts the shim worker thread. Called from DllMain.
void startShim(HMODULE module);

// Called on the game thread once per engine input poll.
void onGameFrame();

// Captured simulation LuaConfig pointer (from Scar::GetState), or null.
void* simState();

// Global LuaConfig pointer (from GlobalLua::GetState), or null.
void* globalState();

// Evaluates a Lua expression in the given LuaConfig state.
// When scarWrapper is true the code is wrapped in Scar_DoString([==[...]==]).
bool evalInState(void* luaConfig, const std::string& expression, bool scarWrapper,
                 std::string& value, std::string& error);

} // namespace ReplayEnhancer
