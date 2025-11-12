cmake_minimum_required(VERSION 3.16)

# Top-level workspace for hft-simulator
project(hft_workspace LANGUAGES CXX)

# Global defaults (subdirs can override if needed)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Options to toggle components as the workspace grows
option(BUILD_MARKET "Build the market component" ON)

if(BUILD_MARKET)
  add_subdirectory(market)
endif()

