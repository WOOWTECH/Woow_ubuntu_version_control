# 1-N100-second-host（第二台主機的歷史快照）

第二台 Intel N100 主機以 `scripts/capture.sh` 掃描的清單（2026-07-11），只供根目錄舊版 capture／restore 流程參考；新設備請使用 [distribution/](../distribution/README.md)。

公開版本已把可辨識這台主機的值換成占位字：家目錄 → `~`，帳號 → `<user>`，主機名稱與 machine-id → `<host>`、`<machine-id>`，區網位址 → 文件範例位址 `192.0.2.10`，對外網址 → `example.com`，Tunnel ID → `<tunnel-id>`；環境變數值依 `scripts/lib/neutralize.py` 的預設遮蔽規則換成 `<redacted>`。

這些遮蔽規則是啟發式的，不保證完整：每次更新這個資料夾，都要逐行檢查 `git diff`。規則抓不到的例子：
名稱看不出是密碼的參數（`redis-server --requirepass`、`redis-cli -a`、`mysql -p`）、以一般參數傳入的密碼、
environment 區塊以外中性鍵名下的值、公開 IP、人名與產品名稱（完整說明見[根目錄 README](../README.md)）。
`scripts/restore.sh` 不會用這裡的副本覆蓋已安裝的 systemd unit，也不安裝仍含占位字的 unit。

未遮蔽的掃描結果不屬於這個倉庫。要還原這台主機時，使用主機本身的檔案或其私人備份，不要把它們加入任何公開位置。
