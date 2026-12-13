import argparse
import os
import sys
from pathlib import Path

import yaml

from . import __version__, compiler
from .tomo import Tomo


def parser():
    result = argparse.ArgumentParser(description="Extract and compile Tomodachi Life: Living the Dream Mii parts")
    result.add_argument("--version", action="version", version=f"ltd-part-cli {__version__}")
    commands = result.add_subparsers(dest="command", required=True)

    build = commands.add_parser("build", help="Compile extracted part bundles into one mod")
    add = commands.add_parser("add", help="Add new parts to a generated mod, keeping its existing IDs")
    add.add_argument("--mod", type=Path, required=True, help="Existing mod folder containing build-report.json and romfs")

    for command in (build, add):
        command.add_argument("--parts", type=Path, required=True, help="One bundle folder or a folder containing several bundles")
        command.add_argument("--out", type=Path, required=True, help="New mod folder to create")
        command.add_argument("--padding", type=int, default=65536, help="Extra allocation bytes per changed resource")

    extract_part = commands.add_parser("extract-part", aliases=["template"], help="Extract a part bundle with its complete settings")
    extract_part.add_argument("--source", required=True, help="The part definition to extract, e.g. Mouth021")
    extract_part.add_argument("--name", required=True, help="Unique internal name for the new part")
    extract_part.add_argument("--out", type=Path, required=True, help="New authoring bundle folder")

    listing = commands.add_parser("list", help="List source part definitions and IDs")
    listing.add_argument("--category", help="Only show this category, e.g. Eye")

    for command in (build, add, extract_part, listing):
        command.add_argument("--romfs", type=Path, required=True, help="Untouched game ROMFS directory")
        command.add_argument("--tomo", help="Override the bundled tomo executable")

    return result


def main():
    args = parser().parse_args()
    try:
        tomo = Tomo(args.tomo)

        if args.command in {"build", "add"}:
            mod = None
            if args.command == "add":
                mod = args.mod
            compiler.build(args.romfs, tomo, args.parts, args.out, args.padding, mod)
        elif args.command in {"extract-part", "template"}:
            compiler.extract_part(args.romfs, tomo, args.source, args.name, args.out)
        else:
            compiler.list_parts(args.romfs, tomo, args.category)
        
    except BrokenPipeError:
        sys.stdout = open(os.devnull, "w")
    
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        raise SystemExit(130)
    
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(1)
