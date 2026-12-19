cmake_minimum_required(VERSION 3.24)
project(replay_enhancer_shim LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")

if(NOT WIN32)
    message(FATAL_ERROR "Replay Enhancer shim requires Windows")
endif()
if(NOT CMAKE_SIZEOF_VOID_P EQUAL 4)
    message(FATAL_ERROR "Company of Heroes Relaunch is 32-bit; configure with -A Win32")
endif()

add_library(minhook STATIC
    vendor/minhook/src/buffer.c
    vendor/minhook/src/hook.c
    vendor/minhook/src/trampoline.c
    vendor/minhook/src/hde/hde32.c
)
target_include_directories(minhook PUBLIC vendor/minhook/include)

add_library(dsound SHARED
    src/proxy.cpp
    src/shim.cpp
    src/probe.cpp
    src/ipc.cpp
    src/dsound.def
)
set_target_properties(dsound PROPERTIES PREFIX "" OUTPUT_NAME "dsound")
target_include_directories(dsound PRIVATE src)
target_compile_definitions(dsound PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX)
target_compile_options(dsound PRIVATE /utf-8)
target_link_libraries(dsound PRIVATE minhook)
