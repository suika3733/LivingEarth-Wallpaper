"""同目录临时文件。写入完成才替换目标，失败保留旧文件。"""
from contextlib import contextmanager
from pathlib import Path
from tempfile import mkstemp
import os


@contextmanager
def staged_file(destination):
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = mkstemp(dir=dest.parent, prefix=".partial-", suffix=dest.suffix + ".tmp")
    os.close(fd)
    try:
        yield Path(temp)
        os.replace(temp, dest)
    finally:
        Path(temp).unlink(missing_ok=True)
