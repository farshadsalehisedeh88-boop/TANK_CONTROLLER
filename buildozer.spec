[app]
title = Tank Controller
package.name = tankcontroller
package.domain = org.example

source.dir = .
source.include_exts = py,png,jpg,kv,atlas,ttf
source.exclude_dirs = bin

version = 1.4

requirements = python3,kivy==2.2.1,requests,urllib3,idna,charset-normalizer,certifi,pyjnius,arabic_reshaper,python-bidi

orientation = landscape
fullscreen = 1

android.permissions = INTERNET,ACCESS_NETWORK_STATE,RECORD_AUDIO
android.extra_manifest_xml = ./extra_manifest.xml
android.extra_manifest_application_arguments = ./application-attributes.xml

android.api = 33
android.minapi = 24
android.archs = arm64-v8a, armeabi-v7a
android.accept_sdk_license = True

[buildozer]
log_level = 2
warn_on_root = 0
