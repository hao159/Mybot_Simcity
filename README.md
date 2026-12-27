# MyBot

[![CI](https://github.com/hao159/Mybot_Simcity/actions/workflows/ci.yml/badge.svg)](https://github.com/hao159/Mybot_Simcity/actions/workflows/ci.yml)

Bot Clash of Clans cho BlueStacks 5, viết bằng Python: tự thu tài nguyên, nâng tường, mua quân, tìm trận, làm Clan Games, đánh làng phụ, chạy nhiều tài khoản cùng lúc. Lấy ý tưởng tính năng từ app Simplicity v3.50.0, mã nguồn viết mới hoàn toàn.

**[Tải bản mới nhất](https://github.com/hao159/Mybot_Simcity/releases/latest)**: lấy `MyBot.zip`, giải nén, bấm `MyBot.exe`.

> Supercell cấm phần mềm tự động. Tài khoản dùng bot có thể bị khóa. App không có tính năng che giấu việc này.

## Chạy
1. Chỉnh BlueStacks 5 một lần: màn hình **1600x900**, 300 DPI, bật ADB. Game để tiếng Anh.
2. Bấm đúp `MyBot.exe`. Bấm X thì cửa sổ thu xuống biểu tượng ở góc đồng hồ và bot vẫn chạy; muốn tắt hẳn thì bấm chuột phải vào biểu tượng, chọn **Thoát hẳn**. Thích dùng trình duyệt thì chạy `run.bat`, hoặc mở `http://127.0.0.1:8765` lúc app đang chạy.
3. Chọn chiến thuật ở tab Quân đội, rồi bấm Bắt đầu. BlueStacks hay game chưa mở thì bot tự mở, tự về làng chính.

### Đóng gói, mang sang máy khác
- `dist\MyBot.zip` là bản mang đi: giải nén rồi bấm đúp `MyBot.exe`, không cần cài Python. Trong đó không có thư mục `data` (tài khoản, thống kê). Máy kia cần BlueStacks 5 và WebView2 (Windows 11 có sẵn). Exe không có chữ ký số nên Windows có thể hỏi ở lần mở đầu.
- Sửa file trong `mybot` hay `templates` thì chỉ cần Thoát hẳn rồi mở lại. Chỉ khi cài thêm thư viện, sửa `launcher.py`, hoặc muốn làm mới file zip mới cần đóng gói lại: `powershell -ExecutionPolicy Bypass -File build.ps1`.
- Tự chạy cùng Windows: bấm `Win+R`, gõ `shell:startup`, để vào đó một shortcut của `MyBot.exe` có thêm ` --tray` ở cuối ô Target.
- App không mở được thì xem `data/app.log`.

### Cập nhật
MyBot hỏi GitHub lúc mở và mỗi 6 giờ. Có bản mới thì hiện thông báo ở đầu trang: dừng các làng rồi bấm **Cập nhật**, app tự tải, kiểm tra mã SHA-256, thay file và mở lại. Bật "Tự cài bản mới" ở tab Cài đặt thì nó tự làm khi không làng nào chạy. Thư mục `data` giữ nguyên; bản cũ (kể cả file `.py` đã tự sửa) nằm trong `data/update/old`. Thư mục có `.git` thì không tự cập nhật, dùng `git pull`.

Ra bản mới: tăng `VERSION` trong `mybot/version.py` rồi đẩy lên `main`. GitHub Actions chạy test, đóng gói và đăng release.

### Chơi nhiều làng cùng lúc
Tab **Nhiều làng**, bấm **Tạo BlueStacks riêng** ở làng muốn tách ra (làng đó cần có tag và tên trong Supercell ID). Bot đóng BlueStacks, sao chép bằng Multi-Instance Manager của BlueStacks, hạ cấu hình bản sao còn 1280x720, 2 nhân, 4 GB RAM, 20 fps, rồi mở đúng tài khoản. Mất vài phút, tốn khoảng 13 GB ổ đĩa mỗi bản. Lúc đó không đụng vào cửa sổ Multi-Instance Manager.

Ở Tổng quan, mỗi BlueStacks có một ô: bấm vào ô để xem và điều khiển riêng, hoặc **Chạy tất cả** / **Dừng tất cả**. Các làng dùng chung một BlueStacks vẫn chơi luân phiên như cũ. Muốn đổi làng sang BlueStacks khác thì chọn ở mục "Chạy trên" của làng. Không để hai BlueStacks mở cùng một tài khoản: game sẽ ngắt một bên.

Chạy từ mã nguồn: `py -3.11 -m venv .venv`, tải adb bằng `powershell -ExecutionPolicy Bypass -File tools\get_adb.ps1`, rồi `.venv\Scripts\python -m pip install --use-feature=truststore -r requirements.txt`.
(`truststore`: pip dùng kho chứng chỉ của Windows; máy này từng báo lỗi SSL khi thiếu cờ đó.)

## Mỗi vòng làm gì
thu tài nguyên → nâng tường → Clan Games (nhận nhiệm vụ) → xin quân, chuẩn bị quân → tìm trận, đánh → quà sự kiện → làng phụ → Thủ phủ (việc nào tắt thì bỏ qua)

- **Smart Train**: đội hình khác combo đã chọn thì bị **xóa và mua lại**. Ở sức chứa 340: 13 Rồng + 16 Bóng, hoặc 8 Rồng Điện + 20 Bóng; kèm 4 Cuồng nộ + 3 Đóng băng.
- **Quick Train**: áp dụng Army 1 đến 6 đã lưu. Game không hỏi lại: đội hình, tướng, pet và trang bị hiện tại bị thay ngay.
- **Chỉ đánh nhà chết** (tick chọn): chỉ đánh khi trụ hết đạn (từ 2 Inferno trở lên đều tắt lửa, hoặc 1 Inferno tắt kèm đại bàng gục đầu), hoặc khi mọi thợ đều ngủ (zzz), máy bơm lâu chưa thu và vàng dầu nhiều. Vẫn phải đạt mức tài nguyên ở tab Chung.
- **Chiến thuật Goblin cướp kho**: chọn nhà có từ 9 mỏ, máy bơm, kho trở lên nằm ở vòng ngoài hoặc cách vòng ngoài một lần nhảy tường (và ít nhất 60% tổng số nhìn thấy). Thả từng nhóm sát mỗi mỏ, ném tối đa 4 phép Nhảy lên tường trước cụm kho, thả Goblin thẳng hướng phép Nhảy, rồi cứ vài giây thả thêm vào chỗ còn đứng. Hết Goblin hoặc sau 4 đợt thì thả tướng vào góc còn nhiều kho nhất. Dùng Goblin tàng hình khi còn hạn, hết hạn thì dùng Goblin thường; bật "Tự gia hạn" thì trả 25.000 dầu đen cho 3 ngày, không dùng gem hay Super Potion.
- **Cách đánh của Rồng**: mọi tướng trên thanh lính đều được thả, kể cả tướng mới hoặc mặc skin mà bot chưa có mẫu; vào từ phía có nhiều máy bơm và kho dầu nhất; Rồng ra trước, Bóng theo sau 4 giây; Đóng băng ném vào Inferno còn lửa khi quân tới gần; kỹ năng tướng bấm khi máu dưới một nửa (hoặc sau khoảng 40 giây).
- **Hết cái để cướp thì rời trận**: rời khi đã được 50% đến 84% và cướp gần hết vàng, dầu (từ 85% thì chờ sao cuối); hoặc khi khoảng 25 giây không phá thêm được gì.
- **Kho vàng đầy thì thôi đánh**; **tự nhận quà sự kiện** miễn phí sau mỗi vài giờ.
- **Làng phụ** (bật "Tự sang làng phụ"): đi thuyền sang, thu vàng, dầu, xe dầu, đánh bằng Phù thủy dơi thả ở góc ngoài bản đồ xa nhà địch nhất, rồi tự về làng chính. Mặc định nghỉ đánh khi đã nhận đủ thưởng sao.
- **Clan Games** (bật "Tự làm Clan Games"): đọc mô tả từng nhiệm vụ, biết nó thuộc làng chính hay làng phụ, nhận cái nhiều điểm nhất so với thời gian phải đánh, rồi đánh phần còn thiếu. Nhiệm vụ đòi lính hay phép riêng thì dùng combo Rồng, bớt Bóng (hoặc phép) để nhét vào. Bot không bao giờ bấm Trash. "Thắng nhiều trận liên tiếp" mặc định tắt. Nhiệm vụ làng phụ cần bật thêm "Tự sang làng phụ".
- **Tự nâng tường**: "Nâng tường đang ở cấp" là cấp hiện tại của tường muốn nâng (tên hiện ra khi bấm vào tường trong game; số nhỏ cạnh hình trong danh sách nâng cấp là cấp sẽ đạt). Bot nâng lần lượt từng tường, trả bằng kho đang nhiều hơn, cho tới khi vàng và tiên dược đều dưới mức đã đặt; tối đa 30 tường mỗi vòng.
- Gặp màn hình lạ, quá giờ hoặc mất ADB: bot dừng, ghi lý do và lưu ảnh vào `data/debug`.

## Bản quyền hình ảnh
Ảnh trong `templates` và `samples` cắt từ Clash of Clans, thuộc về Supercell, chỉ dùng để bot nhận ra màn hình. Dự án không liên quan tới Supercell và không được Supercell chứng thực.

## Tình trạng kiểm chứng
Xem `docs/STATUS.md`.

## Sửa khi game đổi giao diện
1. Lấy ảnh lỗi trong `data/debug`, chép vào `samples/live/<màn>_<số>.png`.
2. Cắt mẫu: `python tools/label.py samples/live/x.png ten_mau X Y W H`
3. Khai báo màn trong `templates/manifest.json`, thêm tên vào `LIVE_SCREENS` ở `tests/test_vision.py`.
4. `python -m pytest -n 4 tests`

| Việc | File |
|---|---|
| Tọa độ thả quân, phép, lúc rời trận | `mybot/flows/attack.py` |
| Combo quân, gia hạn Goblin tàng hình | `mybot/flows/army.py` |
| Cách chọn nhà và thả Goblin | `mybot/flows/goblin.py` |
| Thu tài nguyên, tường | `mybot/flows/general.py` |
| Chuyển làng, Thủ phủ | `mybot/flows/multi_village.py`, `clan_capital.py` |
| Clan Games: thao tác cửa sổ / hiểu và chấm điểm nhiệm vụ | `mybot/flows/clan_games.py` / `challenges.py` |
| Làng phụ | `mybot/flows/builder.py` |
| Nút tiện ích, quà sự kiện | `mybot/flows/tools.py`, `rewards.py` |
| Dấu hiệu nhà chết | `dead_base` trong `mybot/vision.py` |
| Giao diện web, icon | `mybot/web/static/` (`icons.svg`) |
| Nhận diện, ADB | `mybot/vision.py`, `mybot/device.py` |
| Cửa sổ app, biểu tượng ở góc đồng hồ | `mybot/window.py`, `launcher.py` |
| Tự cập nhật | `mybot/update.py`, `mybot/update.ps1`, `mybot/version.py` |
| Start / Pause / End | `mybot/runner.py`, `mybot/context.py` |
| Nhiều BlueStacks cùng lúc | `mybot/fleet.py`, `mybot/emulator.py`, `mybot/clone.ps1` |

Cấu hình, thống kê và nhật ký nằm trong `data/mybot.db` (SQLite), ảnh lỗi trong `data/debug`. Muốn sao lưu thì tắt app rồi chép cả thư mục `data`. Khôi phục mặc định: tắt app rồi đổi tên thư mục đó. Dữ liệu JSON của bản trước được tự chuyển sang ở lần mở đầu tiên, bản gốc giữ trong `data/backup_json`.

Tab Tổng quan có một dòng cho biết bot đang làm gì trong game. Tab Thống kê lọc theo ngày, theo làng và theo nơi đánh (làng chính, làng phụ); mỗi trận được ghi ngay khi có kết quả. Khi khoảng lọc có hôm nay, số so với kỳ trước chỉ tính tới cùng giờ.
ADB dùng server riêng ở cổng 5038 nên không ảnh hưởng công cụ khác.
