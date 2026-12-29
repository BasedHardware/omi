# The plugin targets Armv8.2+FP16 even on Armv8.0 devices. That emitted an
# unconditional LDADDAL in ggml. Let the NDK select atomics at runtime.
if(ANDROID_ABI STREQUAL "arm64-v8a")
    set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
    function(omi_whisper_arm64)
        get_target_property(options whisper COMPILE_OPTIONS)
        list(TRANSFORM options REPLACE "^-march=.*$" "-march=armv8-a")
        set_property(TARGET whisper PROPERTY COMPILE_OPTIONS "${options}")

        # Per-source options can override the target. Check the generated
        # commands for this ABI and build directory before compiling either target.
        add_custom_target(omi_check_whisper_arm64
            COMMAND python3 "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../scripts/test_whisper_arm64.py"
                    "${CMAKE_BINARY_DIR}/compile_commands.json"
            VERBATIM)
        add_dependencies(whisper omi_check_whisper_arm64)
        add_dependencies(whisper_flutter omi_check_whisper_arm64)
    endfunction()
    # CMAKE_PROJECT_INCLUDE runs before the plugin creates its whisper target.
    cmake_language(DEFER CALL omi_whisper_arm64)
endif()
