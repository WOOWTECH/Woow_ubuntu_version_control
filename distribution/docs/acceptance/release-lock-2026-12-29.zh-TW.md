# 版本清單驗收紀錄，2026-12-29（版本 2026.12.29-rc1）

[English](release-lock-2026-12-29.md)

版本清單 [2026.12.29-rc1](../../releases/2026.12.29-rc1/README.zh-TW.md) 記錄參考機器 2026-12-29 更新後的狀態
（Cockpit 外掛 2026.12.28.1 連同 Apporo 並行入口、EMQX、Nextcloud）。這份紀錄寫：記錄了什麼、怎麼記錄、每個元件的決定、
缺口和每個缺口怎麼解決、CI 執行結果，以及沒有涵蓋的部分。

> **勘誤（2026-12-30）：** 第一次密碼的 PAM 例外（`build.py` 寫的本機 `/etc/pam.d/systemd-user`，改掉初始密碼前有效）
> 是在 **2026-12-28** 照建議代老闆決定接受的，老闆仍可以改；2026-12-29 才記進這份清單。已發布的 2026.12.29-rc1 `provenance.json`
> 把決定日期寫成 2026-12-29；已發布的清單不再更改，所以在這裡更正日期。

## 記錄了什麼、怎麼記錄

- 工具：倉庫自己的 `distribution/image/lock-from-host.py`，版本 `42deff96ddab1fa8b630c432077f15848bc8c9f1`
  （開工時的 main），在參考機器上執行，指令如 `provenance.json` 的 `generator.tool` 所記：
  `distribution/image/lock-from-host.py --online --previous-lock distribution/releases/2026.12.27-rc1/lock.json`。
  那個欄位只記影響結果的參數；執行時另外給了必填的版本名稱（`--release 2026.12.29-rc1`），以及指向倉庫外暫存資料夾的
  `--output`、`--report`、`--facts-out`。facts 檔含主機細節，只留在機器上。
- 唯讀：執行前先讀過程式碼。它只執行 `podman ps -a`、`podman image inspect`，在套件目錄執行 `git rev-parse`、
  `git status`（不加鎖）、`git remote get-url`、`git tag --points-at`，以及 `dpkg-query`、`ip -j addr show`
  （用來拒絕把主機位址寫進輸出）、一般的讀檔；加 `--online` 時再對公開倉庫執行 `git ls-remote` 和一次 GitHub API 查詢。
  它只寫 `--output`、`--report`、`--facts-out` 指定的檔案。沒有 sudo、沒有拉映像、沒有碰任何服務或容器。
- 它的主機細節檢查通過（清單裡沒有位址、主機或使用者名稱、家目錄路徑、電子郵件或像權杖的值）。
- 另外唯讀讀了：nodejs、tailscale、rustdesk 的 `dpkg-query`；原生 Pi 的安裝清單和兩個 CLI 的版本；這次更新改到的
  6 個 Cockpit 檔案的 git blob id；單元檔的修改時間（哪些在 2026.12.27-rc1 之後變過）。只有 root 能讀的檔案
  （例如 Cockpit 安裝器的紀錄）沒有讀。

工具結果：52 個容器、39 個映像（21 個私有）、12 個來源已決定、7 個缺口。映像、容器、平台套件、MCP 標籤、作業系統、
原生 Pi 版本、Pi Web 檔案和外部授權，都和 2026.12.27-rc1 逐位元相同。提交的 `lock.json` 就是 2026.12.27-rc1 的檔案，
只改了版本名稱和三個來源的 commit（工具會把來源排序；清單保留 2026.12.27-rc1 的來源順序）。

## 每個元件的決定

| 來源 | 2026.12.29-rc1 的 commit | 決定 | 根據 |
| --- | --- | --- | --- |
| Woow_cockpit | `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45` | 前進（發行版 2026.12.28.1） | 2026-12-29 從這個 commit 安裝；6 個改到的檔案 git blob id 相同；Apporo 入口收據寫它 |
| Woow_podman_emqx | `6daacec498ca691c5e672c96cfc531ff158d27c0` | 前進 | 套件指標（工具）；EMQX 單元檔就是這個 commit 的產出 |
| Woow_podman_nextcloud | `6fb1ed6f3edd8e6bbc292071972f47494881289b` | 前進 | 乾淨的固定目錄（工具）；閘道、Office 單元檔和 gateway.conf 是這個 commit 的產出 |
| Woow_podman_homeassistant | `b0de2182682763294f1f3cf90165c667c68751cf` | 維持（已決定） | 映像 ID 相同、單元檔沒變 |
| Woow_podman_mcp_edge | `988662a51e66468558e99a7db1b56c87d23cdb0a` | 維持 | 映像 ID 相同、單元檔沒變 |
| Woow_native_os_pi_agent | `0dc491446c116898696684cdb551e685ff593a45` | 維持 | 版本標籤 v0.2.27（工具） |
| Woow_podman_litellm、n8n、omnigent_package、opendesign、vpn_headscale_package、hermes | 和 2026.12.27-rc1 相同 | 維持 | 套件指標（工具）等於 2026.12.27-rc1 的 commit |
| Woow_cloudflare_tunnel_webgui、Woow_podman__mcp_server | 和 2026.12.27-rc1 相同 | 維持 | 映像標籤（工具） |
| Woow_podman_odoo、code_server_package、woowtechbot、hc_watchdog | 和 2026.12.27-rc1 相同 | 維持 | 工具的缺口；映像相同、單元檔沒變（hc_watchdog：參考機器跑的是手動安裝的版本，見缺口 4） |

Hermes 實際讀到的是：套件指標指向一個乾淨的目錄，HEAD 是 `4fb676c93285`；`hermes-agent` 映像標籤也是同一個 commit。
單元檔這次沒有再比對（2026.12.27-rc1 之後沒變）。

## 缺口和每個缺口怎麼解決

1. **Cockpit**：工具選了 `2987656fe0dd`（`release/2026.12.28.1` 的最新 commit，依照安裝的 VERSION），因為機器上沒有目錄
   指向實際安裝的發行版。安裝器是從 `6c24bd78f4ab`（PR #60 合併進 main）執行的；兩者的 tree 都是 `902bcf94deb8`。
   清單寫 `6c24bd78f4ab`（安裝器和收據都寫它；品牌材料鎖需要 main 上的 commit）；分支上的 commit 記在
   `provenance.json` 的 `same_tree_as`。
2. **Home Assistant、Odoo、code-server、woowtechbot、MCP edge**：沒有套件指標。Home Assistant、code-server、
   woowtechbot 只有其他 commit 的工作目錄，Odoo 沒有固定版本的目錄，MCP edge 則是倉庫成立前手動安裝的。
   維持 2026.12.27-rc1 的 commit：映像 ID 沒變，2026.12.27-rc1 之後也沒有單元檔變過。健康檢查看門狗同樣沒有套件指標，
   清單也維持它在 2026.12.27-rc1 的 commit，但參考機器上跑的不是這個 commit：見第 4 項。
3. **兩次 MCP 管理映像建置**：沒變（`mcp_builds`、`second_build`）。
4. **健康檢查看門狗（`Woow_podman_hc_watchdog`）**：清單寫的是 `f232c9fe6d15`，但參考機器上跑的不是這個 commit，
   而是 2026-11-16 手動安裝的版本（那時倉庫還沒成立；使用者單元檔和程式的日期都是這一天）。2026-12-30 以唯讀方式
   比對過：計時器（timer）和 path 單元檔和 `f232c9fe6d15` 一模一樣；服務單元檔和程式不一樣（註解、測試用的掛勾，
   以及可以設定的額外儲存區清單，手動安裝的那份是直接寫死一個額外儲存區），和 `provenance.json` 裡寫的一致。
   這一項留到下一份清單解決，兩種做法擇一：用套件自己的安裝程式把清單上的 commit 裝到參考機器上，
   或是在清單裡如實記錄參考機器實際跑的版本。

紀錄格式（草稿驗收時要求的）：每個 commit 值都是單純的 40 字元 SHA，說明放在各自的欄位（`ref`、`evidence`、
`same_tree_as`、`later_on_branch`），有測試檢查；不記錄目錄名稱或其他主機配置。

## 跟著三項更新的變化

- 2026.12.27-rc1 的 EMQX 補丁退役（`backports` 是空的）；安裝器那一步保留，遇到已經有那一行的單元檔就不動。
- `pending_changes` 是空的；Cockpit 和 EMQX 的本機修改都由上游解決。
- Nextcloud 備份補丁改成對齊 `6fb1ed6f3edd`（只有行號）；它的變異測試改成指向新的基準。
- 重建舊版：這個補丁檔所有版本共用，它的 `Base:` 行現在寫 `6fb1ed6f3edd`。所以要建置或安裝 2026.12.27-rc1
  （Nextcloud `19a76095e00f`），須使用本倉庫剛好在 `42deff96ddab` 的 checkout（2026.12.29-rc1 合併前 main 的最後一個 commit；更早的部分 commit 也建不出來）；較新的
  checkout 只帶 2026.12.29-rc1 用的補丁。
- 新的品牌材料鎖 `2026.12.29-rc1-dual-brand.json`；兩個品牌設定和安裝器（`RELEASE`）都改用 2026.12.29-rc1。
- 新機安裝 CI 改用新清單；`nextcloud-lock` 現在要求 Office 管理頁被拒絕，因為清單的 commit 已含 PR #13。
- 刻意留在 2026.12.27-rc1 的：建置用的廠商版本工作流程（廠商、平台、原生版本都一樣）和更新路徑（它的「更新前」狀態）。

## CI 執行

同樣版本已經通過的測試不重跑。

| 執行 | 內容 | 結果 |
| --- | --- | --- |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52523211495> | Reproducible Ubuntu distribution，head `8fc0bd8`：606 個單元測試、新 commit 上的固定來源測試（Nextcloud 補丁、patch_first_boot、元件步驟）、兩個品牌的計畫 | 通過 |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52523284770> | 新機安裝，head `8fc0bd8`，`emqx-lock`（EMQX `6daacec498ca`）和 `nextcloud-lock`（Nextcloud `6fb1ed6f3edd`），各在乾淨的機器上 | 通過，2/2（EMQX 16 項檢查通過；Nextcloud 冒煙測試通過、Office 管理頁被拒絕） |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52523289633> | 母片 VM 端到端，head `8fc0bd8`：母片建置含 Cockpit 外掛 `6c24bd78f4ab`（第 1 階段）和 EMQX `6daacec498ca`（第 2 階段）、封存、擷取、燒錄、第一次開機 | 第 1、第 2 階段都通過（母片建置、封存、擷取、燒錄、第一次開機、重開機） |
| 同一次執行的 mutation-check | 變更步驟的變異測試 | 失敗：一個過期的變異（M69，補丁基準那一行還寫舊的 Nextcloud commit）；下一個 commit 已修正 |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52532109914> | 母片 VM 端到端再跑一次，head `d72267c`（M69 修正後）：測試工具檢查、變異測試、第 1 和第 2 階段 | 通過：變異測試 146 個變異全部被抓到（M69 也被抓到）；第 1、第 2 階段都通過 |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52532096981> | Reproducible Ubuntu distribution，head `d72267c` | 通過 |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52540243732> | Reproducible Ubuntu distribution，head `7b03480`（第 3 輪，只改這份紀錄；push） | 通過（validate、woowtech 和 apporo 品牌計畫） |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52540254426> | Reproducible Ubuntu distribution，head `7b03480`（第 3 輪，只改這份紀錄；pull request） | 通過（validate、woowtech 和 apporo 品牌計畫） |

合併進 main 之後（PR #21 合併為 `7eb2c59`，接著 PR #20 合併為 `2b2300e`）：

| 執行 | 內容 | 結果 |
| --- | --- | --- |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52542479968> | 母片 VM 端到端，`7eb2c59`：測試工具檢查、變異測試、第 1 和第 2 階段 | 通過：變異測試 146 個變異全部被抓到；第 1、第 2 階段都通過 |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52542480116> | Reproducible Ubuntu distribution，`7eb2c59` | 通過 |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52542479971> | 建置用廠商版本，`7eb2c59`：平台套件、CLI 鎖定檔、Node.js 20、廠商更新、變異測試 | 通過（變異測試 146 個全部被抓到） |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52542480065> | 新機安裝，`7eb2c59` | 通過；這次 push 它的計畫沒有選到任何套件（矩陣是空的），所以沒有實際安裝 |
| <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52544940266> | Reproducible Ubuntu distribution，`2b2300e` | 通過 |

同樣版本之前已通過、沒有重跑的：建置用廠商版本
<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52392670296>（Node.js 20、netavark 和 aardvark-dns、CLI 鎖定檔）；
沒變的套件的新機安裝 <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52304164520> 和
[fresh-install-2026-12-27.zh-TW.md](fresh-install-2026-12-27.zh-TW.md) 列的執行；更新路徑
<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52304164450>。

## 沒有涵蓋的

- 用這份清單在乾淨機器上安裝、在真的 N100 上做母片（母片第 2 到第 4 階段）。
- 私有映像和需要它們的元件（edge 後面的 MCP 產品、woowtechbot、Apporo 通道）：永遠不進公開 CI。
- EMQX 清理行在 6daacec498ca 上的「不正常關機殘留」測試（當初是對 2026.12.27-rc1 的補丁跑的；現在那一行是套件自己的）。
- Cockpit 安裝器紀錄（只有 root 能讀），以及沒變的來源再做一次範本比對（沒有重做）。
