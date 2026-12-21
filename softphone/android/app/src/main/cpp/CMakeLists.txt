# libtelrisesip_jni.so: JNI-Brücke zur statischen SIP-Schicht (third_party/build-android.sh).
# Vorher für jede ABI bauen:  zsh softphone/third_party/build-android.sh   (ABI=... für weitere)
cmake_minimum_required(VERSION 3.22)
project(telrisesip_jni C)

set(TP "${CMAKE_CURRENT_SOURCE_DIR}/../../../../../third_party")
set(TELRISESIP_LIB "${TP}/build/android/${ANDROID_ABI}/libtelrisesip.a")
if(NOT EXISTS "${TELRISESIP_LIB}")
  message(FATAL_ERROR "libtelrisesip.a fehlt für ${ANDROID_ABI}: zuerst third_party/build-android.sh ausführen")
endif()

add_library(telrisesip_jni SHARED telrisesip_jni.c)
target_include_directories(telrisesip_jni PRIVATE "${TP}/telrisesip")
target_compile_options(telrisesip_jni PRIVATE -Wall -Wno-unused-parameter)

# Die Objekte der statischen Bibliothek müssen vollständig ins Gemeinsame Objekt
target_link_libraries(telrisesip_jni PRIVATE
  -Wl,--whole-archive "${TELRISESIP_LIB}" -Wl,--no-whole-archive
  OpenSLES mediandk log android z m dl)

# Android 15+ mit 16-KB-Seiten: LOAD-Segmente auf 16 KB ausrichten (NDK 27 setzt das noch nicht selbst)
target_link_options(telrisesip_jni PRIVATE "-Wl,-z,max-page-size=16384" "-Wl,-z,common-page-size=16384")
