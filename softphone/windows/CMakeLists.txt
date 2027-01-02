# Telrise Softphone für Windows – Win32-App (Infobereich + Anruf-Fenster) über baresip/telrisesip.
# Gebaut von build.ps1: Abhängigkeiten (libre, baresip, opus, libg722) liegen in TELRISE_DEPS, OpenSSL über vcpkg.
cmake_minimum_required(VERSION 3.20)
project(TelriseWin C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_C_STANDARD 11)

set(TELRISE_DEPS "${CMAKE_CURRENT_SOURCE_DIR}/build/deps" CACHE PATH "Abhängigkeiten aus build.ps1")
set(TELRISE_BUILD_NUMBER "0" CACHE STRING "Build-Nummer (Anzahl der Commits)")
set(TELRISE_BUILD_HASH "dev" CACHE STRING "Commit")
set(TP "${CMAKE_CURRENT_SOURCE_DIR}/../third_party")

# OpenSSL statisch (vcpkg x64-windows-static)
set(OPENSSL_USE_STATIC_LIBS ON)
set(OPENSSL_MSVC_STATIC_RT ON)
find_package(OpenSSL REQUIRED)

# Dieselben Definitionen wie libre (sonst passen z.B. struct sa / mbuf nicht zusammen) – wie build.sh
find_package(re CONFIG REQUIRED HINTS ${TP}/src/re/cmake)

set(PRE "${TELRISE_DEPS}/prefix")
find_library(RE_LIB NAMES re-static re PATHS "${PRE}/lib" NO_DEFAULT_PATH REQUIRED)
find_library(OPUS_LIB NAMES opus PATHS "${PRE}/lib" NO_DEFAULT_PATH REQUIRED)
find_library(G722_LIB NAMES g722 PATHS "${PRE}/lib" NO_DEFAULT_PATH REQUIRED)
find_library(BARESIP_LIB NAMES libbaresip PATHS "${TELRISE_DEPS}/baresip" NO_DEFAULT_PATH REQUIRED)
# Module (g711, libg722, opus, srtp, wasapi) sind OBJECT-Bibliotheken von baresip
file(GLOB_RECURSE MODULE_OBJS "${TELRISE_DEPS}/baresip/modules/*.obj")
if(NOT MODULE_OBJS)
  message(FATAL_ERROR "Keine baresip-Module unter ${TELRISE_DEPS}/baresip/modules – build.ps1 -Deps")
endif()

# Video: Kamera und H.264 über Media Foundation (telrisevideo_win.cpp). Mit -DTELRISE_VIDEO=OFF die Fassung ohne Video.
option(TELRISE_VIDEO "Video über Media Foundation" ON)
if(TELRISE_VIDEO)
  set(TELRISE_VIDEO_SRC ${TP}/telrisesip/telrisevideo_win.cpp)
  set(TELRISE_VIDEO_LIBS mfplat mfreadwrite mf mfuuid wmcodecdspuuid)
else()
  set(TELRISE_VIDEO_SRC ${TP}/telrisesip/telrisevideo_stub.c)
  set(TELRISE_VIDEO_LIBS)
endif()

add_executable(Telrise WIN32
  src/main.cpp
  src/app.cpp
  src/settings.cpp
  src/sprache.cpp
  src/http.cpp
  src/json.cpp
  src/sip.cpp
  src/ui_toast.cpp
  src/ui_dialpad.cpp
  src/ui_history.cpp
  src/ui_kollegen.cpp
  src/ui_chat.cpp
  src/ui_settings.cpp
  src/ui_log.cpp
  src/ui_lizenzen.cpp
  src/audio_devices.cpp
  src/ui_video.cpp
  src/ui_markieren.cpp
  src/ui_media.cpp
  src/recording.cpp
  src/deskphone.cpp
  src/tastatur.cpp
  src/contacts.cpp
  res/app.rc
  ${TP}/telrisesip/telrisesip.c
  ${TELRISE_VIDEO_SRC}
  ${MODULE_OBJS}
)

set_source_files_properties(${TP}/telrisesip/telrisesip.c ${TELRISE_VIDEO_SRC} PROPERTIES
  COMPILE_DEFINITIONS "${RE_DEFINITIONS}")
target_include_directories(Telrise PRIVATE
  src
  ${TP}/telrisesip
  ${PRE}/include/re
  ${PRE}/include
  ${TP}/src/baresip/include)

target_compile_definitions(Telrise PRIVATE
  UNICODE _UNICODE NOMINMAX WIN32_LEAN_AND_MEAN _CRT_SECURE_NO_WARNINGS
  TELRISE_BUILD_NUMBER="${TELRISE_BUILD_NUMBER}" TELRISE_BUILD_HASH="${TELRISE_BUILD_HASH}")
if(MSVC)
  target_compile_options(Telrise PRIVATE $<$<COMPILE_LANGUAGE:CXX>:/utf-8 /W3 /EHsc> $<$<COMPILE_LANGUAGE:C>:/utf-8>)
  # eingebettetes Manifest kommt aus res/app.manifest (app.rc)
  target_link_options(Telrise PRIVATE /MANIFEST:NO)
elseif(MINGW)
  # build-docker.sh: wWinMain, alles statisch (keine DLLs von GCC neben der App)
  target_link_options(Telrise PRIVATE -municode -static)
endif()

target_link_libraries(Telrise PRIVATE
  ${BARESIP_LIB} ${RE_LIB} ${OPUS_LIB} ${G722_LIB}
  OpenSSL::SSL OpenSSL::Crypto
  qwave iphlpapi wsock32 ws2_32 dbghelp winmm gdi32 crypt32 strmiids ole32 oleaut32
  winhttp bcrypt comctl32 comdlg32 gdiplus shell32 shlwapi uxtheme dwmapi advapi32 user32 hid setupapi rpcrt4 avrt ksuser ${TELRISE_VIDEO_LIBS})

# Wurzelzertifikate für TLS zum SIP-Gateway (dieselbe Liste wie iOS/Mac)
add_custom_command(TARGET Telrise POST_BUILD
  COMMAND ${CMAKE_COMMAND} -E copy_if_different
          "${CMAKE_CURRENT_SOURCE_DIR}/../Telrise/Core/cacert.pem" "$<TARGET_FILE_DIR:Telrise>/cacert.pem")
