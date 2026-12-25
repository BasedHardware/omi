#!/bin/bash
# Shared, side-effect-free primitives for prepare-agent-runtime.sh's local cache.
# This file is sourced by production code and its hermetic shell tests.

arc_sha256_stream() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 | awk '{print $1}'
  else
    sha256sum | awk '{print $1}'
  fi
}

arc_sha256_file() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    sha256sum "$1" | awk '{print $1}'
  fi
}

arc_file_matches_sha256() {
  local file="$1"
  local expected="$2"
  [ -f "$file" ] || return 1
  [ "$(arc_sha256_file "$file")" = "$expected" ]
}

arc_restore_verified_cache_file() {
  local cache_file="$1"
  local expected="$2"
  local destination="$3"
  arc_file_matches_sha256 "$cache_file" "$expected" || return 1
  cp -f "$cache_file" "$destination"
  arc_file_matches_sha256 "$destination" "$expected"
}

# Hash names, kinds, permission modes, symlink destinations, and file contents
# deterministically. Input callers exclude working node_modules; output callers
# intentionally include the complete prepared trees copied into the app bundle.
arc_hash_paths() {
  python3 - "$@" <<'PY' | arc_sha256_stream
import hashlib
import os
import sys

for raw in sys.argv[1:]:
    path = os.path.abspath(raw)
    if not os.path.lexists(path):
        print(f"missing\0{path}\0")
        continue
    roots = [path]
    if os.path.isdir(path) and not os.path.islink(path):
        roots = []
        for current, dirs, files in os.walk(path):
            dirs.sort()
            files.sort()
            roots.append(current)
            roots.extend(os.path.join(current, name) for name in files)
            roots.extend(os.path.join(current, name) for name in dirs if os.path.islink(os.path.join(current, name)))
    for entry in roots:
        relative = entry
        mode = os.lstat(entry).st_mode & 0o7777
        if os.path.islink(entry):
            print(f"link\0{relative}\0{mode:o}\0{os.readlink(entry)}\0")
        elif os.path.isfile(entry):
            digest = hashlib.sha256()
            with open(entry, "rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            print(f"file\0{relative}\0{mode:o}\0{digest.hexdigest()}\0")
        elif os.path.isdir(entry):
            print(f"dir\0{relative}\0{mode:o}\0")
PY
}

arc_stamp_field() {
  local stamp="$1"
  local field="$2"
  [ -f "$stamp" ] || return 1
  sed -n "s/^${field}=//p" "$stamp" | head -1
}

arc_cache_status() {
  local stamp="$1"
  local expected_key="$2"
  local expected_output_digest="$3"
  local stamped_key stamped_output_digest
  stamped_key="$(arc_stamp_field "$stamp" key || true)"
  stamped_output_digest="$(arc_stamp_field "$stamp" output_digest || true)"
  [ "$stamped_key" = "$expected_key" ] || return 1
  [ "$stamped_output_digest" = "$expected_output_digest" ] || return 1
}

arc_cache_policy() {
  local ci_value="${1:-}"
  local skip_npm="${2:-0}"
  local force_rebuild="${3:-0}"
  if [ "$ci_value" = "true" ] || [ "$ci_value" = "1" ]; then
    printf '%s\n' "bypass:CI clean preparation"
  elif [ "$skip_npm" = "1" ]; then
    printf '%s\n' "bypass:--skip-npm"
  elif [ "$force_rebuild" = "1" ]; then
    printf '%s\n' "bypass:OMI_AGENT_RUNTIME_FORCE_REBUILD=1"
  else
    printf '%s\n' "eligible"
  fi
}

# How prepare-agent-runtime.sh may use the shared Node binary cache.
#   reuse   — stage a validated cached binary, or publish one on miss
#   refresh — ignore the cached binary, rebuild, then publish
#   direct  — CI: write the worktree binary only; do not read or write the cache
arc_node_runtime_cache_policy() {
  local ci_value="${1:-}"
  local force_rebuild="${2:-0}"
  if [ "$ci_value" = "true" ] || [ "$ci_value" = "1" ]; then
    printf '%s\n' "direct"
  elif [ "$force_rebuild" = "1" ]; then
    printf '%s\n' "refresh"
  else
    printf '%s\n' "reuse"
  fi
}

arc_node_runtime_cache_name() {
  local version="$1"
  local mode="$2"
  local material="$3"
  local sha
  sha="$(printf '%s' "$material" | arc_sha256_stream)"
  printf '%s-%s-%s\n' "$version" "$mode" "$sha"
}

arc_node_runtime_cache_file() {
  local cache_dir="$1"
  local version="$2"
  local mode="$3"
  local material="$4"
  local name
  name="$(arc_node_runtime_cache_name "$version" "$mode" "$material")"
  printf '%s/%s/node\n' "$cache_dir" "$name"
}

# Nearest existing ancestor of PATH. clonefile's destination volume is the
# volume of the directory that will contain the clone, which may not exist yet.
arc_existing_ancestor() {
  local path="$1"
  path="${path%/}"
  [ -n "$path" ] || path="/"
  while [ ! -e "$path" ]; do
    if [ "$path" = "/" ] || [ "$path" = "." ]; then
      return 1
    fi
    path="$(dirname "$path")"
  done
  printf '%s\n' "$path"
}

# Print why SRC cannot be cloned into DEST_DIR, and return 1.
# Return 0 with no output when both are the same device and that filesystem
# is APFS. `cp -c` exits 0 and writes a full copy across volumes, so callers
# must refuse here instead of treating a successful cp as a clone.
# stat -L follows a symlink such as a `.build` that points at another volume.
arc_clone_block_reason() {
  local src="$1"
  local dest_dir="$2"
  local dest_probe src_dev dest_dev src_fs
  if [ "$(uname -s)" != "Darwin" ]; then
    printf 'not Darwin\n'
    return 1
  fi
  if [ ! -e "$src" ]; then
    printf 'source does not exist: %s\n' "$src"
    return 1
  fi
  dest_probe="$(arc_existing_ancestor "$dest_dir")" || {
    printf 'destination has no existing ancestor: %s\n' "$dest_dir"
    return 1
  }
  src_dev="$(stat -L -f '%d' "$src" 2>/dev/null)" || {
    printf 'cannot stat source device: %s\n' "$src"
    return 1
  }
  dest_dev="$(stat -L -f '%d' "$dest_probe" 2>/dev/null)" || {
    printf 'cannot stat destination device: %s\n' "$dest_probe"
    return 1
  }
  if [ "$src_dev" != "$dest_dev" ]; then
    printf 'different devices (%s vs %s)\n' "$src_dev" "$dest_dev"
    return 1
  fi
  # macOS stat -f %T is the file type (directory prints "/"), not the
  # filesystem. df names the device; mount names the filesystem.
  src_fs="$(df -P "$src" | awk 'NR==2 {print $1}')"
  if [ -z "$src_fs" ]; then
    printf 'cannot identify source filesystem: %s\n' "$src"
    return 1
  fi
  if ! mount | awk -v spec="$src_fs" '$1 == spec { print; exit }' | grep -q '(apfs'; then
    printf 'filesystem %s is not APFS\n' "$src_fs"
    return 1
  fi
  return 0
}

arc_can_clone() {
  arc_clone_block_reason "$1" "$2" >/dev/null
}

# Highest writable ancestor of ANCHOR that stays on ANCHOR's device.
# The result is where a volume-local cache may be created.
arc_highest_writable_same_device() {
  local anchor="$1"
  local dev current parent parent_dev best
  anchor="$(cd "$anchor" && pwd -P)"
  dev="$(stat -L -f '%d' "$anchor")"
  current="$anchor"
  best="$anchor"
  while [ "$current" != "/" ]; do
    parent="$(dirname "$current")"
    parent_dev="$(stat -L -f '%d' "$parent" 2>/dev/null || true)"
    [ "$parent_dev" = "$dev" ] || break
    [ -w "$parent" ] || break
    best="$parent"
    current="$parent"
  done
  printf '%s\n' "$best"
}

# Cache directory for the shared Node binary.
# OMI_AGENT_RUNTIME_NODE_CACHE_DIR wins. Otherwise the historical
# XDG/Library path is used when it can take an APFS clone of ANCHOR.
# Otherwise the cache is the highest writable same-device ancestor plus
# /.omi-cache/OmiDesktop/node-runtime.
arc_node_runtime_cache_dir() {
  local anchor="$1"
  local standard
  if [ -n "${OMI_AGENT_RUNTIME_NODE_CACHE_DIR:-}" ]; then
    printf '%s\n' "$OMI_AGENT_RUNTIME_NODE_CACHE_DIR"
    return 0
  fi
  standard="${XDG_CACHE_HOME:-$HOME/Library/Caches}/OmiDesktop/node-runtime"
  if arc_can_clone "$anchor" "$standard"; then
    printf '%s\n' "$standard"
    return 0
  fi
  printf '%s/.omi-cache/OmiDesktop/node-runtime\n' "$(arc_highest_writable_same_device "$anchor")"
}

# Single-file stage. Clone when the helper allows it; otherwise copy this one
# file on purpose. Never use cp -c as the probe: across volumes it exits 0
# after a full physical copy.
arc_clone_or_copy_file() {
  local src="$1"
  local dest="$2"
  mkdir -p "$(dirname "$dest")"
  if [ -e "$dest" ] || [ -L "$dest" ]; then
    rm -f "$dest"
  fi
  if arc_can_clone "$src" "$(dirname "$dest")"; then
    cp -c "$src" "$dest"
    return 0
  fi
  cp -f "$src" "$dest"
}

# Remove RUN_ROOT/run.* directories whose recorded owner.pid is not alive.
# Directories with no owner.pid, or a live owner, are left in place: a trap
# does not run after SIGKILL, but a live run must never be deleted.
arc_reap_dead_owner_dirs() {
  local root="$1"
  local run owner pid
  [ -d "$root" ] || return 0
  shopt -s nullglob
  for run in "$root"/run.*; do
    [ -d "$run" ] || continue
    owner="$run/owner.pid"
    [ -f "$owner" ] || continue
    pid="$(tr -d '[:space:]' <"$owner")"
    [[ "$pid" =~ ^[0-9]+$ ]] || continue
    if kill -0 "$pid" 2>/dev/null; then
      continue
    fi
    rm -rf "$run"
  done
  shopt -u nullglob
}

# Exit 0 when both paths are regular files sharing an APFS clone id.
arc_same_clone() {
  local left="$1"
  local right="$2"
  python3 - "$left" "$right" <<'PY'
import ctypes
import ctypes.util
import struct
import sys

if sys.platform != "darwin":
    raise SystemExit(1)

libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)


class AttrList(ctypes.Structure):
    _fields_ = [
        ("bitmapcount", ctypes.c_ushort),
        ("reserved", ctypes.c_uint16),
        ("commonattr", ctypes.c_uint32),
        ("volattr", ctypes.c_uint32),
        ("dirattr", ctypes.c_uint32),
        ("fileattr", ctypes.c_uint32),
        ("forkattr", ctypes.c_uint32),
    ]


ATTR_BIT_MAP_COUNT = 5
ATTR_CMNEXT_CLONEID = 0x00000100
FSOPT_ATTR_CMN_EXTENDED = 0x00000020


def clone_id(path):
    attrs = AttrList()
    attrs.bitmapcount = ATTR_BIT_MAP_COUNT
    attrs.forkattr = ATTR_CMNEXT_CLONEID
    buf = ctypes.create_string_buffer(64)
    rc = libc.getattrlist(
        path.encode(),
        ctypes.byref(attrs),
        buf,
        ctypes.sizeof(buf),
        FSOPT_ATTR_CMN_EXTENDED,
    )
    if rc != 0:
        raise SystemExit(1)
    raw = bytes(buf)
    length = struct.unpack_from("<I", raw, 0)[0]
    if length < 12:
        raise SystemExit(1)
    return struct.unpack_from("<Q", raw, 4)[0]


left_id = clone_id(sys.argv[1])
right_id = clone_id(sys.argv[2])
raise SystemExit(0 if left_id == right_id else 1)
PY
}

arc_remove_broken_symlinks() {
  local directory="$1"
  python3 - "$directory" <<'PY'
import os
import sys

directory = sys.argv[1]
if not os.path.isdir(directory):
    raise SystemExit(0)

for name in os.listdir(directory):
    path = os.path.join(directory, name)
    if os.path.islink(path) and not os.path.exists(path):
        os.unlink(path)
PY
}

arc_write_stamp() {
  local stamp="$1"
  local key="$2"
  local output_digest="$3"
  local temp
  mkdir -p "$(dirname "$stamp")"
  temp="$(mktemp "${stamp}.tmp.XXXXXX")"
  printf 'version=1\nkey=%s\noutput_digest=%s\n' "$key" "$output_digest" >"$temp"
  mv -f "$temp" "$stamp"
}

# Lock ownership is an owner record (pid + process start stamp), not a bare pid.
# A pid alone cannot say whether the process that created the directory is still
# the one holding it, and destroying a directory on that guess is what let two
# contenders overlap. Mirrors desktop/macos/scripts/run-sh-build-lock.sh.
if [ -z "${ARC_LOCK_OWNER_FILE+x}" ]; then
  readonly ARC_LOCK_OWNER_FILE="owner"
fi
if [ -z "${ARC_LOCK_EMPTY_GRACE_SECONDS+x}" ]; then
  readonly ARC_LOCK_EMPTY_GRACE_SECONDS=5
fi

arc_process_start_stamp() {
  local pid="$1"
  # On Linux the kernel's starttime ticks (field 22 of /proc/<pid>/stat) are
  # immutable for a process's lifetime. ps lstart is derived from wall-clock
  # boot time, which can step under the runner's clock sync and falsely make a
  # live lock holder look like a reused pid.
  if [ -r "/proc/$pid/stat" ]; then
    local stat rest
    local -a fields
    IFS= read -r stat < "/proc/$pid/stat" || return 1
    rest="${stat##*) }"
    IFS=' ' read -r -a fields <<< "$rest"
    [ "${#fields[@]}" -ge 20 ] || return 1
    printf 'linux-starttime:%s\n' "${fields[19]}"
    return 0
  fi
  ps -o lstart= -p "$pid" 2>/dev/null | awk '{$1 = $1; print}'
}

arc_lock_owner_file() {
  printf '%s/%s\n' "$1" "$ARC_LOCK_OWNER_FILE"
}

arc_lock_dir_mtime() {
  local lock_dir="$1"
  if [ "$(uname -s)" = "Darwin" ]; then
    stat -f '%m' "$lock_dir"
  else
    stat -c '%Y' "$lock_dir"
  fi
}

# Success only when no live process owns the lock. An ownerless directory gets a
# small grace window so a contender cannot delete it between mkdir and the
# owner-record publish. A record is stale only when its pid is gone or its
# current start stamp differs from the recorded one; "cannot confirm" on a fresh
# directory is never staleness. The legacy bare `pid` record is still read as a
# fallback for one release so an in-flight older process is not misread.
arc_lock_is_stale() {
  local lock_dir="$1"
  local owner_file owner_pid="" owner_start="" current_start lock_mtime now

  owner_file="$(arc_lock_owner_file "$lock_dir")"
  if [ ! -f "$owner_file" ]; then
    if [ -f "$lock_dir/pid" ]; then
      owner_pid="$(cat "$lock_dir/pid" 2>/dev/null || true)"
      [ -n "$owner_pid" ] || return 0
      kill -0 "$owner_pid" 2>/dev/null && return 1
      return 0
    fi
    lock_mtime="$(arc_lock_dir_mtime "$lock_dir" 2>/dev/null || true)"
    now="$(date +%s)"
    [ -n "$lock_mtime" ] && [ $((now - lock_mtime)) -ge "$ARC_LOCK_EMPTY_GRACE_SECONDS" ]
    return
  fi

  if ! IFS=$'\t' read -r owner_pid owner_start < "$owner_file" 2>/dev/null; then
    # The record vanished between the existence check and read: the holder is
    # releasing, so retry instead of treating the transient as staleness. A
    # record that is still present but malformed is stale.
    [ -f "$owner_file" ] || return 1
  fi
  [[ "$owner_pid" =~ ^[0-9]+$ ]] || return 0
  if ! kill -0 "$owner_pid" 2>/dev/null; then
    return 0
  fi

  # An unavailable start stamp is not proof that a live pid was reused.
  [ -n "$owner_start" ] || return 1
  current_start="$(arc_process_start_stamp "$owner_pid" || true)"
  [ -n "$current_start" ] && [ "$current_start" != "$owner_start" ]
}

# Pin the directory before checking/removing its record. Another reclaimer may
# remove this generation and a new owner may recreate the pathname while we
# are paused; relative unlinks must still address the old generation.
arc_recover_stale_lock() (
  local lock_dir="$1"
  case "$lock_dir" in
    /*) ;;
    *) lock_dir="$PWD/$lock_dir" ;;
  esac

  cd "$lock_dir" 2>/dev/null || return 1
  arc_lock_is_stale . || return 1
  rm -f "$ARC_LOCK_OWNER_FILE" pid 2>/dev/null || true
  rmdir "$lock_dir" 2>/dev/null
)

# Create a directory atomically. Ubuntu 26.04's uutils mkdir can report success
# to two concurrent mkdir calls on one path, which would let both lock
# contenders inside the critical section. Use the mkdir syscall through
# python3 so creation stays atomic.
arc_mkdir_atomic() {
  local dir="$1"
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$dir" 2>/dev/null <<'PY'
import os
import sys

try:
    os.mkdir(sys.argv[1])
except OSError:
    raise SystemExit(1)
PY
    return
  fi
  mkdir "$dir" 2>/dev/null
}

arc_acquire_lock() {
  local lock_dir="$1"
  local timeout_seconds="${2:-600}"
  local started now owner_start temp
  case "$lock_dir" in
    /*) ;;
    *) lock_dir="$PWD/$lock_dir" ;;
  esac
  owner_start="$(arc_process_start_stamp "$$" || true)"
  if [ -z "$owner_start" ]; then
    echo "ERROR: cannot determine agent runtime lock owner start stamp" >&2
    return 1
  fi
  mkdir -p "$(dirname "$lock_dir")"
  started="$(date +%s)"
  while :; do
    if arc_mkdir_atomic "$lock_dir"; then
      # Publish atomically: a contender must never read a half-written record.
      # The temp file lives beside the lock directory, not inside it, so a
      # crashed publish cannot leave the directory non-empty and defeat rmdir.
      temp="$(dirname "$lock_dir")/.$(basename "$lock_dir").owner.$$"
      printf '%s\t%s\n' "$$" "$owner_start" >"$temp"
      # Pin this directory while publishing, too: a reclaimer's final rmdir
      # may remove an empty generation, in which case publication must fail.
      if (cd "$lock_dir" && mv -f "$temp" "./$ARC_LOCK_OWNER_FILE") 2>/dev/null; then
        return 0
      fi
      rm -f "$temp" 2>/dev/null || true
      # The directory vanished between mkdir and publish; retry.
    elif arc_lock_is_stale "$lock_dir"; then
      arc_recover_stale_lock "$lock_dir" && continue
    fi
    now="$(date +%s)"
    if [ $((now - started)) -ge "$timeout_seconds" ]; then
      echo "ERROR: timed out waiting for agent runtime preparation lock: $lock_dir" >&2
      return 1
    fi
    sleep 0.1
  done
}

arc_release_lock() {
  local lock_dir="$1"
  [ -d "$lock_dir" ] || return 0
  local owner_file owner_pid owner_start current_start
  owner_file="$(arc_lock_owner_file "$lock_dir")"
  if [ -f "$owner_file" ]; then
    IFS=$'\t' read -r owner_pid owner_start < "$owner_file" || true
    current_start="$(arc_process_start_stamp "$$")"
    if [ "$owner_pid" != "$$" ] || [ -z "$owner_start" ] || [ "$owner_start" != "$current_start" ]; then
      return 0
    fi
  else
    # Legacy bare-pid record: release only when it names this process.
    owner_pid="$(cat "$lock_dir/pid" 2>/dev/null || true)"
    [ "$owner_pid" = "$$" ] || return 0
  fi
  rm -f "$owner_file" "$lock_dir/pid" 2>/dev/null || true
  rmdir "$lock_dir" 2>/dev/null || true
}
