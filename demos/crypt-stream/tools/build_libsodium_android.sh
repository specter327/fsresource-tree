#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

VERSION="1.0.22"
ARCHIVE="libsodium-${VERSION}.tar.gz"
BASE_URL="https://download.libsodium.org/libsodium/releases"
MINISIGN_PUBLIC_KEY="U0ydTozIP3s57PgrY/1q9ZDA1h28+6Yg2Omth5KCXI18cSA/YcLZe3ks"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PACKAGE_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
TARGET_DIR="${PACKAGE_DIR}/crypt_stream/_native/lib/android-aarch64"
BUILD_DIR="$(mktemp -d "${TMPDIR:-${PREFIX:-/data/data/com.termux/files/usr}/tmp}/crypt-stream-libsodium.XXXXXX")"

cleanup() {
    rm -rf -- "${BUILD_DIR}"
}
trap cleanup EXIT

for command_name in curl minisign tar make clang python sha256sum; do
    if ! command -v "${command_name}" >/dev/null 2>&1; then
        printf 'Missing build tool: %s\n' "${command_name}" >&2
        printf 'Install Termux packages: clang make curl minisign\n' >&2
        exit 1
    fi
done

printf '[1/7] Downloading libsodium %s source...\n' "${VERSION}"
curl --fail --location --retry 3 --output "${BUILD_DIR}/${ARCHIVE}" "${BASE_URL}/${ARCHIVE}"
curl --fail --location --retry 3 --output "${BUILD_DIR}/${ARCHIVE}.minisig" "${BASE_URL}/${ARCHIVE}.minisig"

printf '[2/7] Verifying upstream Minisign signature...\n'
minisign -Vm "${BUILD_DIR}/${ARCHIVE}" -P "${MINISIGN_PUBLIC_KEY}"

SOURCE_SHA256="$(sha256sum "${BUILD_DIR}/${ARCHIVE}" | awk '{print $1}')"
printf 'Source SHA-256: %s\n' "${SOURCE_SHA256}"

printf '[3/7] Extracting source...\n'
mkdir -p "${BUILD_DIR}/source"
tar -xzf "${BUILD_DIR}/${ARCHIVE}" -C "${BUILD_DIR}/source" --strip-components=1

cd "${BUILD_DIR}/source"

printf '[4/7] Configuring Android ARM64 shared library...\n'
CC=clang ./configure \
    --prefix="${BUILD_DIR}/install" \
    --enable-shared \
    --disable-static

printf '[5/7] Building libsodium...\n'
make -j"$(nproc)"

printf '[6/7] Running upstream test suite...\n'
make check

make install

LIBRARY_PATH="$(find "${BUILD_DIR}/install/lib" -maxdepth 1 -type f -name 'libsodium.so*' -print -quit)"
if [ -z "${LIBRARY_PATH}" ]; then
    printf 'No shared libsodium library was produced.\n' >&2
    exit 1
fi

mkdir -p "${TARGET_DIR}"
cp -- "${LIBRARY_PATH}" "${TARGET_DIR}/libsodium.so"

printf '[7/7] Checking the packaged library through ctypes...\n'
python - "${TARGET_DIR}/libsodium.so" <<'PY'
import ctypes
import sys

library = ctypes.CDLL(sys.argv[1])
library.sodium_init.argtypes = []
library.sodium_init.restype = ctypes.c_int
library.crypto_secretstream_xchacha20poly1305_keybytes.argtypes = []
library.crypto_secretstream_xchacha20poly1305_keybytes.restype = ctypes.c_size_t

if library.sodium_init() < 0:
    raise SystemExit("sodium_init() failed")
key_bytes = library.crypto_secretstream_xchacha20poly1305_keybytes()
if key_bytes != 32:
    raise SystemExit(f"Unexpected SecretStream key size: {key_bytes}")
print(f"Native library loaded; SecretStream key size: {key_bytes} bytes")
PY

{
    printf 'Library: libsodium\n'
    printf 'Version: %s\n' "${VERSION}"
    printf 'Platform: Android ARM64 (Termux)\n'
    printf 'Source: %s/%s\n' "${BASE_URL}" "${ARCHIVE}"
    printf 'Source SHA-256: %s\n' "${SOURCE_SHA256}"
    printf 'Signature: verified with upstream Minisign public key\n'
    printf 'Compiler: %s\n' "$(clang --version | head -n 1)"
    printf 'Configure: --enable-shared --disable-static\n'
} > "${TARGET_DIR}/BUILD-INFO.txt"

printf '\nBuild complete. Bundled library: %s\n' "${TARGET_DIR}/libsodium.so"
printf 'Build metadata: %s\n' "${TARGET_DIR}/BUILD-INFO.txt"
