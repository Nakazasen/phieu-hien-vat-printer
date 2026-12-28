# Tasks (`001-delta-a4-rbac-kaizen`)

- [x] **T1**: Harden `core/po_registry.py` (`BEGIN IMMEDIATE` in `_register_combos_impl`).
- [x] **T2**: Compact `template.pdf` bottom area (`97.45 -> 90.00 mm`), deduplicate images, update `layout_config.json` and `core/slip_printer_engine.py` (constants, presets, v1->v2 migration, `generate_sheet_preview_image`).
- [x] **T3**: Implement Delta Auto-Update in `updater/update_security.py`, `updater/update_delivery.py`, `updater/app_updates.py`, `package_app.py`, and `build_installer.bat`.
- [x] **T4**: Implement `core/access_control.py` (`PC0575` Super Admin, `PC1097` Semi Admin, AD lookup, `LocalPinVault`, startup & `5000PJ`/manual gates).
- [x] **T5**: Implement `core/kaizen_feedback.py` (LAN `feedback_queue`, clarity analyzer, `PC0575FeedbackDispatcher`, `Re:` email thread builder, Outlook/`.eml` draft).
- [x] **T6**: Integrate UI (`ui/app_state.py`, `ui/preview_renderer.py`, `ui/components/layout_tab.py`, `ui/components/data_tab.py`, `ui/components/admin_kanban_dialog.py`, `ui/components/feedback_tab.py`, `ui/components/user_guide_content.py`, `ui/app_controller.py`, `ui/main_window.py`, `slip_printer_app.py`).
- [x] **T7**: Update & expand automated tests (`tests/`), run full `pytest`, visually verify `template.pdf` & generated A4 6-tem PDF, run `package_app.py` build & delta smoke verification, update `graphify`, and save AgentMemory checkpoint.
