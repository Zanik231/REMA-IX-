"""Краткий вывод сбора и подробный журнал для приложения Windows."""
import sys
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from threading import Lock


class _LogTee:
    def __init__(self, console, logfile, lock, verbose):
        self.console, self.logfile, self.lock = console, logfile, lock
        self.verbose = verbose

    def write(self, text, *, detail=False):
        with self.lock:
            if not detail or self.verbose:
                self.console.write(text)
            if self.logfile is not None:
                self.logfile.write(text)
                self.logfile.flush()
        return len(text)

    def flush(self):
        with self.lock:
            self.console.flush()
            if self.logfile is not None:
                self.logfile.flush()

    def __getattr__(self, name):
        return getattr(self.console, name)


@contextmanager
def collection_output(logfile, *, verbose):
    lock = Lock()
    with redirect_stdout(_LogTee(sys.stdout, logfile, lock, verbose)), \
            redirect_stderr(_LogTee(sys.stderr, logfile, lock, verbose)):
        yield


def detail(message, *, show=False):
    """Записать строку в журнал и показать её в консоли при show или --verbose."""
    stream = sys.stdout
    if show:
        print(message, flush=True)
    elif isinstance(stream, _LogTee):
        stream.write(message + "\n", detail=True)
        if stream.verbose:
            stream.flush()
