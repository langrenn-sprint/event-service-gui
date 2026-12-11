"""Module for backup control adapter.

Reads and writes the backup control file (BACKUP_CONTROL_FILE), which the
deploy scripts read before each backup to see if backups are paused. Format:
langrenn-sprint/deploy#23.
"""

import json
import logging
import os
import tempfile
from pathlib import Path

# Readable by the deploy scripts on the host: the GUI container runs as root,
# and a temporary file is only readable by its owner.
CONTROL_FILE_MODE = 0o644


class BackupControlAdapter:
    """Class representing the backup control file."""

    @staticmethod
    def get_path() -> Path | None:
        """Path of the control file, or None if BACKUP_CONTROL_FILE is not set."""
        control_file = os.getenv("BACKUP_CONTROL_FILE", "").strip()
        return Path(control_file) if control_file else None

    def unavailable_reason(self) -> str:
        """Why the control file cannot be written, or "" if it can."""
        path = self.get_path()
        if path is None:
            return "BACKUP_CONTROL_FILE er ikke satt."
        folder = path.parent
        if not folder.is_dir():
            return f"Folderen {folder} (BACKUP_CONTROL_FILE) finnes ikke."
        if not os.access(folder, os.W_OK | os.X_OK):
            return f"Folderen {folder} (BACKUP_CONTROL_FILE) er ikke skrivbar."
        return ""

    def read(self) -> dict | None:
        """Read the control file.

        Returns:
            The parsed file, or None if BACKUP_CONTROL_FILE is not set, or the
            file is missing, unreadable or not a JSON object.
        """
        path = self.get_path()
        if path is None:
            return None
        try:
            with path.open(encoding="utf-8") as f:
                control = json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            logging.warning(f"Could not read backup control file {path}: {e}")
            return None
        return control if isinstance(control, dict) else None

    def write(self, control: dict) -> None:
        """Write the control file atomically.

        The content is written to a temporary file in the same folder, which
        then replaces the control file, so a reader never sees a half
        written file.

        Raises:
            RuntimeError: BACKUP_CONTROL_FILE is not set.
            OSError: The file could not be written.
        """
        path = self.get_path()
        if path is None:
            msg = "BACKUP_CONTROL_FILE is not set"
            raise RuntimeError(msg)
        fd, tmp_name = tempfile.mkstemp(
            dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(control, f, indent=2)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            Path(tmp_name).chmod(CONTROL_FILE_MODE)
            Path(tmp_name).replace(path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
