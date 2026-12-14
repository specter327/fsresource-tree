# crypt-stream

Local patched integration of `crypt-stream` for `fsresource-tree`.

Distribution name: `crypt-stream`
Python import: `crypt_stream`
Version: `0.1.0.post1`

## Installation

From the root of the fsresource-tree repository:

```bash
python -m pip install -e ./demos/crypt-stream
```

## Dependencies

- Python >= 3.10
- PyNaCl >= 1.5.0

Optional benchmarking dependency:

```bash
python -m pip install -e "./demos/crypt-stream[benchmark]"
```

## License

MIT. See [LICENSE](LICENSE).

Original copyright notices are retained.
This integration includes local modifications for lock-file
placement and stable file-change verification.
