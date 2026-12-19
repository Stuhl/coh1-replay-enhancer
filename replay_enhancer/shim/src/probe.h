#pragma once

#include <filesystem>
#include <string>

namespace ReplayEnhancer {

// Runs the probe suite against the captured states and returns a report.
std::string runProbe();

// Writes the report to the given path (truncating).
void writeProbeReport(const std::string& report, const std::filesystem::path& path);

} // namespace ReplayEnhancer
