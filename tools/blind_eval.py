"""Run the blind-set savers through Blackoutpy and referee every verdict.

The referee takes each crash image from tools/ref_enumerator.py, writes it to a real
temporary directory and calls the saver's own load() on it, so it shares no
enumeration or verdict code with the checker it judges.
"""

import argparse
import importlib.util
import inspect
import json
import os
from pathlib import Path
import sys
import tempfile

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO_ROOT), str(REPO_ROOT / "tools")]

import blackoutpy  # noqa: E402
from blackoutpy.session import run_recorded  # noqa: E402
import ref_enumerator  # noqa: E402
from blackoutpy.saver import _snapshot_vfs  # noqa: E402

OLD = {"theme": "dark", "volume": 3}
NEW = {"theme": "light", "volume": 7}
PROPERTIES = ("ATOMICITY", "DURABILITY")
MODELS = ("strict", "relaxed")


def _load_module(path):
    name = f"_blind_{path.parent.name}_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _cases(root):
    for path in sorted(root.glob("*/*.py")):
        module = _load_module(path)
        label = f"{path.parent.name}/{path.stem}"
        first = path.read_text(encoding="utf-8").splitlines()[0]
        belief = ""
        if first.startswith("# Author believes"):
            belief = "not safe" if "not crash-safe" in first else "safe"
        for name, func in inspect.getmembers(module, inspect.isfunction):
            if name == "save" or name.startswith("save_"):
                suffix = "" if name == "save" else f":{name}"
                yield label + suffix, func, module.load, belief


def _target(root):
    return os.path.join(root, "data", "state.json")


def _record(save):
    """Return the operation log of save(NEW) on the state that save(OLD) left behind."""
    before = run_recorded(lambda root: save(_target(root), OLD), dirs=["data"], funcs=(save,))
    dirs, files = _snapshot_vfs(before.vfs)

    def _new(root):
        save(_target(root), NEW)
        blackoutpy.ack("new")

    return run_recorded(_new, dirs=sorted({"data", *dirs}), files=files, funcs=(save,)).oplog


def _observed_paths(oplog):
    paths = set(oplog.get("setup", {}).get("files", {}))
    for call in oplog["calls"]:
        if call["call"] in ("create", "write", "truncate"):
            paths.add(call.get("path"))
        if call["call"] == "rename":
            paths.update((call.get("src"), call.get("dst")))
    return sorted(p for p in paths if p)


def _recovered(image, paths, load):
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "data"))
        for path, data in zip(paths, image):
            if data is not None:
                real = Path(tmp, path)
                real.parent.mkdir(parents=True, exist_ok=True)
                real.write_bytes(data)
        try:
            return True, load(_target(tmp))
        except Exception:
            return False, None


def _referee(oplog, load, model, torn):
    paths = _observed_paths(oplog)
    status = dict.fromkeys(PROPERTIES, "SAFE")
    acked = False
    images_by_point = ref_enumerator.reference_images(oplog, paths, model, torn)
    for k, images in enumerate(images_by_point):
        acked = acked or any(c["call"] == "ack" for c in oplog["calls"][:k])
        for image in images:
            ok, value = _recovered(image, paths, load)
            if not ok or value not in (OLD, NEW):
                status["ATOMICITY"] = "UNSAFE"
            if acked and (not ok or value != NEW):
                status["DURABILITY"] = "UNSAFE"
    return status


def _combined(by_model, prop):
    strict, relaxed = by_model["strict"][prop], by_model["relaxed"][prop]
    if strict == "UNSAFE":
        return "UNSAFE"
    if relaxed == "UNSAFE":
        return "DEPENDS ON FILESYSTEM"
    return "SAFE" if (strict, relaxed) == ("SAFE", "SAFE") else "NO FAILURE FOUND"


def evaluate(save, load, torn):
    """Return one result row: tool verdicts and whether the referee agrees."""
    try:
        tool = {}
        for model in MODELS:
            report = blackoutpy.check_saver(save, load, OLD, NEW, model=model, torn=torn)
            tool[model] = {p: report.verdicts[p].status for p in PROPERTIES}
    except blackoutpy.BlackoutpyError as exc:
        return {"outcome": "refused", "detail": f"{type(exc).__name__}: {exc}"}
    row = {"outcome": "verdict", **{p.lower(): _combined(tool, p) for p in PROPERTIES}}
    try:
        oplog = _record(save)
        ref = {model: _referee(oplog, load, model, torn) for model in MODELS}
    except ref_enumerator.TooManyWorlds:
        row["referee"] = "not run: too many worlds"
        return row
    wrong = [
        f"{model} {prop}: tool {tool[model][prop]}, referee {ref[model][prop]}"
        for model in MODELS for prop in PROPERTIES
        if tool[model][prop] != ref[model][prop]
        and not (tool[model][prop] == "NO FAILURE FOUND" and ref[model][prop] == "SAFE")
    ]
    row["referee"] = "; ".join(wrong) if wrong else "agrees"
    return row


def main(argv=None):
    """Print one JSON result per saver and a summary; exit 1 on any disagreement."""
    parser = argparse.ArgumentParser(description="Referee the blind-set savers.")
    parser.add_argument("root", nargs="?", default=str(REPO_ROOT / "blindsets"))
    parser.add_argument("--torn", action="store_true")
    parser.add_argument("--out", help="also write the results as JSON to this file")
    args = parser.parse_args(argv)
    rows = []
    for label, save, load, belief in _cases(Path(args.root)):
        row = {"saver": label, "author_believes": belief, **evaluate(save, load, args.torn)}
        rows.append(row)
        print(json.dumps(row), flush=True)
    decided = [r for r in rows if r["outcome"] == "verdict"]
    summary = {
        "savers": len(rows),
        "verdicts": len(decided),
        "refused": len(rows) - len(decided),
        "referee_agrees": sum(r["referee"] == "agrees" for r in decided),
        "disagreements": sum(r["referee"] not in ("agrees", "not run: too many worlds") for r in decided),
        "not_refereed": sum(r["referee"].startswith("not run") for r in decided),
        "torn": args.torn,
    }
    print(json.dumps({"summary": summary}))
    if args.out:
        text = json.dumps({"summary": summary, "savers": rows}, indent=2, sort_keys=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8", newline="\n")
    return 1 if summary["disagreements"] else 0


if __name__ == "__main__":
    sys.exit(main())
