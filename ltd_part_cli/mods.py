import shutil

from . import __version__, byml
from .bundles import FORMAT, identifier, read_json, version_key


def check_compiler_version(record):
    minimum = record.get("minimum_compiler_version")
    if minimum is not None and version_key(minimum) > version_key(__version__):
        raise ValueError(f"This mod needs compiler {minimum} or newer. You have {__version__}")


def load(mod, root, output):
    if mod == root or mod.is_relative_to(root):
        raise ValueError("Keep the existing mod outside the original game dump")

    if output == mod or output.is_relative_to(mod):
        raise ValueError("Write the updated mod to a new folder outside the existing mod")

    report_path = mod.joinpath("build-report.json")
    romfs = mod.joinpath("romfs")
    if not report_path.is_file() or not romfs.is_dir():
        raise ValueError("--mod must be a generated mod folder containing build-report.json and romfs")

    for path in mod.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"The existing mod must not contain symlinks: {path}")

    report = read_json(report_path)
    if not isinstance(report, dict):
        raise ValueError("build-report.json must contain an object")

    report_format = report.get("format")
    if type(report_format) is not int or not 1 <= report_format <= FORMAT:
        raise ValueError("The existing mod uses an unsupported build-report format")

    check_compiler_version(report)

    for field in ("parts", "modpacks", "allocations"):
        if not isinstance(report.get(field), list):
            raise ValueError(f"build-report.json needs a {field} list")

    names = set()
    assigned = set()
    for part in report["parts"]:
        if not isinstance(part, dict):
            raise ValueError("The existing mod has a malformed part record")

        name = identifier(part.get("name"))
        category = identifier(part.get("category"))
        part_id = part.get("id")
        if category == "Hair":
            limit = 65535
        else:
            limit = 255
        if type(part_id) is not int or not 0 <= part_id <= limit:
            raise ValueError(f"The existing mod has an invalid ID for {name}")

        if name in names or (category, part_id) in assigned:
            raise ValueError(f"The existing mod has duplicate part names or IDs: {name}")
        names.add(name)
        assigned.add((category, part_id))
        check_compiler_version(part)

    for modpack in report["modpacks"]:
        if not isinstance(modpack, dict):
            raise ValueError("The existing mod has a malformed modpack record")
        check_compiler_version(modpack)

    for allocation in report["allocations"]:
        if not isinstance(allocation, dict) or not isinstance(allocation.get("path"), str):
            raise ValueError("The existing mod has a malformed allocation record")

    tables = sorted(romfs.joinpath("RSDB").glob("MiiParts.Product.*.rstbl.byml.zs"))
    if len(tables) != 1 or not romfs.joinpath("Pack/MiiParts.pack.zs").is_file():
        raise ValueError("The existing mod is missing its generated Mii part tables")

    relative = tables[0].relative_to(romfs)
    if not root.joinpath(relative).is_file():
        raise ValueError("Use the original game dump that this mod was built for")

    return report


def check_parts(report, rows):
    actual = {}
    for row in rows:
        name = byml.scalar(row["FileName"])
        identity = byml.scalar(row["Category"]), byml.scalar(row["PartsIndex"])
        if name in actual:
            raise ValueError(f"The existing part database has a duplicate definition: {name}")
        actual[name] = identity

    for part in report["parts"]:
        expected = part["category"], part["id"]
        if actual.get(part["name"]) != expected:
            raise ValueError(f"The existing mod's report and part database disagree: {part['name']}")


def merge_allocations(previous, updated):
    allocations = {}
    for allocation in previous:
        allocations[allocation["path"]] = allocation
    for allocation in updated:
        allocations[allocation["path"]] = allocation
    return list(allocations.values())


def copy_remaining(mod, stage):
    for source in sorted(mod.rglob("*")):
        if not source.is_file():
            continue

        output = stage.joinpath(source.relative_to(mod))
        if not output.exists():
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, output)
