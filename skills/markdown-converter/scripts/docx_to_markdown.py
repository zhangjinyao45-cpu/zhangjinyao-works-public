#!/usr/bin/env python3
"""Convert DOCX to Markdown and export embedded images with accurate links."""

from __future__ import annotations

import argparse
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

DOCUMENT_PART = "word/document.xml"
RELATIONSHIPS_PART = "word/_rels/document.xml.rels"
A_BLIP = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
V_IMAGEDATA = "{urn:schemas-microsoft-com:vml}imagedata"
R_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
R_LINK = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}link"
R_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
DATA_IMAGE_RE = re.compile(
    r"!\[(?P<alt>[^\]\r\n]*)\]\((?P<target>data:image/[^)\r\n]+)\)"
)
WEB_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg"}


class ConversionError(RuntimeError):
    """A conversion cannot be completed without risking incorrect output."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Convert DOCX with MarkItDown, export embedded images to an assets "
            "folder, and replace Base64 placeholders with relative links."
        )
    )
    parser.add_argument("input", type=Path, help="Source .docx file")
    parser.add_argument("-o", "--output", type=Path, help="Output .md file")
    parser.add_argument(
        "--assets-dir",
        type=Path,
        help="Image directory, relative to the output file unless absolute",
    )
    parser.add_argument(
        "--force", action="store_true", help="Overwrite the output and generated images"
    )
    return parser.parse_args()


def resolve_part(target: str) -> str:
    if target.startswith("/"):
        return posixpath.normpath(target.lstrip("/"))
    return posixpath.normpath(posixpath.join("word", target))


def read_image_references(
    archive: zipfile.ZipFile,
) -> tuple[list[str], dict[str, str]]:
    """Return image part names in document order and their relationship targets."""
    try:
        document = ET.fromstring(archive.read(DOCUMENT_PART))
        relationships_root = ET.fromstring(archive.read(RELATIONSHIPS_PART))
    except KeyError as exc:
        raise ConversionError(f"DOCX is missing a required part: {exc.args[0]}") from exc

    relationships: dict[str, tuple[str, str]] = {}
    for relationship in relationships_root:
        if not relationship.attrib.get("Type", "").endswith("/image"):
            continue
        relationship_id = relationship.attrib.get("Id")
        target = relationship.attrib.get("Target")
        if relationship_id and target:
            relationships[relationship_id] = (
                target,
                relationship.attrib.get("TargetMode", "Internal"),
            )

    references: list[str] = []
    targets: dict[str, str] = {}
    available_parts = set(archive.namelist())

    for element in document.iter():
        relationship_id = None
        if element.tag == A_BLIP:
            relationship_id = element.attrib.get(R_EMBED) or element.attrib.get(R_LINK)
        elif element.tag == V_IMAGEDATA:
            relationship_id = element.attrib.get(R_ID)

        if not relationship_id:
            continue
        if relationship_id not in relationships:
            raise ConversionError(
                f"Image relationship {relationship_id!r} has no embedded image target"
            )

        target, target_mode = relationships[relationship_id]
        if target_mode.lower() == "external":
            raise ConversionError(
                "The DOCX contains externally linked images. Embed them in Word "
                "before conversion so the Markdown can remain self-contained."
            )

        part_name = resolve_part(target)
        if part_name not in available_parts:
            raise ConversionError(f"DOCX image part does not exist: {part_name}")
        references.append(part_name)
        targets[part_name] = target

    return references, targets


def build_asset_names(references: list[str]) -> dict[str, str]:
    asset_names: dict[str, str] = {}
    for part_name in references:
        if part_name in asset_names:
            continue
        extension = Path(part_name).suffix.lower()
        if extension not in WEB_IMAGE_EXTENSIONS:
            raise ConversionError(
                f"Image format {extension or '(none)'} is not broadly supported by "
                "Markdown viewers. Convert the source image to PNG or JPEG first."
            )
        asset_names[part_name] = f"image-{len(asset_names) + 1:03d}{extension}"
    return asset_names


def markdown_destination(output: Path, assets_dir: Path, asset_name: str) -> str:
    try:
        relative = os.path.relpath(assets_dir / asset_name, output.parent)
    except ValueError as exc:
        raise ConversionError(
            "The assets directory must be on the same drive as the Markdown file"
        ) from exc
    relative = relative.replace(os.sep, "/")
    relative = (
        relative.replace("%", "%25")
        .replace("#", "%23")
        .replace("?", "%3F")
        .replace("<", "%3C")
        .replace(">", "%3E")
    )
    return f"<{relative}>"


def run_markitdown(source: Path, raw_markdown: Path) -> None:
    uvx = shutil.which("uvx")
    if not uvx:
        raise ConversionError(
            "uvx is required but was not found. Install it with: python -m pip install uv"
        )

    command = [
        uvx,
        "--from",
        "markitdown[all]",
        "markitdown",
        str(source),
        "-o",
        str(raw_markdown),
    ]
    try:
        result = subprocess.run(
            command,
            shell=False,
            cwd=source.parent,
            capture_output=True,
            encoding="utf-8",
            errors="strict",
            timeout=600,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ConversionError("MarkItDown timed out after 600 seconds") from exc

    if result.returncode != 0:
        details = "\n".join(part for part in (result.stdout, result.stderr) if part)
        raise ConversionError(f"MarkItDown failed:\n{details}")
    if not raw_markdown.is_file():
        raise ConversionError("MarkItDown reported success but produced no Markdown file")


def replace_image_placeholders(
    markdown: str,
    references: list[str],
    asset_names: dict[str, str],
    output: Path,
    assets_dir: Path,
) -> str:
    matches = list(DATA_IMAGE_RE.finditer(markdown))
    if len(matches) != len(references):
        raise ConversionError(
            "Image mapping aborted: the DOCX has "
            f"{len(references)} main-document image references, but MarkItDown "
            f"produced {len(matches)} recognizable image placeholders. No files "
            "were overwritten. The document may contain unsupported image layouts."
        )
    if markdown.count("data:image/") != len(matches):
        raise ConversionError(
            "Image mapping aborted: an unrecognized data-image syntax was found. "
            "No files were overwritten."
        )

    position = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal position
        part_name = references[position]
        position += 1
        destination = markdown_destination(
            output, assets_dir, asset_names[part_name]
        )
        return f"![{match.group('alt')}]({destination})"

    converted = DATA_IMAGE_RE.sub(replace, markdown)
    if position != len(references) or "data:image/" in converted:
        raise ConversionError("Image replacement did not complete safely")
    return converted


def convert(args: argparse.Namespace) -> tuple[Path, Path, int, int]:
    source = args.input.expanduser().resolve()
    if not source.is_file() or source.suffix.lower() != ".docx":
        raise ConversionError(f"Input must be an existing .docx file: {source}")

    output = (args.output or source.with_suffix(".md")).expanduser()
    if not output.is_absolute():
        output = (Path.cwd() / output).resolve()
    if output.suffix.lower() != ".md":
        raise ConversionError("Output must use the .md extension")
    if output == source:
        raise ConversionError("Output cannot overwrite the source DOCX")
    if output.exists() and not args.force:
        raise ConversionError(f"Output already exists (use --force to replace it): {output}")

    output.parent.mkdir(parents=True, exist_ok=True)
    assets_dir = args.assets_dir or Path(f"{output.stem}.assets")
    if not assets_dir.is_absolute():
        assets_dir = output.parent / assets_dir
    assets_dir = assets_dir.resolve()

    with zipfile.ZipFile(source) as archive:
        references, _ = read_image_references(archive)
        asset_names = build_asset_names(references)

        for asset_name in set(asset_names.values()):
            if (assets_dir / asset_name).exists() and not args.force:
                raise ConversionError(
                    f"Generated image already exists (use --force to replace it): "
                    f"{assets_dir / asset_name}"
                )

        with tempfile.TemporaryDirectory(
            prefix=".docx-to-markdown-", dir=output.parent
        ) as temporary_directory:
            temporary = Path(temporary_directory)
            raw_markdown = temporary / "raw.md"
            converted_markdown = temporary / "converted.md"
            staged_assets = temporary / "assets"

            run_markitdown(source, raw_markdown)
            markdown = raw_markdown.read_text(encoding="utf-8-sig")
            converted = replace_image_placeholders(
                markdown, references, asset_names, output, assets_dir
            )

            if asset_names:
                staged_assets.mkdir()
                for part_name, asset_name in asset_names.items():
                    data = archive.read(part_name)
                    if not data:
                        raise ConversionError(f"DOCX image is empty: {part_name}")
                    (staged_assets / asset_name).write_bytes(data)

            converted_markdown.write_text(converted, encoding="utf-8", newline="\n")

            if asset_names:
                assets_dir.mkdir(parents=True, exist_ok=True)
                for asset_name in set(asset_names.values()):
                    shutil.copyfile(
                        staged_assets / asset_name, assets_dir / asset_name
                    )
                    if not (assets_dir / asset_name).is_file():
                        raise ConversionError(f"Failed to export image: {asset_name}")

            os.replace(converted_markdown, output)

    return output, assets_dir, len(references), len(asset_names)


def main() -> int:
    args = parse_args()
    try:
        output, assets_dir, reference_count, unique_count = convert(args)
    except (
        ConversionError,
        FileNotFoundError,
        PermissionError,
        zipfile.BadZipFile,
        ET.ParseError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"markdown={output}")
    if unique_count:
        print(f"assets={assets_dir}")
    print(f"image_references={reference_count}")
    print(f"unique_images={unique_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
