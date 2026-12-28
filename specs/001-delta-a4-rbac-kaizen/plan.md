# Implementation Plan Summary (`001-delta-a4-rbac-kaizen`)

See approved artifact: `implementation_plan.md`.

## Module Architecture

1. **Delta Updater & Packaging**:
   - `updater/update_security.py` -> `MAX_MANIFEST_BYTES = 4 MiB`, `read_manifest_file()`.
   - `updater/update_delivery.py` -> `DELTA_CATALOG_SCHEMA = 1`, `latest.delta.json` parser, `fetch_delta_plan()` with SHA-256 local reuse + `zlib` CAS fetch.
   - `updater/app_updates.py` -> `stage_delta_update()`, `install_delta_or_full_update()`, `prune_old_versions()`, orphan backup handling.
   - `package_app.py`, `build_installer.bat` -> `--noarchive`, module excludes, launcher slimming, `build_delta_artifacts()`, `publish_update()` CAS + `latest.delta.json` + `latest.json` + `Setup.exe`.

2. **A4 6-Tem Geometry & Preview**:
   - `template.pdf` -> compact lower blank cells (`276.24 -> 255.12 pt` = `90.00 mm`), inset 4px solid outer borders strictly inside `EDI_TEMPLATE_CROP`, deduplicate stacked images.
   - `core/slip_printer_engine.py`, `layout_config.json` -> v2 coords (`qr_full y=256`, `barcode y=152`, `cav y=249`), bold `Helvetica-Bold` rendering for `item_code` & `item_name`, A4 constants (`top=5.0mm`, `row_gap=8.5mm`, `left=4.65mm`, `col_gap=8.0mm`), presets/validation, v1->v2 migration, `generate_sheet_preview_image()`.
   - `ui/preview_renderer.py`, `ui/components/data_tab.py`, `ui/components/layout_tab.py`, `ui/components/user_guide_content.py`.

3. **RBAC & Admin Kanban**:
   - `core/access_control.py` -> Win32/AD identity, `LocalPinVault`, `UserAccessRegistry` (`KTCT`/`PC0575` Super Admin, `CTLK`/`PC1097` Semi Admin), permission gates.
   - `core/po_registry.py` -> `BEGIN IMMEDIATE` in `_register_combos_impl()`.
   - `ui/components/admin_kanban_dialog.py`, `ui/app_state.py`, `ui/app_controller.py`, `ui/main_window.py`, `slip_printer_app.py`.

4. **Kaizen Feedback & `PC0575` Ticket Dispatch**:
   - `core/kaizen_feedback.py` -> `KaizenTicket`, `analyze_proposal_clarity()`, `submit_kaizen_ticket()`, `PC0575FeedbackDispatcher`, `build_clarification_email_thread()`, `open_outlook_draft_or_eml()`.
   - `ui/components/feedback_tab.py`, `ui/components/admin_kanban_dialog.py`, `ui/main_window.py`.
