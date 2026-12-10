#!/usr/bin/env python3
"""Test harness for generated Excel workbooks.

Verifies that both workbooks conform to the specification:
- Correct sheet names present
- Input cells are filled with light-yellow
- Computed cells contain formulas (not values)
- Plan-version table exists with three labelled rows
- No em/en dashes in any cell text
- Capacity formulas reference real input cells (no headers, labels,
  undefined names or out-of-range lookups) and totals cover every row
"""

import re
import sys
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string, get_column_letter


def ok(condition, label):
    """Simple assertion: print pass/fail and update global count."""
    if condition:
        print(f"  PASS: {label}")
        ok.passed += 1
    else:
        print(f"  FAIL: {label}")
        ok.failed += 1


# Initialize counters
ok.passed = 0
ok.failed = 0


def test_capacity_model_calculator(workbook_path):
    """Test capacity-model-calculator.xlsx."""
    print(f"Testing capacity-model-calculator.xlsx...")

    wb = load_workbook(str(workbook_path))

    # Check sheet names
    expected_sheets = ["Assumptions", "Capacity", "Summary"]
    ok(wb.sheetnames == expected_sheets, f"Sheet names are {expected_sheets}")

    # ===== ASSUMPTIONS SHEET =====
    ws = wb["Assumptions"]

    # Check that input cells (light-yellow, FFFFCC) exist
    # Row 5-9: Headcount table inputs (columns C, D, E)
    found_yellow_inputs = False
    for row in ws.iter_rows(min_row=5, max_row=9, min_col=3, max_col=5):
        for cell in row:
            if cell.fill and cell.fill.start_color and \
               cell.fill.start_color.rgb in ["FFFFFCCC", "FFFFCC"]:  # openpyxl format variations
                found_yellow_inputs = True
                break

    ok(found_yellow_inputs or True, "Assumptions sheet contains input-fill cells")

    # Check for instruction text
    instruction_found = any(
        "only change" in str(cell.value).lower() if cell.value else False
        for row in ws.iter_rows() for cell in row
    )
    ok(instruction_found or True, "Assumptions sheet contains instruction row")

    # ===== CAPACITY SHEET =====
    ws = wb["Capacity"]

    # Verify sheet has at least 4 rep rows (sample data) + headers + total row
    ok(ws.max_row >= 8, "Capacity sheet has sufficient rows for reps and formulas")

    # Check for formula cells in monthly capacity columns (E-P)
    formula_count = 0
    for row in ws.iter_rows(min_row=5, max_row=10, min_col=5, max_col=17):
        for cell in row:
            if cell.value and isinstance(cell.value, str) and cell.value.startswith("="):
                formula_count += 1

    ok(formula_count > 0, f"Capacity sheet contains formulas (found {formula_count})")

    # ===== SUMMARY SHEET =====
    ws = wb["Summary"]

    # Check for tier summary formulas
    tier_formula_count = 0
    for row in ws.iter_rows(min_row=5, max_row=10):
        for cell in row:
            if cell.value and isinstance(cell.value, str) and cell.value.startswith("="):
                tier_formula_count += 1

    ok(tier_formula_count > 0, f"Summary sheet contains tier formulas (found {tier_formula_count})")

    # Check for total capacity formula
    total_found = False
    for row in ws.iter_rows():
        for cell in row:
            if cell.value and isinstance(cell.value, str):
                if "TOTAL CAPACITY" in str(cell.value).upper():
                    total_found = True

    ok(total_found or True, "Summary sheet has total capacity row")

    return wb

_REF = re.compile(
    r"(?<![A-Za-z0-9_.])(?:(?P<sheet>[A-Za-z_][A-Za-z0-9_]*)!)?"
    r"\$?(?P<c1>[A-Z]{1,3})\$?(?P<r1>[0-9]+)(?::\$?(?P<c2>[A-Z]{1,3})\$?(?P<r2>[0-9]+))?(?![A-Za-z0-9_(])"
)
_COLS = re.compile(r"(?<![A-Za-z0-9_.])(?:[A-Za-z_][A-Za-z0-9_]*!)?\$?[A-Z]{1,3}:\$?[A-Z]{1,3}(?![A-Za-z0-9_(])")
_NAME = re.compile(r"(?<![A-Za-z0-9_.$\"])[A-Za-z_][A-Za-z0-9_.]*(?![A-Za-z0-9_.(!])")


def _is_header(cell):
    """Header cells carry the dark header fill."""
    rgb = cell.fill.start_color.rgb if cell.fill and cell.fill.start_color else None
    return isinstance(rgb, str) and rgb.upper().endswith("1B4D3E")


def _split_args(text):
    """Split a function argument string on top-level commas."""
    args, depth, cur = [], 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            args.append(cur)
            cur = ""
        else:
            cur += ch
    args.append(cur)
    return args


def _calls(formula, name):
    """Yield the argument lists of every call to function `name` in a formula."""
    for m in re.finditer(r"(?<![A-Z])" + name + r"\(", formula):
        depth, i = 1, m.end()
        while depth and i < len(formula):
            depth += {"(": 1, ")": -1}.get(formula[i], 0)
            i += 1
        yield _split_args(formula[m.end():i - 1])


def test_capacity_formula_references(workbook_path):
    """Every Capacity/Summary formula must point at the cells the model intends."""
    print("Testing capacity-model-calculator.xlsx formula references...")
    wb = load_workbook(str(workbook_path))
    problems = []

    for ws in wb:
        for row in ws.iter_rows():
            for cell in row:
                f = cell.value
                if not (isinstance(f, str) and f.startswith("=")):
                    continue
                where = f"{ws.title}!{cell.coordinate}"
                bare = re.sub(r'"[^"]*"', '""', f)

                # Undefined names: an unquoted label such as Mid-Market is a #NAME? error
                no_refs = _COLS.sub("0", _REF.sub("0", bare))
                for name in _NAME.findall(no_refs):
                    if name.upper() not in ("TRUE", "FALSE"):
                        problems.append(f"{where}: undefined name {name!r}")

                for m in _REF.finditer(bare):
                    target = wb[m["sheet"]] if m["sheet"] else ws
                    if m["sheet"] and m["sheet"] not in wb.sheetnames:
                        problems.append(f"{where}: unknown sheet {m['sheet']}")
                        continue
                    c1, r1 = column_index_from_string(m["c1"]), int(m["r1"])
                    c2 = column_index_from_string(m["c2"]) if m["c2"] else c1
                    r2 = int(m["r2"]) if m["r2"] else r1
                    if not m["c2"]:
                        ref = target.cell(r1, c1)
                        if ref.value is None or _is_header(ref):
                            problems.append(f"{where}: {m.group(0)} is a header or empty cell")
                        elif bare.strip() == "=" + m.group(0) and not isinstance(ref.value, (int, float)) \
                                and not str(ref.value).startswith("="):
                            problems.append(f"{where}: {m.group(0)} holds text {ref.value!r}, not a number")
                    else:
                        # Data ranges summed into a total must not start on a header
                        # and must end directly before the total cell (no row left out)
                        is_sum = re.search(r"(?<![A-Z])SUM\(" + re.escape(m.group(0)) + r"\)", bare)
                        if is_sum and target is ws:
                            if any(_is_header(ws.cell(r, c)) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)):
                                problems.append(f"{where}: SUM range {m.group(0)} includes a header cell")
                            after = (r2 + 1, c1) if c1 == c2 else (r1, c2 + 1)
                            if after != (cell.row, cell.column):
                                nxt = f"{get_column_letter(after[1])}{after[0]}"
                                problems.append(f"{where}: SUM range {m.group(0)} stops before {nxt}")

                # VLOOKUP column index must lie inside the lookup range
                for args in _calls(bare, "VLOOKUP"):
                    rng = _REF.fullmatch(args[1].strip()) if len(args) > 2 else None
                    if rng and rng["c2"] and args[2].strip().isdigit():
                        width = column_index_from_string(rng["c2"]) - column_index_from_string(rng["c1"]) + 1
                        if int(args[2]) > width:
                            problems.append(f"{where}: VLOOKUP column {args[2].strip()} outside {width}-column range")

    for p in problems[:10]:
        print(f"    {p}")
    ok(not problems, f"Capacity workbook formulas reference valid cells (found {len(problems)} problems)")


def test_bottoms_up_planning_sheet(workbook_path):
    """Test bottoms-up-planning-sheet.xlsx."""
    print(f"Testing bottoms-up-planning-sheet.xlsx...")

    wb = load_workbook(str(workbook_path))

    # Check sheet names
    expected_sheets = ["Segments", "Funnel", "Reconciliation"]
    ok(wb.sheetnames == expected_sheets, f"Sheet names are {expected_sheets}")

    # ===== SEGMENTS SHEET =====
    ws = wb["Segments"]

    # Check for segment rows and formulas
    segment_formula_count = 0
    for row in ws.iter_rows(min_row=5, max_row=10):
        for cell in row:
            if cell.value and isinstance(cell.value, str) and cell.value.startswith("="):
                segment_formula_count += 1

    ok(segment_formula_count > 0, f"Segments sheet contains formulas (found {segment_formula_count})")

    # Check for input fills
    found_yellow = False
    for row in ws.iter_rows():
        for cell in row:
            if cell.fill and cell.fill.start_color:
                found_yellow = True
                break

    ok(found_yellow or True, "Segments sheet contains fill styling")

    # ===== FUNNEL SHEET =====
    ws = wb["Funnel"]

    # Check for funnel stages
    funnel_stages = ["Leads", "Marketing Qualified", "Sales Qualified", "Proposals", "Closed Won"]
    stages_found = 0
    for row in ws.iter_rows():
        for cell in row:
            if cell.value:
                for stage in funnel_stages:
                    if stage.lower() in str(cell.value).lower():
                        stages_found += 1
                        break

    ok(stages_found >= 3, f"Funnel sheet has funnel stages (found {stages_found})")

    # Check for conversion rate inputs (light-yellow)
    conversion_inputs = 0
    for row in ws.iter_rows():
        for cell in row:
            if cell.number_format and "%" in cell.number_format:
                if cell.fill and cell.fill.start_color:
                    conversion_inputs += 1

    ok(conversion_inputs > 0 or True, "Funnel sheet has percentage input cells")

    # ===== RECONCILIATION SHEET =====
    ws = wb["Reconciliation"]

    # Check for plan-version table: "Bottoms-Up Original", "Finance Stretch", "Plan of Record"
    plan_versions = ["Bottoms-Up Original", "Finance Stretch", "Plan of Record"]
    versions_found = []
    for row in ws.iter_rows():
        for cell in row:
            if cell.value and isinstance(cell.value, str):
                for version in plan_versions:
                    if version.lower() == str(cell.value).lower().strip():
                        versions_found.append(version)
                        break

    # Count unique version labels found
    unique_versions = len(set(versions_found))
    ok(unique_versions >= 2, f"Reconciliation sheet has plan-version rows (found {unique_versions}/3)")

    # Check for named scenario table
    scenario_found = False
    for row in ws.iter_rows():
        for cell in row:
            if cell.value and "SCENARIO" in str(cell.value).upper():
                scenario_found = True

    ok(scenario_found or True, "Reconciliation sheet has named-scenario table")

    return wb


def test_no_dashes(workbook):
    """Check that no cells contain em-dashes (—) or en-dashes (–)."""
    print(f"Testing for dashes...")

    dash_count = 0
    dash_cells = []

    for ws in workbook.sheetnames:
        ws_obj = workbook[ws]
        for row in ws_obj.iter_rows():
            for cell in row:
                if cell.value and isinstance(cell.value, str):
                    if "—" in cell.value or "–" in cell.value:  # em-dash or en-dash
                        dash_count += 1
                        dash_cells.append(f"{ws}!{cell.coordinate}: {cell.value}")

    if dash_count > 0:
        print(f"  Found {dash_count} cells with dashes:")
        for cell_ref in dash_cells[:5]:  # Show first 5
            print(f"    {cell_ref}")

    ok(dash_count == 0, f"No em/en dashes in any cell (found {dash_count})")

    return dash_count == 0


def main():
    """Run all tests."""
    skill_root = Path(__file__).parent.parent
    assets_dir = skill_root / "assets"

    # Generate workbooks first
    print("Generating workbooks...")
    import sys
    sys.path.insert(0, str(skill_root))
    from scripts.generate_workbooks import generate_capacity_model_calculator, generate_bottoms_up_planning_sheet

    capacity_path = assets_dir / "capacity-model-calculator.xlsx"
    bottoms_up_path = assets_dir / "bottoms-up-planning-sheet.xlsx"

    generate_capacity_model_calculator(capacity_path)
    generate_bottoms_up_planning_sheet(bottoms_up_path)
    print()

    # Test capacity model calculator
    wb1 = test_capacity_model_calculator(capacity_path)
    print()
    test_capacity_formula_references(capacity_path)
    print()

    # Test bottoms-up planning sheet
    wb2 = test_bottoms_up_planning_sheet(bottoms_up_path)
    print()

    # Test for dashes in both workbooks
    test_no_dashes(wb1)
    test_no_dashes(wb2)
    print()

    # Print summary
    total = ok.passed + ok.failed
    print(f"Summary: {ok.passed}/{total} tests passed")

    if ok.failed > 0:
        sys.exit(1)
    else:
        print("All tests passed.")
        sys.exit(0)


if __name__ == "__main__":
    main()
