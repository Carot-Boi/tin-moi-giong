# tin-moi-giong

Giọng đọc cho trang tin [bantinmoi.pages.dev](https://bantinmoi.pages.dev).

Ngay khi trang có tin mới (dự phòng: 30 phút một lần), workflow **Đọc sẵn tin** chia tin cho tối đa 6 máy cùng đọc các tin mới trên trang bằng [VieNeu-TTS](https://github.com/pnnbao97/VieNeu-TTS) (mã nguồn mở, Apache 2.0, giọng "Hải Đăng"), rồi đưa file MP3 lên GitHub Pages:

- `https://carot-boi.github.io/tin-moi-giong/index.json`: danh sách tin đã có giọng đọc
- `https://carot-boi.github.io/tin-moi-giong/a/<mã tin>.mp3`: giọng đọc từng tin

Kho này không chứa khoá bí mật. Nội dung tin là bản tóm tắt tiếng Việt do trang tin tạo, có link tới bài gốc trên trang.
