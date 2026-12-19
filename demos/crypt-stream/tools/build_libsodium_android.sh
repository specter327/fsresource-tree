#!/usr/bin/env bash
set -euo pipefail

VERSION="1.0.22"
ARCHIVE="libsodium-${VERSION}.tar.gz"
ASSET_API_URL="https://api.github.com/repos/jedisct1/libsodium/releases/assets/393157580"
SIGNATURE_URL="https://github.com/jedisct1/libsodium/releases/download/1.0.22-RELEASE/${ARCHIVE}.minisig"
EXPECTED_SHA256="adbdd8f16149e81ac6078a03aca6fc03b592b89ef7b5ed83841c086191be3349"
MINISIGN_PUBLIC_KEY="RWQf6LRCGA9i53mlYecO4IzT51TGPpvWucNSCh1CBM0QTaLn73Y7GFO3"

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

SOURCE_ARCHIVE="${LIBSODIUM_SOURCE_ARCHIVE:-}"
SOURCE_SIGNATURE="${LIBSODIUM_SIGNATURE:-}"

if [ -n "${SOURCE_ARCHIVE}" ]; then
    if [ ! -f "${SOURCE_ARCHIVE}" ]; then
        printf 'Source archive not found: %s\n' "${SOURCE_ARCHIVE}" >&2
        exit 1
    fi

    if [ -z "${SOURCE_SIGNATURE}" ]; then
        SOURCE_SIGNATURE="${SOURCE_ARCHIVE}.minisig"
    fi
    if [ ! -f "${SOURCE_SIGNATURE}" ]; then
        printf 'Source signature not found: %s\n' "${SOURCE_SIGNATURE}" >&2
        exit 1
    fi

    printf '[1/7] Using supplied libsodium source archive...\n'
    cp -- "${SOURCE_ARCHIVE}" "${BUILD_DIR}/${ARCHIVE}"
    cp -- "${SOURCE_SIGNATURE}" "${BUILD_DIR}/${ARCHIVE}.minisig"
    SOURCE_URL="Local verified source archive"
else
    printf '[1/7] Downloading libsodium %s source from GitHub...\n' "${VERSION}"
    curl --fail --location --retry 3 --retry-all-errors \
        --connect-timeout 20 --max-time 300 \
        -H "Accept: application/octet-stream" \
        -H "X-GitHub-Api-Version: 2022-11-28" \
        --output "${BUILD_DIR}/${ARCHIVE}" "${ASSET_API_URL}"
    curl --fail --location --retry 3 --retry-all-errors \
        --connect-timeout 20 --max-time 120 \
        --output "${BUILD_DIR}/${ARCHIVE}.minisig" "${SIGNATURE_URL}"
    SOURCE_URL="${ASSET_API_URL}"
fi

printf '[2/7] Verifying upstream Minisign signature...\n'
minisign -Vm "${BUILD_DIR}/${ARCHIVE}" \
    -x "${BUILD_DIR}/${ARCHIVE}.minisig" \
    -P "${MINISIGN_PUBLIC_KEY}"

SOURCE_SHA256="$(sha256sum "${BUILD_DIR}/${ARCHIVE}" | awk '{print $1}')"
printf 'Source SHA-256: %s\n' "${SOURCE_SHA256}"
if [ "${SOURCE_SHA256}" != "${EXPECTED_SHA256}" ]; then
    printf 'Unexpected libsodium source SHA-256.\n' >&2
    exit 1
fi

printf '[3/7] Extracting source...\n'
mkdir -p "${BUILD_DIR}/source"
tar -xzf "${BUILD_DIR}/${ARCHIVE}" -C "${BUILD_DIR}/source" --strip-components=1

cd "${BUILD_DIR}/source"

printf '[4/7] Configuring Android ARM64 shared library...\n'
# Android bionic does not expose memset_explicit for this target. Force the
# portable secure-zeroing fallback instead of trusting Autoconf detection.
ac_cv_func_memset_explicit=no CC=clang ./configure \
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
    printf 'Source: %s\n' "${SOURCE_URL}"
    printf 'Source SHA-256: %s\n' "${SOURCE_SHA256}"
    printf 'Signature: verified with upstream Ed25519 Minisign public key\n'
    printf 'Compiler: %s\n' "$(clang --version | head -n 1)"
    printf 'Configure: ac_cv_func_memset_explicit=no --enable-shared --disable-static\n'
} > "${TARGET_DIR}/BUILD-INFO.txt"

printf '\nBuild complete. Bundled library: %s\n' "${TARGET_DIR}/libsodium.so"
printf 'Build metadata: %s\n' "${TARGET_DIR}/BUILD-INFO.txt"
