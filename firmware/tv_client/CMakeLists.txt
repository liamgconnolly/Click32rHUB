cmake_minimum_required(VERSION 3.22)

# esp_websocket_client and cJSON are not vendored: clone them next to this file (see README.md)
# or pass -DESP_PROTOCOLS_PATH=... / -DCJSON_PATH=...
set(ESP_PROTOCOLS_PATH "${CMAKE_CURRENT_LIST_DIR}/esp-protocols" CACHE PATH "esp-protocols checkout")
set(CJSON_PATH "${CMAKE_CURRENT_LIST_DIR}/cJSON" CACHE PATH "cJSON checkout")
set(EXTRA_COMPONENT_DIRS "${ESP_PROTOCOLS_PATH}/components/esp_websocket_client")

include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(tv_client)
