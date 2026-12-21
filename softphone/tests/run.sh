#!/bin/sh
# Tests ohne Xcode (laufen auch unter Linux):
#   Tischtelefon-Bausteine (Swift); push-relay und telrise-Teil (Python, ../tests)
set -e
cd "$(dirname "$0")/.."
swiftc -o /tmp/deskphone_tests tests/DeskPhoneTests/main.swift \
  TelriseMac/DeskPhone/CiscoXML.swift TelriseMac/DeskPhone/DialogInfo.swift
/tmp/deskphone_tests
cd .. && python3 tests/test_relay.py && TELRISE_DEMO=true python3 tests/test_phoneapp.py
