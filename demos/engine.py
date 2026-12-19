"""Reusable assurance engine built on fsresource-tree and fscryptography."""

from __future__ import annotations

import asyncio
import ctypes
import errno
import hashlib
import os
import stat
import sys
import time

from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Callable

import fscryptography
from fsresourcetree import Directory, File, resource_from_path


class AssuranceEngine:
    """Recognize filesystem resources and apply idempotent file assurance."""

    class OPERATIONS(Enum):
        ENCRYPT = "encrypt"
        DECRYPT = "decrypt"

    ENCRYPTED_EXTENSION = ".fscrypt"

    def __init__(
        self,
        key: bytes | str,
        *,
        max_concurrency: int = 1,
        encrypted_extension: str = ENCRYPTED_EXTENSION,
    ) -> None:
        if isinstance(key, str):
            try:
                key_bytes = fscryptography.key.decode(key)
            except (TypeError, ValueError) as exc:
                raise ValueError("key is not valid Base64") from exc
        elif isinstance(key, bytes):
            key_bytes = key
        else:
            raise TypeError("key must be bytes or a Base64 string")

        if len(key_bytes) != 32:
            raise ValueError("key must contain exactly 32 bytes")
        if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int):
            raise TypeError("max_concurrency must be an integer")
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be greater than zero")
        if (
            not isinstance(encrypted_extension, str)
            or not encrypted_extension.startswith(".")
            or len(encrypted_extension) < 2
            or os.sep in encrypted_extension
            or (os.altsep and os.altsep in encrypted_extension)
        ):
            raise ValueError("encrypted_extension must be a valid filename suffix")

        self._key = bytearray(key_bytes)
        self.max_concurrency = max_concurrency
        self.encrypted_extension = encrypted_extension
        self.recognized_files: list[str] = []
        self.recognized_directories: list[str] = []
        self.selected_files: list[str] = []
        self._destinations: dict[str, str] = {}
        self._operation: AssuranceEngine.OPERATIONS | None = None
        self._running = False
        self._closed = False
        self._listeners: list[Callable] = []
        self._event_listeners: list[Callable] = []
        self.statistics = EngineStatistics()

    @property
    def recognized_resources(self) -> tuple[list[str], list[str]]:
        """Return recognized files and directories, in that order."""
        return self.recognized_files, self.recognized_directories

    @property
    def operation(self) -> OPERATIONS | None:
        return self._operation

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def encoded_key(self) -> str:
        """Return the engine key encoded as Base64."""
        self._ensure_open()
        return fscryptography.key.encode(bytes(self._key))

    async def recognize(self, target: str) -> tuple[list[str], list[str]]:
        """Recursively recognize regular files and directories under target."""
        self._ensure_available()
        files, directories = await asyncio.to_thread(
            self._recognize_sync,
            target,
        )
        self.recognized_files = files
        self.recognized_directories = directories
        return self.recognized_resources

    @staticmethod
    def _recognize_sync(target: str) -> tuple[list[str], list[str]]:
        if not isinstance(target, (str, os.PathLike)):
            raise TypeError("target must be a filesystem path")

        try:
            root_path = Path(target).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError(f"could not resolve target directory: {exc}") from exc

        if not root_path.is_dir():
            raise NotADirectoryError(str(root_path))

        root = resource_from_path(root_path)
        if not isinstance(root, Directory):
            root.close_provider()
            raise NotADirectoryError(str(root_path))

        files: list[str] = []
        directories: list[str] = [str(root_path)]
        stack: list[tuple[Directory, Path]] = [(root, root_path)]

        try:
            root.scan(
                recursive=True,
                on_error="skip",
                symlink_policy="skip",
                special_entry_policy="skip",
            )

            while stack:
                current, current_path = stack.pop()
                for child in current.children:
                    if isinstance(child, Directory):
                        child_path = current_path / child.name
                        directories.append(str(child_path.absolute()))
                        stack.append((child, child_path))
                    elif isinstance(child, File):
                        files.append(
                            str((current_path / child.filename()).absolute())
                        )
        finally:
            root.close_provider()

        return files, directories

    def select_targets(
        self,
        files: list[str],
        operation: OPERATIONS,
    ) -> list[str]:
        """Select eligible files and apply operation-specific idempotency rules.

        The supplied paths are independent of the recognized inventory. Invalid,
        missing, symbolic-link, non-regular, already-processed, and conflicting
        candidates are excluded.
        """
        self._ensure_available()
        if not isinstance(files, list):
            raise TypeError("files must be a list")
        operation = self._coerce_operation(operation)

        selected: list[str] = []
        destinations: dict[str, str] = {}
        seen: set[str] = set()

        for value in files:
            if not isinstance(value, (str, os.PathLike)):
                continue

            candidate = Path(os.path.abspath(os.path.expanduser(os.fspath(value))))
            source = str(candidate)

            if source in seen:
                continue
            seen.add(source)

            try:
                info = candidate.lstat()
            except OSError:
                continue

            if not stat.S_ISREG(info.st_mode):
                continue

            try:
                if operation is self.OPERATIONS.ENCRYPT:
                    if candidate.name.endswith(self.encrypted_extension):
                        continue
                    destination = candidate.with_name(
                        candidate.name + self.encrypted_extension
                    )
                else:
                    if not candidate.name.endswith(self.encrypted_extension):
                        continue
                    destination_name = candidate.name[:-len(self.encrypted_extension)]
                    if not destination_name:
                        continue
                    destination = candidate.with_name(destination_name)

                if os.path.lexists(destination):
                    continue
            except (OSError, ValueError):
                continue

            selected.append(source)
            destinations[source] = str(destination)

        self.selected_files = selected
        self._destinations = destinations
        self._operation = operation
        self.statistics = EngineStatistics(
            operation=operation.value,
            status="selected",
            total_files=len(selected),
        )
        self._notify()
        return self.selected_files

    async def insure(self) -> EngineStatistics:
        """Encrypt the selected files."""
        return await self._execute(self.OPERATIONS.ENCRYPT)

    async def uninsure(self) -> EngineStatistics:
        """Decrypt the selected files."""
        return await self._execute(self.OPERATIONS.DECRYPT)

    async def _execute(self, expected_operation: OPERATIONS) -> EngineStatistics:
        self._ensure_available()
        if self._operation is not expected_operation:
            raise RuntimeError(
                f"the selected operation is not {expected_operation.value}"
            )
        if self._running:
            raise RuntimeError("an assurance operation is already running")

        self._running = True
        started = time.monotonic()
        sizes: dict[str, int | None] = {}
        for source in self.selected_files:
            try:
                sizes[source] = os.path.getsize(source)
            except OSError:
                sizes[source] = None

        total_bytes = sum(size for size in sizes.values() if size is not None)
        self.statistics = EngineStatistics(
            operation=expected_operation.value,
            status="running",
            total_files=len(self.selected_files),
            total_bytes=total_bytes,
            pending_bytes=total_bytes,
        )
        self._notify()

        manager = None
        try:
            manager = fscryptography.Manager(key=bytes(self._key))
            semaphore = asyncio.Semaphore(self.max_concurrency)

            async def process(source: str) -> None:
                destination = self._destinations[source]
                async with semaphore:
                    self.statistics.current_file = source
                    self.statistics.current_destination = destination
                    self.statistics.current_status = "processing"
                    self._notify()
                    self._notify_event(
                        EngineEvent(
                            event_type="file_started",
                            operation=expected_operation.value,
                            source=source,
                            destination=destination,
                            timestamp=time.monotonic(),
                            statistics=self._statistics_snapshot(),
                        )
                    )
                    result = await asyncio.to_thread(
                        self._process_one,
                        manager,
                        source,
                        destination,
                        expected_operation,
                        sizes[source],
                    )
                self._record_result(result, started)
                self._notify_event(
                    EngineEvent(
                        event_type="file_completed",
                        operation=expected_operation.value,
                        source=source,
                        destination=destination,
                        timestamp=time.monotonic(),
                        result=replace(result),
                        statistics=self._statistics_snapshot(),
                    )
                )

            await asyncio.gather(
                *(process(source) for source in self.selected_files)
            )
        except BaseException:
            self.statistics.status = "interrupted"
            self.statistics.elapsed_time = max(0.0, time.monotonic() - started)
            self.statistics.pending_bytes = max(
                0,
                self.statistics.total_bytes
                - self.statistics.processed_bytes
                - self.statistics.failed_bytes
                - self.statistics.skipped_bytes,
            )
            self._notify()
            raise
        finally:
            if manager is not None:
                manager.close()
            self._running = False

        elapsed = max(0.0, time.monotonic() - started)
        self.statistics.elapsed_time = elapsed
        self.statistics.pending_bytes = max(
            0,
            self.statistics.total_bytes
            - self.statistics.processed_bytes
            - self.statistics.failed_bytes
            - self.statistics.skipped_bytes,
        )
        self.statistics.average_speed_mbps = (
            self.statistics.processed_bytes / 1_000_000 / elapsed
            if elapsed > 0
            else 0.0
        )
        self.statistics.eta_seconds = 0.0
        self.statistics.status = (
            "completed_with_errors"
            if self.statistics.failed_files
            else "completed"
        )
        self._notify()
        return self.statistics

    @staticmethod
    def _process_one(
        manager,
        source: str,
        destination: str,
        operation: OPERATIONS,
        known_size: int | None,
    ) -> "FileOperationResult":
        source_path = Path(source)
        destination_path = Path(destination)
        started = time.monotonic()
        before_hash = None
        after_hash = None
        partial_effects: list[str] = []
        size = known_size or 0

        try:
            info = source_path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("source is no longer a regular file")
            size = info.st_size

            # Revalidate immediately before transformation. Selection is only
            # advisory because the filesystem can change after it completes.
            if os.path.lexists(destination_path):
                return FileOperationResult(
                    source=source,
                    destination=destination,
                    status="skipped",
                    bytes_processed=0,
                    duration=max(0.0, time.monotonic() - started),
                    error_type="DestinationExistsError",
                    error_message="destination already exists",
                    bytes_skipped=size,
                )

            before_hash = AssuranceEngine._sha256_file(source_path)
            if operation is AssuranceEngine.OPERATIONS.ENCRYPT:
                manager.file.encrypt(source_path)
            else:
                manager.file.decrypt(source_path)
            partial_effects.append("content_transformed_in_place")

            after_hash = AssuranceEngine._sha256_file(source_path)
            AssuranceEngine._rename_no_replace(source_path, destination_path)
            partial_effects.append("destination_published")

            return FileOperationResult(
                source=source,
                destination=destination,
                status="success",
                bytes_processed=size,
                duration=max(0.0, time.monotonic() - started),
                sha256_before=before_hash,
                sha256_after=after_hash,
                partial_effects=tuple(partial_effects),
            )
        except Exception as exc:
            rollback_error = None
            if "content_transformed_in_place" in partial_effects:
                try:
                    if operation is AssuranceEngine.OPERATIONS.ENCRYPT:
                        manager.file.decrypt(source_path)
                    else:
                        manager.file.encrypt(source_path)
                    partial_effects.append("source_restored_after_publish_failure")
                except Exception as rollback_exc:
                    rollback_error = rollback_exc
                    partial_effects.append("source_restore_failed")

            try:
                if source_path.exists():
                    after_hash = AssuranceEngine._sha256_file(source_path)
            except OSError:
                pass

            message = f"{type(exc).__name__}: {exc}"
            if rollback_error is not None:
                message += (
                    f"; rollback failed: {type(rollback_error).__name__}: "
                    f"{rollback_error}"
                )

            return FileOperationResult(
                source=source,
                destination=destination,
                status="failed",
                bytes_processed=0,
                duration=max(0.0, time.monotonic() - started),
                sha256_before=before_hash,
                sha256_after=after_hash,
                error_type=type(exc).__name__,
                error_message=message,
                partial_effects=tuple(partial_effects),
                bytes_failed=size,
            )

    @staticmethod
    def _sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(chunk_size), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _rename_no_replace(source: Path, destination: Path) -> None:
        """Atomically rename a file without replacing an existing destination."""
        if os.name == "nt":
            # Windows os.rename does not replace an existing destination.
            os.rename(source, destination)
            return

        if not sys.platform.startswith(("linux", "android")):
            raise OSError(
                errno.ENOTSUP,
                "atomic no-replace rename is unavailable on this platform",
                str(destination),
            )

        libc = ctypes.CDLL(None, use_errno=True)
        source_bytes = os.fsencode(source)
        destination_bytes = os.fsencode(destination)
        at_fdcwd = -100
        rename_noreplace = 1

        try:
            renameat2 = libc.renameat2
        except AttributeError:
            renameat2 = None

        if renameat2 is not None:
            renameat2.argtypes = (
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
            )
            renameat2.restype = ctypes.c_int
            result = renameat2(
                at_fdcwd,
                source_bytes,
                at_fdcwd,
                destination_bytes,
                rename_noreplace,
            )
            if result == 0:
                return
            error_number = ctypes.get_errno()
            if error_number not in {
                errno.ENOSYS,
                errno.EINVAL,
                getattr(errno, "EOPNOTSUPP", errno.EINVAL),
                getattr(errno, "ENOTSUP", errno.EINVAL),
            }:
                raise OSError(
                    error_number,
                    os.strerror(error_number),
                    str(destination),
                )

        # Android's Bionic libc may not export renameat2 even when the
        # underlying Linux kernel implements the syscall.
        machine = os.uname().machine.lower()
        syscall_numbers = {
            "aarch64": 276,
            "arm64": 276,
            "x86_64": 316,
            "amd64": 316,
            "i386": 353,
            "i686": 353,
            "armv7l": 382,
            "armv8l": 382,
            "riscv64": 276,
        }
        syscall_number = syscall_numbers.get(machine)
        if syscall_number is None:
            raise OSError(
                errno.ENOTSUP,
                f"renameat2 syscall number is unknown for {machine}",
                str(destination),
            )

        try:
            syscall = libc.syscall
        except AttributeError as exc:
            raise OSError(
                errno.ENOTSUP,
                "libc does not expose syscall()",
                str(destination),
            ) from exc

        syscall.restype = ctypes.c_long
        result = syscall(
            ctypes.c_long(syscall_number),
            ctypes.c_int(at_fdcwd),
            ctypes.c_char_p(source_bytes),
            ctypes.c_int(at_fdcwd),
            ctypes.c_char_p(destination_bytes),
            ctypes.c_uint(rename_noreplace),
        )
        if result == 0:
            return

        error_number = ctypes.get_errno()
        raise OSError(
            error_number,
            os.strerror(error_number),
            str(destination),
        )

    def _record_result(
        self,
        result: "FileOperationResult",
        operation_started: float,
    ) -> None:
        stats = self.statistics
        stats.results.append(result)
        stats.processed_files += 1
        if result.status == "success":
            stats.successful_files += 1
            stats.processed_bytes += result.bytes_processed
        elif result.status == "skipped":
            stats.skipped_files += 1
            stats.skipped_bytes += result.bytes_skipped
        else:
            stats.failed_files += 1
            stats.failed_bytes += result.bytes_failed

        stats.elapsed_time = max(0.0, time.monotonic() - operation_started)
        stats.pending_bytes = max(
            0,
            stats.total_bytes
            - stats.processed_bytes
            - stats.failed_bytes
            - stats.skipped_bytes,
        )
        stats.average_speed_mbps = (
            stats.processed_bytes / 1_000_000 / stats.elapsed_time
            if stats.elapsed_time > 0
            else 0.0
        )
        remaining = max(0, stats.total_files - stats.processed_files)
        average_per_file = (
            stats.elapsed_time / stats.processed_files
            if stats.processed_files
            else 0.0
        )
        stats.eta_seconds = average_per_file * remaining
        stats.current_file = result.source
        stats.current_destination = result.destination
        stats.current_status = result.status
        self._notify()

    @staticmethod
    def _safe_size(path: str) -> int:
        try:
            return os.path.getsize(path)
        except OSError:
            return 0

    @classmethod
    def _coerce_operation(cls, operation) -> OPERATIONS:
        if isinstance(operation, cls.OPERATIONS):
            return operation
        if isinstance(operation, str):
            try:
                return cls.OPERATIONS(operation.lower())
            except ValueError:
                pass
        raise ValueError("operation must be OPERATIONS.ENCRYPT or OPERATIONS.DECRYPT")

    def add_listener(self, callback: Callable) -> None:
        """Register a callback invoked after selection and statistics updates."""
        if not callable(callback):
            raise TypeError("callback must be callable")
        if callback not in self._listeners:
            self._listeners.append(callback)

    def remove_listener(self, callback: Callable) -> bool:
        """Remove a previously registered statistics callback."""
        try:
            self._listeners.remove(callback)
            return True
        except ValueError:
            return False

    def add_event_listener(self, callback: Callable) -> None:
        """Register a callback for file_started and file_completed events."""
        if not callable(callback):
            raise TypeError("callback must be callable")
        if callback not in self._event_listeners:
            self._event_listeners.append(callback)

    def remove_event_listener(self, callback: Callable) -> bool:
        """Remove a previously registered engine event callback."""
        try:
            self._event_listeners.remove(callback)
            return True
        except ValueError:
            return False

    def _statistics_snapshot(self) -> "EngineStatistics":
        return replace(
            self.statistics,
            results=[replace(result) for result in self.statistics.results],
        )

    def _notify_event(self, event: "EngineEvent") -> None:
        for callback in tuple(self._event_listeners):
            try:
                callback(event)
            except Exception:
                # A presentation/monitoring callback must not interrupt processing.
                continue

    def _notify(self) -> None:
        for callback in tuple(self._listeners):
            try:
                callback(self.statistics)
            except Exception:
                # A presentation/monitoring callback must not interrupt processing.
                continue

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("AssuranceEngine is closed")

    def _ensure_available(self) -> None:
        self._ensure_open()
        if self._running:
            raise RuntimeError("AssuranceEngine is processing an operation")

    def close(self) -> None:
        """Zeroize the engine's mutable key copy and close the instance."""
        if self._running:
            raise RuntimeError("cannot close AssuranceEngine while it is running")
        if self._closed:
            return
        for index in range(len(self._key)):
            self._key[index] = 0
        self._closed = True

    def __enter__(self):
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    async def __aenter__(self):
        self._ensure_open()
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        self.close()


@dataclass
class FileOperationResult:
    """Outcome and integrity metadata for one processed file."""

    source: str
    destination: str
    status: str
    bytes_processed: int
    duration: float
    bytes_failed: int = 0
    bytes_skipped: int = 0
    sha256_before: str | None = None
    sha256_after: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    partial_effects: tuple[str, ...] = ()


@dataclass(frozen=True)
class EngineEvent:
    """Immutable lifecycle event emitted by an assurance operation."""

    event_type: str
    operation: str
    source: str
    destination: str
    timestamp: float
    result: FileOperationResult | None = None
    statistics: "EngineStatistics | None" = None


@dataclass
class EngineStatistics:
    """Live aggregate statistics for the current assurance operation."""

    operation: str | None = None
    status: str = "idle"
    total_files: int = 0
    processed_files: int = 0
    successful_files: int = 0
    failed_files: int = 0
    skipped_files: int = 0
    total_bytes: int = 0
    processed_bytes: int = 0
    failed_bytes: int = 0
    skipped_bytes: int = 0
    pending_bytes: int = 0
    elapsed_time: float = 0.0
    average_speed_mbps: float = 0.0
    eta_seconds: float = 0.0
    current_file: str | None = None
    current_destination: str | None = None
    current_status: str | None = None
    results: list[FileOperationResult] = field(default_factory=list)


__all__ = [
    "AssuranceEngine",
    "EngineEvent",
    "EngineStatistics",
    "FileOperationResult",
]
