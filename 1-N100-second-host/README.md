# 1-N100-second-host（第二台主機的歷史快照）

第二台 Intel N100 主機以 `scripts/capture.sh` 掃描的清單（2026-07-11），只供根目錄舊版 capture／restore 流程參考；新設備請使用 [distribution/](../distribution/README.md)。

公開版本已把可辨識這台主機的值換成占位字：家目錄 → `~`，帳號 → `<user>`，主機名稱與 machine-id → `<host>`、`<machine-id>`，區網位址 → 文件範例位址 `192.0.2.10`，對外網址 → `example.com`，Tunnel ID → `<tunnel-id>`；環境變數值依 `scripts/lib/neutralize.py` 的預設遮蔽規則換成 `<redacted>`。

未遮蔽的掃描結果不屬於這個倉庫。要還原這台主機時，使用主機本身的檔案或其私人備份，不要把它們加入任何公開位置。
