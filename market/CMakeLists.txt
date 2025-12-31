cmake_minimum_required(VERSION 3.16)
project(hft-simulator LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Interface target to hold common options and includes
add_library(hft INTERFACE)
add_library(hft::hft ALIAS hft)

target_include_directories(hft INTERFACE
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)

if (MSVC)
  # High warning level and standard-conformance mode
  target_compile_options(hft INTERFACE /W4 /permissive-)
else()
  # Warnings and pedantic + conversion checks
  target_compile_options(hft INTERFACE -Wall -Wextra -Wconversion -pedantic)

  # AddressSanitizer in Debug builds
  target_compile_options(hft INTERFACE $<$<CONFIG:Debug>:-fsanitize=address -fno-omit-frame-pointer>)
  target_link_options(hft INTERFACE    $<$<CONFIG:Debug>:-fsanitize=address>)

  # On Apple systems compiled with Clang we must link against libc++ explicitly;
  # otherwise builds can fail with missing symbols such as __hash_memory.
  if(APPLE AND CMAKE_CXX_COMPILER_ID STREQUAL "Clang")
    target_compile_options(hft INTERFACE -stdlib=libc++)
    target_link_options(hft INTERFACE -stdlib=libc++)
  endif()
endif()

# Core sources
add_library(hft_core STATIC
  src/fifo_list.cpp
  src/candlesticks.cpp
  src/book.cpp
  src/engine.cpp
)
add_library(hft::core ALIAS hft_core)
target_link_libraries(hft_core PUBLIC hft::hft)

add_executable(main_sim src/main_sim.cpp)
target_link_libraries(main_sim PRIVATE hft::core)

# Standalone market process (long-running loop)
add_executable(market
  src/main.cpp
  src/ipc/communications_manager.cpp
  src/ipc/services/book_service.cpp
  src/ipc/services/directory_service.cpp
  src/ipc/services/candles_service.cpp
  src/ipc/services/order_service.cpp
  src/ipc/uds_server.cpp
  src/ipc/json_codec.cpp
)
target_include_directories(market PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
# Use header-only nlohmann/json from third-party/json
target_include_directories(market PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/third-party/json/single_include)
target_link_libraries(market PRIVATE hft::core)

# Candles test utility
add_executable(candles_test
  src/candles_test.cpp
  src/ipc/services/candles_service.cpp
)
target_link_libraries(candles_test PRIVATE hft::core)
target_include_directories(candles_test PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)
