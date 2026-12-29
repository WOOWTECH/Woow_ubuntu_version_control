# 版本 2026.12.29-rc1：2026-12-29 更新後的母片版本清單

[English](README.md)

這是**第一版母片**的版本清單，在參考機器 2026-12-29 更新後重新記錄。安裝器
`distribution/installer/woow-release.py`、母片建置和兩個品牌設定從這一版起改用它，
取代 [2026.12.27-rc1](../2026.12.27-rc1/README.zh-TW.md)；2026.12.27-rc1 原封不動留在倉庫裡。

- 52 個容器；39 個映像，其中 21 個私有（20 個本機建置、1 個來自私有 registry）；18 個原始碼來源；
  原生 Pi Agent v0.2.27；格式（`schema_version` 1）和檔案配置都和 2026.12.27-rc1 相同。
- [lock.json](lock.json)：版本清單本身。
- [provenance.json](provenance.json)：每個來源怎麼證明、產生工具沒辦法決定的缺口和每個缺口怎麼解決、
  各項決定，以及沒有變的廠商、平台和原生版本（機器可讀）。
- [native-clis/](native-clis/)：Claude Code 2.1.346 和 Codex 0.177.4 的 npm 檔案，和 2026.12.27-rc1 逐位元相同。
- [../../brand-materials/2026.12.29-rc1-dual-brand.json](../../brand-materials/2026.12.29-rc1-dual-brand.json)：
  綁定這份清單的 Cockpit 品牌材料（兩個品牌共用）。
- 驗收紀錄：[release-lock-2026-12-29.zh-TW.md](../../docs/acceptance/release-lock-2026-12-29.zh-TW.md)。

狀態：候選版，還沒有在乾淨的機器上驗證（[母片說明](../../docs/golden-image.zh-TW.md)的第 2 階段）。

## 和 2026.12.27-rc1 比，改了什麼、為什麼

規則不變：版本清單記錄參考機器實際在跑的東西。參考機器在 2026-12-29 裝了三項更新
（先裝 Cockpit 外掛，因為新的 EMQX 設定引擎需要 Cockpit 2026.12.27.1 以上）。清單只跟著這三項走：

| 來源 | 2026.12.27-rc1 | 2026.12.29-rc1 | 原因 |
| --- | --- | --- | --- |
| Woow_cockpit | `457111554ef10b6ded26b2e901394637082fb87f`（2026.12.12.2） | `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45`（2026.12.28.1） | 參考機器從 2026-12-29 起跑 Cockpit 外掛 2026.12.28.1；Apporo 並行入口也從同一個 commit 重裝。 |
| Woow_podman_emqx | `937ab4b15fb7d33ce89befa988cde3d1db4741b8` | `6daacec498ca691c5e672c96cfc531ff158d27c0` | 2026-12-29 裝上。它本身就含 PR #18 的清理那一行，所以 2026.12.27-rc1 記錄的補丁（backport）退役。 |
| Woow_podman_nextcloud | `19a76095e00f80167453856295c0b26b4f38beae` | `6fb1ed6f3edd8e6bbc292071972f47494881289b` | 2026-12-29 裝上。它含 PR #13：Office 閘道不再對外提供 Collabora 管理頁。 |

和 2026.12.27-rc1 一樣、沒有變的：

- 其他 15 個來源維持原來的 commit。Home Assistant 維持 `b0de2182682763294f1f3cf90165c667c68751cf`
  （參考機器正在跑的版本，已決定）。這些倉庫很多都有更新的 commit，但參考機器沒有裝，所以等之後的版本清單。
- 所有映像 ID、容器、平台套件、MCP 標籤和 Pi Web 檔案：產生工具的輸出和 2026.12.27-rc1 逐位元相同。
  這次更新用同樣的映像重建了五個容器（EMQX 本體和入口、Nextcloud 閘道和 Office、Apporo PWA）。
- Node.js 20、Tailscale、RustDesk、原生 Pi Agent v0.2.27 和兩個 CLI 的版本（2026-12-29 再核對過）。
- 外部授權，以及 woowtechbot 只限內部使用的規則。

三項更新帶來的變化：

- **EMQX 補丁退役**：`provenance.json` 的 `backports` 是空的。安裝器加清理行的那一步遇到已經有這一行的單元檔就不動，
  所以對 6daacec498ca 什麼都不做。
- **Cockpit 應用頁的手動複製解決了**：2026.12.27-rc1 時參考機器上有兩個應用頁檔案是手動複製的；
  2026.12.28.1 發行版就是這兩個檔案，Cockpit 已經沒有本機修改。
- **EMQX 手加的清理行不見了**：參考機器上的 EMQX 單元檔現在就是 6daacec498ca 產生的版本。
- **計畫中的替換完成**：`pending_changes` 是空的；2026.12.27-rc1 計畫的 EMQX 和 Nextcloud 替換已經做了，
  用的是參考機器實際裝上的較新 commit。
- **Nextcloud 備份補丁重新對齊**：`overlays/nextcloud-rootless-backup.patch`（Nextcloud PR #8 審過的
  rootless 設定備份）改成對齊 6fb1ed6f3edd，只有兩段的行號變了。
- **品牌材料**：新的材料鎖 [2026.12.29-rc1-dual-brand.json](../../brand-materials/2026.12.29-rc1-dual-brand.json)
  指向 Cockpit 6c24bd78f4ab，兩個品牌設定都改用它。

## 怎麼記錄的

在參考機器上用倉庫自己的產生工具唯讀執行，輸出到倉庫外的暫存資料夾：
`python3 distribution/image/lock-from-host.py --release 2026.12.29-rc1 --online --previous-lock distribution/releases/2026.12.27-rc1/lock.json --output <scratch>/lock.json --report <scratch>/gaps.json --facts-out <scratch>/facts.json`
（工具版本 `42deff96ddab1fa8b630c432077f15848bc8c9f1`）。它只列出和檢查容器與映像、不加鎖地讀套件目錄的 git commit、
讀 dpkg 版本和檔案，並向公開的 GitHub 查標籤和 Pi Web 摘要；沒有改任何東西，也沒有用 sudo。

結果：52 個容器、39 個映像、12 個來源已決定、7 個缺口。每個缺口怎麼解決寫在 `provenance.json` 的 `generator.gaps`：

- **Cockpit 的 commit**：工具選了 `2987656fe0dd`（`release/2026.12.28.1` 分支的最新 commit），因為機器上沒有任何目錄指向
  實際安裝的發行版（安裝器是從暫存的 checkout 執行）。發行版實際是從 `6c24bd78f4ab` 安裝的，那是 PR #60 合併進 main 的
  commit。兩個 commit 的 tree 都是 `902bcf94deb8`，檔案完全相同。清單寫 `6c24bd78f4ab`：安裝器和 Apporo 入口的收據都寫它，
  品牌材料鎖也需要 main 上的 commit。這次更新改到的 6 個 Cockpit 檔案，git blob id 都和這個 commit 相同。
  安裝器自己的紀錄只有 root 能讀，沒有讀。
- **六個沒有指標的來源**（Home Assistant、Odoo、code-server、woowtechbot、MCP edge、健康檢查看門狗）：映像沒變，
  單元檔從 2026.12.27-rc1 之後也沒變，所以維持 2026.12.27-rc1 的 commit 和證明。
- **兩次 MCP 管理映像建置**：沒變（`mcp_builds`）。

Hermes：工具讀到套件指標指向一個乾淨的目錄，它的 HEAD 是 `4fb676c932853d44f76bc1ec671dc0c16ac3901a`，
`hermes-agent` 映像標籤也是同一個 commit。單元檔在 2026.12.27-rc1 時和範本比對過，之後沒有變；這次沒有再比對。

## 沒有變的章節

遠端連線（RustDesk 和 Tailscale）、Node.js 20、平台套件 netavark 和 aardvark-dns、原生 Pi Agent、排除的旁支服務和
只限內部的規則，都和 2026.12.27-rc1 記錄得一模一樣；說明見[它的 README](../2026.12.27-rc1/README.zh-TW.md)，
同樣的項目也在這一版的 `provenance.json` 裡。

## 決定

2026.12.27-rc1 的決定都還有效，只有 EMQX 補丁退役。2026-12-29 新增：版本名稱；Home Assistant 維持 b0de2182682；
Nextcloud 記錄實際安裝的 6fb1ed6f3edd，不是 `maint/image-v1` 後來只改文件的最新 commit；第一次密碼的 PAM 例外接受；
交付設備上的 RustDesk 用共用畫面（建置還沒接上）；quadlet 函式庫維持每個倉庫各自一份。
還沒決定：Cockpit 的預設品牌（兩個都支援，建置時用 `--brand` 指定）。

## 建置機器還要提供的

- **品牌**：`woowtech` 或 `apporo`：`--brand <name> --brand-lock 2026.12.29-rc1-dual-brand.json`。
- 21 個私有映像的授權材料。和 2026.12.27-rc1 是同樣的映像；這一版的 `materials.json` 在匯出時寫入。
- Tailscale 1.104.5、RustDesk 1.5.1 和 Node.js 20.20.2-1nodesource1，各自用 `provenance.json` 的 sha256 核對。

## 沒有涵蓋的

- 用這份清單在乾淨機器上安裝、在真的 N100 上做母片（第 2 到第 4 階段）。
- 私有映像和需要它們的元件（edge 後面的 MCP 產品、woowtechbot、Apporo 通道）：永遠不進公開 CI。
- CI 實際跑了什麼，見驗收紀錄。
