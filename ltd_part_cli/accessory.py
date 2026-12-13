import copy
import struct

from . import byml

COMPONENT = "EyeAccessoryRef"
STYLES = ("EyelashUpper", "EyelashLower", "EyelidUpper", "EyelidLower", "Highlight")


def murmur3(data):
    def rotate_left(value, bits):
        return ((value << bits) | (value >> (32 - bits))) & 0xFFFFFFFF

    hash_value = 0
    block_end = len(data) - len(data) % 4

    for (block,) in struct.iter_unpack("<I", data[:block_end]):
        block = rotate_left(block * 0xCC9E2D51 & 0xFFFFFFFF, 15) * 0x1B873593 & 0xFFFFFFFF
        hash_value ^= block
        hash_value = (rotate_left(hash_value, 13) * 5 + 0xE6546B64) & 0xFFFFFFFF

    block = int.from_bytes(data[block_end:], "little")
    if block_end != len(data):
        block = rotate_left(block * 0xCC9E2D51 & 0xFFFFFFFF, 15) * 0x1B873593 & 0xFFFFFFFF
        hash_value ^= block
    
    hash_value ^= len(data)
    hash_value ^= hash_value >> 16
    hash_value = hash_value * 0x85EBCA6B & 0xFFFFFFFF
    hash_value ^= hash_value >> 13
    hash_value = hash_value * 0xC2B2AE35 & 0xFFFFFFFF

    return hash_value ^ (hash_value >> 16)


def load(resources, source):
    source_hash = byml.scalar(source.get("ComponentsHash", {}).get(COMPONENT))
    if source_hash is None:
        return None
    
    relative = resources.table("MiiEyeAccessoryParam")
    document = resources.document(relative)

    rows = [row for row in document["root"] if byml.scalar(row["__RowId"]) == source_hash]
    if len(rows) != 1:
        raise ValueError(f"Expected only one eye accessory row for hash {source_hash}")
    
    return relative, document, rows[0]


def export(resources, source):
    found = load(resources, source)
    if found is None:
        return None

    relative, document, row = found
    return byml.export_settings(row)


def apply(resources, source, name, overrides, definition, row, parts):
    found = load(resources, source)
    if not found:
        raise ValueError("This source has no eye accessory component")
    
    relative, document, original = found
    updated = copy.deepcopy(original)
    reference = f"Work/Mii/EyeAccessoryParam/{name}.mii__EyeAccessoryParam.gyml"
    row_hash = murmur3(reference.encode())

    for item in document["root"]:
        if byml.scalar(item["__RowId"]) == row_hash:
            raise ValueError(f"Eye accessory hash collision for {name}")

    for field, value in overrides.items():
        if field == "__RowId" or field not in original:
            raise ValueError(f"Unknown or managed eye_accessory setting: {field}")
        
        if field.endswith("DefaultPartsIndex") and isinstance(value, str):
            category = field.removesuffix("DefaultPartsIndex")
            matches = []
            for part in parts:
                part_category = byml.scalar(part["Category"])
                part_name = byml.scalar(part["FileName"])
                if part_category == category and part_name == value:
                    matches.append(part)
            
            if len(matches) != 1:
                raise ValueError(f"eye_accessory.{field}: expected one {category} part named {value}")
            
            value = byml.scalar(matches[0]["PartsIndex"])
        
        try:
            updated[field] = byml.merge(original[field], value)
        
        except ValueError as error:
            raise ValueError(f"eye_accessory.{field}: {error}") from error

    for category in STYLES:
        field = category + "DefaultPartsIndex"
        style = byml.scalar(updated[field])
        style_exists = False

        for part in parts:
            part_category = byml.scalar(part["Category"])
            part_id = byml.scalar(part["PartsIndex"])
            if part_category == category and part_id == style:
                style_exists = True
                break
        
        if not style_exists:
            raise ValueError(f"eye_accessory.{field}: style {style} does not exist")

    updated["__RowId"] = byml.Tagged("u32", row_hash)
    document["root"].append(updated)
    document["root"].sort(key=lambda item: byml.scalar(item["__RowId"]))

    resources.changed.add(relative)

    definition.setdefault("Components", {})[COMPONENT] = byml.Tagged("str", reference)
    
    for target in (definition, row):
        target.setdefault("ComponentsHash", {})[COMPONENT] = byml.Tagged("u32", row_hash)
