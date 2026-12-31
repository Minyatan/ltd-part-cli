import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import __version__

FORMAT = 2
FIELDS = {
    "format", "version", "minimum_compiler_version", "name", "source",
    "texture", "model", "physics", "resources", "icon", "icon_source",
    "extra_textures", "orders", "settings", "eye_accessory",
}

VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$")


def read_json(path):
    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def invalid_number(value):
        raise ValueError(f"Invalid JSON number: {value}")

    with path.open(encoding="utf-8") as source:
        return json.load(source, object_pairs_hook=unique_keys, parse_constant=invalid_number)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def version_key(value):
    if not isinstance(value, str):
        raise ValueError(f"Expected a semantic version, got {value!r}")

    match = VERSION.fullmatch(value)
    if match is None:
        raise ValueError(f"Expected a semantic version, got {value!r}")
    
    major, minor, patch, prerelease, metadata = match.groups()
    identifiers = []

    if prerelease:
        for item in prerelease.split("."):
            if not item:
                raise ValueError(f"Invalid prerelease version: {value}")

            if item.isdigit():
                if len(item) > 1 and item.startswith("0"):
                    raise ValueError(f"Invalid prerelease version: {value}")
                identifiers.append((0, int(item)))
            else:
                identifiers.append((1, item))

    if metadata:
        for item in metadata.split("."):
            if not item:
                raise ValueError(f"Invalid build metadata: {value}")

    is_release = prerelease is None
    return int(major), int(minor), int(patch), is_release, tuple(identifiers)


def check_versions(spec):
    if type(spec.get("format")) is not int or spec["format"] != FORMAT:
        raise ValueError(f"Only bundle format {FORMAT} is supported")
    
    if spec.get("version") is not None:
        version_key(spec["version"])
    
    minimum = spec.get("minimum_compiler_version")
    if minimum is not None and version_key(minimum) > version_key(__version__):
        raise ValueError(f"This content needs compiler {minimum} or newer. You have {__version__}")


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_]+", value):
        raise ValueError(f"Use letters, digits and underscores in internal names: {value!r}")
    
    return value


def asset(folder, value):
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise ValueError("Artwork paths must be relative to the bundle")
    
    path = (folder.joinpath(value)).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        raise ValueError(f"Missing artwork or path outside its bundle: {value}")
    
    return path


def asset_map(folder, filenames):
    files = {}
    for name, filename in filenames.items():
        files[name] = asset(folder, filename)
    
    return files


def optional_asset(folder, filename):
    if filename is None:
        return None

    return asset(folder, filename)


def check_resource_paths(resources):
    for relative in resources:
        path = Path(relative)
        invalid_path = not path.parts or path.is_absolute() or ".." in path.parts or "\\" in relative
        if invalid_path:
            raise ValueError(f"Invalid companion resource path: {relative}")

        if path.parts[0] not in {"Tex", "Shader", "Phive"}:
            raise ValueError(f"Invalid companion resource path: {relative}")


@dataclass
class Bundle:
    spec: dict
    png: Path | None
    models: dict
    physics: dict
    resources: dict
    icon: Path | None
    extra_textures: dict

    @classmethod
    def load(cls, path):
        spec = read_json(path)
        if not isinstance(spec, dict):
            raise ValueError("part.json must contain an object")
        
        unknown = set(spec) - FIELDS
        if unknown:
            raise ValueError(f"Unknown part.json fields: {', '.join(sorted(unknown))}")
        
        check_versions(spec)
        identifier(spec.get("name"))
        identifier(spec.get("source"))

        for field in ("settings", "extra_textures"):
            if not isinstance(spec.get(field, {}), dict):
                raise ValueError(f"{field} must be an object")
        
        if spec.get("eye_accessory") is not None and not isinstance(spec["eye_accessory"], dict):
            raise ValueError("eye_accessory must be an object")
        
        has_settings = bool(spec.get("settings")) or spec.get("eye_accessory") is not None
        if has_settings and not spec.get("minimum_compiler_version"):
            raise ValueError("Settings bundles need minimum_compiler_version")
        
        orders = spec.get("orders", [])
        if not isinstance(orders, list):
            raise ValueError("orders must be a list")
        
        for order in orders:
            identifier(order)
        
        if spec.get("icon_source") is not None and not isinstance(spec["icon_source"], str):
            raise ValueError("icon_source must be a string")

        folder = path.parent
        png = optional_asset(folder, spec.get("texture"))
        models = spec.get("model")

        if isinstance(models, str):
            models = {"ModelUnit": models}
        elif models is None:
            models = {}
        elif not isinstance(models, dict):
            raise ValueError("model must be a file path or an object of model slots and file paths")

        models = asset_map(folder, models)
        physics = spec.get("physics", {})
        resources = spec.get("resources", {})

        if not isinstance(physics, dict) or not isinstance(resources, dict):
            raise ValueError("physics and resources must be objects of paths")

        physics = asset_map(folder, physics)
        check_resource_paths(resources)
        resources = asset_map(folder, resources)

        if models and not spec.get("minimum_compiler_version"):
            raise ValueError("Model bundles need minimum_compiler_version")

        icon = optional_asset(folder, spec.get("icon"))
        extra = asset_map(folder, spec.get("extra_textures", {}))

        return cls(spec, png, models, physics, resources, icon, extra)


def load_modpack(path):
    pack = read_json(path)
    allowed = {"format", "name", "id", "version", "minimum_compiler_version"}

    if not isinstance(pack, dict) or set(pack) != allowed:
        raise ValueError(f"{path}: expected format, name, id, version and minimum_compiler_version")

    check_versions(pack)
    if not isinstance(pack["name"], str) or not pack["name"].strip():
        raise ValueError("A modpack needs a name")

    if not isinstance(pack["id"], str) or not pack["id"].strip():
        raise ValueError("A modpack needs an id")

    version_key(pack["version"])
    version_key(pack["minimum_compiler_version"])
    
    return pack


def discover(folder):
    if not folder.is_dir():
        raise ValueError("--parts must be an extracted bundle folder")
    
    parts = []
    packs = []

    def visit(directory):
        for path in sorted(directory.iterdir()):
            if path.is_symlink():
                raise ValueError(f"Extract bundles without symlinks: {path}")
            
            if path.is_dir():
                visit(path)
            elif path.name == "part.json":
                parts.append(path)
            elif path.name == "modpack.json":
                packs.append(load_modpack(path))

    visit(folder)
    if not parts:
        raise ValueError("No part.json files found.")
    
    return parts, packs
