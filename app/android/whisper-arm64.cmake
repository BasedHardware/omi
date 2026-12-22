# The plugin targets Armv8.2+FP16 even on Armv8.0 devices. That emitted an
# unconditional LDADDAL in ggml. Let the NDK select atomics at runtime.
if(ANDROID_ABI STREQUAL "arm64-v8a")
    function(omi_whisper_arm64)
        get_target_property(options whisper COMPILE_OPTIONS)
        list(TRANSFORM options REPLACE "^-march=.*$" "-march=armv8-a")
        set_property(TARGET whisper PROPERTY COMPILE_OPTIONS "${options}")
    endfunction()
    # CMAKE_PROJECT_INCLUDE runs before the plugin creates its whisper target.
    cmake_language(DEFER CALL omi_whisper_arm64)
endif()
