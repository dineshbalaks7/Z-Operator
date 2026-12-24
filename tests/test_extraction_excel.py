"""Tests for Module 8: Data Extraction, Deduplication, Verification & Excel Export."""

from __future__ import annotations

from openpyxl import load_workbook

from app.extraction.exporter import export_records_to_excel, process_extracted_table


def test_deduplication_count_verification_and_excel_export(tmp_path):
    rows = [
        {"ID": "ENQ-1", "Customer": "Alice", "Status": "Pending"},
        {"ID": "ENQ-2", "Customer": "Bob", "Status": "Pending"},
        {"ID": "ENQ-1", "Customer": "Alice", "Status": "Pending"},  # duplicate
    ]
    processed = process_extracted_table(
        headers=["ID", "Customer", "Status"],
        rows=rows,
        expected_row_count=2,
        deduplicate=True,
    )
    assert processed["raw_row_count"] == 3
    assert processed["deduped_row_count"] == 2
    assert processed["duplicates_removed"] == 1
    assert processed["count_verified"] is True

    # Mismatched expected count MUST fail verification
    unverified = process_extracted_table(
        headers=["ID", "Customer", "Status"],
        rows=rows,
        expected_row_count=5,
        deduplicate=True,
    )
    assert unverified["count_verified"] is False

    out_file = tmp_path / "enquiries.xlsx"
    export_records_to_excel(
        output_path=out_file,
        columns=processed["columns"],
        rows=processed["rows"],
        source_url="http://127.0.0.1:8000/demo-crm/enquiries?status=Pending",
        metadata={"Count Verified": True},
    )
    assert out_file.exists()

    wb = load_workbook(str(out_file))
    assert "Extracted Records" in wb.sheetnames
    assert "Evidence Metadata" in wb.sheetnames
    ws = wb["Extracted Records"]
    assert ws.max_row == 3  # 1 header + 2 unique rows
    assert ws.cell(row=1, column=1).value == "ID"
    assert ws.cell(row=2, column=2).value == "Alice"
    assert ws.cell(row=3, column=2).value == "Bob"
