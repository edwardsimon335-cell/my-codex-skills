#!/usr/bin/env python3
"""Read-only tracking workbook contract validator. Python standard library only."""
import argparse
import json
import posixpath
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
SCHEMA = json.loads((Path(__file__).resolve().parents[1] / "references/schema.json").read_text())


def validate(path):
    errors, warnings = [], []
    with zipfile.ZipFile(path) as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        sheets = workbook.find("s:sheets", NS)
        if sheets is None or len(sheets) != 1:
            return ["必须且只能有一个工作表（含隐藏表）。"], []
        if sheets[0].get("state", "visible") != "visible":
            errors.append("唯一工作表必须可见。")
        relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = {item.get("Id"): item.get("Target") for item in relationships}
        target = targets[sheets[0].get(RID)]
        sheet_path = target.lstrip("/") if target.startswith("/") else posixpath.normpath("xl/" + target)
        root = ET.fromstring(archive.read(sheet_path))
        shared = []
        if "xl/sharedStrings.xml" in archive.namelist():
            shared = ["".join(x.itertext()) for x in ET.fromstring(archive.read("xl/sharedStrings.xml"))]
        cells = {}
        for cell in root.findall("s:sheetData/s:row/s:c", NS):
            address = cell.get("r", "")
            value = cell.find("s:v", NS)
            kind = cell.get("t")
            if kind == "inlineStr":
                inline = cell.find("s:is", NS)
                text = "".join(inline.itertext()) if inline is not None else ""
            elif kind == "s" and value is not None:
                text = shared[int(value.text)]
            else:
                text = value.text or "" if value is not None else ""
            if kind == "e" or cell.find("s:f", NS) is not None:
                errors.append(f"{address} 包含错误值或非必要公式。")
            if text:
                cells[address] = text
                if not re.fullmatch(r"[A-J][1-9][0-9]*", address):
                    errors.append(f"{address}：内容超出固定A:J十列。")
                if "上报口径" in text:
                    errors.append(f"{address}：存在已取消的口径区域引用/内容。")
        headers = [cells.get(f"{chr(65+i)}1", "") for i in range(10)]
        if headers != SCHEMA["headers"]:
            errors.append("A1:J1与固定表头不完全相同。")
        merged = set()
        for item in root.findall("s:mergeCells/s:mergeCell", NS):
            ref = item.get("ref", "")
            match = re.fullmatch(r"([A-Z]+)(\d+):([A-Z]+)(\d+)", ref)
            if not match:
                errors.append(f"无效合并区：{ref}")
                continue
            col, start, end_col, end = match.groups()
            start, end = int(start), int(end)
            if col != end_col or col not in SCHEMA["vertical_merge_columns"] or start < 2 or end <= start:
                errors.append(f"{ref}：仅G/H/I参数列支持表体纵向合并。")
                continue
            if not cells.get(f"{col}{start}"):
                errors.append(f"{ref}：左上角没有共享参数内容。")
            for row in range(start, end + 1):
                address = f"{col}{row}"
                if address in merged:
                    errors.append(f"重叠合并：{ref}")
                merged.add(address)
                if row > start and cells.get(address):
                    errors.append(f"{address}：合并区下属单元格存在隐藏内容。")
        if merged and root.find("s:tableParts", NS) is not None:
            errors.append("含合并参数区时不能保留冲突的Excel原生Table。")
        rows = sorted({int(re.search(r"\d+$", a).group()) for a in cells if re.fullmatch(r"[A-J]\d+", a)} - {1})
        if not rows:
            errors.append("没有事件内容。")
        seen = set()
        for row in rows:
            for col in "ABDE":
                if not cells.get(f"{col}{row}"):
                    errors.append(f"{col}{row}：事件名、平台、类型、标识不可空。")
            event = cells.get(f"E{row}", "")
            if event in seen and event:
                errors.append(f"E{row}：重复事件标识 {event}")
            seen.add(event)
            if event and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", event):
                errors.append(f"E{row}：事件标识不符合命名限制。")
            if len(cells.get(f"J{row}", "")) > 140:
                warnings.append(f"J{row}：特殊说明超过140字，建议继续精简。")
    return errors, warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path)
    args = parser.parse_args()
    try:
        errors, warnings = validate(args.workbook)
    except (OSError, ValueError, KeyError, IndexError, zipfile.BadZipFile, ET.ParseError) as exc:
        errors, warnings = [f"无法读取工作簿：{exc}"], []
    for message in warnings:
        print("WARN:", message)
    for message in errors:
        print("ERROR:", message)
    if not errors:
        print("PASS: 单表、固定十列、事件及合并区域检查通过。")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
