"""Резервная копия настроенной базы PostgreSQL."""

import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from tempfile import mkstemp

from .settings import DB_CONFIG, PROJECT_ROOT


def main() -> int:
    pg_dump = shutil.which("pg_dump")
    if pg_dump is None:
        print("Не найден pg_dump. Добавьте папку bin PostgreSQL в PATH.", file=sys.stderr)
        return 1

    env = os.environ.copy()
    env["PGPASSWORD"] = DB_CONFIG["password"]
    env.setdefault("PGCONNECT_TIMEOUT", str(DB_CONFIG["connect_timeout"]))

    backup_dir = PROJECT_ROOT / "backup"
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
    backup_path = backup_dir / f"rema_{timestamp}.dump"
    try:
        backup_dir.mkdir(exist_ok=True)
        fd, temp_name = mkstemp(prefix="rema_", suffix=".partial", dir=backup_dir)
        temp_path = Path(temp_name)
        try:
            os.close(fd)
            result = subprocess.run(
                [
                    pg_dump,
                    "--host", DB_CONFIG["host"],
                    "--port", str(DB_CONFIG["port"]),
                    "--username", DB_CONFIG["user"],
                    "--dbname", DB_CONFIG["database"],
                    "--no-password",
                    "--format=custom",
                    "--file", str(temp_path),
                ],
                env=env,
            )
            if result.returncode:
                return result.returncode
            temp_path.rename(backup_path)
        finally:
            temp_path.unlink(missing_ok=True)
    except OSError as error:
        print(f"Не удалось сохранить резервную копию: {error}", file=sys.stderr)
        return 1

    print(f"Резервная копия создана: {backup_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
