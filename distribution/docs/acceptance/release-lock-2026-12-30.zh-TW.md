# 版本清單驗收紀錄，2026-12-30（版本 2026.12.30-rc1）

[English](release-lock-2026-12-30.md)

版本清單 [2026.12.30-rc1](../../releases/2026.12.30-rc1/README.zh-TW.md) 記錄參考機器在 2026-12-30 第一批更新之後的狀態
（Headscale、LiteLLM、n8n 用套件自己的升級程式升級，健康檢查看門狗改用套件安裝）。這份紀錄說明記了什麼、怎麼記、
每個元件的決定、缺口和解法、CI 執行結果，以及沒有涵蓋的部分。

## 記了什麼、怎麼記

- 工具：倉庫自己的 `distribution/image/lock-from-host.py`，版本 `c41cf282ab2494d54554a129d9bef1c7bd8c1259`（開工時的 main），
  2026-12-30 15:12（台灣時間）在第一批更新剛完成後於參考機器上執行，參數寫在 `provenance.json` 的 `generator.tool`：
  `--online --previous-lock distribution/releases/2026.12.29-rc1/lock.json`，另加版本名稱和輸出到倉庫外暫存資料夾的
  `--output`、`--report`、`--facts-out`。facts 檔含主機細節，只留在那台機器上。
- 唯讀：執行前再讀過一次程式碼。它只跑 `podman ps -a`、`podman image inspect`、套件目錄裡的 `git rev-parse`、
  `git status`（不加鎖）、`git remote get-url`、`git tag --points-at`、`dpkg-query`、`ip -j addr show`（用來擋掉輸出裡的主機位址）、
  一般讀檔，加上 `--online` 時的 `git ls-remote` 和一次公開 GitHub API 查詢。只寫入上面三個輸出檔。沒有 sudo、沒有下載映像、
  沒有動任何服務或容器。
- 它的主機細節檢查通過。
- 另外唯讀查了：nodejs、tailscale、rustdesk 的 `dpkg-query`（沒變）；原生 Pi 的安裝紀錄和兩個 CLI 版本（沒變）；
  `litellm` 容器正在跑的映像；單元檔的修改時間（2026.12.29-rc1 之後哪些改過）；三個升級套件裝上的每個檔案的 sha256，
  和第一批更新事先算好的預期值比對；看門狗裝上的程式和單元檔與它的 commit 逐位元比對；用登入後的 GitHub API 讀 Pi Web 檔案摘要。

產生工具結果：52 個容器、39 個映像（21 個私有）、13 個來源已決定、7 個缺口。和 2026.12.29-rc1 比，只差三個升級的來源，
以及 litellm 的映像和容器紀錄；其他映像、容器、平台套件、MCP 標籤、作業系統、原生 Pi 版本和外部授權都一樣。
提交的 `lock.json` 就是 2026.12.29-rc1 的檔案加上這些變更（來源順序不變），sha256 是
`79336983e40ca830480358d1ecdbb53370733eb3a0d227de9f96f1bc319d122c`。

## 每個元件的決定

| 來源 | 2026.12.30-rc1 的 commit | 決定 | 證據 |
| --- | --- | --- | --- |
| Woow_podman_vpn_headscale_package | `de57cc5981714872ed82b4d3c2119d6b32bb9f74` | 改 | 套件指標和乾淨的固定版本目錄（工具）；15 個檔案都和這個 commit 的離線產生結果相同（htpasswd 由密鑰算出、沒變）；映像沒變 |
| Woow_podman_litellm | `111dc60f6c5fc38e39710bc0bddec36935867c74` | 改 | 套件指標和乾淨的固定版本目錄（工具）；7 個檔案都相同；litellm 容器跑升級時從這個 commit 建的 `a1421c9593f1`；發行版 `package-2026-12-28` 就在這個 commit |
| Woow_podman_n8n | `5ebe1f07fdd72701e9c39d7e02d94695a013a77a` | 改 | 套件指標和乾淨的固定版本目錄（工具）；14 個檔案都相同；映像沒變 |
| Woow_podman_hc_watchdog | `f232c9fe6d15df524cf4c3e938f4fe393cb36f33` | 不變；現在機器上跑的就是它 | 乾淨的固定版本目錄（工具）；程式和 service、timer、path 單元檔逐位元相同，2026-12-30 由套件安裝程式裝上 |
| Woow_cockpit | `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45` | 不變 | 發行標籤 2026.12.28.1（工具；標籤 2026-12-30 發布）；備份引擎 VERSION 是 2026.12.28.1 |
| Woow_podman_emqx、nextcloud、omnigent_package、opendesign、hermes | 和 2026.12.29-rc1 相同 | 不變 | 套件指標或固定版本目錄（工具）等於 2026.12.29-rc1 的 commit |
| Woow_native_os_pi_agent | `0dc491446c116898696684cdb551e685ff593a45` | 不變 | 版本標籤 v0.2.27（工具） |
| Woow_cloudflare_tunnel_webgui、Woow_podman__mcp_server | 和 2026.12.29-rc1 相同 | 不變 | 映像標籤（工具） |
| Woow_podman_homeassistant、odoo、code_server_package、woowtechbot、mcp_edge | 和 2026.12.29-rc1 相同 | 不變 | 工具缺口；映像相同，2026.12.29-rc1 之後單元檔沒變 |

`lock.json` 的每個釘選值和 `provenance.json` 的每個 commit 欄位都是完整 40 字元 SHA；測試會檢查 2026.12.29-rc1 和 2026.12.30-rc1。

2026.12.29-rc1 之後改過的單元檔（依修改時間，唯讀）：`litellm.container`、`litellm-backup.service`、七個 n8n 容器單元檔和
`podman-hc-watchdog.service`，都來自第一批更新。其他 Quadlet 和使用者單元檔都沒改。同一天停用了一個舊的 Cloudflare 網頁介面服務
（不是容器，也不在任何版本清單裡），和清單無關。

## 缺口和解法

1. **Home Assistant、Odoo、code-server、woowtechbot、MCP edge**：沒有套件指標（和上一版一樣）。映像 ID 沒變、單元檔也沒改，
   維持 2026.12.29-rc1 的 commit。
2. **兩次 MCP 管理映像建置**：沒變（`mcp_builds`、`second_build`）。
3. **Pi Web 摘要**：工具這次匿名查 GitHub API 沒拿到摘要。用登入後的查詢讀到 v0.2.27 的 `piweb-0.25.0-linux-x64.tar.gz`
   公布的摘要 `7deeedcded8191584122eb9f3c759b986425c94b30cab0a23775b4d02559f264`，和 2026.12.29-rc1 相同，清單沿用。

上一版的缺口這次解決的：

- **健康檢查看門狗（2026-12-29 紀錄的缺口 4）已解決。** 參考機器不再跑 2026-11-16 手動安裝的版本：第一批更新用套件自己的
  `scripts/install.sh`，從以 commit 命名的乾淨目錄裝上 `f232c9fe6d15`。工具現在自己就能判斷來源，裝上的程式和單元檔和
  commit 逐位元相同。額外映像存放處的清單是安裝程式寫的每台設備設定，不在版本清單裡。
- **Cockpit 的 commit**：工具不再取分支最新的 commit，而是依 2026-12-30 在 `6c24bd78f4ab` 發布的發行標籤 `2026.12.28.1` 選到它。

## 跟著改的地方

- 換掉一個私有映像：`litellm` 改跑 `localhost/woow-release/litellm:a1421c9593f1`（`localhost/woow-litellm:1.104.0-0.3.22-r1`）。
  所以這一版的映像材料和 2026.12.29-rc1 只差這一個封存檔；`materials.json` 仍然還沒寫（第 2 階段的擋路項目，沒變）。
- 新的品牌材料鎖 `2026.12.30-rc1-dual-brand.json`（Cockpit commit 和 tree 相同，綁定新清單的內容）。倉庫沒有產生這種檔案的工具，
  照 2026.12.29-rc1 的格式寫，再用安裝器自己的 `brand_profile.load_lock` 和清單測試檢查。
- 兩個品牌設定和安裝器（`RELEASE`）改用 2026.12.30-rc1；全新安裝 CI 跟著新清單；母片文件、驗收清單 B10 和功能設定說明都改寫新版本。
- 刻意不動：build-lock 廠商釘選流程維持 2026.12.27-rc1（廠商、平台、原生版本沒變）、更新路徑維持原本的起點、
  Nextcloud 補丁的對齊 commit 維持 `6fb1ed6f3edd`（新的 checkout 仍可建 2026.12.29-rc1）。
- 這一版 provenance 把第一次密碼的 PAM 例外寫成 2026-12-28 決定（2026-12-29 紀錄的更正）。

## 清單釘選版本的 GitHub 發行版

負責人的規則：每個 Podman 套件在清單釘選的 commit 都要有 GitHub 發行版。2026-12-30 唯讀查過：LiteLLM 在 `111dc60f6c5f` 有
`package-2026-12-28`，看門狗在 `f232c9fe6d15` 有 `package-2026-12-27`。Headscale `de57cc598171` 和 n8n `5ebe1f07fdd7` 還沒有；
建立它們的腳本已在倉庫外準備好，等負責人決定（沒有建立任何標籤或發行版）。

## CI 執行

相同釘選版本已經通過的測試不重跑。

| 執行 | 內容 | 結果 |
| --- | --- | --- |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52702748906> | Reproducible Ubuntu distribution，head `4f55103`（push）：631 項單元測試，包含在新 commit 上跑的固定來源測試（Headscale `de57cc598171` 的元件步驟、Headscale MCP 來源設定檢查、Nextcloud 補丁、patch_first_boot），以及兩個品牌的 plan | 通過 |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52703216639> | Reproducible Ubuntu distribution，head `4f55103`（pull request） | 通過 |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52702768075> | 全新安裝，head `4f55103`，手動執行 `only=headscale,litellm,n8n`：三個套件各在乾淨的執行器上照新 commit 安裝（LiteLLM 和 Headscale 映像在工作中從同樣的 commit 建置） | 通過，3 個都過（各 4 項檢查全過、沒有問題；n8n 用佇列模式加 webhook 程序） |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52702772479> | 母片 VM 端到端，head `4f55103`，scope all：harness 檢查、突變檢查、第 1 和第 2 階段（第 2 階段用清單裡的 n8n、Headscale ngrok 和看門狗元件建母片、封裝、擷取、燒錄、開機兩次） | 通過：突變檢查 146 個全部抓到；第 1 階段 70 項通過、0 項失敗；第 2 階段 72 項通過、0 項失敗（H4 n8n 兩次開機各 34 項通過、0 失敗；B12、H20 看門狗通過；B13 Headscale ngrok 照規定被閘門擋住）；標為部分或未涵蓋的是 CI 範圍限制，和 2026.12.29-rc1 一樣 |

沒有重跑、釘選相同的較早通過結果：沒升級的套件沿用 [release-lock-2026-12-29.zh-TW.md](release-lock-2026-12-29.zh-TW.md)
和 [fresh-install-2026-12-27.md](fresh-install-2026-12-27.md) 列的全新安裝結果；build-lock 廠商釘選
<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52542479971>（廠商、平台、原生和 CLI 釘選相同）。

## 沒有涵蓋的

- 用這份清單在乾淨機器上安裝、在真的 N100 上做母片（第 2 到第 4 階段）。
- 私有映像和需要它們的元件（edge 後面的 MCP 產品、woowtechbot、Apporo 通道，以及參考機器自己建的 LiteLLM、Headscale 映像）：
  永遠不進公開 CI。CI 從同樣的 commit 建 LiteLLM 和 Headscale 映像；建置結果不會逐位元相同。
- 沒升級的來源的範本比對（沒有重做）。
