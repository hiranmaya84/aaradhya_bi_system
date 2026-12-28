"""Tests for Product Composition resolution, storage, and bulk import/export."""

from __future__ import annotations

import io
import zipfile

import pandas as pd

from core.auth import create_first_admin
from core.database import init_db, load_product_master
from core.product_composition import (
    auto_populate_compositions,
    build_composition_brand_comparison_table,
    canonical_composition_key,
    export_composition_brand_comparison_excel,
    export_composition_brand_comparison_pdf,
    export_composition_items_excel,
    export_composition_items_pdf,
    export_compositions_excel,
    import_compositions_file,
    infer_composition_from_name,
    load_composition_wise_item_list,
    save_product_composition,
)


def test_infer_composition_from_name() -> None:
    assert "Hydroquinone" in infer_composition_from_name("SKINSHINE CREAM")
    assert "Aceclofenac" in infer_composition_from_name("LIVINAC P TAB")
    assert "Telmisartan" in infer_composition_from_name("TELMIBLESS AMH TAB")
    assert "Paracetamol" in infer_composition_from_name("DOLO 650MG TAB")
    assert "Azithromycin" in infer_composition_from_name("AZITHRAL 500 TAB")


def test_composition_migration_populate_save_and_import_export(tmp_path) -> None:
    con = init_db(tmp_path / "comp.sqlite")
    admin_id = int(
        create_first_admin(
            con,
            username="admin",
            display_name="Admin",
            password="Password123!",
            password_confirmation="Password123!",
        )
    )
    con.execute(
        """
        INSERT INTO snapshots (snapshot_key, source_file, sha256, uploaded_at, cutoff_date, status, financial_year)
        VALUES ('snap_1', 's.zip', 'sha1', '2026-12-01T00:00:00', '2026-12-01', 'Validated', 'FY26-27')
        """
    )
    con.executemany(
        """
        INSERT INTO products (snapshot_key, code, product_name, category, therapeutic_category, brand, manufacturer, product_form, strength, pack_size)
        VALUES (?, ?, ?, '', '', '', '', '', '', '')
        """,
        [
            ("snap_1", "P1", "LIVINAC P TAB"),
            ("snap_1", "P2", "SKINSHINE CREAM"),
            ("snap_1", "P3", "CUSTOM UNKNOWN HERB"),
        ],
    )
    con.commit()

    stats = auto_populate_compositions(con, "snap_1", use_online=False, acting_user_id=admin_id)
    assert stats["total_products"] == 3
    assert stats["newly_populated"] == 2
    assert stats["still_missing"] == 1

    pm = load_product_master(con, "snap_1")
    assert "Aceclofenac" in pm.loc[pm["code"] == "P1", "composition"].iloc[0]
    assert "Hydroquinone" in pm.loc[pm["code"] == "P2", "composition"].iloc[0]
    assert pm.loc[pm["code"] == "P3", "composition"].iloc[0] == ""

    # Single edit
    save_product_composition(
        con,
        snapshot_key="snap_1",
        product_code="P3",
        composition="Ashwagandha + Shatavari",
        acting_user_id=admin_id,
    )
    pm2 = load_product_master(con, "snap_1")
    assert pm2.loc[pm2["code"] == "P3", "composition"].iloc[0] == "Ashwagandha + Shatavari"

    # Excel export & bulk import
    xlsx = export_compositions_excel(pm2)
    with zipfile.ZipFile(io.BytesIO(xlsx)) as zf:
        assert "xl/workbook.xml" in zf.namelist()

    csv_bytes = b"Product Code,Composition\nP3,Ashwagandha 500mg + Shatavari 250mg\n"
    imp = import_compositions_file(con, csv_bytes, "comps.csv", snapshot_key="snap_1", acting_user_id=admin_id)
    assert imp["updated"] == 1
    pm3 = load_product_master(con, "snap_1")
    assert pm3.loc[pm3["code"] == "P3", "composition"].iloc[0] == "Ashwagandha 500mg + Shatavari 250mg"

    # Bulk import matching by Product Name (without Product Code)
    csv_by_name = b"Product Name,Composition\nCUSTOM UNKNOWN HERB,Ashwagandha 600mg Extract\nUNKNOWN MED,Some Salt\n"
    imp2 = import_compositions_file(con, csv_by_name, "comps_name.csv", snapshot_key="snap_1", acting_user_id=admin_id)
    assert imp2["updated"] == 1
    assert imp2["unmatched"] == 1
    pm4 = load_product_master(con, "snap_1")
    assert pm4.loc[pm4["code"] == "P3", "composition"].iloc[0] == "Ashwagandha 600mg Extract"

    # Composition-wise item list with MRP, Company, and Rates
    pd.DataFrame(
        [
            {"snapshot_key": "snap_1", "product_code": "P1", "packing": "10'S", "mrp": 110.0, "rate_ptr": 78.5, "prate": 55.0, "balance_qty": 40.0},
            {"snapshot_key": "snap_1", "product_code": "P2", "packing": "15GM", "mrp": 149.0, "rate_ptr": 105.0, "prate": 72.0, "balance_qty": 25.0},
        ]
    ).to_sql("product_commercial_catalog", con, if_exists="replace", index=False)

    comp_list = load_composition_wise_item_list(con, "snap_1")
    assert len(comp_list) == 3
    p1_row = comp_list[comp_list["Product Code"] == "P1"].iloc[0]
    assert float(p1_row["MRP (INR)"]) == 110.0
    assert float(p1_row["PTR / Sale Rate (INR)"]) == 78.5
    assert float(p1_row["Purchase Rate (INR)"]) == 55.0
    assert float(p1_row["Stock Qty"]) == 40.0
    assert p1_row["Pack"] == "10'S"

    assert export_composition_items_pdf(comp_list).startswith(b"%PDF")
    with zipfile.ZipFile(io.BytesIO(export_composition_items_excel(comp_list))) as zf:
        assert "xl/workbook.xml" in zf.namelist()

    # Side-by-side multi-brand comparison per composition (1 row per composition)
    piv = build_composition_brand_comparison_table(comp_list, max_brands=4)
    assert len(piv) == 3
    assert "Best Price / Lowest Rate" in piv.columns
    assert "Brand 4 Rate" in piv.columns
    assert export_composition_brand_comparison_pdf(piv, max_brands=4).startswith(b"%PDF")
    with zipfile.ZipFile(io.BytesIO(export_composition_brand_comparison_excel(piv, max_brands=4))) as zf:
        assert "xl/workbook.xml" in zf.namelist()


def test_canonical_composition_key_and_order_independent_grouping() -> None:
    # Example 1
    assert canonical_composition_key("Aceclofenac (100 mg) + Paracetamol (325 mg) (10S)") == canonical_composition_key(
        "Aceclofenac (100mg) + Paracetamol (325mg) (10S)"
    )
    # Example 2
    k2a = canonical_composition_key("Aceclofenac (100mg) + Chlorzoxazone (250mg) + Paracetamol (325mg) (10S)")
    k2b = canonical_composition_key("Aceclofenac (100mg) + Paracetamol (325mg) + Chlorzoxazone (250mg)(10S)")
    k2c = canonical_composition_key("Aceclofenac (100mg) + Paracetamol (500mg) + Chlorzoxazone (250mg) (10S)")
    k2d = canonical_composition_key("Aceclofenac + Paracetamol + Chlorzoxazone (10S)")
    assert k2a == k2b == k2c == k2d == "Aceclofenac + Chlorzoxazone + Paracetamol"
    # Example 3
    k3a = canonical_composition_key("Aceclofenac (100mg) + Paracetamol (325mg) + Serratiopeptidase (10mg)(10S)")
    k3b = canonical_composition_key("Aceclofenac + Paracetamol + Serratiopeptidase (10'S)")
    assert k3a == k3b == "Aceclofenac + Paracetamol + Serratiopeptidase"

    # Verify they group into 1 row with Brand 1..4 in build_composition_brand_comparison_table
    items = pd.DataFrame(
        [
            {"Composition": "Aceclofenac (100mg) + Chlorzoxazone (250mg) + Paracetamol (325mg) (10S)", "Product Name": "BRAND A", "Company": "COMP1", "Pack": "10'S", "MRP (INR)": 100.0, "PTR / Sale Rate (INR)": 70.0},
            {"Composition": "Aceclofenac (100mg) + Paracetamol (325mg) + Chlorzoxazone (250mg)(10S)", "Product Name": "BRAND B", "Company": "COMP2", "Pack": "10'S", "MRP (INR)": 95.0, "PTR / Sale Rate (INR)": 65.0},
            {"Composition": "Aceclofenac + Paracetamol + Chlorzoxazone (10S)", "Product Name": "BRAND C", "Company": "COMP3", "Pack": "10'S", "MRP (INR)": 90.0, "PTR / Sale Rate (INR)": 60.0},
        ]
    )
    piv = build_composition_brand_comparison_table(items, max_brands=4)
    assert len(piv) == 1
    assert "BRAND C" in piv.iloc[0]["Brand 1"]
    assert "BRAND B" in piv.iloc[0]["Brand 2"]
    assert "BRAND A" in piv.iloc[0]["Brand 3"]
    assert "₹60.00" in piv.iloc[0]["Best Price / Lowest Rate"]


def test_canonical_composition_key_excel_salt_and_synonym_cases() -> None:
    # Row 2: Maleate / Hydrobromide
    assert canonical_composition_key("Ambroxol + Chlorpheniramine + Dextromethorphan + Menthol + Phenylephrine") == canonical_composition_key(
        "Ambroxol + Chlorpheniramine Maleate + Dextromethorphan Hydrobromide + Menthol + Phenylephrine"
    )
    # Row 3: Sulphate + (2ML)
    assert canonical_composition_key("Amikacin (2ML)") == canonical_composition_key("Amikacin Sulphate\n(2ML)")
    # Row 4: Dihydrochloride
    assert canonical_composition_key("Aceclofenac + Caffeine + Cetirizine + Paracetamol + Phenylephrine\n(10S)") == canonical_composition_key(
        "Aceclofenac + Caffeine + Cetirizine Dihydrochloride + Paracetamol + Phenylephrine\n(10S)"
    )
    # Row 5: Sodium
    assert canonical_composition_key("Aceclofenac + Rabeprazole\n(10S)") == canonical_composition_key("Aceclofenac + Rabeprazole Sodium\n(10S)")
    # Row 6: Bacillus Clausii 2 Billion Spores
    assert canonical_composition_key("Bacillus Clausii 2 Billion Spores\n(5ML)") == canonical_composition_key("Bacillus Clausii Spores\n(5ML)") == canonical_composition_key(
        "Bacillus Clausii Spores 2 Billion\n(5ML)"
    )
    # Row 7: Calcium Carbonate / Elemental + Cholecalciferol / Calcitriol / Vitamin D3 + Vitamin K2-7
    assert canonical_composition_key("Calcium Carbonate + Cholecalciferol + Vitamin K2-7\n(10S)") == canonical_composition_key(
        "Calcium + Vitamin D3 + Vitamin K2-7\n(15 S)"
    ) == canonical_composition_key("Calcitriol + Elemental Calcium + Vitamin K2-7\n(10S)")
    # Row 8: L-Methyl Folate vs L-Methylfolate
    assert canonical_composition_key(
        "Calcitriol + Calcium Carbonate + L-Methyl Folate + Magnesium + Methylcobalamin + Vitamin K2-7 + Zinc\n(10 S)"
    ) == canonical_composition_key(
        "Calcitriol + Calcium Carbonate + L-Methylfolate + Magnesium + Methylcobalamin + Vitamin K2-7 + Zinc\n(10TAB)"
    )
    # Row 9: Zinc vs Zinc Sulfate vs Zinc Sulphate
    assert canonical_composition_key("Calcitriol + Calcium Carbonate + Zinc\n(10S)") == canonical_composition_key(
        "Calcitriol + Calcium Carbonate + Zinc Sulfate\n(10S)"
    ) == canonical_composition_key("Calcitriol + Calcium Carbonate + Zinc Sulphate\n(15S)")
    # Row 10: Calcium + Vitamin D3 vs Calcium Carbonate + Vitamin D3
    assert canonical_composition_key("Calcium + Vitamin D3\n(15 S)") == canonical_composition_key("Calcium Carbonate + Vitamin D3\n(15S)")
    # Row 11: Zinc vs Zinc Sulphate
    assert canonical_composition_key("Calcium Citrate + Magnesium + Vitamin D3 + Zinc\n(10S)") == canonical_composition_key(
        "Calcium Citrate + Magnesium + Vitamin D3 + Zinc Sulphate\n(15S)"
    )
    # Row 12: Niacinamide vs Nicotinamide
    assert canonical_composition_key("D-Panthenol + Methylcobalamin + Niacinamide + Pyridoxine\n(2ML)") == canonical_composition_key(
        "D-Panthenol + Methylcobalamin + Nicotinamide + Pyridoxine\n(2ML)"
    )
    # Row 13: Rabeprazole Sodium vs Rabeprazole
    assert canonical_composition_key("Rabeprazole Sodium\n(15S)") == canonical_composition_key("Rabeprazole\n(10S)")
