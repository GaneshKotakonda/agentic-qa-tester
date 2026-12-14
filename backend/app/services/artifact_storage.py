"""Access only recognized files inside API-managed run directories."""

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID


ARTIFACT_TYPES = {
    "result.json": ("application/json", 16 * 1024),
    "failure.png": ("image/png", 8 * 1024 * 1024),
    "trace.zip": ("application/zip", 16 * 1024 * 1024),
}
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def valid_run_id(run_id: str) -> bool:
    try:
        return str(UUID(run_id)) == run_id
    except ValueError:
        return False


def managed_directory(root: Path, run_id: str, registered_path: str | None) -> bool:
    return valid_run_id(run_id) and registered_path == str(root / run_id)


@contextmanager
def open_artifact(root: Path, filename: str, *, run_id: str | None = None):
    """Open by directory descriptor so validation and reading use the same file."""
    _, maximum_size = ARTIFACT_TYPES[filename]
    if run_id is not None and not valid_run_id(run_id):
        raise OSError("Artifact is unavailable")
    root_fd = os.open(root, DIRECTORY_FLAGS)
    try:
        directory_fd = root_fd
        if run_id is not None:
            directory_fd = os.open(run_id, DIRECTORY_FLAGS, dir_fd=root_fd)
        try:
            fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= maximum_size:
                    raise OSError("Artifact is unavailable")
                yield file
        finally:
            if directory_fd != root_fd:
                os.close(directory_fd)
    finally:
        os.close(root_fd)


def available_artifacts(root: Path, run_id: str, registered_path: str | None) -> list[str]:
    if not managed_directory(root, run_id, registered_path):
        return []
    available = []
    for filename in ARTIFACT_TYPES:
        try:
            with open_artifact(root, filename, run_id=run_id):
                available.append(filename)
        except OSError:
            continue
    return available
