# 版本 2026.12.30-rc1：2026-12-30 第一批更新後的母片版本清單

[English](README.md)

這是**第一版母片**的版本清單，在參考機器 2026-12-30 第一批更新之後重新記錄。安裝器
`distribution/installer/woow-release.py`、母片建置和兩個品牌設定從這一版起改用它，
取代 [2026.12.29-rc1](../2026.12.29-rc1/README.zh-TW.md)；2026.12.29-rc1 和更早的清單原封不動留在倉庫裡。

- 52 個容器；39 個映像，其中 21 個私有（20 個本機建置、1 個來自私有 registry）；18 個原始碼來源；
  原生 Pi Agent v0.2.27；格式（`schema_version` 1）和檔案配置都和 2026.12.29-rc1 相同。
- [lock.json](lock.json)：版本清單本身。
- [provenance.json](provenance.json)：每個來源怎麼證明、產生工具沒辦法決定的缺口和每個缺口怎麼解決、
  各項決定，以及沒有變的廠商、平台和原生版本（機器可讀）。
- [native-clis/](native-clis/)：Claude Code 2.1.346 和 Codex 0.177.4 的 npm 檔案，和 2026.12.29-rc1 逐位元相同。
- [../../brand-materials/2026.12.30-rc1-dual-brand.json](../../brand-materials/2026.12.30-rc1-dual-brand.json)：
  綁定這份清單的 Cockpit 品牌材料（兩個品牌共用；Cockpit commit 和 2026.12.29-rc1 相同）。
- 驗收紀錄：[release-lock-2026-12-30.zh-TW.md](../../docs/acceptance/release-lock-2026-12-30.zh-TW.md)。

狀態：候選版，還沒有在乾淨的機器上驗證（[母片說明](../../docs/golden-image.zh-TW.md)的第 2 階段）。

## 和 2026.12.29-rc1 比，改了什麼、為什麼

規則不變：版本清單記錄參考機器實際在跑的東西。參考機器在 2026-12-30 裝了第一批更新
（依序是 Headscale、LiteLLM、n8n，各用套件自己的升級程式；最後用套件安裝健康檢查看門狗）。清單只跟著這些走：

| 來源 | 2026.12.29-rc1 | 2026.12.30-rc1 | 原因 |
| --- | --- | --- | --- |
| Woow_podman_vpn_headscale_package | `f580cf123a0fdbb56ca7b80c8e24ee3d9b086255` | `de57cc5981714872ed82b4d3c2119d6b32bb9f74` | 2026-12-30 升級。設定引擎 2.0.8，網域規則和 HA、PaaS 一致（PR #18、#19）。在這台機器上產生的檔案和以前一樣，映像沒變。 |
| Woow_podman_litellm | `a8e6d748b2aec0edab33f49190b7dac9e0b951c6`（package-2026-12-25.2） | `111dc60f6c5fc38e39710bc0bddec36935867c74`（package-2026-12-28，1.104.0-0.3.22-r1） | 2026-12-30 升級。升級時建了 `localhost/woow-litellm:1.104.0-0.3.22-r1`（映像 ID `a1421c9593f1`），錯誤訊息會遮住內部主機名稱（PR #20）；設定引擎 2.0.8（PR #18）。 |
| Woow_podman_n8n | `0c8ac412d0aafeb4a161723ccb03a680b8f936fe` | `5ebe1f07fdd72701e9c39d7e02d94695a013a77a` | 2026-12-30 升級。健康檢查會等慢啟動、停止和重開機更乾淨（PR #16）；設定引擎 2.0.8（PR #15）。映像沒變。 |

跟著換的映像只有一個：`litellm` 容器改跑 `localhost/woow-release/litellm:a1421c9593f1`
（私有、由 LiteLLM 套件在新 commit 本機建置，和被取代的映像一樣），不再是 `0ca4e364016e`。
記錄方式和 2026.12.29-rc1 記私有映像一樣：映像 ID、manifest 摘要、大小、封存格式和
`localhost/woow-release/...` 部署名稱；直接用產生工具的輸出。

**2026.12.29-rc1 記下的健康檢查看門狗缺口已經解決。** `Woow_podman_hc_watchdog` 維持
`f232c9fe6d15df524cf4c3e938f4fe393cb36f33`，而參考機器現在跑的就是這個 commit：第一批更新用套件自己的安裝程式裝上它，
取代 2026-11-16 手動安裝的版本。裝上的程式和 service、timer、path 三個單元檔都和這個 commit 逐位元相同。

和 2026.12.29-rc1 一樣、沒有變的：

- 其他 15 個來源維持原來的 commit（Home Assistant 維持 `b0de2182682763294f1f3cf90165c667c68751cf`，已決定）。
  這些倉庫很多都有更新的 commit，但參考機器沒有裝，所以等之後的版本清單。
- 其他 38 個映像、其他 51 個容器、平台套件、MCP 標籤和 Pi Web 檔案：產生工具的輸出和 2026.12.29-rc1 相同。
- Node.js 20、Tailscale、RustDesk、原生 Pi Agent v0.2.27 和兩個 CLI 的版本（2026-12-30 再核對過）。
- 外部授權，以及 woowtechbot 只限內部使用的規則。
- Nextcloud 備份補丁（對齊的 commit 還是 `6fb1ed6f3edd`），所以同一份倉庫也還能建 2026.12.29-rc1。
- `backports` 和 `pending_changes` 仍然是空的。

## 怎麼記錄的

在參考機器上用倉庫自己的產生工具唯讀執行，輸出到倉庫外的暫存資料夾：
`python3 distribution/image/lock-from-host.py --release 2026.12.30-rc1 --online --previous-lock distribution/releases/2026.12.29-rc1/lock.json --output <scratch>/lock.json --report <scratch>/gaps.json --facts-out <scratch>/facts.json`
（工具版本 `c41cf282ab2494d54554a129d9bef1c7bd8c1259`）。它只列出和檢查容器與映像、不加鎖地讀套件目錄的 git commit、
讀 dpkg 版本和檔案，並向公開的 GitHub 查標籤和 Pi Web 摘要；沒有改任何東西，也沒有用 sudo。

結果：52 個容器、39 個映像、13 個來源已決定、7 個缺口。提交的 `lock.json` 就是 2026.12.29-rc1 的檔案，
只改了版本名稱、三個來源 commit，以及 litellm 的映像和容器紀錄（來源順序沿用 2026.12.29-rc1）。
每個缺口怎麼解決寫在 `provenance.json` 的 `generator.gaps`：

- **五個沒有指標的來源**（Home Assistant、Odoo、code-server、woowtechbot、MCP edge）：映像沒變，
  單元檔從 2026.12.29-rc1 之後也沒變，所以維持 2026.12.29-rc1 的 commit 和證明。
- **兩次 MCP 管理映像建置**：沒變（`mcp_builds`）。
- **Pi Web 摘要**：產生工具匿名查 GitHub 沒拿到摘要；用登入後的查詢讀到 GitHub 公布的摘要，和 2026.12.29-rc1 相同。

上一版的缺口這次已經解決的（`generator.closed_since_previous`）：Cockpit 的 commit（工具現在自己選到 `6c24bd78f4ab`，
因為 2026-12-30 在這個 commit 發布了 2026.12.28.1 的發行標籤），以及健康檢查看門狗（工具從乾淨的固定版本目錄讀到；見上）。

三個升級的套件都和新 commit 的產生結果比對過：每個套件裝上的單元檔和設定檔，都等於用套件自己的產生程式、
在新 commit、用這台設備的設定離線產生的結果（升級後比對 sha256；Headscale 15 個檔案、LiteLLM 7 個、n8n 14 個）。

## 沒有變的章節

遠端連線（RustDesk 和 Tailscale）、Node.js 20、平台套件 netavark 和 aardvark-dns、原生 Pi Agent、排除的旁支服務和
只限內部的規則，都和 2026.12.29-rc1 記錄得一模一樣；說明見 [2026.12.27-rc1 的 README](../2026.12.27-rc1/README.zh-TW.md)，
同樣的項目也在這一版的 `provenance.json` 裡。

## 決定

2026.12.29-rc1 的決定都還有效。2026-12-30 新增：版本名稱；Headscale、LiteLLM、n8n 改記第一批更新裝上的 commit；
健康檢查看門狗維持原 commit，參考機器現在跑的就是它。更正：第一次密碼的 PAM 例外是 2026-12-28 決定的
（2026.12.29-rc1 的 provenance 寫成 2026-12-29）。還沒決定：Cockpit 的預設品牌（兩個都支援，建置時用 `--brand` 指定）。

## 建置機器還要提供的

- **品牌**：`woowtech` 或 `apporo`：`--brand <name> --brand-lock 2026.12.30-rc1-dual-brand.json`。
- 21 個私有映像的授權材料。除了 LiteLLM（`a1421c9593f1`）以外和 2026.12.29-rc1 是同樣的映像；這一版的 `materials.json` 在匯出時寫入。
- Tailscale 1.104.5、RustDesk 1.5.1 和 Node.js 20.20.2-1nodesource1，各自用 `provenance.json` 的 sha256 核對。

## 沒有涵蓋的

- 用這份清單在乾淨機器上安裝、在真的 N100 上做母片（第 2 到第 4 階段）。
- 私有映像和需要它們的元件（edge 後面的 MCP 產品、woowtechbot、Apporo 通道）：永遠不進公開 CI。
- CI 實際跑了什麼，見驗收紀錄。
