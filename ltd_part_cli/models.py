import copy
from pathlib import PurePosixPath

from . import byml
from .bundles import identifier


def references(row, path=()):
    found = []
    value = byml.scalar(row)

    if not isinstance(value, dict):
        return found

    for key, item in value.items():
        if key in {"Fmdb", "PhivePhcl"} and byml.scalar(item):
            found.append((path, key, byml.scalar(item)))
        else:
            nested = references(item, path + (key,))
            found.extend(nested)
    return found


def slot_name(path):
    names = []

    for key in path:
        if isinstance(key, int):
            names.append(f"0x{key:08x}")
        else:
            names.append(key)
    
    return "/".join(names)


def find_model_slot(row, path):
    value = row
    for key in path:
        value = byml.scalar(value)[key]
    
    return value


def resource(reference, kind):
    path = PurePosixPath(reference)

    if kind == "Fmdb":
        if not reference.startswith("Work/Model/") or path.suffix != ".fmdb" or path.parent.name != "output":
            raise ValueError(f"Invalid model reference: {reference}")

        container = path.parent.parent
        name = identifier(container.name)
        return f"Model/{name}.bfres.zs"

    if not reference.startswith("Work/Phive/Cloth/") or path.suffix != ".phcl":
        raise ValueError(f"Invalid physics reference: {reference}")

    return f"Phive/Cloth/{identifier(path.stem)}.Nin_NX_NVN.bphcl"


def export(resources, source, stage):
    files = {"Fmdb": {}, "PhivePhcl": {}}
    copied = {}

    for path, kind, reference in references(source):
        relative = resource(reference, kind)
        if relative not in copied:
            original = resources.raw(relative)

            if kind == "Fmdb":
                resources.tomo.check_bfres(original)

            filename = PurePosixPath(relative).name.removesuffix(".zs")

            if kind == "Fmdb":
                folder = "models"
            else:
                folder = "physics"
            
            output = stage.joinpath(folder, filename)
            output.parent.mkdir(exist_ok=True)
            output.write_bytes(original.read_bytes())
            copied[relative] = output.relative_to(stage).as_posix()

        files[kind][slot_name(path)] = copied[relative]

    return files["Fmdb"], files["PhivePhcl"]


def new_paths(name, reference, kind):
    old_path = PurePosixPath(reference)

    if kind == "Fmdb":
        container = old_path.parent.parent
        group = name + "_" + container.name
        relative = f"Model/{group}.bfres.zs"
        reference = str(container.parent / group / "output" / old_path.name)
    else:
        group = name + "_" + old_path.stem
        relative = f"Phive/Cloth/{group}.Nin_NX_NVN.bphcl"
        reference = str(old_path.with_name(group + ".phcl"))
    
    return relative, reference


def check_model_names(tomo, asset, source, relative):
    details = tomo.check_bfres(asset)
    model_names = set()
    for model in details.get("model_list", []):
        model_names.add(model["name"])

    required_names = set()
    for path, kind, reference in references(source):
        if kind == "Fmdb" and resource(reference, kind) == relative:
            required_names.add(PurePosixPath(reference).stem)

    missing_names = required_names - model_names
    if missing_names:
        names = ", ".join(sorted(missing_names))
        raise ValueError(f"Keep these BFRES internal model names: {names}")


def apply(bundle, resources, source, definition, row, romfs):
    supplied = {"Fmdb": bundle.models, "PhivePhcl": bundle.physics}
    known = {"Fmdb": set(), "PhivePhcl": set()}
    outputs = {}
    report = []
    name = bundle.spec["name"]

    for path, kind, reference in references(source):
        slot = slot_name(path)
        known[kind].add(slot)
        asset = supplied[kind].get(slot)
        if asset is None:
            raise ValueError(f"Missing {kind} asset for {slot}")

        relative = resource(reference, kind)
        new_relative, new_reference = new_paths(name, reference, kind)

        if new_relative in outputs and outputs[new_relative] != asset:
            raise ValueError(f"Slots in {relative} must use the same file")

        if new_relative not in outputs:
            output = romfs.joinpath(new_relative)

            if resources.exists(new_relative) or output.exists():
                raise ValueError(f"Resource already exists: {new_relative}")
            
            if kind == "Fmdb":
                check_model_names(resources.tomo, asset, source, relative)
                resources.tomo.compress(asset, output)
            else:
                data = asset.read_bytes()

                if len(data) < 48 or data[:5] != b"Phive":
                    raise ValueError(f"Not a native Phive physics file: {asset}")
                
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(data)

            resources.new_sources[new_relative] = relative
            outputs[new_relative] = asset
            report.append(new_relative)

        top = path[0]

        if top not in definition:
            definition[top] = copy.deepcopy(source[top])
        
        for target in (definition, row):
            byml.set_value(find_model_slot(target, path), kind, new_reference)

    for kind, assets in supplied.items():
        unknown = set(assets) - known[kind]
        if unknown:
            raise ValueError(f"Unknown {kind} slots for this source: {', '.join(sorted(unknown))}")

    return report
