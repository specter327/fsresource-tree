# crypt-stream

Local integration of `crypt-stream` for `fsresource-tree`.

Distribution name: `crypt-stream`
Python import: `crypt_stream`
Version: `0.1.0.post2`

## Installation

From the root of the fsresource-tree repository:

```bash
python -m pip install ./demos/crypt-stream
```

When the package is published, the normal installation command will be:

```bash
python -m pip install crypt-stream
```

No backend selection or native-library path configuration is required:

- Linux, Windows and macOS install PyNaCl automatically as a runtime
  dependency. The selector uses PyNaCl when it is importable.
- Android/Termux wheels are built on Android ARM64 and carry an Android
  platform tag. They do not install PyNaCl as a dependency and use the bundled
  libsodium binary through the ctypes backend.
- Desktop wheels retain PyNaCl as an automatic runtime dependency. Android
  wheels are not interchangeable with desktop wheels; build them on the target
  Android environment using `tools/build_wheel_android.sh`.
- A wheel built on a desktop host must never be published as an Android wheel.

Basic use:

```python
from crypt_stream import Manager, key

secret = key.generate()

with Manager(secret) as manager:
    manager.file.encrypt("document.txt")
    manager.file.decrypt("document.txt")
```

The operation is in-place: encryption replaces the original file with the
authenticated encrypted representation, and decryption restores its content.

Optional benchmarking dependency:

```bash
python -m pip install "./demos/crypt-stream[benchmark]"
```

## Building bundled libsodium for Android ARM64

The experimental branch includes a reproducible build script for Termux.
It downloads the immutable upstream libsodium 1.0.22 source archive, verifies
its Minisign signature using the upstream public key, builds the shared
library, runs the upstream test suite, and copies the resulting library into
the package's Android ARM64 resource directory.

Install the build tools in Termux:

```bash
pkg install clang make curl minisign
```

Run from the repository root. The script downloads the official GitHub release
asset and its signature when no local archive is supplied:

```bash
bash demos/crypt-stream/tools/build_libsodium_android.sh
```

To build from an archive and signature that have already been downloaded and
verified, supply their paths. The script independently verifies the Minisign
signature and the pinned SHA-256 before extracting anything:

```bash
LIBSODIUM_SOURCE_ARCHIVE="$PREFIX/tmp/libsodium-download/libsodium-1.0.22.tar.gz" \
bash demos/crypt-stream/tools/build_libsodium_android.sh
```

By default, the matching signature is expected at
`<archive-path>.minisig`. Set `LIBSODIUM_SIGNATURE` to override that path.

The script creates:

```text
demos/crypt-stream/crypt_stream/_native/lib/android-aarch64/
├── libsodium.so
└── BUILD-INFO.txt
```

The metadata records the source archive SHA-256 and compiler version.
The native binary is a build artifact and must be reviewed and tested before
it is committed or distributed. Do not replace signature verification with
an unauthenticated download or a system-installed libsodium dependency.

## PyInstaller

crypt-stream registers its PyInstaller hook directory through the
`pyinstaller40` entry-point mechanism. When PyInstaller is installed in the
build environment, the hook is discovered automatically.

Install and freeze an application:

```bash
python -m pip install "./demos/crypt-stream[pyinstaller]"
pyinstaller --onefile main.py
```

For a directory-based bundle:

```bash
pyinstaller --onedir main.py
```

The hook collects crypt-stream's Python backend modules and any packaged
libsodium shared library. Build the executable separately on each target
operating system and architecture; PyInstaller does not produce universal
cross-platform executables.

A platform is supported only when its crypt-stream wheel contains the
corresponding bundled libsodium binary and the resulting frozen application
has passed clean-machine tests. The native wheel build and validation matrix
are still being completed on this experimental branch.

## Native library

Production ctypes loading resolves libsodium only from
`crypt_stream/_native/lib/<platform>/`. It does not search system library
paths or download binaries at runtime.

The bundled libsodium version, upstream provenance, checksums, and license
notices must be maintained with the native build artifacts.

## License

MIT. See [LICENSE](LICENSE).

Original copyright notices are retained.
This integration includes local modifications for lock-file placement and
stable file-change verification.
