import copy
import json
import re
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

from . import byml
from .bundles import read_json, write_json

PACK = "Pack/MiiParts.pack.zs"
TEXTURES = "Tex/Pack/MiiParts.bntx.zs"
ICONS = "Tex/Pack/MiiEditorIcon.bntx.zs"


def allocation_entry(table, resource_name):
    if resource_name in table["paths"]:
        return table["paths"], resource_name

    checksum = zlib.crc32(resource_name.encode())
    key = f"0x{checksum:08x}"
    return table["crc"], key


class Tomo:
    def __init__(self, executable=None):
        if sys.platform == "win32":
            filename = "tomo.exe"
        else:
            filename = "tomo"

        bundled = Path(__file__).resolve().parent.joinpath("bin", filename)

        if executable:
            candidate = executable
        elif bundled.is_file():
            candidate = bundled
        else:
            candidate = shutil.which("tomo")

        if not candidate:
            raise ValueError("Bundled TomoCLI was not found. Use a complete release bundle or pass --tomo /path/to/tomo")

        found = shutil.which(str(candidate))
        self.executable = str(Path(found or candidate).resolve())
        version = self.run("--version").stdout.strip()
        match = re.search(r"tomo (\d+)\.(\d+)\.(\d+)", version)

        if match is None:
            raise ValueError("TomoCLI 1.9.0 or newer is required")

        major, minor, patch = match.groups()
        version_numbers = (int(major), int(minor), int(patch))

        if version_numbers < (1, 9, 0):
            raise ValueError("TomoCLI 1.9.0 or newer is required")

        self.version = version

    def run(self, *arguments):
        command = [self.executable, "--color", "never"]

        for argument in arguments:
            command.append(str(argument))
            
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")

        if result.returncode:
            detail = result.stderr.strip() or result.stdout.strip()
            operation = " ".join(command[3:5])
            raise ValueError(f"TomoCLI {operation} failed:\n{detail}")

        return result

    def load_byml(self, binary, yaml_path):
        self.run("byml", "extract", binary, "-o", yaml_path)
        return byml.load(yaml_path)

    def save_byml(self, document, binary, yaml_path):
        byml.save(yaml_path, document)
        binary.parent.mkdir(parents=True, exist_ok=True)
        self.run("byml", "pack", yaml_path, "-o", binary, "--force")

    def compress(self, raw, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        self.run("zs", "pack", raw, "-o", output, "--level", "10")

    def check_bfres(self, path):
        result = self.run("bfres", "info", path, "--list", "--json")

        try:
            details = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise ValueError(f"TomoCLI returned invalid BFRES information for {path}") from error

        if type(details.get("models")) is not int or details["models"] < 1:
            raise ValueError(f"{path} does not contain a BFRES model")

        return details


class Resources:
    def __init__(self, root, workspace, tomo, mod_root=None):
        self.root = root
        self.mod_root = mod_root
        self.workspace = workspace
        self.tomo = tomo
        self.documents = {}
        self.changed = set()
        self.raw_files = {}
        self.original_files = {}
        self.archives = {}
        self.new_sources = {}
        self.counter = 0

    def temporary(self, suffix):
        self.counter += 1
        return self.workspace.joinpath(f"work-{self.counter}{suffix}")

    def table(self, name):
        matches = sorted((self.root.joinpath("RSDB")).glob(f"{name}.Product.*.rstbl.byml.zs"))

        if len(matches) != 1:
            raise ValueError(f"Expected exactly one {name} table in the game's RSDB folder")

        return matches[0].relative_to(self.root).as_posix()

    def source_file(self, relative):
        if self.mod_root is not None:
            mod_file = self.mod_root.joinpath(relative)
            if mod_file.exists():
                return mod_file

        return self.root.joinpath(relative)

    def exists(self, relative):
        return self.source_file(relative).exists()

    def raw(self, relative, original=False):
        files = self.raw_files
        source = self.source_file(relative)
        if original:
            files = self.original_files
            source = self.root.joinpath(relative)

        if relative not in files:
            if not source.is_file():
                raise ValueError(f"Missing original resource: {relative}")

            if relative.endswith(".zs"):
                raw = self.temporary(".raw")
                self.tomo.run("zs", "extract", source, "-o", raw)
            else:
                raw = source

            files[relative] = raw
        
        return files[relative]

    def document(self, relative):
        if relative not in self.documents:
            self.documents[relative] = self.tomo.load_byml(self.raw(relative), self.temporary(".yaml"))

        return self.documents[relative]

    def texture_archive(self, relative, previews=False):
        if relative not in self.archives:
            directory = self.temporary(".textures")

            if previews:
                flag = "--raw-channels"
            else:
                flag = "--no-preview"

            self.tomo.run("bntx", "extract", self.raw(relative), flag, "-o", directory)
            self.archives[relative] = TextureArchive(directory, self.tomo)

        return self.archives[relative]

    def write_documents(self, romfs):
        for relative in sorted(self.changed):
            raw = self.temporary(".byml")
            self.tomo.save_byml(self.documents[relative], raw, self.temporary(".yaml"))
            output = romfs.joinpath(relative)

            if relative.endswith(".zs"):
                self.tomo.compress(raw, output)
            else:
                output.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(raw, output)

    def update_allocations(self, romfs, padding):
        matches = sorted((self.root.joinpath("System/Resource")).glob("ResourceSizeTable.*.rsizetable.zs"))
        if len(matches) != 1:
            raise ValueError("Expected exactly one resource-size table")

        table_path = matches[0].relative_to(self.root).as_posix()
        json_path = self.temporary(".json")
        self.tomo.run("rstbl", "extract", self.raw(table_path), "-o", json_path)

        table = read_json(json_path)
        original_table = None
        if self.mod_root is not None:
            original_json = self.temporary(".json")
            self.tomo.run("rstbl", "extract", self.raw(table_path, original=True), "-o", original_json)
            original_table = read_json(original_json)

        allocations = []

        for output in sorted(romfs.rglob("*")):
            if not output.is_file():
                continue

            relative = output.relative_to(romfs).as_posix()

            if relative == table_path:
                continue

            resource = relative.removesuffix(".zs")
            entries, key = allocation_entry(table, resource)

            baseline = self.new_sources.get(relative, relative)
            original_file = self.source_file(baseline)
            original_size = 0
            baseline_table = table

            if original_table is not None and self.root.joinpath(baseline).is_file():
                baseline_table = original_table
                original_raw = self.raw(baseline, original=True)
                original_size = original_raw.stat().st_size
            elif original_file.is_file():
                original_raw = self.raw(baseline)
                original_size = original_raw.stat().st_size

            edited = output

            if relative.endswith(".zs"):
                edited = self.temporary(".raw")
                self.tomo.run("zs", "extract", output, "-o", edited)

            if baseline != relative:
                if key in entries:
                    raise ValueError(f"Resource hash collision for {resource}")
                
                baseline_name = baseline.removesuffix(".zs")
                baseline_entries, baseline_key = allocation_entry(baseline_table, baseline_name)
                original = baseline_entries.get(baseline_key)

                if original is None:
                    raise ValueError(f"No source allocation for {baseline_name}")
            else:
                if not original_file.is_file() and key in entries:
                    raise ValueError(f"Resource hash collision for {resource}")
                
                baseline_entries, baseline_key = allocation_entry(baseline_table, resource)
                original = baseline_entries.get(baseline_key, 0)
            edited_size = edited.stat().st_size
            growth = max(0, edited_size - original_size)
            updated = original + growth + padding
            if baseline == relative:
                updated = max(updated, entries.get(key, 0))

            if updated > 0xFFFFFFFF:
                raise ValueError(f"Resource allocation overflow: {resource}")

            entries[key] = updated
            allocations.append({"path": resource, "original": original, "updated": updated})

        write_json(json_path, table)

        raw = self.temporary(".rsizetable")
        self.tomo.run("rstbl", "pack", json_path, "-o", raw)
        self.tomo.compress(raw, romfs.joinpath(table_path))

        return allocations


class TextureArchive:
    def __init__(self, directory, tomo):
        self.directory = directory
        self.tomo = tomo
        self.metadata = read_json(directory.joinpath("meta.json"))
        self.added = 0

    def find(self, name):
        matches = [texture for texture in self.metadata["textures"] if texture["name"] == name]
        if len(matches) != 1:
            raise ValueError(f"Expected one source texture named {name}")

        return matches[0]

    def preview(self, name):
        texture = self.find(name)
        png = self.directory.joinpath(Path(texture["data"]).with_suffix(".png"))

        if not png.is_file():
            raise ValueError(f"TomoCLI could not export a PNG preview for {name}")

        return png

    def add(self, source, name, png):
        if any(texture["name"] == name for texture in self.metadata["textures"]):
            raise ValueError(f"Texture name already exists: {name}")

        texture = copy.deepcopy(self.find(source))

        with png.open("rb") as image:
            header = image.read(24)

        if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
            raise ValueError(f"Not a PNG image: {png}")

        dimensions = struct.unpack(">II", header[16:24])
        if dimensions != (texture["width"], texture["height"]):
            raise ValueError(f"{png.name} is {dimensions}. expected {texture['width']}x{texture['height']}")

        if texture["array_count"] != 1 or texture["depth"] != 1:
            raise ValueError("Only non-array 2D textures are supported")

        original_data = self.directory.joinpath(texture["data"])
        texture["name"] = name
        texture["data"] = name + ".bin"

        shutil.copyfile(original_data, self.directory.joinpath(texture["data"]))
        shutil.copyfile(png, self.directory.joinpath(name + ".png"))

        self.metadata["textures"].append(texture)
        self.added += 1

    def pack(self, raw):
        write_json(self.directory.joinpath("meta.json"), self.metadata)
        result = self.tomo.run("bntx", "pack", self.directory, "--from-png", "-o", raw)
        expected = f"re-encoded {self.added} texture(s) from PNG"

        if expected not in result.stdout or "no encoder" in result.stderr:
            raise ValueError("TomoCLI did not encode every new PNG.")
