"""Structured content and asset paths for the Real-User Visual Guide (Cẩm nang Hướng dẫn Sử dụng Trực quan).

Comprehensive 8-chapter visual manual built from real screenshots of the live application
covering Excel batch printing, 5000PJ lookup & Split CAV, QR Split/Return, A4 6-slip sheet
layout (8.5/10mm cutting gaps & bold item labels), KTCT/CTLK RBAC Kanban (PC0575/PC1097),
Kaizen feedback dispatch, and Delta Auto-Update.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from core.runtime_paths import bundle_dir


def get_user_guide_assets_dir() -> Path:
    """Resolve the directory containing generated user guide screenshots, HTML, and PDF manuals."""
    bundled = bundle_dir() / "assets" / "user_guide"
    if bundled.is_dir():
        return bundled
    repo_fallback = Path(__file__).resolve().parents[2] / "assets" / "user_guide"
    return repo_fallback


USER_GUIDE_CHAPTERS: list[dict[str, Any]] = [
    {
        "id": "ch01",
        "short_title": "1. Nhập Excel & Kiểm trùng EDI",
        "title": "Nhập dữ liệu từ Excel & Kiểm tra trùng lặp mã EDI trên LAN",
        "summary": (
            "Đọc hàng loạt dữ liệu từ file Excel (.xlsx/.xlsm), tự động đối chiếu cơ sở dữ liệu dùng chung trên LAN "
            "bằng khóa giao dịch BEGIN IMMEDIATE để tô đỏ các dòng đã từng xuất (trùng PO + Chi tiết + Phụ + Số thùng)."
        ),
        "image_filename": "ch01_excel_import.png",
        "target_tab_index": 0,
        "steps": [
            {
                "num": 1,
                "color": "#2563EB",
                "title": "Chọn tệp Excel tại cột trái rồi bấm 'Nhập từ Excel'",
                "detail": (
                    "Bấm nút 'Chọn' tại mục 'Tệp Excel (nếu nhập)' để chọn bảng kế hoạch (.xlsx hoặc .xlsm), sau đó bấm 'Nhập từ Excel'. "
                    "Hệ thống tự đọc từ dòng 4, tự sinh số PO 10 chữ số cho các dòng để trống PO, tự tra CAV từ 5000PJ và nạp toàn bộ vào bảng."
                ),
            },
            {
                "num": 2,
                "color": "#EF4444",
                "title": "Kiểm tra các dòng tô nền ĐỎ cảnh báo trùng lặp mã EDI",
                "detail": (
                    "Ngay khi nạp xong, phần mềm kiểm tra với CSDL dùng chung po_registry.db trên mạng LAN. "
                    "Bất kỳ thùng nào đã từng in trước đó (kể cả vừa được máy khác xuất trong cùng chuyền) hoặc trùng ngay trong danh sách đều tô nền đỏ."
                ),
            },
            {
                "num": 3,
                "color": "#10B981",
                "title": "Đối chiếu khung '🔍 Xem trước tem in' (hỗ trợ 1 tem & Cả tờ giấy)",
                "detail": (
                    "Bấm chọn từng dòng trong bảng để kiểm tra trực tiếp tem in bên phải: Mã hàng & Tên hàng in đậm, "
                    "Mã vạch 1D Code 39, Mã QR 2D chuẩn 129 ký tự KDTVN, CAV No. và Box No."
                ),
            },
            {
                "num": 4,
                "color": "#F59E0B",
                "title": "Dọn bảng bằng '🗑️ Xóa dòng' (Delete) hoặc '🗑️ Xóa tất cả'",
                "detail": (
                    "• Xóa 1 dòng đang chọn: bấm nút đỏ '🗑️ Xóa dòng' hoặc nhấn phím Delete.\n"
                    "• Xóa toàn bộ danh sách chờ in: bấm '🗑️ Xóa tất cả' ở góc phải thanh tiêu đề bảng.\n"
                    "• Phân biệt: nút '🧹 Xóa biểu mẫu' chỉ xóa trắng các ô nhập liệu phía trên, không làm mất bảng bên dưới."
                ),
            },
        ],
        "tips": [
            "Nếu bảng đang lẫn dòng cũ đã xuất (tô đỏ) và dòng mới, khi bấm 'Tạo PDF' phần mềm sẽ hiện hộp thoại 'Một số tem đã được xuất' — hãy bấm nút xanh 'Chỉ xuất X tem mới' để bỏ qua tem cũ.",
            "Ngay sau khi tạo file PDF thành công, phần mềm tự động dọn sạch các dòng vừa xuất khỏi bảng chờ in để bạn nhập lô kế tiếp mà không sợ in lặp.",
        ],
    },
    {
        "id": "ch02",
        "short_title": "2. Nhập tay, 5000PJ & Tách CAV",
        "title": "Tra cứu dữ liệu chuẩn 5000PJ, Quy tắc nhập tay & Tách CAV",
        "summary": (
            "Tự động tra cứu tên linh kiện, SL/thùng, Rev và CAV từ thư mục Inspection_data (5000PJ) trên LAN; "
            "áp dụng kiểm soát quyền nhập tay ngoài 5000PJ và hỗ trợ tách lẻ từng lòng khuôn (CAV)."
        ),
        "image_filename": "ch02_manual_cav.png",
        "target_tab_index": 0,
        "steps": [
            {
                "num": 1,
                "color": "#10B981",
                "title": "Gõ 'Mã hàng (*)' (VD: 302YJ03340) — Tự động tra cứu CSV 5000PJ",
                "detail": (
                    "Sau khi ngừng gõ ~0.4 giây (hoặc nhấn Enter), phần mềm tìm tệp CSV mới nhất trong \\\\10.170.178.1\\data\\5000PJ\\Inspection_data "
                    "để tự điền Tên hàng, SL/thùng, Rev và danh sách CAV hợp lệ (ví dụ: 1, 2, 3, 4 hoặc 5, 6, 7, 8)."
                ),
            },
            {
                "num": 2,
                "color": "#2563EB",
                "title": "Quy tắc 5000PJ vs Nhập tay ngoài dữ liệu chuẩn",
                "detail": (
                    "• Máy có quyền đọc 5000PJ (như PC1097 & máy line chuẩn) sẽ tự nạp dữ liệu chuẩn CSV như bình thường.\n"
                    "• Tài khoản thường chưa được cấp quyền 'Cho phép tự nhập tay' khi mất đường dẫn 5000PJ sẽ bị khóa các ô thông số để chống tự ý sai lệch.\n"
                    "• Riêng PC0575 (KTCT) hoặc user được Admin bật quyền nhập tay vẫn gõ thủ công được và vẫn qua khóa PO LAN."
                ),
            },
            {
                "num": 3,
                "color": "#F59E0B",
                "title": "Gạt công tắc 'Tách CAV' để chọn riêng từng lòng khuôn (CAV) trong thùng",
                "detail": (
                    "Khi gạt công tắc 'Tách CAV', thanh 'Chọn CAV in:' hiện các ô tích tương ứng với các CAV của mã hàng. "
                    "Hãy tích chọn đúng những số CAV đóng thực tế vào thùng (VD: chỉ chọn CAV 1, 2) và theo dõi ô CAV No. bên phải cập nhật ngay."
                ),
            },
            {
                "num": 4,
                "color": "#EF4444",
                "title": "Nhập SL/thùng & Số thùng -> Bấm '➕ Thêm mới' để đưa vào bảng",
                "detail": (
                    "Phần mềm tự cấp PO 10 số duy nhất theo quy tắc '11 + YYMMDD + STT' (Chi tiết: 00010, Phụ: +001). "
                    "Nếu gõ Số thùng = 4, hệ thống tự bung thành 4 tem liên tiếp từ 001/004 đến 004/004 đưa xuống bảng."
                ),
            },
        ],
        "tips": [
            "Nếu bộ phận QC vừa bổ sung mã hàng mới vào CSV 5000PJ mà gõ chưa thấy, hãy bấm nút 🔄 cạnh ô Mã hàng để xóa bộ nhớ đệm và đọc lại ngay.",
            "Bất kỳ người dùng nào nhập tay hay dùng 5000PJ khi bấm 'Tạo PDF' đều đi qua cơ chế khóa giao dịch BEGIN IMMEDIATE của po_registry.db nên không thể cấp trùng mã khóa trên cùng mạng LAN.",
        ],
    },
    {
        "id": "ch03",
        "short_title": "3. Quét QR: Phân tách / Hoàn kho",
        "title": "Quét mã QR — Phân tách (分割), Hoàn kho (戻入) & Cấp lại phiếu",
        "summary": (
            "Dùng súng bắn mã vạch 2D quét trực tiếp lên phiếu hiện vật cũ để giải mã 129 ký tự EDI: "
            "tự động trừ lùi số lượng và cấp số PO nhánh chuẩn quy định KDTVN cho Phân tách hoặc Hoàn kho."
        ),
        "image_filename": "ch03_qr_scan.png",
        "target_tab_index": 3,
        "steps": [
            {
                "num": 1,
                "color": "#2563EB",
                "title": "Chuyển tab '📷 Quét QR', để bộ gõ EN và bắn súng vào ô nhập mã",
                "detail": (
                    "Đặt con trỏ chuột vào ô nhập QR rồi bóp cò súng quét mã vạch (hoặc dán chuỗi QR 129 ký tự và nhấn Enter). "
                    "Hệ thống tự động bóc tách Mã linh kiện, Tên hàng, Số PO gốc, Số lượng gốc, Rev và Số thùng."
                ),
            },
            {
                "num": 2,
                "color": "#F59E0B",
                "title": "Chọn đúng chế độ nghiệp vụ ở thanh phân đoạn phía trên",
                "detail": (
                    "• Phân tách (分割 - Chia lẻ thùng): Tách thùng lớn thành thùng nhỏ (PO chi tiết tự tăng 10010, 20010...).\n"
                    "• Hoàn kho (戻入 - Trả kho dư): Trả hàng dư về kho theo số lượng thực tế (đuôi 80010, 90010...).\n"
                    "• Cấp lại phiếu: In lại nguyên vẹn thông tin tem bị rách, mờ hoặc mất."
                ),
            },
            {
                "num": 3,
                "color": "#10B981",
                "title": "Nhập Số lượng mới — Hệ thống tự kiểm tra hợp lệ và trừ lùi",
                "detail": (
                    "Gõ số lượng tách/hoàn kho (phải nhỏ hơn số lượng gốc khi phân tách). "
                    "Khung kiểm tra bên dưới sẽ tính toán ngay mã nhánh chưa từng tồn tại trên LAN DB."
                ),
            },
            {
                "num": 4,
                "color": "#EF4444",
                "title": "Kiểm tra chuỗi QR 129 ký tự mới & Bấm '➕ Thêm vào danh sách in'",
                "detail": (
                    "Đưa trực tiếp tem mới sang bảng danh sách chờ in ở Tab 1 để in PDF đơn lẻ hoặc in gộp cùng các tem khác."
                ),
            },
        ],
        "tips": [
            "Luôn tắt chế độ gõ tiếng Việt (chuyển Unikey sang EN) trước khi bắn súng quét QR, nếu không chuỗi 129 ký tự sẽ bị chèn dấu làm sai định dạng.",
            "Lịch sử các lần Phân tách của cùng một số PO gốc được đồng bộ trên mạng LAN để nhánh sau luôn tăng tiếp mà không bao giờ trùng nhánh trước.",
        ],
    },
    {
        "id": "ch04",
        "short_title": "4. Xem trước & Xuất PDF A4 6 tem",
        "title": "Xem trước Cả tờ giấy & Xuất file PDF A4 6 tem (Khe cắt rộng, Chữ đậm)",
        "summary": (
            "Kiểm tra trước cả tờ A4 trước khi in, áp dụng phôi tem cao 90.0 mm có khe cắt dao bàn 8.5 / 8.0 mm, "
            "viền đáy liền nét 4px và in đậm Mã hàng + Tên linh kiện để dễ đối chiếu tại line."
        ),
        "image_filename": "ch04_pdf_export.png",
        "target_tab_index": 0,
        "steps": [
            {
                "num": 1,
                "color": "#F59E0B",
                "title": "Bật công tắc '1 tem' / 'Cả tờ giấy' ngay trên khung Xem trước",
                "detail": (
                    "Chọn '1 tem' để soi kỹ từng ký tự, mã vạch và QR; chọn 'Cả tờ giấy' để xem trước bố cục đủ 6 tem/trang A4 "
                    "(hoặc 4 tem/trang Letter) kèm đường nét đứt căn dao cắt và thông số khe cắt hiện hành."
                ),
            },
            {
                "num": 2,
                "color": "#10B981",
                "title": "Chọn khổ giấy 'A4 (6 tem)' hoặc 'Letter (4 tem)' ở cột bên trái",
                "detail": (
                    "• A4 (6 phiếu/trang): Sử dụng phôi 90.0 mm chuẩn mới, mặc định khe ngang giữa 2 hàng là 8.5 mm, "
                    "khe dọc giữa 2 cột là 8.0 mm, lề trên/dưới 5.0 mm — đủ rộng để dao cắt bàn cắt nhiều tờ một lúc không lẹm vào chữ.\n"
                    "• Letter (4 phiếu/trang): Dàn 2×2 tự động giãn rộng khe hàng 20.0 mm · khe cột 13.0 mm (lề trên/dưới 39.7 mm · lề trái/phải 5.1 mm)."
                ),
            },
            {
                "num": 3,
                "color": "#2563EB",
                "title": "Bấm 'Tạo PDF' -> 'Mở PDF vừa tạo' & Chọn tỷ lệ in Actual Size (100%)",
                "detail": (
                    "Khi in hàng loạt từ Adobe Reader / Microsoft Edge, BẮT BUỘC chọn 'Actual Size' (hoặc Scale 100%) "
                    "và TẮT chế độ 'Fit to printable area / Shrink to fit' để máy in giữ nguyên khoảng khe cắt chuẩn 8.5–10.0 mm."
                ),
            },
            {
                "num": 4,
                "color": "#EF4444",
                "title": "Kiểm tra 4 điểm trọng yếu trên bản PDF xuất ra",
                "detail": (
                    "1) Mã hàng & Tên hàng in ĐẬM (Arial Bold) nổi bật, tự co vừa khung không tràn sang cột PD.\n"
                    "2) Khung viền đen đáy tem & các góc tem liền nét sắc sảo.\n"
                    "3) Mã vạch 1D Code 39 & Mã QR 35.28 × 35.28 mm chuẩn tỉ lệ.\n"
                    "4) Ô Line QC, Part QC, PD, Box No. và CAV No. sạch sẽ, rõ nét."
                ),
            },
        ],
        "tips": [
            "Nếu cắt chồng rất dày bằng dao cắt bàn vẫn cần khe hàng lớn hơn nữa, hãy sang Tab 'Chỉnh sửa Layout PDF' chọn Preset 'Khe hàng tối đa 10.0 mm' (khe hàng tăng lên 10.0 mm).",
            "Khi chọn 'Letter (4 tem)', phần mềm sẽ hiện hộp thoại nhắc kiểm tra lại khay giấy máy in trước khi in.",
        ],
    },
    {
        "id": "ch05",
        "short_title": "5. Dàn trang A4/Letter & Lịch sử",
        "title": "Tùy chỉnh Khe cắt A4 / Letter, Layout tem & Lịch sử EDI",
        "summary": (
            "Điều chỉnh khe cắt theo dao cắt thực tế tại xưởng ngay trên UI, bật/tắt tùy chọn hiển thị thông minh "
            "trên tem và tra cứu, thu hồi lịch sử PO đã phát hành."
        ),
        "image_filename": "ch05_layout_history.png",
        "target_tab_index": 1,
        "steps": [
            {
                "num": 1,
                "color": "#10B981",
                "title": "Dàn trang A4 (6 tem) / Letter (4 tem) & Khe dao cắt (mm) ở Tab Layout",
                "detail": (
                    "Chọn khổ giấy A4 hoặc Letter rồi chọn nhanh Preset:\n"
                    "• A4: Cân bằng (hàng 8.5 mm · cột 8.0 mm), Khe hàng 10.0 mm, hoặc Khe cột 17.3 mm.\n"
                    "• Letter: Cân bằng cắt giữa tờ (hàng 20.0 mm · cột 13.0 mm), Khe cực rộng (30.0 / 14.0 mm), Khe cột tối đa 23.2 mm, hoặc Sát mép trên 8.0 mm.\n"
                    "Hoặc tự nhập số mm, bật/tắt đường nét đứt căn dao cắt rồi bấm '📐 Áp dụng & Lưu dàn trang'."
                ),
            },
            {
                "num": 2,
                "color": "#2563EB",
                "title": "Bật/Tắt 'Tùy chọn hiển thị thông minh' (Ẩn tổng SL / Ẩn PACKAGE QTY)",
                "detail": (
                    "• 'Chỉ in SL thùng (ẩn tổng SL)': In gọn số lượng 1 thùng (VD: 100) thay vì '100 / 300'.\n"
                    "• 'Ẩn số thùng tại ô PACKAGE QTY': Để trống ô cạnh mã vạch PACKAGE QTY khi mẫu xưởng yêu cầu ghi tay.\n"
                    "(Hai công tắc này cũng đặt sẵn ngay trên khung Xem trước ở Tab 1 để bấm nhanh.)"
                ),
            },
            {
                "num": 3,
                "color": "#F59E0B",
                "title": "Dịch chuyển tọa độ từng trường & Lưu / Khôi phục mặc định",
                "detail": (
                    "Chọn trường trong bảng tọa độ, chọn bước nhảy 1 / 5 / 15 mm, bấm D-pad điều hướng hoặc thay đổi kích thước "
                    "rồi bấm '💾 Lưu vị trí này'. Nếu lỡ chỉnh lệch, bấm '⚙️ Khôi phục gốc' để đưa về chuẩn A4 v2."
                ),
            },
            {
                "num": 4,
                "color": "#EF4444",
                "title": "Tra cứu tại tab '📊 Lịch sử Đăng ký EDI' & '📋 Master Linh Kiện'",
                "detail": (
                    "• Tab Lịch sử EDI: Tìm kiếm mọi thùng hàng đã xuất theo Mã linh kiện hoặc Số PO; xóa bản ghi in nhầm để giải phóng mã.\n"
                    "• Tab Master Linh Kiện: Tra cứu thông số linh kiện nội bộ đã đồng bộ."
                ),
            },
        ],
        "tips": [
            "Phần mềm tự động kiểm tra giới hạn lề dưới & lề phải (>= 0 mm) trước khi lưu dàn trang A4 để đảm bảo tem không bao giờ bị cắt mất rìa trang giấy.",
            "Chuỗi mã QR 129 ký tự luôn lưu đủ 100% dữ liệu gốc bất kể bạn bật hay tắt các tùy chọn hiển thị trên mặt giấy.",
        ],
    },
    {
        "id": "ch06",
        "short_title": "6. Phân quyền & Kanban Admin",
        "title": "Phân quyền KTCT / CTLK (PC0575 & PC1097) & Menu Kanban Quản trị viên",
        "summary": (
            "Kiểm soát user mở phần mềm ngay lúc khởi động, phân tách 2 cấp quản trị PC0575 (Super Admin KTCT) "
            "và PC1097 (Semi Admin CTLK) với bảng Kanban/chi tiết, tra cứu Active Directory và nhật ký bảo mật."
        ),
        "image_filename": "ch06_rbac_admin.png",
        "target_tab_index": 0,
        "steps": [
            {
                "num": 1,
                "color": "#2563EB",
                "title": "Cổng kiểm soát khi mở app — Chặn người dùng chưa cấp phép",
                "detail": (
                    "Khi khởi chạy, phần mềm tự đọc Tài khoản Windows + Tên máy PC đối chiếu với sổ phân quyền dùng chung trên LAN. "
                    "Tài khoản chưa được duyệt sẽ tự đưa vào hàng '⏳ Chờ duyệt', tài khoản bị khóa hoặc mở sai PC cấp phép sẽ hiện thông báo và chặn toàn bộ giao diện in."
                ),
            },
            {
                "num": 2,
                "color": "#F59E0B",
                "title": "Mở Menu '🛡️ Quản trị (Kanban)' & Thiết lập mã PIN trạm Admin",
                "detail": (
                    "Chỉ xuất hiện trên 2 máy quản trị: PC0575 (👑 Super Admin KTCT — quản toàn hệ thống) và PC1097 (🛡️ Semi Admin CTLK — quản riêng nhân sự CTLK). "
                    "Lần đầu mở cần tạo PIN 4–12 chữ số (không dùng PIN mặc định; sai 3 lần tự khóa 5 phút)."
                ),
            },
            {
                "num": 3,
                "color": "#10B981",
                "title": "Thêm / Duyệt nhân sự, Tra cứu AD & Cấp quyền Nhập tay ngoài 5000PJ",
                "detail": (
                    "Bấm '➕ Thêm nhân sự', nhập Tài khoản Windows rồi bấm '🔎 Tra cứu tên AD từ Windows' để điền tự động; "
                    "nhập Tên tiếng Việt, Email, PC cấp phép (* = mọi PC), chọn Bộ phận (KTCT/CTLK), tích quyền 'Được phép in tem', "
                    "'Cho phép tự nhập tay (Khi không có 5000PJ)', 'Sửa Layout' rồi bấm '✅ Duyệt' ngay trên thẻ Kanban."
                ),
            },
            {
                "num": 4,
                "color": "#EF4444",
                "title": "Chuyển chế độ '🗂️ Kanban / 📋 Bảng chi tiết' & Xem '🩺 Nhật ký Bảo mật'",
                "detail": (
                    "Theo dõi số lượng tem đã in (SL tem), thời gian dùng cuối của từng user, đồng bộ 2 chiều LAN ngay khi mạng thông "
                    "và kiểm tra mọi lịch sử cấp/khóa quyền trong tab Nhật ký Truy cập."
                ),
            },
        ],
        "tips": [
            "PC1097 thuộc quyền Semi Admin chỉ nhìn thấy và chỉnh sửa nhân sự của bộ phận CTLK; không xem hoặc sửa được user của KTCT hay tab Vé Cải tiến của PC0575.",
            "Nếu trạm PC1097 quên mật khẩu PIN Kanban, quản trị viên PC0575 có thể bấm nút '🔓 Reset PIN PC1097' trên thanh công cụ để cấp phép đặt lại PIN mới.",
        ],
    },
    {
        "id": "ch07",
        "short_title": "7. Gửi Đề xuất Cải tiến (Kaizen)",
        "title": "Gửi Đề xuất Cải tiến từ Line, Phát vé PC0575 & Luồng Thư Hỏi đáp Re:",
        "summary": (
            "Giúp người vận hành ngoài line báo lỗi hoặc đề xuất cải tiến ngay trong phần mềm kèm nhiều hình ảnh mô tả, "
            "tự động phát vé về Kanban PC0575 và dựng sẵn email hỏi đáp theo đúng luồng trao đổi."
        ),
        "image_filename": "ch07_kaizen_feedback.png",
        "target_tab_index": 5,
        "steps": [
            {
                "num": 1,
                "color": "#2563EB",
                "title": "Chuyển sang tab '💡 Đề xuất Cải tiến' & Nhập Email người gửi",
                "detail": (
                    "Nhập đầy đủ 'Email của bạn (*)' (dùng để nhận thư phản hồi hoặc câu hỏi làm rõ từ Kỹ thuật chế tạo). "
                    "Ô 'Gửi tới (To)' mặc định trỏ tới vinh.bd@dtvn.kyocera.com; chọn Bộ phận, Hạng mục và gõ Tiêu đề ngắn gọn."
                ),
            },
            {
                "num": 2,
                "color": "#10B981",
                "title": "Mô tả rõ Hiện trạng + Đề xuất & Đính kèm / Chụp / Dán ảnh minh họa",
                "detail": (
                    "Điền rõ mục '1. Mô tả Hiện trạng thực tế' và '2. Đề xuất cải tiến mong muốn'. "
                    "Có thể bấm '🖼️ Chọn ảnh...', '📸 Chụp cửa sổ App' hoặc nhấn PrintScreen / Win+Shift+S rồi bấm '📋 Dán ảnh Clipboard' (tối đa 6 ảnh)."
                ),
            },
            {
                "num": 3,
                "color": "#F59E0B",
                "title": "Bấm '🔎 Kiểm tra độ rõ ràng' -> '🚀 Gửi Đề xuất & Phát vé PC0575'",
                "detail": (
                    "AI tự chấm điểm độ rõ ràng (khuyến khích bổ sung thêm chi tiết nếu còn mơ hồ). Khi bấm Gửi, vé được lưu lên hàng đợi LAN, "
                    "phát trực tiếp sang hộp thư/Kanban PC0575 và tự mở sẵn bản nháp Outlook (hoặc file .eml) đính kèm ảnh để bạn nhấn Send."
                ),
            },
            {
                "num": 4,
                "color": "#EF4444",
                "title": "Theo dõi danh sách vé & Trả lời theo luồng Email 'Re: [PM-InTem][KAIZEN-...]'",
                "detail": (
                    "Khung bên phải cập nhật trạng thái (Mới tiếp nhận / Chờ làm rõ / Đang xử lý / Hoàn thành). "
                    "Nếu mô tả khó hiểu, PC0575 sẽ nhận cảnh báo và dựng sẵn thư hỏi làm rõ ngay trong cùng luồng Subject để người gửi phản hồi thuận tiện."
                ),
            },
        ],
        "tips": [
            "Nên đính kèm ít nhất 1 ảnh chụp màn hình hoặc ảnh chụp tem thực tế bị lỗi giúp KTCT (PC0575) tái hiện nhanh gấp nhiều lần.",
            "Trường hợp không thể mô tả hết ngay lúc gửi, bạn vẫn có thể bấm YES để gửi ở trạng thái 'Chờ làm rõ' và trao đổi tiếp qua luồng email tự động tạo sẵn.",
        ],
    },
    {
        "id": "ch08",
        "short_title": "8. Sự cố & Delta Auto-Update",
        "title": "Xử lý sự cố LAN/CSV, Nhật ký Error Log & Cập nhật Delta Auto-Update",
        "summary": (
            "Cách xử lý nhanh khi mất mạng LAN, nạp lại CSV 5000PJ, theo dõi log lỗi và sử dụng cơ chế "
            "Delta Auto-Update (chỉ tải phần thay đổi siêu nhẹ, kiểm chứng SHA-256, tự fallback an toàn)."
        ),
        "image_filename": "ch08_troubleshooting_delta.png",
        "target_tab_index": 0,
        "steps": [
            {
                "num": 1,
                "color": "#10B981",
                "title": "Quan sát đèn LAN DB & Dùng nút khóa 🔓/🔒 cạnh ô PO khi cần",
                "detail": (
                    "• Đèn Xanh ('🟢 LAN DB Đã kết nối'): Tự đồng bộ lịch sử chống trùng và tự sinh PO.\n"
                    "• Đèn Đỏ ('🔴 Mất kết nối'): Ổ mạng LAN tạm gián đoạn; bấm 🔓 cạnh ô PO (chuyển thành 🔒 PO nhập tay) nếu Quản lý cấp số PO chỉ định."
                ),
            },
            {
                "num": 2,
                "color": "#F59E0B",
                "title": "Nạp lại CSV (🔄 / 📁) & Theo dõi tệp chẩn đoán error_log",
                "detail": (
                    "Khi file CSV trong 5000PJ\\Inspection_data vừa thay đổi hoặc đổi thư mục, bấm 🔄 (tải lại) hoặc 📁 (chọn thư mục). "
                    "Mọi thao tác/lỗi được ghi tự động theo từng ngày (error_log_YYYY-MM-DD.log) và tự dọn file cũ nhất khi vượt 500 MB."
                ),
            },
            {
                "num": 3,
                "color": "#2563EB",
                "title": "Kiểm tra & Cài đặt bản mới bằng Delta Auto-Update (Từ v0.1.19+)",
                "detail": (
                    "Khi mở app hoặc bấm nút 'Kiểm tra bản cập nhật', phần mềm đọc latest.delta.json tại \\\\fstvn01\\...\\release_update. "
                    "Các file không đổi trên máy trạm được xác thực SHA-256 và tái sử dụng 100% tại chỗ — chỉ tải các blob .zlib của những file thay đổi "
                    "(vài chục KB–vài MB thay vì cả gói 70–150 MB), rồi tự động dọn bản cũ chỉ giữ 2 bản gần nhất."
                ),
            },
            {
                "num": 4,
                "color": "#EF4444",
                "title": "Cài mới lần đầu & Cơ chế tự động chuyển gói dự phòng (Fallback)",
                "detail": (
                    "• Nếu thư mục CAS trên LAN thiếu blob hoặc lỗi kiểm chứng hash, phần mềm tự động chuyển sang tải gói đầy đủ .phieuupdate mà không báo lỗi gián đoạn.\n"
                    "• Máy trạm cài mới lần đầu bằng InPhieuHienVat_Setup_x.y.z.exe đều nhận cấu trúc thư mục Launcher chuẩn để dùng Delta Update cho các lần nâng cấp sau."
                ),
            },
        ],
        "tips": [
            "Nhấn phím tắt F1 hoặc bấm nút '💡 Hướng dẫn' trên góc phải bất cứ lúc nào để mở lại Cẩm nang 8 chuyên đề này.",
            "Trong cửa sổ Hướng dẫn, bấm '🌐 Mở bản Web (HTML) phóng to' để xem trên trình duyệt hoặc '📄 Mở / In bản PDF (A4)' để in ra giấy dán tại bàn line.",
        ],
    },
]
