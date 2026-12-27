# Tình trạng kiểm chứng (27/12/2026, game 19.32.21, BlueStacks 5, 1600x900)

| Chức năng | Trạng thái |
|---|---|
| Kết nối ADB, chụp màn hình, zoom out | Đã chạy trên game thật |
| Tự mở BlueStacks và game khi bấm Bắt đầu | Đã chạy thật từ lúc BlueStacks đóng hẳn: 35 giây là về tới làng. Cửa sổ BlueStacks còn mở nhưng Android bên trong đã tắt thì bot báo lỗi sau 180 giây, phải tự đóng cửa sổ đó |
| Tạo BlueStacks riêng cho một làng | Đã chạy thật trọn vẹn: đóng, sao chép (3 phút 30 giây), hạ cấu hình, mở, đổi đúng tài khoản; tổng 5 phút 20 giây |
| Hai BlueStacks chạy cùng lúc | Đã chạy thật: Làng 1 và Làng 2 đánh song song. CPU khoảng 61% (Ryzen 5 3600, có game khác đang mở), mỗi BlueStacks chiếm khoảng 3 GB RAM. **Chưa thử** 3 bản cùng lúc hay chạy nhiều giờ |
| Nhận diện ở 1280x720 | Chữ vẽ khác bản 1600x900 nên so mềm hơn. Đã đi thật: về làng, cài đặt, đổi tài khoản, quân đội, đánh Rồng, kết quả trận, quà sự kiện, nâng tường. **Chưa đi thật** ở cỡ này: làng phụ, Clan Games, Goblin. Màn nào không nhận ra thì cắt thêm mẫu bằng `tools/template720.py` |
| Bị ngắt vì để yên quá lâu ("Anyone there?") | Đã chạy thật: bot tự bấm Reload Game |
| Màn "Welcome Back Chief!" | Đã chạy thật: bot tự bấm Okay |
| Start / Pause / End, Start lại nhiều lần | Đã chạy trên game thật; End trả về sau khoảng 0,03 giây |
| Thu vàng, tiên dược, hắc ám | Đã chạy trên game thật |
| Smart Train Rồng, Rồng Điện | Cả hai combo: bot tự mua trên game thật, đủ 340/340 |
| Quick Train (Army 1 đến 6) | Đã thử thao tác bằng tay trên game thật; flow mới có test giả lập |
| Tìm trận, thả quân, nhận thưởng, về làng | Đã chạy trên game thật |
| Bấm Next khi mục tiêu không đạt | Đã chạy trên game thật (bỏ qua 2 làng, đánh làng thứ 3) |
| Chạy nhiều vòng liên tiếp | Đã chạy trên game thật, mới 2 vòng (khoảng 7 phút); **chưa thử chạy nhiều giờ** |
| Popup sau trận: rương, hộp quà, Star Bonus, đánh giá app | Đã gặp trên game thật; popup lạ khác sẽ làm bot dừng an toàn |
| Thả phép Đóng băng | Đã sửa sau khi thấy bị sót 3 bình; test ảnh đạt, chưa nhìn lại tận mắt trong trận |
| Thống kê, nhật ký, web | Đã chạy trên game thật. Đã chuyển sang SQLite (`data/mybot.db`), số liệu cũ khớp; ghi trận mới vào SQLite mới có test |
| Nâng tường | Đã chạy thật trên Làng 2: nâng liên tục 8 tường cấp 14 (3.000.000 mỗi cái), dừng khi cả vàng và tiên dược dưới mức 5.000.000. Mỗi tường mất khoảng 15 đến 40 giây. Trước đây không nâng được vì chữ trong danh sách đọc ra dính liền ("Wallx303") |
| Xin quân | **Chưa thử**: đang có sự kiện tự đầy Clan Castle nên nút bị khóa |
| Chuyển làng | Đã chạy trên game thật cả hai chiều (21 đến 25 giây), tag khớp. **Chưa thử** luân phiên tự động nhiều làng |
| Làng khác (Town Hall 14, 300 chỗ quân, nút Shop đang hiện Free!) | Đã chạy trên game thật |
| Goblin cướp kho | Đã đánh thật 7 trận với Goblin tàng hình: phá 18 đến 63%. Hai trận với cách thả mới nhất: 905.098 + 737.373 (46%, 0 sao) và 1.124.583 + 1.050.780 (60%, 2 sao). Goblin thường và nút tự gia hạn chưa chạy thật trọn vẹn |
| Rời trận sớm | Đã chạy thật: bấm End Battle rồi Okay |
| Chỉ đánh nhà chết | Đã đánh thật 3 nhà: cả 3 đều 100% và cướp hết (539.823 + 740.097; 503.061 + 518.063; 945.438 + 1.064.382 vàng + dầu). Thử trên 42 nhà đã chụp: chọn 5. Trụ hết đạn mới có mẫu Inferno loại xanh dương |
| Đọc thông tin làng (vàng, dầu, thợ, nhà chính), nút tiện ích | Đã chạy trên game thật |
| Dừng đánh khi kho vàng đầy | Có test; **chưa gặp** kho đầy trong lúc chạy thật |
| Tự nhận quà sự kiện | Đã nhận 4 quà trên game thật ở Làng 1; ô chọn 1 trong 2 thì chừa lại |
| Tự xoá ảnh gỡ lỗi (giữ 30 ảnh, tối đa 3 ngày) | Có test |
| Làng phụ | Đã chạy thật trên Làng 2: đi về bằng thuyền, thu vàng, dầu, xe dầu; 4 trận gần nhất đều 200%, 6 sao, 146.000 vàng. Free Boost của tháp đồng hồ: chưa thấy bot tự bấm |
| Clan Games | Đã làm thật 5 nhiệm vụ, từ 0 lên 1.800 điểm: làng phụ (Multi Mortar, 600, 300 và 600), phép riêng (Lightning Spell, 150), cướp vàng (400.000, 150). Bot tự nhận nhiệm vụ và đổi quân theo. **Chưa thử thật** nhiệm vụ đòi lính riêng (mới có phép); nhận thưởng cuối sự kiện chưa làm |
| Thủ phủ Clan | **Khóa phần tấn công** (`VERIFIED = False`): mẫu lấy từ giao diện cũ, chưa thử trên game thật |
| Mất mạng | Đã gặp trên game thật: đang chạy thì bot dừng, ghi rõ lý do; bấm Bắt đầu thì bot tự bấm TRY AGAIN (tối đa 2 lần) rồi về làng |
| Đăng nhập máy khác, bảo trì | Chưa có mẫu: coi là màn lạ, bot dừng an toàn |

## Mở khóa Thủ phủ khi Raid Weekend diễn ra
Chụp từng màn vào `samples/live`, cắt lại mẫu, cho test chạy đạt, thử có người ngồi xem, rồi mới đổi `VERIFIED = True`
trong `mybot/flows/clan_capital.py`.

## Khác với bản cũ
- Kế hoạch ghi .NET/WPF; làm bằng Python + web theo yêu cầu mới hơn trong cùng tin nhắn.
- Tìm tường bằng danh sách nâng cấp trong game và đọc chữ, thay cho bộ ảnh tường từng cấp.
- Mặc định chỉ cần một loại tài nguyên đạt mức là đánh; đổi được ở tab Chung.
- Không ngẫu nhiên hóa điểm chạm.
- Bỏ quân sự kiện cũ (azure dragon, ice minion...).
