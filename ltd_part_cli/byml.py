import copy
import math
import struct
from dataclasses import dataclass

import yaml

try:
    from yaml import CSafeDumper as SafeDumper, CSafeLoader as SafeLoader
except ImportError:
    from yaml import SafeDumper, SafeLoader


@dataclass
class Tagged:
    tag: str
    value: object


class Loader(SafeLoader):
    pass


class Dumper(SafeDumper):
    def ignore_aliases(self, data):
        return True


def float32(value):
    try:
        result = struct.unpack("<f", struct.pack("<f", value))[0]
    except (OverflowError, struct.error) as error:
        raise ValueError("Number does not fit a 32-bit float") from error

    if not math.isfinite(result):
        raise ValueError("Expected a finite 32-bit float")
    
    return result


def short_float(value):
    for precision in range(1, 10):
        text = format(value, f".{precision}g")
        
        if float32(float(text)) == value:
            return text
    
    return repr(value)


def construct_tag(loader, tag, node):
    if isinstance(node, yaml.MappingNode):
        value = loader.construct_mapping(node, deep=True)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_scalar(node)
        
        if tag in {"i32", "u32", "i64", "u64"}:
            if value.lower().startswith(("0x", "-0x")):
                value = int(value, 16)
            else:
                value = int(value)
        elif tag in {"f32", "f64"}:
            value = float(value)
            if tag == "f32":
                value = float32(value)
        elif tag == "bool":
            if value.lower() not in {"true", "false"}:
                raise ValueError(f"Invalid BYML boolean: {value}")
            value = value.lower() == "true"
        elif tag == "null":
            value = None

    return Tagged(tag, value)


def represent_tag(dumper, item):
    tag = "!" + item.tag
    value = item.value

    if isinstance(value, dict):
        return dumper.represent_mapping(tag, value)
    
    if isinstance(value, list):
        return dumper.represent_sequence(tag, value)
    
    if item.tag == "bool":
        text = "true" if value else "false"
    elif item.tag == "null":
        text = "null"
    elif item.tag == "f32":
        text = short_float(value)
    else:
        text = str(value)

    return dumper.represent_scalar(tag, text)


Loader.add_multi_constructor("!", construct_tag)
Dumper.add_representer(Tagged, represent_tag)


def load(path):
    with path.open(encoding="utf-8") as source:
        document = yaml.load(source, Loader=Loader)

    if not isinstance(document, dict) or "root" not in document:
        raise ValueError("TomoCLI returned an invalid BYML document")

    return document


def save(path, document):
    with path.open("w", encoding="utf-8", newline="\n") as output:
        yaml.dump(document, output, Dumper=Dumper, sort_keys=False, allow_unicode=True, width=140)


def scalar(value):
    if isinstance(value, Tagged):
        return value.value
    return value


def plain(value):
    if isinstance(value, Tagged):
        if value.tag in {"hash32", "hash64"}:
            if value.tag == "hash32":
                width = 8
            else:
                width = 16

            result = {}
            for key, item in value.value.items():
                hex_key = f"0x{key:0{width}x}"
                result[hex_key] = plain(item)
            return result
        
        if value.tag == "f32":
            return float(short_float(value.value))
        
        return plain(value.value)
    
    if isinstance(value, dict):
        result = {}

        for key, item in value.items():
            result[key] = plain(item)
        
        return result
    
    if isinstance(value, list):
        result = []

        for item in value:
            result.append(plain(item))
        
        return result
    
    return value


def merge(source, value):
    if isinstance(source, Tagged):
        tag = source.tag
        original = source.value

        if tag in {"i32", "u32", "i64", "u64"}:
            bits = int(tag[1:])
            if tag.startswith("i"):
                lower = -(1 << (bits - 1))
                upper = (1 << (bits - 1)) - 1
            else:
                lower = 0
                upper = (1 << bits) - 1

            if type(value) is not int or not lower <= value <= upper:
                raise ValueError(f"Expected an integer in the {tag} range")
        elif tag in {"f32", "f64"}:
            if type(value) not in {int, float} or not math.isfinite(value):
                raise ValueError("Expected a finite number")
            
            if tag == "f32":
                value = float32(value)
            else:
                value = float(value)
        elif tag == "bool":
            if type(value) is not bool:
                raise ValueError("Expected true or false")
        elif tag == "str":
            if not isinstance(value, str):
                raise ValueError("Expected a string")
        elif tag == "null":
            if value is not None:
                raise ValueError("Expected null")
        elif tag in {"hash32", "hash64"}:
            if not isinstance(value, dict):
                raise ValueError("Expected a hash object")
            
            converted = {}
            for key, item in value.items():
                if not isinstance(key, str) or not key.startswith("0x"):
                    raise ValueError("Hash keys must start with 0x")
                converted[int(key, 16)] = item
            
            value = merge(original, converted)
        else:
            if value != plain(source):
                raise ValueError(f"Editing !{tag} settings is not supported")
            
            return copy.deepcopy(source)

        return Tagged(tag, value)

    if isinstance(source, dict):
        if not isinstance(value, dict):
            raise ValueError("Expected an object")
        
        result = copy.deepcopy(source)
        for key, item in value.items():
            if key not in source:
                raise ValueError(f"Unknown setting {key}")
            try:
                result[key] = merge(source[key], item)
            except ValueError as error:
                raise ValueError(f"{key}: {error}") from error
            
        return result

    if isinstance(source, list):
        if not isinstance(value, list) or len(source) != len(value):
            raise ValueError("Keep the source array length")
        
        result = []
        for original, item in zip(source, value):
            result.append(merge(original, item))
        
        return result

    raise ValueError("Expected a tagged BYML setting")


def set_value(row, key, value):
    row[key] = merge(row[key], value)


def managed(key):
    generated_fields = {
        "FileName", "PartsIndex", "__RowId", "Category", "PartsType",
        "Components", "ComponentsHash", "EditorIconName",
        "ModelUnit", "ModelUnitForHat", "FlippedModelUnit", "FlippedModelUnitForHat",
        "HairPartsModelUnit", "HairPartsModelUnitForHat",
    }

    return key in generated_fields or key.endswith("TextureName")


def export_settings(row):
    settings = {}
    
    for key, value in row.items():
        if not managed(key):
            settings[key] = plain(value)
    
    return settings


def apply_settings(source, overrides, definition, row):
    for key, value in overrides.items():
        if managed(key):
            raise ValueError(f"{key} is managed by the compiler")
        
        if key not in source:
            raise ValueError(f"Unknown setting {key}")
        try:
            updated = merge(source[key], value)
        except ValueError as error:
            raise ValueError(f"settings.{key}: {error}") from error

        if updated != source[key]:
            definition[key] = copy.deepcopy(updated)
            row[key] = updated
