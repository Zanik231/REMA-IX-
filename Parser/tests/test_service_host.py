import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import windows_service


@unittest.skipUnless(os.name == "nt", "WinSW и идентификаторы каталогов NTFS")
class ServiceHostTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "private service"
        self.code = Path(temp.name) / "shared code"
        self.home.mkdir()
        for folder in ("scripts", "rema_parser", "sql"):
            (self.code / folder).mkdir(parents=True)
        for name in ("windows_service.py", "env.bat", "service_control.py"):
            shutil.copyfile(windows_service.CODE / "scripts" / name, self.code / "scripts" / name)
        shutil.copyfile(windows_service.CODE / "scripts/service_host.py", self.home / "service_host.py")
        (self.code / "rema_parser/__init__.py").touch()
        shutil.copyfile(windows_service.CODE / "rema_parser/settings.py", self.code / "rema_parser/settings.py")
        (self.code / "rema_parser/records.py").write_text("TOMSK_TIMEZONE = now_dt = None\n")
        (self.code / "rema_parser/cli.py").write_text(
            "def parse_args(argv): assert argv == ['--service']\n_run_once = None\n")
        (self.code / "config").mkdir()
        (self.code / "config/rema_config.bat").write_text("exit /b 9\n")
        (self.home / "config").mkdir()
        (self.home / "config/rema_config.bat").write_text('@set "DB_NAME=private_db"\n')
        (self.code / "scripts/check_full.py").write_text(
            "from rema_parser.settings import DB_CONFIG, PROJECT_ROOT\n"
            "def main():\n"
            "    return int(DB_CONFIG['database'] != 'private_db' or PROJECT_ROOT.name != 'private service')\n")
        self.command = [sys.executable, "-I", "-B", "-X", "utf8", str(self.home / "service_host.py")]
        subprocess.run([*self.command, "--bind", str(self.code)], check=True)

    def test_private_config_and_replaced_directory(self):
        subprocess.run([*self.command, "--check"], check=True)
        (self.code / "sql").rename(self.code / "old-sql")
        (self.code / "sql").mkdir()
        result = subprocess.run([*self.command, "--check"], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Изменились каталоги".encode(), result.stderr)

    def test_same_supervisor_reads_new_source_and_recovers_after_import_error(self):
        module = self.code / "rema_parser/cli.py"
        log = self.home / "job.log"
        job = {"request": None, "log": str(log)}
        source = (
            "from types import SimpleNamespace\n"
            "from .settings import PROJECT_ROOT\n"
            "import sys, os, json\n"
            "def parse_args(argv):\n"
            "    assert argv == ['--service', '--media-dir', 'shared media']\n"
            "    return SimpleNamespace()\n"
            "def _run_once(opts):\n"
            "    with open(opts.log, 'a', encoding='utf-8') as f:\n"
            "        print(json.dumps([str(PROJECT_ROOT), os.getpid(), 'versionA']), file=f)\n"
            "    return 8\n")
        module.write_text(source)
        modified = module.stat().st_mtime_ns
        with patch.object(windows_service, "ROOT", self.home), \
                patch.object(sys, "argv", ["host", "--media-dir", "shared media"]):
            self.assertEqual(windows_service.start_worker(job), 8)
            module.write_text("raise ImportError('test')\n")
            self.assertNotEqual(windows_service.start_worker(job), 0)
            module.write_text(source.replace("versionA", "versionB"))
            os.utime(module, ns=(modified, modified))
            self.assertEqual(windows_service.start_worker(job), 8)
        one, two = map(json.loads, log.read_text(encoding="utf-8").splitlines())
        self.assertEqual((Path(one[0]), Path(two[0])), (self.home, self.home))
        self.assertEqual((one[2], two[2]), ("versionA", "versionB"))
        self.assertNotIn(os.getpid(), (one[1], two[1]))
