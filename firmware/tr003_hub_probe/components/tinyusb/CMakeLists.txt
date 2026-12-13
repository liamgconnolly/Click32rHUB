# The early requirements pass does not see cache variables such as TINYUSB_PATH
if(CMAKE_BUILD_EARLY_EXPANSION)
  idf_component_register(PRIV_REQUIRES esp_mm)
  return()
endif()

if(NOT EXISTS "${TINYUSB_PATH}/src/tusb.h")
  message(FATAL_ERROR "TinyUSB not found at '${TINYUSB_PATH}'. Clone it first, see README.md")
endif()

include(${TINYUSB_PATH}/src/CMakeLists.txt)
tinyusb_sources_get(srcs)
list(APPEND srcs
  ${TINYUSB_PATH}/src/portable/synopsys/dwc2/hcd_dwc2.c
  ${TINYUSB_PATH}/src/portable/synopsys/dwc2/dwc2_common.c)

idf_component_register(SRCS ${srcs}
  INCLUDE_DIRS . ${TINYUSB_PATH}/src
  PRIV_REQUIRES esp_mm)

target_compile_definitions(${COMPONENT_LIB} PUBLIC
  CFG_TUSB_MCU=OPT_MCU_ESP32S3
  CFG_TUSB_OS=OPT_OS_FREERTOS
  SINGLE_MODULE=${SINGLE_MODULE})
