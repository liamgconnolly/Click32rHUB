cmake_minimum_required(VERSION 3.22)

# TinyUSB is not vendored: clone it next to this file (see README.md) or pass -DTINYUSB_PATH=...
set(TINYUSB_PATH "${CMAKE_CURRENT_LIST_DIR}/tinyusb" CACHE PATH "TinyUSB checkout")
# 1 = no hub driver at all, for one module plugged straight into the Nano (fault isolation)
set(SINGLE_MODULE 0 CACHE STRING "Single module build")

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(tr003_hub_probe)
