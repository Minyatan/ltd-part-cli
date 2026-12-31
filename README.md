# LTD Part Compiler

A Python program for compiling new Mii parts into a Tomodachi Life: Living the Dream mod.

This uses [a fork of TomoCLI](https://github.com/Minyatan/tomo) that fixes some weird padding bug. Executables are bundled with the release.

## Setup

Requires Python 3.10 or newer. From the extracted release folder on Linux/macOS:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m ltd_part_cli --help
```

On Windows, use `python -m venv .venv`, then `.venv\Scripts\python.exe` in place of `.venv/bin/python`.

## Compile downloaded parts

Extract modpacks into a folder:

```text
Parts/
  01_StarEyes/
    part.json
    part.png
    icon.png
  02_Smile/
    part.json
    part.png
```

Run:

```sh
python -m ltd_part_cli build --romfs /path/to/game/romfs --parts Parts --out MyPartMod
```

Use an untouched game dump for your romfs. The output folder must not already exist.

The first build assigns IDs in alphabetical folder order. After that, use `add` to extend the generated mod while keeping its existing IDs.

## Add parts to an existing mod

Put the new downloaded bundles in a folder, then run:

```sh
python -m ltd_part_cli add --romfs /path/to/game/romfs --mod MyPartMod --parts NewParts --out UpdatedMod
```

`NewParts` only needs the parts you are adding, you don't need the original bundles. New parts get IDs after the original parts.

`UpdatedMod` is a complete mod containing the existing parts and the new ones. For the next addition, use `UpdatedMod` as `--mod`. Keep `build-report.json` beside its `romfs` folder. The output must be a new folder.

You can use an existing custom part's internal name as a source or eye-accessory default. Adding a bundle with a name that already exists is rejected.

## Create a part bundle

List source templates and export one:

```sh
python -m ltd_part_cli list --romfs /path/to/game/romfs --category Eye
python -m ltd_part_cli template --romfs /path/to/game/romfs --source Eye001 --name StarEyes --out StarEyes
```

The template contains all the editable settings

| Field | Meaning |
| --- | --- |
| `name` | Unique internal name for the part |
| `source` | The source part this part is based on |
| `texture` | New PNG, relative to this bundle |
| `model` | BFRES files for the source model slots |
| `physics` | BPHCL files for physics references |
| `resources` | Additional textures or shaders, mapped from ROMFS path to bundle file |
| `icon` | Optional thumbnail PNG |
| `icon_source` | Source internal icon to clone when the source lacks an explicit icon |
| `extra_textures` | Other textures that may need to be included, e.g. `{"NoLipTextureName": "no-lip.png"}` |
| `settings` | Ordinary game settings |
| `eye_accessory` | Lash/eyelid/highlight placement and defaults for sources with this component |
| `orders` | Optional list override. No idea what happens if you actually change this lol |

Setting an upper/lower lash's `DefaultPartsIndex` to `0` selects its "nothing" style.

### Edit a model part

Use `template` for any part category listed by `list`. Model templates include the BFRES files and any physics files they reference. Open the BFRES in Switch Toolbox, edit it, and save it back to the same file.

Keep the internal model names from the template. A normal hairstyle and its hat variant can be two models inside the same BFRES file. Their entries in `model` should point to that same file. The compiler gives the container a new resource path while keeping its internal model names.

`model` can be one file path for `ModelUnit`, or a dict with keys `ModelUnit` and `ModelUnitForHat`. Hair attachments use hash keys in their slot names. Templates fill these in for you:

```json
{
  "model": {
    "ModelUnit": "models/MiiHairFront001.bfres",
    "ModelUnitForHat": "models/MiiHairFront001.bfres"
  },
  "physics": {
    "ModelUnit": "physics/MiiHairFront001.Nin_NX_NVN.bphcl",
    "ModelUnitForHat": "physics/MiiHairFront001.Nin_NX_NVN.bphcl"
  }
}
```

For new external texture or shader files, add `resources` to the bundle. Keys are the new ROMFS paths and values are files inside your bundle:

```json
{
  "resources": {
    "Tex/MyHair.bntx.zs": "textures/MyHair.bntx"
  }
}
```

For an eye's accessory defaults, use either an existing numeric ID or the internal name of another part in your collection, such as `"EyelashUpperDefaultPartsIndex": "StarLashes"`.

## Part categories and game limits

Hair IDs have a 16-bit limit, other supported categories have an 8-bit limit.

## Modpacks

A modpack may include `modpack.json` beside its part folders:

```json
{
  "format": 2,
  "name": "My custom parts",
  "id": "putauniqueid",
  "version": "0.2.0",
  "minimum_compiler_version": "0.2.0"
}
```

Every part in a versioned modpack must declare its own compiler requirement too.
