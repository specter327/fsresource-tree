#!/usr/bin/env bash
set -euo pipefail

PACKAGE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUTPUT_DIR="${OUTPUT_DIR:-"$PACKAGE_DIR/dist/android"}"
BUILD_DIR="$(mktemp -d)"
trap 'rm -rf "$BUILD_DIR"' EXIT

cd "$PACKAGE_DIR"

python - <<'PY'
import platform
import struct
import sys
import sysconfig

is_android = (
    sys.platform == "android"
    or callable(getattr(sys, "getandroidapilevel", None))
    or platform.system().lower() == "android"
)
machine = platform.machine().lower()

if not is_android:
    raise SystemExit("ERROR: this wheel must be built on Android/Termux.")
if machine not in {"aarch64", "arm64"} or struct.calcsize("P") != 8:
    raise SystemExit(f"ERROR: Android ARM64 is required; detected {machine!r}.")
if not sysconfig.get_platform().replace("-", "_").startswith("android_"):
    raise SystemExit(
        "ERROR: Python does not expose an Android wheel platform tag: "
        f"{sysconfig.get_platform()!r}. Refusing to create a mis-tagged wheel."
    )

print(f"Building Android ARM64 wheel with platform {sysconfig.get_platform()}")
PY

python -m pip wheel --no-deps --no-build-isolation --wheel-dir "$BUILD_DIR" .

python - "$BUILD_DIR" "$OUTPUT_DIR" <<'PY'
import sys
import zipfile
from pathlib import Path

build_dir = Path(sys.argv[1])
output_dir = Path(sys.argv[2])
wheels = list(build_dir.glob("crypt_stream-*.whl"))
if len(wheels) != 1:
    raise SystemExit(f"ERROR: expected exactly one wheel, found {len(wheels)}")

wheel = wheels[0]
with zipfile.ZipFile(wheel) as archive:
    names = set(archive.namelist())
    native = "crypt_stream/_native/lib/android-aarch64/libsodium.so"
    native_entries = [
        name
        for name in names
        if name == native or name.endswith(".data/purelib/" + native)
    ]
    if len(native_entries) != 1:
        raise SystemExit(
            "ERROR: expected exactly one bundled Android native library "
            f"at {native!r} (including the wheel .data/purelib layout); "
            f"found {native_entries!r}"
        )
    native_info = archive.getinfo(native_entries[0])
    if native_info.file_size <= 0:
        raise SystemExit(
            f"ERROR: bundled Android native library is empty: {native_entries[0]}"
        )

    # Validate the ELF header, not just the filename or file size. Android
    # ARM64 binaries must be ELF64 with e_machine == EM_AARCH64 (183).
    with archive.open(native_entries[0]) as native_file:
        elf_header = native_file.read(20)
    if len(elf_header) < 20 or elf_header[:4] != b"\\x7fELF":
        raise SystemExit("ERROR: bundled libsodium is not a valid ELF binary.")
    elf_class = elf_header[4]
    elf_data = elf_header[5]
    if elf_class != 2:
        raise SystemExit(
            f"ERROR: expected ELF64 libsodium, found ELF class {elf_class}."
        )
    if elf_data == 1:
        elf_machine = int.from_bytes(elf_header[18:20], "little")
    elif elf_data == 2:
        elf_machine = int.from_bytes(elf_header[18:20], "big")
    else:
        raise SystemExit(
            f"ERROR: bundled libsodium has invalid ELF byte order {elf_data}."
        )
    if elf_machine != 183:
        raise SystemExit(
            "ERROR: bundled libsodium is not AArch64 "
            f"(ELF e_machine={elf_machine}, expected 183/EM_AARCH64)."
        )

    metadata_path = next(
        name for name in names if name.endswith(".dist-info/METADATA")
    )
    metadata = archive.read(metadata_path).decode("utf-8")
    pynacl_requirements = [
        line.split(":", 1)[1].strip()
        for line in metadata.splitlines()
        if line.lower().startswith("requires-dist: pynacl")
    ]
    unconditional_pynacl = [
        requirement
        for requirement in pynacl_requirements
        if ";" not in requirement
        or 'extra == "pynacl"' not in requirement.lower()
        and "extra == 'pynacl'" not in requirement.lower()
    ]
    if unconditional_pynacl:
        raise SystemExit(
            "ERROR: Android wheel has an unconditional PyNaCl dependency: "
            f"{unconditional_pynacl!r}"
        )

    wheel_metadata_path = next(
        name for name in names if name.endswith(".dist-info/WHEEL")
    )
    wheel_metadata = archive.read(wheel_metadata_path).decode("utf-8")
    tags = [
        line.split(":", 1)[1].strip()
        for line in wheel_metadata.splitlines()
        if line.startswith("Tag:")
    ]
    if not tags or not all(
        tag.startswith("py3-none-android_") for tag in tags
    ):
        raise SystemExit(f"ERROR: wheel has invalid Android tags: {tags!r}")

output_dir.mkdir(parents=True, exist_ok=True)
destination = output_dir / wheel.name
destination.write_bytes(wheel.read_bytes())
print(f"Android wheel validated: {destination}")
print(f"Wheel tags: {', '.join(tags)}")
print("Bundled libsodium: present")
print("Unconditional PyNaCl dependency: absent")
PY
