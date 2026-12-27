# 版本 2026.12.27-rc1：第一份母片版本鎖

[English](README.md)

這是**第一片母片**的版本鎖。它記下參考機在 2026-12-27 實際在跑的版本。
規則（2026-12-27 決定）：第一片母片用參考機現在的版本；上游比較新的版本留給第二片。

- 52 個容器、39 個映像（21 個是本機自建的私有映像）、18 個原始碼倉庫、
  原生 Pi Agent v0.2.27。格式和 [2026.11.15-rc1](../2026.11.15-rc1/lock.json) 一樣
  （`schema_version` 1）。
- [lock.json](lock.json)：版本鎖本身。
- [provenance.json](provenance.json)：每個來源怎麼證明、參考機上的手動修改、待換的版本、原生元件版本（給程式讀）。
- [../../brand-materials/2026.12.27-rc1-dual-brand.json](../../brand-materials/2026.12.27-rc1-dual-brand.json)：
  綁定這份版本鎖的 Cockpit 品牌素材（兩個品牌都有）。

狀態：候選版。`distribution/installer/woow-release.py` 目前還是安裝 2026.11.15-rc1。
把安裝程式換成這份版本鎖，是第二階段（在乾淨機器上驗證）的工作。

## 每個來源怎麼證明

映像、容器、系統套件、MCP 標籤和 Pi Web 下載檔，都直接用
`distribution/image/lock-from-host.py --online`（只讀）的結果，沒有改。
產生器自己證明了 10 個來源；另外 8 個來源和分成兩次建置的 MCP，是人工比對的，結果如下。
每個 commit 都確認在 GitHub 上。

| 倉庫 | Commit | 證明方式 |
| --- | --- | --- |
| Woow_cockpit | `457111554ef1`（2026.12.12.2 版） | 逐位元組比對：備份引擎 51/51 和 VERSION、服務小幫手、備份與服務頁、品牌檔 |
| Woow_native_os_pi_agent | `0dc491446c11`（v0.2.27 標籤） | 安裝檔自帶的說明、升級紀錄、GitHub 下載檔的雜湊 |
| Woow_podman_homeassistant | `b0de21826827`（PR #7 合併） | 映像標籤、服務設定檔範本；合併後內容和 PR 一樣 |
| Woow_podman_emqx | `937ab4b15fb7` | 7 個檔逐位元組相同，1 個檔是範本加一行手動補的 |
| Woow_podman_litellm | `a8e6d748b2ae`（package-2026-12-25.2） | 固定版本的資料夾、服務設定檔範本 |
| Woow_podman_hermes | `4fb676c93285`（v0.23.6-quadlet.1） | 固定版本的資料夾、映像標籤、服務設定檔範本 |
| Woow_podman_n8n | `0c8ac412d0aa` | 固定版本的資料夾、服務設定檔範本 |
| Woow_podman_nextcloud | `19a76095e00f` | 9 個檔全部相符（就是還沒合併的草稿 PR #7 的最新版） |
| Woow_podman_odoo | `c578b8ab9d7d` | 服務設定檔範本；映像和 2026.11.15-rc1 相同 |
| Woow_podman_omnigent_package | `fa10bbb585e2`（0.21.0-5） | 套件指向的資料夾、映像版本、服務設定檔範本 |
| Woow_podman_opendesign | `ba19a59e73a8` | 套件指向的資料夾、映像標籤、服務設定檔範本 |
| Woow_podman_vpn_headscale_package | `f580cf123a0f` | 固定版本的資料夾、服務設定檔範本 |
| Woow_podman_code_server_package | `e7dbbea1a184`（4.139.1-8） | 映像標籤、5 個檔逐位元組相同、1 個檔是範本加兩處手動修改 |
| Woow_cloudflare_tunnel_webgui | `e6226c53db2c` | 映像標籤、服務設定檔範本 |
| Woow_podman__mcp_server | `a63ba8574a8d` | 9 個管理容器中 8 個的映像標籤；`odoo-mcp-admin` 是從 `b17fa3d7e4b4` 建的 |
| Woow_podman_woowtechbot | `74aea20ac030`（PR #27 合併） | 倉庫裡的部署紀錄寫著正在跑的映像 ID；頁面、小幫手和服務設定檔都相符 |
| Woow_podman_mcp_edge | `988662a51e66`（PR #1 合併） | 這個套件就是照參考機上的入口做的；差異已列出 |
| Woow_podman_hc_watchdog | `f232c9fe6d15`（PR #1 合併） | 這個套件就是照參考機上的看門狗做的；timer 和 path 逐位元組相同 |

用語：「逐位元組比對」＝拿參考機上每個檔的 git blob ID，到倉庫每一個 commit 裡找；
「服務設定檔範本」＝安裝程式把範本裡的變數填好後，和參考機上的檔一樣；
「固定版本的資料夾／套件指向的資料夾」＝套件是從那個 commit 的乾淨資料夾裝的。

## 同一個來源記了兩個 commit

- **Woow_cockpit**：應用頁的兩個檔（`app-settings.js`、`apps.css`）是 2026-12-18 從
  `29befbc91173`（PR #46 合併後的 main）複製過去的。版本鎖記的是正式版 commit；
  建置時要嘛把這兩個檔也放進去，要嘛接受這個差異。參考機上的 Pi Web 入口程式比
  這個 commit 附的舊（2026-11-15 那一版）。
- **Woow_podman__mcp_server**：8 個管理容器的映像是 `a63ba8574a8d` 建的，
  `odoo-mcp-admin` 是 `b17fa3d7e4b4` 建的。兩個都記在 `mcp_provenance`。

## 待換的版本

- **等合併：Nextcloud**：現在記的 commit 是草稿 PR #7 的最新版。PR #7 合併後，換成合併的 commit。
- **已核准、還沒裝上去：Nextcloud PR #13**：2026-12-27 已合併到 `maint/image-v1`，
  commit 是 `284266aa33c1`，參考機還沒裝。裝上去、或建置時套用它，就換過去。
- **EMQX PR #18**：參考機跑的是 `937ab4b15fb7`，再手動加一行清理指令。PR #18
  （合併成 `a28604d21cd9`）把這一行正式做進套件，但它是接在比較新的 main 上，
  還帶了其他套件變更。要不要換，等負責人決定。
- 做這份版本鎖的時候剛好合併的：Home Assistant #7、MCP 入口 #1、看門狗 #1。版本鎖已經用它們合併後的 commit。

## 參考機上的手動修改

建置時要照做，或接受差異：

- EMQX：`ExecStartPre=/usr/bin/podman rm --ignore --force woow-emqx-entrance`。
- code-server：多一行 `WOOW_CONNECTOR_DATA_DIR` 環境變數；映像改用雜湊指定（映像 ID 相同）。
- Cockpit：上面說的應用頁兩個檔。

## 只限內部

woowtechbot 映像是本機自建的私有映像，裡面有 Google Antigravity。
`external_authorizations` 裡有 `google-antigravity` 和 `woowtechbot-internal-only`。
用這份版本鎖做出來的母片只限公司內部使用，Google 同意之前不能公開，也不能交給客戶。

## 原生 Pi Agent（2026-12-27 裝的 v0.2.27）

| 元件 | 版本 |
| --- | --- |
| pi-coding-agent | 1.11.0 |
| Pi Web | 0.25.0 |
| Omnigent | 0.23.0 |
| Claude Code | 2.1.346（v0.2.27 預設是 2.1.296） |
| Codex | 0.177.4（v0.2.27 預設是 0.162.1） |
| Antigravity CLI | 1.5.25 |
| Node.js | v22.23.4 |

## 建置機還要提供的東西

- **品牌**：`woowtech` 或 `apporo`。預設品牌還沒決定，所以品牌是建置時的輸入：
  `--brand <品牌> --brand-lock 2026.12.27-rc1-dual-brand.json`。
- 21 個私有映像的授權素材。這個版本的 `materials.json` 等匯出素材時再寫。
- 上面每一項手動修改要怎麼處理的決定。

第一次開機可以用網路（2026-12-27 決定），例如取得區網位址、從 GitHub 拿正式的 Cockpit 品牌、
快取不完整時下載。

## 第二階段要處理的事

- `woow-release.py` 和品牌設定還固定在 2026.11.15-rc1（`RELEASE`）。
- MCP 步驟用同一個資料夾裝 9 個管理容器，而且沒簽章時要求每個映像的 revision 標籤等於
  那個資料夾的 commit，所以 `odoo-mcp-admin` 需要自己一個 `b17fa3d7e4b4` 的資料夾。
- v0.2.27 的原生安裝程式會裝 Claude Code 2.1.296 和 Codex 0.162.1；要保留參考機的版本。
- `distribution/image/build-plan.json` 裡標成 `pending-new-lock` 的步驟。

## 怎麼重新檢查

1. 在參考機上，用只讀方式把產生器的結果寫到暫存資料夾：
   `python3 distribution/image/lock-from-host.py --release 2026.12.27-candidate --output <暫存>/lock.json --report <暫存>/gaps.json --facts-out <暫存>/facts.json --online`。
   `images`、`containers`、`platform_packages`、`mcp_provenance`、`os`、`native_pi_version`
   要和這份版本鎖一樣。讀不到 Pi Web 下載檔雜湊時，用 `--piweb-sha256` 帶進去。
   facts 檔有主機資料，不要外流。
2. 照 `provenance.json` 每個來源，拿參考機上的檔和固定的 commit 比對
   （檔案的 `git hash-object` 對 commit 的 `git ls-tree`，或範本填好變數後比對）。
3. 執行 `python3 -m unittest discover -s distribution/tests`。
   `test_release_locks.py` 會檢查每份版本鎖的格式、provenance 和品牌素材的綁定，以及主機資料的樣式。
