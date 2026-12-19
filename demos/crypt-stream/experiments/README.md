# ctypes / libsodium experiment

This directory contains an isolated experiment. It is not imported by
`crypt_stream`, does not change the package dependencies, and is not a
supported backend yet.

## Purpose

Exercise libsodium's
`crypto_secretstream_xchacha20poly1305` C API directly through Python
`ctypes`, without PyNaCl. The experiment deliberately leaves the existing
PyNaCl backend and on-disk format untouched.

## Current scope

- Loads an existing libsodium shared library.
- Binds the SecretStream C functions with explicit ctypes signatures.
- Queries key, header, authentication-tag, and state sizes from libsodium.
- Supports initialization, push, and pull operations.
- Tests round trips, empty messages, binary data, multi-segment streams,
  modified ciphertext, and incorrect associated data.

## Run

The host must already provide a loadable libsodium shared library.

From the repository root:

```bash
python -m pytest demos/crypt-stream/experiments/test_ctypes_bindings.py -q
```

If libsodium cannot be loaded, the tests are skipped. A skipped run is not
evidence that the adapter works.

## Not yet solved

This experiment does **not** bundle libsodium. It therefore does not yet
provide the desired self-contained `pip install crypt-stream` experience.

Before integration, the adapter must be tested against the same known-answer
vectors and behavioral tests as the current PyNaCl backend, including file
format compatibility. Native library discovery, packaging, ABI compatibility,
memory handling, and Windows/macOS/Linux/Android distribution also require
separate validation.

Do not use this experiment for production encryption.
