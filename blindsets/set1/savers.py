import json
import os


def _sync_dir(path):
    dir_path = os.path.dirname(os.path.abspath(path))
    dir_fd = os.open(dir_path, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def save_1(path, value):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)


def save_2(path, value):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)
        f.flush()


def save_3(path, value):
    bak_path = path + ".bak"
    if os.path.exists(path):
        with open(path, "rb") as src:
            previous = src.read()
        with open(bak_path, "wb") as dst:
            dst.write(previous)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)


def save_4(path, value):
    new_path = path + ".new"
    with open(new_path, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)
    if os.path.exists(path):
        os.remove(path)
    os.rename(new_path, path)


def save_5(path, value):
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)
    os.replace(tmp_path, path)


def save_6(path, value):
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)


def save_7(path, value):
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)
    _sync_dir(path)


def save_8(path, value):
    log_path = path + ".log"
    entry = json.dumps(value, separators=(",", ":")) + "\n"
    with open(log_path, "a", encoding="utf-8") as log_f:
        log_f.write(entry)
        log_f.flush()
        os.fsync(log_f.fileno())
    _sync_dir(log_path)

    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(value, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)
    _sync_dir(path)

    if os.path.exists(log_path):
        os.remove(log_path)
        _sync_dir(log_path)


def load(path):
    log_path = path + ".log"
    has_log = os.path.exists(log_path)
    value = None
    has_value = False

    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                value = json.load(f)
                has_value = True
        except json.JSONDecodeError:
            if not has_log:
                raise

    if has_log:
        with open(log_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.endswith("\n"):
                    continue
                text = line.strip()
                if not text:
                    continue
                try:
                    value = json.loads(text)
                    has_value = True
                except json.JSONDecodeError:
                    continue

    if not has_value:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        raise FileNotFoundError(path)

    return value