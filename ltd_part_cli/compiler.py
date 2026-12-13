import copy
import shutil
import tempfile
from pathlib import Path

from . import __version__, accessory, byml, models, mods
from .bundles import Bundle, discover, identifier, write_json
from .tomo import ICONS, PACK, TEXTURES, Resources


def check_paths(root, out=None):
    root = root.resolve()
    if not root.is_dir():
        raise ValueError("--romfs must be the extracted game ROMFS directory")
    
    if out is not None:
        if out.exists() or out.is_symlink():
            raise ValueError("Output must be a new folder")
        if out.resolve().is_relative_to(root):
            raise ValueError("Keep output outside the original game dump")
    
    return root


def find_part(rows, name):
    matches = [row for row in rows if byml.scalar(row["FileName"]) == name]

    if len(matches) != 1:
        raise ValueError(f"Expected exactly one source definition named {name}")
    
    return matches[0]


def next_id(rows, category):
    if category == "Mole":
        raise ValueError("New mole slots do not survive saving.\nThe game stores mole selection as a single bit, so unless you got some magic bullshit you're out of luck.")

    highest = 0
    for row in rows:
        if byml.scalar(row["Category"]) != category:
            continue

        part_id = byml.scalar(row["PartsIndex"])
        if type(part_id) is not int:
            raise ValueError("Source database has a malformed PartsIndex")

        highest = max(highest, part_id)

    result = highest + 1
    if category == "Hair":
        limit = 65535
    else:
        limit = 255
    
    if result > limit:
        raise ValueError(f"No more supported IDs in {category} (limit {limit})")
    
    return result


def publish(stage, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.mkdir()

    try:
        for path in stage.iterdir():
            shutil.move(str(path), str(output.joinpath(path.name)))
    except BaseException:
        shutil.rmtree(output)
        raise


def list_parts(root, tomo, category=None):
    root = check_paths(root)

    with tempfile.TemporaryDirectory(prefix="ltd-list-") as temporary:
        resources = Resources(root, Path(temporary), tomo)
        rows = resources.document(resources.table("MiiParts"))["root"]
        print(f"{'CATEGORY':<14} {'DEFINITION':<24} {'ID':>5}  TEXTURE")

        for row in rows:
            values = byml.plain(row)
            if category is None or values["Category"] == category:
                print(f"{values['Category']:<14} {values['FileName']:<24} {values['PartsIndex']:>5}  {values['TextureName']}")


def extract_part(root, tomo, source_name, name, output):
    root = check_paths(root, output)
    identifier(source_name)
    identifier(name)
    output = output.resolve()

    with tempfile.TemporaryDirectory(prefix="ltd-template-") as temporary:
        workspace = Path(temporary)
        resources = Resources(root, workspace, tomo)

        source = find_part(resources.document(resources.table("MiiParts"))["root"], source_name)

        stage = workspace.joinpath("bundle")
        stage.mkdir()

        spec = {
            "format": 2,
            "version": "0.2.0",
            "minimum_compiler_version": __version__,
            "name": name,
            "source": source_name,
        }

        texture_name = byml.scalar(source.get("TextureName"))
        textures = None
        if texture_name:
            textures = resources.texture_archive(TEXTURES, previews=True)
            shutil.copyfile(textures.preview(texture_name), stage.joinpath("part.png"))
            spec["texture"] = "part.png"

        icon = byml.scalar(source.get("EditorIconName"))
        if icon:
            icons = resources.texture_archive(ICONS, previews=True)
            shutil.copyfile(icons.preview(icon), stage.joinpath("icon.png"))
            spec["icon"] = "icon.png"

        extra = {}
        for field, value in source.items():
            value = byml.scalar(value)
            if field != "TextureName" and field.endswith("TextureName") and value:
                if textures is None:
                    textures = resources.texture_archive(TEXTURES, previews=True)

                filename = field + ".png"
                shutil.copyfile(textures.preview(value), stage.joinpath(filename))
                extra[field] = filename
        
        if extra:
            spec["extra_textures"] = extra

        model_files, physics_files = models.export(resources, source, stage)
        if model_files:
            spec["model"] = model_files
        if physics_files:
            spec["physics"] = physics_files

        spec["settings"] = byml.export_settings(source)

        eye = accessory.export(resources, source)
        if eye is not None:
            spec["eye_accessory"] = eye
        
        write_json(stage.joinpath("part.json"), spec)
        publish(stage, output)

    print(f"Extracted {source_name} into {output}.")


def compile_part(bundle, resources, parts, archive, romfs):
    spec = bundle.spec
    name = spec["name"]
    source_name = spec["source"]

    if any(byml.scalar(row["FileName"]) == name for row in parts):
        raise ValueError(f"Definition already exists: {name}")
    
    source = copy.deepcopy(find_part(parts, source_name))

    source_id = byml.scalar(source["PartsIndex"])
    if source_id < 0:
        raise ValueError("Choose a source with a selectable part ID")

    category = identifier(byml.scalar(source["Category"]))
    part_id = next_id(parts, category)

    member = archive.joinpath("Mii/Parts", source_name + ".mii__Parts.bgyml")

    if not member.is_file():
        raise ValueError(f"Source archive definition is missing: {source_name}")
    
    document = resources.tomo.load_byml(member, resources.temporary(".yaml"))
    definition = document["root"]

    definition_name = byml.scalar(definition.get("FileName", source_name))
    definition_id = byml.scalar(definition.get("PartsIndex", source["PartsIndex"]))
    if definition_name != source_name or definition_id != source_id:
        raise ValueError("Source archive identity and database row disagree. choose a source with an explicit ID")

    row = copy.deepcopy(source)

    for target in (definition, row):
        target["FileName"] = byml.merge(source["FileName"], name)
        target["PartsIndex"] = byml.merge(source["PartsIndex"], part_id)
    
    byml.set_value(row, "__RowId", f"Work/Mii/Parts/{name}.mii__Parts.gyml")
    byml.apply_settings(source, spec.get("settings", {}), definition, row)

    imported_paths = models.apply(bundle, resources, source, definition, row, romfs)

    for relative, asset in bundle.resources.items():
        output_asset = romfs.joinpath(relative)

        if resources.exists(relative) or output_asset.exists():
            raise ValueError(f"Resource already exists: {relative}")
        
        if relative.endswith(".zs"):
            resources.tomo.compress(asset, output_asset)
        else:
            output_asset.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(asset, output_asset)

    references = {}
    if bundle.png:
        source_texture = byml.scalar(source.get("TextureName"))
        if not source_texture:
            raise ValueError("The source part has no main texture to copy")

        textures = resources.texture_archive(TEXTURES)
        textures.add(source_texture, name, bundle.png)
        references["TextureName"] = name

    for field, png in bundle.extra_textures.items():
        textures = resources.texture_archive(TEXTURES)

        if not field.endswith("TextureName") or field == "TextureName" or not byml.scalar(source.get(field)):
            raise ValueError(f"Source has no secondary texture reference for {field}")

        texture_name = name + "_" + field
        identifier(texture_name)
        textures.add(byml.scalar(source[field]), texture_name, png)
        references[field] = texture_name

    if bundle.icon:
        icon_source = spec.get("icon_source") or byml.scalar(source.get("EditorIconName"))

        if not icon_source:
            raise ValueError("The source part has no explicit editor icon, Set icon_source in part.json.")
        
        icon_name = f"MiiEditor_Face_{name}_Uit"
        resources.texture_archive(ICONS).add(icon_source, icon_name, bundle.icon)
        references["EditorIconName"] = icon_name

    for field, value in references.items():
        for target in (definition, row):
            target[field] = byml.Tagged("str", value)

    new_member = archive.joinpath("Mii/Parts", name + ".mii__Parts.bgyml")
    if new_member.exists():
        raise ValueError(f"Archive member already exists: {name}")
    
    resources.tomo.save_byml(document, new_member, resources.temporary(".yaml"))
    parts.append(row)

    orders = add_orders(resources, source, row, spec.get("orders"))

    model_paths = []
    physics_paths = []

    for path in imported_paths:
        if path.startswith("Model/"):
            model_paths.append(path)
        elif path.startswith("Phive/"):
            physics_paths.append(path)

    texture_name = None
    if bundle.png:
        texture_name = name

    return {
        "source": source_name,
        "name": name,
        "id": part_id,
        "category": category,
        "texture": texture_name,
        "models": model_paths,
        "physics": physics_paths,
        "resources": list(bundle.resources),
        "orders": orders,
        "version": spec.get("version"),
        "minimum_compiler_version": spec.get("minimum_compiler_version"),
    }


def unpack_back_hair(value):
    hair_id = value >> 16
    attachment_id = (value >> 8) & 255
    flags = value & 255
    return hair_id, attachment_id, flags


def pack_back_hair(hair_id, attachment_id, flags):
    return (hair_id << 16) | (attachment_id << 8) | flags


def append_order_values(items, values):
    added = set()
    for value in values:
        if value not in added:
            items.append(byml.Tagged("u32", value))
            added.add(value)


def add_orders(resources, source, row, requested=None):
    source_id = byml.scalar(source["PartsIndex"])
    part_id = byml.scalar(row["PartsIndex"])
    category = byml.scalar(source["Category"])
    orders = []

    for path in sorted(resources.root.joinpath("Mii/PartsOrder").glob("*.mii__PartsOrder.bgyml")):
        order = path.name.split(".")[0]

        if requested is not None and order not in requested:
            continue

        if requested is None and order not in {category, "HairAll", "HairBack"}:
            continue

        if order in {"HairAll", "HairBack"} and category != "Hair":
            continue

        relative = path.relative_to(resources.root).as_posix()
        items = resources.document(relative)["root"].get("Order")

        if items is None:
            continue

        for item in items:
            if not isinstance(item, byml.Tagged) or item.tag != "u32":
                raise ValueError(f"{order} is not an unsigned ordering list")

        additions = []
        if order == "HairBack":
            for item in items:
                hair_id, attachment_id, flags = unpack_back_hair(byml.scalar(item))

                if hair_id == source_id:
                    additions.append(pack_back_hair(part_id, attachment_id, flags))
        else:
            source_in_list = False

            for item in items:
                if byml.scalar(item) == source_id:
                    source_in_list = True
                    break
            
            if source_in_list or requested is not None:
                additions.append(part_id)

        if additions:
            append_order_values(items, additions)
            resources.changed.add(relative)
            orders.append(order)

    if requested is not None:
        missing = set(requested) - set(orders)

        if missing:
            names = ", ".join(sorted(missing))
            raise ValueError(f"Could not add this part to the requested lists: {names}")

    return orders


def add_attachment(resources, source, row, parts, archive):
    source_name = byml.scalar(source["FileName"])
    name = byml.scalar(row["FileName"])
    source_id = byml.scalar(source["PartsIndex"])
    part_id = byml.scalar(row["PartsIndex"])

    for part in parts:
        attachments = part.get("HairPartsAttachInfo", [])
        originals = [item for item in attachments if byml.scalar(item["HairPartsName"]) == source_name]

        if not originals:
            continue

        for item in originals:
            addition = copy.deepcopy(item)
            byml.set_value(addition, "HairPartsName", name)
            attachments.append(addition)

        member = archive.joinpath("Mii/Parts", byml.scalar(part["FileName"]) + ".mii__Parts.bgyml")
        document = resources.tomo.load_byml(member, resources.temporary(".yaml"))
        document["root"]["HairPartsAttachInfo"] = copy.deepcopy(attachments)
        resources.tomo.save_byml(document, member, resources.temporary(".yaml"))

    relative = "Mii/PartsOrder/HairBack.mii__PartsOrder.bgyml"
    items = resources.document(relative)["root"]["Order"]
    additions = []

    for item in items:
        hair_id, attachment_id, flags = unpack_back_hair(byml.scalar(item))
        if attachment_id == source_id:
            additions.append(pack_back_hair(hair_id, part_id, flags))
    
    append_order_values(items, additions)
    resources.changed.add(relative)


def link_eye_accessories(bundle, resources, parts, archive):
    source = find_part(parts, bundle.spec["source"])
    row = find_part(parts, bundle.spec["name"])
    member = archive.joinpath("Mii/Parts", bundle.spec["name"] + ".mii__Parts.bgyml")
    document = resources.tomo.load_byml(member, resources.temporary(".yaml"))

    overrides = bundle.spec["eye_accessory"]
    accessory.apply(resources, source, bundle.spec["name"], overrides, document["root"], row, parts)
    resources.tomo.save_byml(document, member, resources.temporary(".yaml"))


def build(root, tomo, parts_folder, output, padding=65536, mod=None):
    root = check_paths(root, output)
    output = output.resolve()

    if not 0 <= padding <= 0xFFFFFFFF:
        raise ValueError("Padding must be an unsigned 32-bit size")

    previous = {"parts": [], "modpacks": [], "allocations": []}
    mod_root = None
    if mod is not None:
        mod = mod.resolve()
        previous = mods.load(mod, root, output)
        mod_root = mod.joinpath("romfs")
    
    configs, modpacks = discover(parts_folder)
    bundles = []

    for config in configs:
        try:
            bundle = Bundle.load(config)
            if modpacks and not bundle.spec.get("minimum_compiler_version"):
                raise ValueError("Every part in a versioned modpack needs minimum_compiler_version")
            
            bundles.append((config, bundle))
        except (OSError, ValueError) as error:
            raise ValueError(f"{config}: {error}") from error

    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix=".ltd-build-", dir=output.parent) as temporary:
        workspace = Path(temporary)
        stage = workspace.joinpath("output")

        romfs = stage.joinpath("romfs")
        romfs.mkdir(parents=True)

        resources = Resources(root, workspace, tomo, mod_root)
        database = resources.table("MiiParts")

        parts = resources.document(database)["root"]
        if mod is not None:
            mods.check_parts(previous, parts)
        archive = workspace.joinpath("archive")

        tomo.run("sarc", "extract", resources.raw(PACK), "-o", archive)
        reports = []

        for config, bundle in bundles:
            try:
                report = compile_part(bundle, resources, parts, archive, romfs)
            except (OSError, ValueError) as error:
                raise ValueError(f"{config}: {error}") from error
            
            print(f"Compiled {report['name']}: {report['category']} ID {report['id']}", flush=True)
            reports.append(report)

        for config, bundle in bundles:
            if bundle.spec.get("eye_accessory") is not None:
                link_eye_accessories(bundle, resources, parts, archive)

        for report in reports:
            if report["category"] == "HairParts":
                source = find_part(parts, report["source"])
                row = find_part(parts, report["name"])
                add_attachment(resources, source, row, parts, archive)

        parts.sort(key=lambda row: byml.scalar(row["__RowId"]))
        resources.changed.add(database)
        resources.write_documents(romfs)
        raw_pack = resources.temporary(".pack")

        tomo.run("sarc", "pack", archive, "--align", "8", "-o", raw_pack)
        tomo.compress(raw_pack, romfs.joinpath(PACK))

        for relative, textures in resources.archives.items():
            raw = resources.temporary(".bntx")
            textures.pack(raw)
            tomo.compress(raw, romfs.joinpath(relative))

        allocations = resources.update_allocations(romfs, padding)
        report = {
            "format": 2,
            "compiler_version": __version__,
            "minimum_compiler_version": __version__,
            "tomo_version": tomo.version,
            "modpacks": previous["modpacks"] + modpacks,
            "parts": previous["parts"] + reports,
            "allocations": mods.merge_allocations(previous["allocations"], allocations),
        }
        
        write_json(stage.joinpath("build-report.json"), report)
        if mod is not None:
            mods.copy_remaining(mod, stage)
        publish(stage, output)

    if mod is None:
        print(f"Built {len(reports)} parts into {output}")
    else:
        print(f"Added {len(reports)} parts into {output} ({len(report['parts'])} parts total)")
