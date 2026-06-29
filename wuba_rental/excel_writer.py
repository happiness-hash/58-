from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook

from .config import BASE_COLUMNS


class StreamingExcelWriter:
    def __init__(self, path: Path, sheet_name: str = "流式结果") -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            self.workbook = load_workbook(path)
        else:
            self.workbook = Workbook()
            self.workbook.active.title = sheet_name
        self.headers_by_sheet: dict[str, list[str]] = {}
        self.ensure_headers(BASE_COLUMNS, sheet_name)

    def get_sheet(self, sheet_name: str):
        if sheet_name in self.workbook.sheetnames:
            return self.workbook[sheet_name]
        return self.workbook.create_sheet(sheet_name)

    def get_headers(self, sheet_name: str) -> list[str]:
        if sheet_name in self.headers_by_sheet:
            return self.headers_by_sheet[sheet_name]
        sheet = self.get_sheet(sheet_name)
        headers = [cell.value for cell in sheet[1] if cell.value] if sheet.max_row else []
        self.headers_by_sheet[sheet_name] = headers
        return headers

    def ensure_headers(self, keys: list[str], sheet_name: str) -> None:
        sheet = self.get_sheet(sheet_name)
        headers = self.get_headers(sheet_name)
        changed = False
        for key in keys:
            if key not in headers:
                headers.append(key)
                sheet.cell(row=1, column=len(headers), value=key)
                changed = True
        if changed:
            self.workbook.save(self.path)

    def append(self, row: dict[str, Any], sheet_name: str = "全部抓取") -> None:
        self.ensure_headers(list(row.keys()), sheet_name)
        sheet = self.get_sheet(sheet_name)
        headers = self.get_headers(sheet_name)
        sheet.append([row.get(header) for header in headers])
        self.workbook.save(self.path)

    def rewrite(self, rows: list[dict[str, Any]], sheet_name: str) -> None:
        if sheet_name in self.workbook.sheetnames:
            del self.workbook[sheet_name]
        sheet = self.workbook.create_sheet(sheet_name)
        headers = BASE_COLUMNS.copy()
        for row in rows:
            for key in row.keys():
                if key not in headers:
                    headers.append(key)
        self.headers_by_sheet[sheet_name] = headers
        for col, header in enumerate(headers, start=1):
            sheet.cell(row=1, column=col, value=header)
        for row in rows:
            sheet.append([row.get(header) for header in headers])
        self.workbook.save(self.path)
