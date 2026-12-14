idf_component_register(SRCS "main.c" "lgtv.c" "lgtv_proto.c"
  PRIV_REQUIRES esp_websocket_client nvs_flash esp_wifi esp_netif esp_event esp_timer esp_driver_uart esp_driver_usb_serial_jtag lwip)

# cJSON left ESP-IDF in v6; it is not vendored either (see README.md). The early pass does not see CJSON_PATH.
if(NOT CMAKE_BUILD_EARLY_EXPANSION)
  if(NOT EXISTS "${CJSON_PATH}/cJSON.c")
    message(FATAL_ERROR "cJSON not found at '${CJSON_PATH}'. Clone it first, see README.md")
  endif()
  target_sources(${COMPONENT_LIB} PRIVATE "${CJSON_PATH}/cJSON.c")
  target_include_directories(${COMPONENT_LIB} PRIVATE "${CJSON_PATH}")
endif()
