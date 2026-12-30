#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
out=$1
ndk=$2
rev=c2e03f26442ab2e4b9e14c3919a85eede2f86d84
target=aarch64-linux-android
export PATH="$HOME/.cargo/bin:$PATH"
export RUSTUP_TOOLCHAIN=1.101.0
mkdir -p "$out/jniLibs/arm64-v8a" "$out/assets/tinyasr"
cd "$out"

# Codemagic images need not include Rust. Bootstrap only inside Gradle's
# disposable build directory, without changing the runner's PATH or profile.
if ! command -v rustup >/dev/null; then
    case "$(uname -sm)" in
        "Linux x86_64") host=x86_64-unknown-linux-gnu
            sha=dd881cd289f588cae10e098b675fe77e2dc66cba7246a2ef2381f33a0f363c13 ;;
        "Darwin arm64") host=aarch64-apple-darwin
            sha=217d1f3386b158fa54c14e234bf59b060abfb955d511e2603e94ace0467796f8 ;;
        "Darwin x86_64") host=x86_64-apple-darwin
            sha=f97e49b1b02ec47930267463c8f1167971e1cef8b664ef98eabb891cdd420d40 ;;
        *) echo "Install rustup to build TinyASR on this host" >&2 && exit 1 ;;
    esac
    export CARGO_HOME="$PWD/cargo" RUSTUP_HOME="$PWD/rustup"
    export PATH="$CARGO_HOME/bin:$PATH"
    if [[ ! -x "$CARGO_HOME/bin/rustup" ]]; then
        curl -fsSL --retry 3 "https://static.rust-lang.org/rustup/archive/1.29.4/$host/rustup-init" -o rustup-init
        echo "$sha  rustup-init" | shasum -a 256 -c -
        chmod +x rustup-init
        ./rustup-init -y --no-modify-path --default-toolchain none
    fi
fi
if ! rustup target list --installed --toolchain "$RUSTUP_TOOLCHAIN" 2>/dev/null | grep -qx "$target"; then
    rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal --target "$target" --no-self-update
fi

# Fetch only source. The upstream models directory alone exceeds 1 GiB.
if [[ ! -d "source-$rev" ]]; then
    tmp=$(mktemp -d "$PWD/fetch.XXXXXX")
    git init -q "$tmp"
    git -C "$tmp" remote add origin https://github.com/dkaraush/tinyasr.git
    git -C "$tmp" fetch --depth=1 --filter=blob:none origin "$rev"
    git -C "$tmp" checkout "$rev" -- Cargo.toml src include LICENSE
    mv "$tmp" "source-$rev"
fi
cd "source-$rev"
git checkout "$rev" -- src/vad.rs
git apply "$here/silero.patch"
cp LICENSE ../assets/tinyasr/LICENSE
if [[ "$ndk" == host ]]; then
    cargo build --offline --release --features c-api
    clang -dynamiclib -Iinclude "$here/cores.c" -Wl,-force_load,target/release/libtinyasr.a -o ../libtinyasr.dylib
    exit
fi
cargo build --offline --target "$target" --release --features c-api
cc="$ndk/toolchains/llvm/prebuilt/$(uname -s | tr '[:upper:]' '[:lower:]')-x86_64/bin/aarch64-linux-android29-clang"
"$cc" -shared -O2 -Iinclude "$here/cores.c" -Wl,-z,max-page-size=16384,-z,defs,-soname,libtinyasr.so \
    -Wl,--whole-archive "target/$target/release/libtinyasr.a" -Wl,--no-whole-archive \
    -Wl,--gc-sections,--version-script="$here/exports.map" -ldl -llog -lm -o ../jniLibs/arm64-v8a/libtinyasr.so
