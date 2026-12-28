# 版本 2026.12.27-rc1：第一份母片版本鎖

[English](README.md)

這是**第一片母片**的版本鎖。它記下參考機在 2026-12-27 實際在跑的版本，
只有一組旁支容器是刻意不收的（見[這個版本不包含的東西](#這個版本不包含的東西)）。
規則（2026-12-27 決定）：第一片母片用參考機現在的版本；上游比較新的版本留給第二片
（全部的決定見[已決定的事項](#已決定的事項2026-12-27-決定)）。

- 52 個容器；39 個映像，其中 21 個是私有映像（20 個本機自建、1 個來自私有映像庫）；
  18 個原始碼倉庫；原生 Pi Agent v0.2.27；以及遠端維護用的 RustDesk 和 Tailscale 版本。
  格式和 [2026.11.15-rc1](../2026.11.15-rc1/lock.json) 一樣（`schema_version` 1）。
- [lock.json](lock.json)：版本鎖本身。
- [provenance.json](provenance.json)：每個來源怎麼證明、參考機上的手動修改、待換的版本、原生元件版本、遠端維護套件、Node.js 20 套件（給程式讀）。
- [../../brand-materials/2026.12.27-rc1-dual-brand.json](../../brand-materials/2026.12.27-rc1-dual-brand.json)：
  綁定這份版本鎖的 Cockpit 品牌素材（兩個品牌都有）。

狀態：候選版。`distribution/installer/woow-release.py` 和兩份品牌設定已經改成安裝這份版本鎖（第二階段）；
還沒做完的見[第二階段要處理的事](#第二階段要處理的事)。還沒在乾淨機器上驗證。

## 已決定的事項（2026-12-27 決定）

這些是設計上的決定，不會因此去改任何正式機器。前五項的細節見母片說明
（[golden-image.zh-TW.md](../../docs/golden-image.zh-TW.md) 的「已決定的事項」）。

- 登入密碼：選甲。每台機器自動產生一組初始密碼，顯示在登入畫面，第一次登入時強制改密碼。
- 交給客戶的機器不開 SSH，用 Cockpit 終端機、RustDesk 或 Tailscale 維護。
- 需要帳號的服務，要等它的 `.ready` 標記檔出現才會啟動。
- 第一片母片就是參考機現在跑的版本（也就是這份版本鎖）；上游比較新的版本留給第二片。
- 第一次開機可以用網路：取得區網位址、從 GitHub 拿正式的 Cockpit 品牌、快取不完整時下載。
- 母片裡的原生命令列工具用參考機的版本：Claude Code 2.1.346、Codex 0.177.4。
  建置時會蓋掉 v0.2.27 安裝程式預設的版本（Claude Code 2.1.296、Codex 0.162.1）。
- 參考機上的手動修改，建置時一律不照做：每一項不是做成 GitHub 上的正式變更，就是捨棄
  （狀態見[參考機上的手動修改](#參考機上的手動修改)）。
- 母片工具 PR #11 的 commit `0fb5f17` 用的是公司的 commit 身分，照原樣接受，不改寫歷史。
- 母片和參考機一樣跑 Node.js 20：NodeSource apt 套件庫的 nodejs `20.20.2-1nodesource1`，建置時裝它，
  不裝 Ubuntu 的 nodejs 18（見 [Node.js 20](#nodejs-20)）。所以 `cloudflare` 模式的 Pi 入口裝得起來；
  設備還是要有自己的 `pi-entrance.json` 才會裝 Pi 入口。

還沒決定（等負責人）：

- 預設的 Cockpit 品牌：woowtech 或 apporo。兩種都會繼續支援，建置時用 `--brand` 指定。
- 建置之前，參考機要不要先裝當時最新的 Cockpit 版本、EMQX `a28604d21cd9` 和 Nextcloud `284266aa33c1`
  （見[待換的版本](#待換的版本)：Cockpit 用負責人核准當時的最新版本，並先經過更新流程的測試；至少要 2026.12.27.1）。
- 交出去的機器要不要像參考機一樣，讓 RustDesk 跑在一個沒有螢幕的虛擬畫面上
  （見[遠端維護](#遠端維護rustdesk-和-tailscale)）。

## 每個來源怎麼證明

映像、容器、系統套件、MCP 標籤和 Pi Web 下載檔，都直接用
`distribution/image/lock-from-host.py --online`（只讀）的結果，沒有改；
只有兩個系統套件是人工加的（見[系統套件：netavark 和 aardvark-dns](#系統套件netavark-和-aardvark-dns)）。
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
| Woow_podman_nextcloud | `19a76095e00f`（`maint/image-v1`） | 9 個檔全部相符；是 PR #13 合併前的那個 commit |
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

## 同一個來源不只一個 commit

- **Woow_cockpit**：應用頁的兩個檔（`app-settings.js`、`apps.css`）是 2026-12-18 從
  `29befbc91173`（PR #46 合併後的 main）複製過去的。版本鎖記的是正式版 commit，
  建置時也不會把這兩個檔放進去（這是參考機上的手動修改，見[參考機上的手動修改](#參考機上的手動修改)）。
  參考機上的 Pi Web 入口程式比這個 commit 附的舊（2026-11-15 那一版）。
- **Cockpit 的 Pi Web 入口服務檔**：`woowtech-piweb-gateway.service`（區網）、
  `woowtech-piweb-gateway-vpn.service`（VPN）和 `woowtech-piweb-gateway-public.service`（公開）
  是 2026-11-13～15 那一版安裝程式（`pi-web-integration/install.sh`，`93c975789041`～`98647b082d37`）
  用 `pi-web-integration` 的範本產生的；和範本只差在填進去的 Environment 值（值不記錄）。
  固定的 commit 範本沒變，但它的 `deploy.py` 把區網和 VPN 這兩個服務當成舊入口，
  改裝公開入口或 VPN 代理容器。
- **Woow_podman__mcp_server**：8 個管理容器的映像是 `a63ba8574a8d` 建的，
  `odoo-mcp-admin` 是 `b17fa3d7e4b4` 建的。兩個都記在 `mcp_provenance`。

## 待換的版本

EMQX 和 Nextcloud 固定在參考機現在跑的版本，參考機更新之前都不換。預定要換的版本：

- **EMQX 固定在 `937ab4b15fb7`**（參考機另外手動加了一行清理指令，建置時不照做）。
  換版之前，建置時會把 PR #18 上游那一行原封不動補上，並記錄成補丁（見[補丁](#補丁)）。
  預定換成 `a28604d21cd9`，也就是 main 上合併 PR #18 的 commit。PR #18 把那一行清理指令正式做進套件；
  這個 commit 也包含 PR #19（設定引擎 2.0.8），而設定引擎 2.0.8 需要先裝好 Cockpit 2026.12.27.1
  （`f6f74cd53efb`）或之後的版本。順序：先換 Cockpit，再換 EMQX。這裡不寫死 Cockpit 的版本：
  換版時用負責人核准當時 Woow_cockpit 的最新版本，而且那個版本要先經過更新流程的工作流程
  （`update-path-e2e.yml`，草稿 PR #14）測試；2026.12.27.1 以後的版本都符合設定引擎的需求。
  EMQX 的 main 現在是 `25a2352d24a7`（PR #20，只有設定）。
- **Nextcloud 固定在 `19a76095e00f`**：這個 commit 在 `maint/image-v1` 上
  （PR #13 合併前的那個 commit），會一直留在那條分支上。它也剛好是草稿 PR #7 的最新版，
  但 PR #7 是要合進 main，而 main 已經比兩者的共同起點多了 13 個 commit，裡面有參考機沒在跑的變更。
  **絕對不要換成 PR #7 合進 main 的 commit。** 預定換成 `284266aa33c1`，也就是 PR #13 合併到
  `maint/image-v1` 的 commit（2026-12-27，已核准的例外）。這是 Nextcloud 唯一要換的一次。
- 建置之前參考機要不要先做這些更新，還在等負責人決定。參考機更新之後，這份版本鎖要重新從參考機收集。
- 做這份版本鎖的時候剛好合併的：Home Assistant #7、MCP 入口 #1、看門狗 #1。版本鎖已經用它們合併後的 commit。

## 參考機上的手動修改

2026-12-27 決定：參考機上的手動修改，建置時一律不照做；每一項不是做成 GitHub 上的正式變更，就是捨棄。

| 參考機上的手動修改 | 狀態 |
| --- | --- |
| EMQX：清理指令 `ExecStartPre=/usr/bin/podman rm --ignore --force woow-emqx-entrance` | 上游已修好：Woow_podman_emqx #18（`a0f1eac0f295`，合併成 `a28604d21cd9`）；換版之前由建置補上上游原本那一行（見[補丁](#補丁)） |
| code-server：多一行 `WOOW_CONNECTOR_DATA_DIR` 環境變數（值不記錄） | 捨棄：這是參考機自己的連接器資料夾 |
| code-server：映像改用雜湊指定，不用本機的標籤（映像 ID 相同） | 捨棄：安裝程式本來就用映像 ID 固定每個映像 |
| Cockpit：上面說的應用頁兩個檔（`app-settings.js`、`apps.css`，來自 `29befbc91173`） | 第一版母片捨棄：上游已在 Cockpit 2026.12.27.1（`f6f74cd53efb`）修好 |
| Cockpit Pi Web：上面說的 2026-11-13 區網和 VPN 入口服務（固定的 Cockpit 把它們當成舊入口） | 捨棄：上游已退役；每台設備用固定的 `deploy.py` 裝自己的 Pi 入口 |

## 補丁

建置時在固定的 commit 上面補一項上游修正（記在 [provenance.json](provenance.json) 的 `backports`）：

- **EMQX 清理指令**：`woow-release.py` 在 `937ab4b15fb7` 的 `quadlet/emqx.container` 裡、`[Service]`
  的下一行加上 `ExecStartPre=/usr/bin/podman rm --ignore --force woow-emqx-entrance woow-emqx-ngrok`，
  跟 Woow_podman_emqx `a0f1eac0f295`（PR #18）那一行一模一樣。檔案的其他地方都不動；已經有這一行的
  檔案就不改，所以換版之後這個補丁自然不再作用。少了這一行，沒有正常結束的停止（例如關機時）會留下
  broker 的命名空間容器，之後每次啟動 broker 都會失敗（exit 125）。

每台設備的 Pi 入口：每台設備在 `~/.config/woow-release/pi-entrance.json` 選擇自己的入口，
`woow-release.py cockpit` 用固定的 `deploy.py` 以那個模式安裝（`cloudflare`：公開入口，需要
`/usr/bin/node` 為 Node.js 20 以上，母片由建置步驟 `vendor-nodejs` 提供；`vpn`：`woow-pi-vpn-proxy`
容器，用版本鎖裡的 nginx 映像 ID）。沒有這個檔案就不裝 Pi 入口。改了這個檔再跑一次時，會重新啟動
代理容器，讓它用新的網址。

## 遠端維護：RustDesk 和 Tailscale

交出去的機器用 Cockpit 終端機、RustDesk 或 Tailscale 維護，不留 SSH（2026-12-27 決定）。
第一片母片裝參考機現在跑的版本：

| 套件 | 版本 | 原廠來源 | sha256 |
| --- | --- | --- | --- |
| tailscale | 1.104.5（amd64） | apt 套件庫 `https://pkgs.tailscale.com/stable/ubuntu` noble main，`pool/tailscale_1.104.5_amd64.deb` | `1f972f2c3e1343042e62eb203310d12970014d7823a081ef16550a4553b5f876` |
| rustdesk | 1.5.1（amd64） | GitHub 發行版 `rustdesk/rustdesk` 1.5.1，`rustdesk-1.5.1-x86_64.deb` | `b5d682ad90cb7571ecbdbf26eef58d3c4514e726a74ef6d08ce3f0b114ef0bd9` |

證明方式：套件資料庫寫著這兩個版本；原廠公布的 sha256（有簽章的 apt 資料、GitHub 下載檔雜湊）
和下載下來的套件一樣；套件裡的 md5sums 清單和參考機上裝好的清單一樣，`dpkg --verify` 也沒有任何檔被改過。
母片裡沒有 RustDesk 的 ID 和金鑰，也沒有登入 Tailscale；這些都是每台機器自己產生。

這兩個套件記在 `provenance.json`（`remote_access`），不放進 `platform_packages`：
系統套件步驟會對每個系統套件跑 `apt-get install`，而這兩個需要原廠來源
（建置計畫的 `remote-tailscale` 和 `remote-rustdesk` 步驟）。apt 套件庫的檔案只能直接放進
`/etc/apt/sources.list.d/` 或 `/usr/share/keyrings/`，其他位置建置一律拒絕。

建置時不幫 RustDesk 接任何虛擬畫面：它用的是設備自己的桌面。參考機的 RustDesk 跑在一個共用、沒有螢幕的
Xvfb 畫面上；交出去的機器要不要也這樣，還沒決定（等負責人），記在 `provenance.json`
（`remote_access.packages.rustdesk.display`、`decisions.open`）。

## Node.js 20

母片跑參考機在用的 Node.js（2026-12-27 決定）：

| 套件 | 版本 | 原廠來源 | sha256 |
| --- | --- | --- | --- |
| nodejs | 20.20.2-1nodesource1（amd64） | apt 套件庫 `https://deb.nodesource.com/node_20.x` nodistro main，`pool/main/n/nodejs/nodejs_20.20.2-1nodesource1_amd64.deb` | `7bfe593d0ec3b752215aa97f360c994a8259207694ca2f830505621dc9c19cef` |

證明方式：參考機的套件資料庫寫著這個版本（也沒有 Ubuntu 的 npm，因為這個套件自己就提供 npm）。
大小和 sha256 是套件庫 `main/binary-amd64/Packages` 索引裡寫的；這個索引的 sha256 列在
`dists/nodistro/InRelease` 裡，而 InRelease 用 gpgv 對 NodeSource 金鑰
`6F71F525282841EEDAF851B42F59B5F99B1BE0B4` 驗證通過（`provenance.json` 的 `vendor_packages`）。
沒有從參考機的 apt 設定拿任何東西。`build-lock-vendor-pins.yml` 這個工作流程會在 GitHub 的機器上
重新檢查簽章和索引，用建置本身的指令把套件裝一次，再像母片建置那樣接著跑系統套件步驟的 apt 指令
（不裝 Ubuntu 的 `nodejs` 和 `npm`，所有版本鎖的套件在同一次安裝裡指定版本，再鎖住版本）：這個套件仍然保留。

建置步驟 `vendor-nodejs` 在 `release-platform` 之前下載套件、核對大小和 sha256，再用 `apt-get` 安裝。
之後系統套件步驟就不裝 Ubuntu 的 `nodejs` 和 `npm`（這個套件自己提供 `npm` 10.8.2，而且和 Ubuntu 的 npm 互斥）。
`woow-release.py verify` 在母片建置上（建置機有建置標記，從母片做出來的設備有 `/etc/woow-image/image.json`）
一定要有這個版本（`vendor_packages`），沒裝或版本不同就判定失敗；直接用 `apply` 裝的機器只在報告裡列出來。
沒有這個套件時（不是照 `build-plan.json` 建的機器），系統套件步驟照舊裝 Ubuntu 的 nodejs 18，並提示這台裝不了
`cloudflare` 模式的 Pi 入口；`cockpit` 也會在改任何東西之前就拒絕裝這種入口。

關於更新流程：從母片做出來的設備會一直算是母片建置（封裝時保留 `/etc/woow-image/image.json`），所以 `verify`
會一直要求它檢查的那個版本所記錄的供應商套件版本。因此 `apply` 的第一步是 `vendor`（也可以單獨跑
`woow-release.py vendor`）：在母片建置上，以及已經裝了同一家供應商較舊版本的機器上，它用建置步驟
`vendor-nodejs` 的同一套方式安裝這個版本記錄的套件：`fetch-verified.py` 下載固定的 `.deb`，大小和 SHA-256
要和 `provenance.json` 從供應商簽章索引記下的一樣才留下，再用 `apt-get install` 安裝那個檔案。所有套件都先
檢查、先下載完，才開始第一個安裝；下載失敗、大小或 SHA-256 不同，或母片建置上已經是更新的版本（`apply`
從不降版），`apply` 都會停下來並說明「Nothing was changed」（什麼都沒改）。直接用 `apply` 裝的機器（Ubuntu 的
nodejs，或沒有裝）這一步只列在報告裡，和 `verify` 一樣。`build-lock-vendor-pins.yml` 的 `apply-vendor-update`
工作在 GitHub 的機器上先裝一個較舊的 NodeSource 20.x，把機器設成像從母片做出來的設備，再實際跑這一步
（`provenance.json` 的 `vendor_packages.update_path`）。這個版本的母片本身就裝這個版本。

母片只裝套件本身，設備上不加 NodeSource 的 apt 來源或金鑰。Node.js 20 已在 2026-04-30 停止支援，
20.20.2 是最後一版，那個套件庫不會再有更新；第二片母片應該換成仍在支援的 Node.js 版本。
原生 Pi Agent 繼續用它自己的 Node.js v22.23.4（見下一節）。

## 系統套件：netavark 和 aardvark-dns

2026-12-28 加進 `platform_packages`，版本是參考機在跑的。Podman 的容器網路靠這兩個套件：podman 需要一套容器網路
（經由 `golang-github-containers-common`，它推薦 netavark），netavark 再推薦 aardvark-dns，由它回答每個網路上的
容器名稱。全新安裝紀錄裡的平台發現（PR #13：netavark 1.4.0 在橋接介面的 MAC 改變時，已在網路上的容器有 15 到
32 秒查不到名稱；netavark 1.9.0 已修好）就是這兩個版本的行為。

| 套件 | 版本 | Ubuntu 套件庫 | sha256 |
| --- | --- | --- | --- |
| netavark | 1.4.0-4（amd64） | noble universe，`pool/universe/n/netavark/netavark_1.4.0-4_amd64.deb` | `108681d08b9e81122adc95bc102a797bbd2d622c5071f4b51b6cfe67fa258be1` |
| aardvark-dns | 1.4.0-5（amd64） | noble universe，`pool/universe/a/aardvark-dns/aardvark-dns_1.4.0-5_amd64.deb` | `658b07957bd126eab07c0227b30fb833d9e1c9f70cdb2ca5dc5c53801324d3ed` |

證明方式（`provenance.json` 的 `platform_packages`）：參考機的套件資料庫寫著這兩個版本；沒有讀參考機的 apt 設定。
大小和 sha256 是套件庫 `universe/binary-amd64/Packages.xz` 索引裡寫的；這個索引的 sha256 列在
`dists/noble/InRelease` 裡，而 InRelease 用 gpgv 對 Ubuntu 套件庫金鑰
`F6ECB3762474EDA9D21B7022871920D1991BC93C` 驗證通過。下載下來的套件就是這個 sha256；套件裡的 md5sums 清單和
參考機上裝好的清單一樣，`dpkg --verify` 也沒有任何檔被改過。Launchpad 上這兩個套件在 noble-updates 和
noble-security 都沒有別的版本。`build-lock-vendor-pins.yml` 會在 GitHub 的機器上重新檢查簽章和兩筆索引資料，
再把系統套件步驟的 apt 指令真的跑一次。

系統套件步驟（`woow-release.py platform`）用一次 `apt-get install` 把每個系統套件裝成版本鎖的版本（和其他
Ubuntu 套件一起），再用 `apt-mark hold` 固定。在同一次安裝裡指定版本，apt 就不會先裝 netavark 或 aardvark-dns
的其他版本（之後再指定版本也換不回來：`apt-get -y` 不肯降版）。`woow-release.py verify` 會檢查每個系統套件和固定狀態。

## 這個版本不包含的東西

- 參考機上另外還跑著一組可攜式 Odoo（`portable-db`、`portable-odoo`、`portable-mcp`）。
  產生器的 `EXCLUDE` 規則會把它和實驗、旁支容器一起排除（名稱開頭是 `portable-`、`lab1227-`、
  `ha3-` 或 `tri-`，名稱裡有 `test`、`soak`、`rollback` 這幾個字，或是 `immich`）。
  產品用的 Odoo 是 Woow_podman_odoo 的 `odoo18` 那一組。
- 母片是在全新的建置機上照這份版本鎖裝出來的，不會從參考機複製任何東西；
  參考機上這份版本鎖沒列的服務、容器和檔案，都不會進母片。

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
| Node.js | v22.23.4（原生安裝程式自己的一份；`/usr/bin/node` 是上面的 Node.js 20） |

原生安裝程式 v0.2.27 照預設的步驟跑，所以它的 `clis` 步驟會先裝它自己預設的版本，接著 `npm ci`
再換成上面的版本：建置和第一次開機時，命令列工具都會下載兩次。單獨重跑 `install.sh` 會把舊版本裝回去；
`woow-release.py verify` 和 `verify.py dynamic` 都會報出來，再跑 `woow-release.py native` 就會換回版本鎖的版本。
要跳過那個步驟，就得自己列出步驟清單，等於要重做安裝程式自己判斷要不要裝 Antigravity 的那段邏輯，所以不這樣做。
`verify.py dynamic` 會拿母片記錄的命令列工具版本和這個版本的 `provenance.json` 比對，沒記錄或不一樣就判定失敗。

## 建置機還要提供的東西

- **品牌**：`woowtech` 或 `apporo`。預設品牌還沒決定，所以品牌是建置時的輸入：
  `--brand <品牌> --brand-lock 2026.12.27-rc1-dual-brand.json`。
- 21 個私有映像的授權素材。這個版本的 `materials.json` 等匯出素材時再寫。woowtechbot 的素材可以不給：沒有它時母片不裝 woowtechbot，也不會因為它標成「只限內部」；有它時母片就是「只限內部」。
- Tailscale 1.104.5 和 RustDesk 1.5.1，各自用上面的 sha256 檢查。
- Node.js 20（nodejs 20.20.2-1nodesource1），用上面的 sha256 檢查。
- 參考機上的手動修改不用準備：建置時不照做（狀態見[參考機上的手動修改](#參考機上的手動修改)）。

第一次開機可以用網路（2026-12-27 決定），例如取得區網位址、從 GitHub 拿正式的 Cockpit 品牌、
快取不完整時下載。

## 第二階段要處理的事

第二階段已經做好的：`woow-release.py`（`RELEASE`）和兩份品牌設定改用這份版本鎖；`odoo-mcp-admin`
有自己一個 `b17fa3d7e4b4` 的資料夾（另外 8 個還是 `a63ba8574a8d`）；原生安裝程式之後，建置用
[native-clis/](native-clis/) 裡提交的 npm 檔案跑 `npm ci`（Claude Code 2.1.346、Codex 0.177.4）；
`remote-tailscale`、`remote-rustdesk` 和 `vendor-nodejs` 先核對大小和 sha256 再安裝上面的版本；
Pi 入口改用上游 `deploy.py` 的模式，兩種模式都裝得起來；五個建置元件（woowtechbot、MCP 入口、看門狗、
Headscale ngrok、Apporo 入口）已經是真的步驟（`woow-release.py components`、建置計畫的 `component-*` 步驟；
見 [golden-image.zh-TW.md](../../docs/golden-image.zh-TW.md)）。還沒做完的：

- 私有映像的 `materials.json`（材料裡有 woowtechbot 映像時才會裝它，母片也因此標成「只限內部」）。
- `woow-release.py` 的來源修改（`patch_first_boot` 和 Nextcloud 備份修改、元件來源的 `patch_images`、
  Headscale ngrok 服務檔的產生）由 `distribution/tests/test_pinned_sources.py` 對這份版本鎖固定的 commit 檢查
  （`distribution.yml` 會下載這些來源，而且這些測試一定要跑）；冒煙檢查和需要私有映像的元件
  （MCP 入口後面的 MCP 產品、woowtechbot、Apporo 通道）要到第一次在建置機上跑時才是真的跑過。
- 交出去的機器上 RustDesk 用哪個畫面（見上面）。

## 怎麼重新檢查

1. 在參考機上，用只讀方式把產生器的結果寫到暫存資料夾：
   `python3 distribution/image/lock-from-host.py --release 2026.12.27-candidate --output <暫存>/lock.json --report <暫存>/gaps.json --facts-out <暫存>/facts.json --online`。
   `images`、`containers`、`platform_packages`、`mcp_provenance`、`os`、`native_pi_version`
   要和這份版本鎖一樣；只有 `netavark` 和 `aardvark-dns` 例外，它們是人工加的（產生器讀的是上一份版本鎖
   2026.11.15-rc1 的套件名稱）。讀不到 Pi Web 下載檔雜湊時，用 `--piweb-sha256` 帶進去。
   facts 檔有主機資料，不要外流。
2. 照 `provenance.json` 每個來源，拿參考機上的檔和固定的 commit 比對
   （檔案的 `git hash-object` 對 commit 的 `git ls-tree`，或範本填好變數後比對）。
3. RustDesk 和 Tailscale：`dpkg-query -W tailscale rustdesk`，從 `provenance.json` 的網址下載套件、
   檢查 sha256，拿套件裡的 md5sums 清單（`dpkg-deb --ctrl-tarfile`）和
   `/var/lib/dpkg/info/<套件>.md5sums` 比對，再跑 `dpkg --verify <套件>`。
   Node.js 20：`dpkg-query -W nodejs`，再跑 `build-lock-vendor-pins.yml` 工作流程，它會拿
   `provenance.json` 核對 NodeSource 的簽章、索引和套件。netavark 和 aardvark-dns：`dpkg-query -W netavark aardvark-dns`，
   md5sums 清單和 `dpkg --verify` 的做法同 RustDesk 和 Tailscale；同一個工作流程會核對 Ubuntu 套件庫的簽章和兩筆索引資料。
4. 執行 `python3 -m unittest discover -s distribution/tests`。
   `test_release_locks.py` 會檢查每份版本鎖的格式、provenance 的綁定（每個 MCP 容器都列在它 revision 的那次建置底下）、
   品牌素材的綁定、遠端維護套件的版本、待換版本和手動修改的狀態，以及新檔案裡沒有主機資料、也沒有 Environment 的值。
   有了 PR #11 的母片工具之後，可以再在自己的終端機設定 `WOOW_HOST_DENYLIST`
   （參考機自己的名稱，用逗號隔開；絕對不要存進專案），一併檢查新檔案裡有沒有這些名稱。
