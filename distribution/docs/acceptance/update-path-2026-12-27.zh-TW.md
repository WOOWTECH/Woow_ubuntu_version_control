# 更新路徑驗收：Cockpit 附加元件、Apporo 入口、EMQX、Nextcloud（2026-12-27）

English: [update-path-2026-12-27.md](update-path-2026-12-27.md)。

參考機器的下一次維護步驟，已在用完即丟的 GitHub 託管機器上從頭到尾真的跑過。每一次執行的起點都是參考機器現在的
版本（發行版本鎖定 `distribution/releases/2026.12.27-rc1` 和它的來源紀錄），每一步都用書面程序裡的同一組指令，
一次做一步。2026-12-28 擁有者那段改成當時最新的 Cockpit 附加元件發行版 2026.12.27.2，同一天稍晚再換成 2026.12.28.1
（這次用新的一行指令更新固定版本），每次都把整條路徑再跑一次（見
[Cockpit 發行版 2026.12.27.2](#cockpit-發行版-2026122722026-12-28) 和 [Cockpit 發行版 2026.12.28.1](#cockpit-發行版-2026122812026-12-28)）。

**結論（2026-12-28，[套件候選版](#套件候選版2026-12-28)）：程序可行，這幾次執行找到的兩個產品問題都已經在套件裡
修好：用 EMQX PR #24（2026-12-28 已合併進 main）和 Nextcloud PR #17（草稿，等擁有者決定），整條路徑在全新的機器上
6 次都通過，任何紀錄裡都沒有密碼、沒有錯誤登入被接受、`install.sh` 沒有停下來，每次第 3 步 bridge 的 MAC 位址都沒有
變。** 修正之前：EMQX 第 2 步（舊的 broker 停止時連進來的用戶端，密碼會被寫進 journal，`upgrade.sh` 因此把更新回退）
和 Nextcloud 第 3 步（`install.sh` 重新啟動 Office 和閘道之後，Nextcloud 本體會停頓 20 到 40 秒，這時 `install.sh`
可能沒有任何訊息就以結束碼 1 結束：用 2026.12.28.1 的 3 次完整執行裡有 1 次，CI 裡同樣的重新啟動總共 35 次裡有 1 次）。
同一天稍晚，一次較小的執行用同樣的候選版驗證了非作者驗收之後的測試工具修正：2 個樣本和重現 job 全部通過（見
[驗收後的測試工具修正](#驗收後的測試工具修正2026-12-28)）。六次完整執行所有檢查都通過：三次用 Cockpit 2026.12.27.1（其中最後一次是在
測試工具的修正回合之後，見[修正回合](#修正回合2026-12-28)），一次用 Cockpit 2026.12.27.2（見
[Cockpit 發行版 2026.12.27.2](#cockpit-發行版-2026122722026-12-28)），兩次用 Cockpit 2026.12.28.1（見
[Cockpit 發行版 2026.12.28.1](#cockpit-發行版-2026122812026-12-28)；用這一版的第一次執行停在 Nextcloud 那一步，說明也在那一節，
[第二次修正回合](#第二次修正回合2026-12-28)量測了那個停頓）。另一次執行發現：舊的 broker 正在停止時如果剛好有 MQTT
用戶端連進來，EMQX 更新會自己回退；另外一個專門的 job 在六次執行裡都是第一次重新啟動就重現了這個問題（見
[EMQX 的發現](#emqx-的發現連線用戶端的密碼寫進日誌更新因此回退)）。

| | |
| --- | --- |
| 測試工具修正（驗證用的執行） | **通過**：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52219339620>，commit `9fcf27459567772216e34cebca708c005242edff`：整條路徑 2 個樣本，每個 244 項檢查，227 項通過、0 項失敗、17 項只記錄；重現 job 43 項通過、0 項失敗（新加的正向對照數到對照組 broker 漏出的密碼 32 次）；整理表 PASS，最後的比對也通過；EMQX = main `cdc9036307f7`（PR #24 已合併），Nextcloud = `refs/pull/17/merge` `3fac49c1`（見[驗收後的測試工具修正](#驗收後的測試工具修正2026-12-28)） |
| 套件候選版的執行 | **通過**：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52207324200>，commit `15d0e712f16b7efcd82c4f4b991085c3ce01487d`：整條路徑 6 個樣本，每個 244 項檢查，227 項通過、0 項失敗、17 項只記錄；重現 job 42 項通過、0 項失敗；EMQX = `refs/pull/24/merge` `76e3df83`（現在是 main `cdc90363`，tree 相同），Nextcloud = `refs/pull/17/merge` `3fac49c1`（見[套件候選版](#套件候選版2026-12-28)） |
| 候選版之前最新一次完整執行 | **通過**：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52172716787>，commit `dbd8af84ceeeacaae5059e47b215f366b89abb6c`（Cockpit 2026.12.28.1，[第二次修正回合](#第二次修正回合2026-12-28)）：217 項檢查，204 項通過、0 項失敗、13 項只記錄不判定 |
| 先前的完整執行（Cockpit 2026.12.28.1） | **通過**：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52164090132>，commit `b69a7c4`：215 項檢查，204 項通過、0 項失敗、11 項只記錄 |
| Nextcloud 第 3 步的量測 | 執行 52172716787 的 `measure-nextcloud-stall` job（`install.sh` 跑 12 次）和執行 <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52175936288>，commit `42bba68`（跑 16 次再加一次刻意製造的停止；其他 job 刻意跳過）：都通過，各 39 項檢查 |
| 先前的完整執行（Cockpit 2026.12.27.2） | **通過**：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52145126489>，commit `f30452a`：213 項檢查，203 項通過、0 項失敗、10 項只記錄 |
| 先前的完整執行（Cockpit 2026.12.27.1） | **通過**：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52137807532>，commit `2de0203`（[修正回合](#修正回合2026-12-28)）：211 項檢查，201 項通過、0 項失敗、10 項只記錄；<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52130839828>，commit `faa83cc`：209 項檢查，199 項通過、0 項失敗、10 項只記錄；<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122615373>，commit `35be033`：204 項檢查，194 項通過、0 項失敗、10 項只記錄 |
| EMQX 的發現 | 執行 <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52127384081>（commit `72179e3`）在第 2 步失敗；由執行 52130839828、52137807532、52145126489、52161599630、52164090132 和 52172716787 的 `repro-emqx-password-log` job 重現 |
| Workflow | `.github/workflows/update-path-e2e.yml`，測試工具在 `distribution/ci/update-path/`（分支 `feat/update-path-e2e-20261227`） |
| 執行機器 | GitHub 託管 `ubuntu-24.04`：Ubuntu 24.04.5、4 顆 CPU、16 GB、systemd 255、podman 4.9.3（aardvark-dns 1.4.0-5、netavark 1.4.0-4）；kernel 7.0.0-1020-azure（執行 52130839828、52145126489 和 52164090132，以及兩次量測 job）、7.0.0-1018-aws（執行 52137807532、52161599630 和 52172716787） |
| 執行當下的 EMQX main | `25a2352d24a7973b200a1abdfa431c87ecfe1fe5`（到 52175936288 為止每一次都是）；候選版的執行改測 `refs/pull/24/merge` `76e3df8322894b4a8f8a1bd967e93272d0109ad9`，也就是合併之後 main `cdc9036307f7` 的 tree |
| 擁有者那段指令 | `distribution/ci/update-path/owner-sudo-step.sh`，從 `1e93348` 起 sha256 是 `845cd08909ec3cd93757d1c5e9e186228fe8df6c50e350e0dcbf02051c10cc44`（Cockpit 2026.12.28.1，和給擁有者的說明裡那段一模一樣）；執行 52145126489 是 `d87dcb1764a624d92c11c04e3ac313862d6f77cc383c4a762bf57a3205f9c932`（Cockpit 2026.12.27.2）；更早的執行是 `ec94d9391608ab51d95664ba3d1e51bdd960d39805a69328706f08ec92dc7dc8`（Cockpit 2026.12.27.1） |
| 擁有者那段用的 Cockpit 發行版 | 從執行 52161599630 起是 2026.12.28.1：commit `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45`（main 合併 Woow_cockpit PR #60 的那個 commit），tree `902bcf94deb8a1aa1659a903dbed33319f508887`；執行 52145126489 是 2026.12.27.2（`f26173a7df1ebad0c0dcf7d224e0e3fa505f9d6e`，tree `7ad2f133b8514fe55cac2f3fcae879a74fcc3d6a`）；更早的執行是 2026.12.27.1（`f6f74cd53efb1f6603b0c501944d1bd17eb8c0df`，tree `74f6515661970aa9872733d83fa00e23c4dc6d97`） |

## 起點（和參考機器相同）

| 部分 | 版本和安裝方式 |
| --- | --- |
| 平台套件 | cockpit、cockpit-bridge、cockpit-networkmanager、cockpit-packagekit、cockpit-storaged、cockpit-system、cockpit-ws 362-1~bpo24.04.1；cockpit-podman 124-1~bpo24.04.1；podman 4.9.3+ds1-1ubuntu0.2（apt 9 個鎖定版本都還拿得到） |
| Cockpit 附加元件 | 2026.12.12.2（`457111554e`），加上參考機器手動複製的兩個應用程式頁面檔案（來自 `29befbc911`） |
| Apporo 平行入口 | 從它紀錄裡的 commit `6cb2ca08b5` 安裝，Pi Web 模式 `cloudflare`，用它自己的設定檔；對外網址用替代值 `https://apporo.example.test` |
| EMQX | `937ab4b15f`，用它的安裝程式裝，再加上同一行手改的 `ExecStartPre`（在 `emqx.container`） |
| Nextcloud | `19a76095e0`，用它的安裝程式裝（Nextcloud 本體、資料庫、Redis、Collabora、閘道） |
| 測試資料 | 一則 MQTT 保留訊息（QoS 1）和一個持久工作階段（clean session 關閉、QoS 1 訂閱）；一個 Nextcloud 使用者和一個 256 KiB 的檔案（記下 sha256） |

## 步驟和結果

這一節說的是用 Cockpit 2026.12.27.1 的那幾次執行。數字來自執行 52130839828；方括號裡是執行 52122615373 不同的數字。
執行 52137807532 通過了同樣的檢查，另外多了兩項遮蔽檢查，中斷時間差不多；它的數字在[修正回合](#修正回合2026-12-28)那一節。
最新一次執行 52145126489 用 Cockpit 2026.12.27.2，通過了同樣的檢查（commit、tree、VERSION 換成那一版的），另外多了兩項
檢查，確認那一版唯一改了內容的安裝檔案；它的數字在[Cockpit 發行版 2026.12.27.2](#cockpit-發行版-2026122722026-12-28)那一節。
執行 52164090132 用 Cockpit 2026.12.28.1 也通過了這些檢查，另外多一項確認測試工具和擁有者那段固定的是同一個發行版；它的
數字在[Cockpit 發行版 2026.12.28.1](#cockpit-發行版-2026122812026-12-28)那一節。

| # | 步驟 | 結果 | 實測中斷時間 | 重新啟動的項目（= 預測） |
| --- | --- | --- | --- | --- |
| 1 | 擁有者 sudo 那段：在一個讀不到主帳號家目錄的第二個 sudo 帳號的終端機裡貼上執行，sudo 會問這個帳號的密碼。內容：以 root 在只有 root 讀得到的 0700 暫存資料夾下載 `f6f74cd53e`，核對 HEAD、tree 和 VERSION，安裝器的 plan 和演練時一樣才安裝 Cockpit 附加元件 2026.12.27.1；用同一份來源重裝 Apporo 入口（plan、install、verify）；9 個 apt 套件鎖版；印出防火牆規則 | 通過（46 項檢查）；密碼提示出現 1 次、只輸入 1 次；這段跑了 7.8 秒 [7.6 秒]，結束碼 0 | Apporo 入口：只有 1 次連線被拒（探測間隔 0.25 秒，所以不到 0.5 秒）。主 Cockpit、EMQX、Nextcloud、Collabora：沒有中斷 | 備份計時器（停止、enable --now）、`cockpit-apporo-pi-public`、`cockpit-apporo-pi-local`、`apporo-cockpit-pwa`（容器換新）。主 Cockpit 沒有重新啟動 |
| 2 | EMQX：先過 dry-run 檢查（dry run 必須和演練時印出的完全一樣），再從執行當下的 main（`25a2352d24`）執行 `upgrade.sh` | 通過（35 項檢查）；upgrade complete，smoke 測試 16 項通過、0 項失敗、1 項警告。見 EMQX 的發現：執行 52127384081 裡這一步回退了 | MQTT 連線探測 5.0 秒 [3.5 秒]、常駐 MQTT 用戶端 4.2 秒 [3.2 秒]、EMQX 管理頁 5.5 秒 [4.3 秒]。其他：沒有中斷 | `emqx.service`、`emqx-entrance.service`（容器換新） |
| 2b | 透過 Cockpit 設定後端儲存一個 EMQX 設定（記錄等級 warning 改成 notice） | 通過（10 項檢查）；背景作業 `succeeded`，env 檔、執行中的 broker 和設定頁都是新的等級 | MQTT 連線探測 4.8 秒 [3.8 秒]、常駐 MQTT 用戶端 4.2 秒 [4.0 秒]、EMQX 管理頁 5.8 秒 [4.3 秒]。其他：沒有中斷 | `emqx.service`、`emqx-entrance.service` |
| 3 | Nextcloud：先過 dry-run 檢查，再從 `maint/image-v1` 的 `284266aa33` 執行 `install.sh` | 通過（31 項檢查）；`build-app.sh` 印出 `localhost/woow-nextcloud:35.0.1-office2 is cached`，什麼都沒有建置；smoke 通過；Office 編輯測試通過 | Nextcloud status.php 0.5 秒 [6.0 秒]、Collabora discovery 4.5 秒 [4.0 秒]。其他：沒有中斷 | `nextcloud-office`、`nextcloud-gateway`（容器換新）；Nextcloud 本體、資料庫、Redis、cron 都沒有重新啟動 |

中斷時間的算法：在這一步的時間範圍內（從開始到結束後 20 秒），某個探測從第一次失敗到下一次成功的最長時間；常駐
MQTT 用戶端則是斷線到重新連上的最長時間。探測項目：每 0.25 秒做一次 MQTT 連線、CONNACK、斷線；一個一直保持
連線的 MQTT 用戶端；每 0.25 秒用 HTTP 檢查 EMQX 管理頁、Nextcloud `status.php`（`installed` 為 true、
`maintenance` 為 false）和 Apporo 入口；每 0.5 秒檢查 Collabora `hosting/discovery` 和主 Cockpit 頁面。

### 第 1 步之後的檢查（擁有者那段）

- 終端機：用 xterm.js 的方式貼上（bracketed paste），按一次 Enter；sudo 問第二帳號的密碼 1 次，終端機輸入 1 次，
  完整畫面文字裡沒有這個密碼（sudo 不會顯示輸入的密碼）。
- 終端機和 `/var/log/woow-owner-step/<時間>.log`（root 擁有、adm 群組、權限 640）印出的 RESULT：
  `cockpit installed 2026.12.27.1; verify=verified; drift=[]`、來源 commit、tree 和 VERSION 都是固定的那一版、
  `parallel ... verify=verified: apporo:reinstalled`、`replay settings engine 2.0.8 bound in the installed
  helper: yes`、計時器 `enabled/active`、`holds held (9 packages)`。
- 安裝器的 plan 檢查（6 個檔案、不建資料夾、不刪檔、不裝套件、品牌 woowtech、計時器停止再 enable --now）和平行入口
  的 plan 檢查（來源 commit 和 tree 相同、設定相同、只寫入口自己的資料夾、不動共用後端和對外開放規則）都在任何
  改動之前通過。
- root 的暫存下載資料夾已刪除；裝好的 5 個檔案和發行版本的雜湊相符；最新的來源備份就是 RESULT 裡的 backup_id；
  安裝器紀錄寫的是 2026.12.27.1、品牌 woowtech。
- Apporo：入口紀錄寫的是 `f6f74cd53e`；紀錄裡的後端和裝好的 helper 相同；用同一個 commit 的來源跑 `verify` 結果是
  `verified`；從入口登入（走入口自己的驗證路徑）後拿到的是新版應用程式頁面檔（sha256 `2f2d2c34...`）；Cockpit 的
  `Origins` 設定沒有變。
- MQTT 保留訊息和持久工作階段（排隊的訊息有送到）都完好；Nextcloud 檔案完好。

### 第 2 步之後的檢查（EMQX）

- 手改的那一行已經不見，換成套件內建的清理行；手改過的那份由安裝程式和升級的單元快照各留一份；同一份來源再跑一次
  dry run 已經沒有要改的東西。
- `woow-emqx` 健康，映像檔 digest 沒變而且就是鎖定紀錄裡的映像檔；`emqx.service` NRestarts 為 0；`package-dir`
  指向新的來源資料夾；常駐用戶端自己重新連上。
- Cockpit 2026.12.27.1 讀得到 EMQX 設定：schema 2、engine 2.0.8。綁定的重新套用：新版 helper 把一個捏造的作業 id
  以 `stale-run` 拒絕（代表它接受了這個引擎版本），2026.12.12.2 的 helper 則以 `replay-unsupported` 拒絕同一個
  請求。這就是 Cockpit 必須先於 EMQX 更新的原因。
- 9 個鎖版都在；保留訊息（存在磁碟）和 Nextcloud 檔案都完好。

### 第 3 步之後的檢查（Nextcloud）

- `nextcloud-office.container` 固定了 `--o:hexify_embedded_urls=false`；`gateway.conf` 是 `284266aa33` 的那一份；
  再跑一次 dry run 已經沒有要改的東西；Nextcloud 本體容器沒有重新啟動（ActiveEnterTimestamp 相同）。
- 閘道在程序列出的 6 個路徑回應 `200 200 404 404 404 404`（更新前是 `200 200 302 401 401 403`）。
- 真的瀏覽器裡的 Office（測試工具自己的編輯測試，更新前後都通過）：新的 ODT 在 Collabora 打開、字數有出現、輸入的
  文字存檔後 2.4 秒就能從 WebDAV 讀回來。
- Nextcloud 使用者和檔案、MQTT 保留訊息和持久工作階段、透過 Cockpit 存的 EMQX 記錄等級都還在；9 個鎖版都在。

### 只記錄、不判定的項目

- MQTT 持久工作階段撐不過第 2 步的 broker 重新啟動（EMQX 5.8.9 把工作階段放在記憶體，沒有啟用 durable
  sessions）。clean session 關閉的用戶端在 EMQX 更新後必須重新訂閱。
- 儲存記錄等級時，`emqx-entrance.service` 會跟著 `emqx.service` 一起重新啟動（入口單元是
  `PartOf=emqx.service`）；設定頁只寫了 `emqx.service`。
- Nextcloud 套件自己的瀏覽器測試（`tests/office_browser.py`）在這台機器上，更新前後都以同樣的方式失敗：它在文件畫布
  一出現的那一刻就讀 Collabora 的字數，而字數大約 0.5 秒後才出現。就算過了這一關，下一步也會卡住：Collabora 歡迎
  畫面的關閉鈕一直不會變成可見（測試工具改用對那個按鈕送出點擊事件來關掉）。伺服器那邊每一次都正常
  （CheckFileInfo 和 GetFile 都回 200）。

## EMQX 的發現：連線用戶端的密碼寫進日誌，更新因此回退

發生的經過（EMQX 5.8.9，937ab4b1 和 main 用的是同一個映像檔）：

1. 一個用套件使用者登入的 MQTT 用戶端，剛好在 emqx.service 停止的過程中連進來（時間窗很短，但真實的裝置一直在
   重新連線）。
2. EMQX 把這次失敗的驗證呼叫連同參數一起寫進日誌，其中包含用戶端的明文密碼：
   `[error] ... msg: failed_to_execute ... reason: badarg ... {ets,lookup,[emqx_authn_chains,'tcp:default']} ...
   failed_call: {emqx_authn_chains,authenticate,[#{... password => <<"...">>, username => <<"woow">> ...}]}`。
   這一行會進到 emqx.service 的 journal。
3. 套件的 smoke 測試（A8，937ab4b1 和 main 都一樣）會在整個 emqx.service journal 裡找這個密碼，找到就失敗，所以
   `upgrade.sh` 會把更新回退。舊的 broker 會恢復正常。
4. 只要那一行還在 journal 裡，之後每一次 smoke 測試和每一次升級都會用同樣的方式失敗。

證據：

- 執行 52127384081：一個連線探測（每秒 4 次）在第 2 步重新啟動時連到舊的 broker；smoke `FAIL A8`；
  `upgrade.sh: ERROR: upgrade failed and was rolled back; the previous version is running again`。
- 執行 52130839828 的主 job：第 2 步通過，但第 2b 步（透過 Cockpit 存設定）的重新啟動寫進了這樣一行（15:44:43）。
  那裡沒有檢查失敗（存設定不跑 smoke 測試）；之後如果再更新 EMQX 就會失敗。
- 執行 52130839828 的 `repro-emqx-password-log` job（最小重現，EMQX 937ab4b1，和參考機器一樣）：8 個用戶端一直
  連線，`systemctl --user restart emqx.service`：第一次重新啟動密碼就出現在 60 行 journal 裡；接著裝好的 smoke 測試
  在 A8 失敗；main 的 `upgrade.sh` 試了 2 次，都在 A8 失敗並回退；broker 一直是健康的。密碼只在程式裡比對，收集的
  結果裡只有次數和把密碼換成 `***` 的那一行；不過這個 job 的執行紀錄還是因為遮蔽的缺陷（見[修正回合](#修正回合2026-12-28)）
  出現過一次產生出來的密碼。
- 執行 52137807532 的 `repro-emqx-password-log` job（修正回合之後）：結果一樣。第一次重新啟動密碼就出現在 39 行
  journal 裡；裝好的 smoke 測試在 A8 失敗；main 的 `upgrade.sh` 試了 2 次，都在 A8 失敗並回退；broker 一直是健康的。
  它的 job 紀錄裡沒有任何一行密鑰以明文出現。

對程序的意義（怎麼做由擁有者決定）：

- 第 2 步之前，先數（不要印出來）套件使用者的 MQTT 密碼在 emqx.service journal 和容器日誌裡出現幾次。不是 0，
  第 2 步就一定會回退。
- 第 2 步進行中，如果有用戶端在不對的時間點連進來，也會發生同樣的事；`upgrade.sh` 會自己回退。不要直接重試：只要
  那一行還在 journal 裡，重試一樣會失敗。
- 密碼本身現在就在 journal 裡，這個帳號和能讀 journal 的人都看得到。
- 可能的修法（這裡都沒有做）：smoke 測試只看這次 broker 啟動之後的日誌；EMQX 不該把密碼寫進日誌（上游）；journal
  裡那幾行只有等 journal 輪替或刪除才會消失。

## 這幾次執行找到的程序問題（已修正）

1. **擁有者那段的 Apporo 重裝（已修正；在參考機器上也會失敗）。** 平行入口的安裝器會以服務擁有者的身分執行
   podman（`runuser`）。從只有 root 讀得到的 0700 下載資料夾啟動時，那個程序進不了目前的資料夾（`cannot chdir
   ... Permission denied`），映像檔下載失敗，安裝器的交易機制把入口還原回去（執行 52120973508）。現在這段改成從
   `/` 用絕對路徑啟動 `manage.py`（安裝器是用自己的檔案路徑找到來源的）。
2. **為什麼一定要重裝 Apporo（已確認）。** 同一次執行裡，Cockpit 那部分已經裝好、入口還沒重裝時，用新來源跑
   `verify` 回報 `Parallel ingress drift: usr/local/libexec/woowtech-cockpit-services`，而且入口給的還是舊的應用程式
   頁面。
3. 只跟測試機器有關（改的是測試工具，參考機器不用做任何事）：job 的 `env` 不能用 `runner.temp`；測試機器的
   `/etc/environment` 對每次登入都設定 `XDG_CONFIG_HOME`，讓第二帳號的 Cockpit bridge 出錯（準備步驟裡把它拿掉）；
   Apporo 安裝器需要擁有者的 Quadlet 資料夾已經存在（參考機器上本來就有）；一個 MQTT 測試用戶端的錯誤；Office
   基準測試（見上面）。

## 修正回合（2026-12-28）

另一位不是作者的成員審查上面這幾次執行時，在測試工具和這份紀錄裡找到下面幾個問題，都已經修正或補上；程序本身
和擁有者那段指令都沒有改（那段的 sha256 仍然是 `ec94d939...`）。

1. **公開的 job 紀錄裡出現過一個產生出來的密碼（`2de0203` 已修正）。** 到 commit `faa83cc` 為止，測試工具的
   `scrub.py` 把 EMQX 兩行的 bootstrap 密鑰（第一行是 CSV 標題，第二行是 MQTT 使用者和它的密碼）當成一個
   `::add-mask::` 指令印出來。GitHub 只把指令讀到那一行結束，所以只遮蔽了標題那一行；帶著這個用完即丟的密碼的
   使用者那一行，就在 job 紀錄的 `emqx-before` 段落以明文出現了一次。受影響的執行：52118051694、52119597802、
   52120973508、52122615373、52127384081 和 52130839828（兩個 job 都有）。那些紀錄後面再出現時都顯示成 `***`，
   因為緊接著每一行也都各自登記成遮蔽值了。這個密碼屬於一台已經不存在的測試機器上的 broker（綁在虛擬網路介面的
   文件專用位址上），別的地方都沒有用到；但這違反了這個分支「每個帳密在使用前先遮蔽」的規則，而這份紀錄先前的
   版本也寫著所有帳密都有遮蔽。要不要刪掉那幾次執行的紀錄由擁有者決定（這是這個分支以外的儲存庫變更）。現在
   `scrub.py` 絕不會把含有換行的值當成一個指令印出來，而是每一行各自遮蔽（單元測試
   `distribution/tests/test_update_path_scrub.py`，在舊版上會失敗）；job 也會在 EMQX 和 Nextcloud 安裝之後檢查：
   遮蔽步驟印出的每一行都是遮蔽指令。
2. **第 2 步有一項檢查太寬鬆（`2de0203` 已修正）。** `smoke test summary: 0 failed` 是在整個 `upgrade.sh` 紀錄裡找
   `N passed, 0 failed`。在執行 52127384081 裡，它比對到 `upgrade.sh` 回退之後跑的快速 smoke 測試
   （`10 passed, 0 failed, 0 warnings (quick)`）而通過，但完整的 smoke 測試其實是 `15 passed, 1 failed`。沒有因此
   放過不該通過的結果（第 2 步另外三項檢查都失敗了），只是這項檢查可能讀錯行。現在它讀的是 `upgrade complete`
   之前最後一個完整 smoke 測試的總結，並要求 `0 failed`（用執行 52127384081 的紀錄試過：失敗；52130839828：通過）。
3. **測試機器和參考機器的差異漏了幾項（下面已補上）：** docker.io 的映像檔鏡像站、NetworkManager 不管理的網路
   裝置，以及第二帳號在準備階段不用密碼的 sudo。

執行 [52137807532](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52137807532)（commit `2de0203`）帶著這些修正
把整條路徑再跑了一次，**全部通過**：211 項檢查，201 項通過、0 項失敗、10 項只記錄不判定。它的重現 job 再次確認了
EMQX 的發現。它的兩個 job 紀錄裡，EMQX bootstrap 密鑰沒有任何一行以明文出現（只計數，從不印出來）；同樣的計數在
上面列出的 7 個受影響的 job 紀錄裡都是 1，在更早的執行裡是 0。

| # | 結果（執行 52137807532） | 實測中斷時間 | 重新啟動的項目（= 預測） |
| --- | --- | --- | --- |
| 遮蔽 | EMQX 安裝之後遮蔽步驟印出 6 行、Nextcloud 安裝之後印出 9 行，全部都是遮蔽指令（重現 job：5 行，全部是遮蔽指令） | | |
| 1 | 通過（46 項檢查）；密碼提示出現 1 次、只輸入 1 次；這段 6.3 秒跑完，結束碼 0 | 所有探測都沒有中斷（這次 Apporo 入口連 1 次被拒都沒有） | 備份計時器（停止、enable --now）、`cockpit-apporo-pi-public`、`cockpit-apporo-pi-local`、`apporo-cockpit-pwa`（容器換新） |
| 2 | 通過（35 項檢查）；`upgrade complete` 之前最後一個完整 smoke 總結：`16 passed, 0 failed, 1 warnings`；EMQX main 仍然是 `25a2352d24` | MQTT 連線迴圈 3.5 秒、常駐 MQTT 用戶端 3.7 秒、EMQX 管理介面 4.0 秒 | `emqx.service`、`emqx-entrance.service` |
| 2b | 通過（10 項檢查） | MQTT 連線迴圈 3.5 秒、常駐 MQTT 用戶端 3.2 秒、EMQX 管理介面 4.0 秒 | `emqx.service`、`emqx-entrance.service` |
| 3 | 通過（31 項檢查）；本體映像檔已經在了，沒有重新建置；Office 編輯測試在更新前後都通過 | Nextcloud status.php 0.25 秒（1 次失敗）、Collabora discovery 2.0 秒 | `nextcloud-office`、`nextcloud-gateway` |

## Cockpit 發行版 2026.12.27.2（2026-12-28）

負責人的決定：擁有者同意時，程序要安裝**當時最新**的 Cockpit 附加元件發行版，而且要先在 CI 重新跑過。上面那幾次執行之後，
Woow_cockpit 的 main 又出了 2026.12.27.2，所以擁有者那段和測試工具都改成這一版，整條路徑再跑一次。

- **用哪一個 commit。** 執行當下（2026-12-27 17:28 UTC）最新的發行版是 2026.12.27.2：main 合併 PR #57 的 commit
  `f26173a7df1ebad0c0dcf7d224e0e3fa505f9d6e`，tree 和發行 commit `ebef4e43` 相同（`7ad2f133...`），VERSION
  `2026.12.27.2`。main 現在最新的 `892588394545`（PR #58：Omnigent 設定頁把功能旗標整理成套件儲存的樣子，包括
  全形逗號、大寫和重複的名稱）是在發行之後才合併的，VERSION 沒有改，不屬於任何發行版，所以沒有固定用它，也沒有
  測它。Woow_cockpit 沒有 tag；發行版就是 `release/<版本>` 分支、它合併進 main 的 commit 和 VERSION。
- **和 2026.12.27.1（`f6f74cd5`）差在哪裡。** 會裝到機器上、而且內容變了的檔案只有 `apps-catalog/omnigent-settings.js`
  （Omnigent 設定頁的 `features-too-many` 改成中文說明）和 VERSION；另外改了三平台規格的固定來源
  （`app-settings/parity/`，不安裝到裝置）、README、文件和測試。安裝器（`scripts/`）、平行入口安裝器
  （`parallel-ingress/`）和服務 helper（`services/service-manager.py`，`BOUND_REPLAY_ENGINES` 2.0.3 到 2.0.8）
  一個位元組都沒變。
- **對擁有者那段的影響。** 只換固定的版本：完整 commit、tree 和 VERSION。安裝器的參數一樣。plan 檢查一樣：用這一版
  自己的 `plan` 對參考機器已安裝檔案的複本試算，列出的還是同樣 6 個檔案（README.md、app-settings.js、
  omnigent-settings.js、helper、VERSION、installed.json），不建資料夾、不刪檔、不裝套件，品牌 woowtech。
  Apporo 入口還是要重裝：發行說明寫的「不用重裝」只適用於已經裝了 2026.12.27.1 的主機，參考機器現在還是
  2026.12.12.2，helper 不一樣（Apporo 入口的紀錄綁定它安裝時的 helper）。設定引擎的綁定沒有變。
- **測試工具。** omnigent-settings.js（`f32bb157...`）和 VERSION（`273841fd...`）的預期雜湊值換新；`run.sh` 裡的
  發行版本號改成一個變數；第 1 步之後多兩項檢查：主 Cockpit 和 Apporo 入口送出的 `omnigent-settings.js` 都要是
  新發行版的那一份（主 Cockpit 的來自共同層，Apporo 的來自它自己那份發行副本）。

執行 [52145126489](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52145126489)（commit `f30452a`）**通過**：213 項檢查，203 項通過、0 項失敗、10 項只記錄不判定。執行當下
的 EMQX main 還是 `25a2352d24`。同一個 commit 上分支的單元測試（workflow `Reproducible Ubuntu distribution`，223 項）
也通過。

| # | 結果（執行 52145126489） | 實測中斷時間 | 重新啟動的項目（= 預測） |
| --- | --- | --- | --- |
| 1 | 通過（48 項檢查，含新加的 2 項）；密碼提示 1 次、只輸入 1 次；這段 10.2 秒跑完，結束碼 0；RESULT 是 `cockpit installed 2026.12.27.2; verify=verified; drift=[]`、來源 `f26173a7...` / `7ad2f133...` / `2026.12.27.2`、`parallel from 2026.12.27.2 (f26173a7...), verify=verified: apporo:reinstalled`、設定引擎 2.0.8 已綁定、計時器 `enabled/active`、9 個套件已鎖版 | Apporo 入口：只有 1 次連線被拒（探測間隔 0.25 秒，所以不到 0.5 秒）。主 Cockpit、EMQX、Nextcloud、Collabora：沒有中斷 | 備份計時器（停止、enable --now）、`cockpit-apporo-pi-public`、`cockpit-apporo-pi-local`、`apporo-cockpit-pwa`（容器換新）。主 Cockpit 沒有重新啟動 |
| 2 | 通過（35 項檢查）；`upgrade complete` 之前最後一次完整 smoke 總結是 `16 passed, 0 failed, 1 warnings`；Cockpit 2026.12.27.2 讀得到 EMQX 設定（設定引擎 2.0.8）；綁定的重新套用：新版 helper 接受這個引擎版本（捏造的作業 id 本身以 `stale-run` 被拒絕），2026.12.12.2 的 helper 則以 `replay-unsupported` 拒絕同一個請求 | MQTT 連線探測 4.75 秒、常駐 MQTT 用戶端 4.26 秒、EMQX 管理頁 5.25 秒。其他：沒有中斷 | `emqx.service`、`emqx-entrance.service` |
| 2b | 通過（10 項檢查） | MQTT 連線探測 4.25 秒、常駐 MQTT 用戶端 4.4 秒、EMQX 管理頁 5.5 秒。其他：沒有中斷 | `emqx.service`、`emqx-entrance.service` |
| 3 | 通過（31 項檢查）；app 映像檔已在本機，什麼都沒有建置；Office 編輯測試在更新前後都通過 | Nextcloud status.php 2.0 秒、Collabora discovery 5.5 秒。其他：沒有中斷 | `nextcloud-office`、`nextcloud-gateway` |

第 1 步之後新加的檢查：透過主 Cockpit（用第二帳號登入）和透過 Apporo 入口拿到的 `omnigent-settings.js` 都是 22858
位元組、sha256 `f32bb157...`（發行版裡那個檔案）。5 個安裝檔案和 `expected-cockpit-after.sha256` 相符；安裝器的紀錄是
2026.12.27.2、品牌 woowtech；Apporo 入口的紀錄寫的是 `f26173a7`，紀錄裡的後端和已安裝的 helper 相同，用同一個
commit 的來源跑 `verify` 結果是 `verified`。

同一次執行的重現 job 再次確認了 EMQX 的發現：第一次重新啟動，密碼就出現在 108 行 journal 裡；已安裝套件的 smoke 測試在
A8 失敗；main 的 `upgrade.sh` 兩次都在 A8 失敗並回退；broker 一直是健康的。主要 job 的第 2 步這次沒有回退。

這次執行的遮蔽：EMQX 安裝後遮蔽步驟印了 6 行、Nextcloud 安裝後 9 行，全部都是遮蔽指令（重現 job：5 行）；兩個公開的
job 紀錄裡都沒有任何一行 EMQX 初始密鑰以明文出現（用它使用者那一行 `<使用者>,<密碼>,false` 的樣式計數、不印出：各 0 行）。

## Cockpit 發行版 2026.12.28.1（2026-12-28）

執行 52145126489 之後，Woow_cockpit 的 main 又出了 2026.12.28.1，所以擁有者那段和測試工具都換成這一版；這次用一個
一行指令就能更新固定版本的工具，然後整條路徑再跑一次。

- **用哪一個 commit。** 執行當下（2026-12-27 19:43 UTC）最新的發行版是 2026.12.28.1：main 合併 PR #60 的 commit
  `6c24bd78f4abce4fdd062e6e697bec2a6aac3e45`，tree 和發行分支最新的 commit `2987656f` 相同（`902bcf94...`），VERSION
  `2026.12.28.1`。它包含 PR #58（上次更新時 main 最新的那個 commit）和 PR #59；main 現在最新的就是這次發行的合併。
- **和 2026.12.27.2（`f26173a7`）差在哪裡。** 會裝到機器上、內容變了的檔案：`apps-catalog/omnigent-settings.js`（Omnigent
  設定頁把功能旗標整理成套件儲存的樣子：全形逗號、大寫、空白、重複）、服務 helper `services/service-manager.py`（裝成
  `/usr/local/libexec/woowtech-cockpit-services`：協定 1 的值，只有 Omnigent 設定用到，超過長度上限或含 NUL 時，現在
  直接以套件自己的拒絕代碼回答，例如 `features-invalid`、`password-too-long`，稽核紀錄記為 `refused:<代碼>`，不再回
  helper 錯誤；這種值不會交給套件）和 VERSION。README、文件和測試也有改。安裝器（`scripts/`）和平行入口安裝器
  （`parallel-ingress/`、`pi-web-integration/`）一個位元組都沒變；helper 的 `BOUND_REPLAY_ENGINES` 沒變（2.0.3 到
  2.0.8），EMQX 用的路徑（設定協定 2）也沒變。
- **對擁有者那段的影響。** 只換固定的版本（完整 commit、tree、VERSION）；那段的註解不再寫死發行版本號。安裝器的參數
  一樣；用這一版自己的 `plan` 對參考機器已安裝檔案的複本試算，列出的還是同樣 6 個檔案，不建資料夾、不刪檔、不裝套件，
  品牌 woowtech。Apporo 入口還是要重裝，而且這次發行說明自己就這樣要求：helper 改了，有 Apporo 雙入口的主機更新共同層
  之後，要用同一份來源再執行一次 `parallel-ingress/manage.py install`。
- **一行指令更新固定版本。** 新的 `distribution/ci/update-path/refresh-cockpit-pin.py` 會找出最新的發行版（已經合併進
  main 的發行分支和已經合併的發行 PR，不管是一般合併還是 squash；還沒合併的發行分支不算發行版），列出從目前固定的
  發行版到它之間，安裝檔案有哪些變了；
  如果只有安裝檔案的內容變了，就改寫 `owner-sudo-step.sh`（和它的 `.sha256`）、`run.sh` 和
  `expected-cockpit-after.sha256` 裡固定的版本。安裝器多了參數、plan 會多出或少掉檔案、或 helper 不再綁定引擎 2.0.8
  時一律拒絕；helper、平行入口安裝器或安裝器程式碼有改時，要等人讀過那個改動、加上 `--reviewed` 才會繼續。這次它一開始
  就拒絕了（helper 有改）；讀完 helper 的改動之後（見上面），用 `--reviewed helper` 改寫了固定版本。`--check` 只回答
  「目前固定的發行版還是不是最新的」：結束碼 0（是）、3（已經有更新的發行版合併了，或有別的狀況要先看），從
  [第二次修正回合](#第二次修正回合2026-12-28)起還有 4（等一下：有更新的發行分支，但還沒合併進 main）；每次執行都會在
  第 1 步記下它的答案，lead 的第 0 項檢查也用它。單元測試：`distribution/tests/test_update_path_refresh_pin.py`（27 項，
  用自己做出來的發行歷史測；第二次修正回合起 30 項）；同一個 commit 上分支的 250 項單元測試都通過。
- **測試工具裡不會失敗的檢查（已修正）。** 「終端機顯示同樣的 RESULT」原本在 `bash -c` 裡跑 `grep ... | tail -n 1`，
  沒有 pipefail，所以就算什麼都沒找到也會通過；現在它比對終端機完整畫面文字和擁有者紀錄檔裡的 9 行 RESULT，任何一邊
  少了或不一樣就失敗。用同樣的方式把 `run.sh` 其他 `bash -c` 管線全部讀過，又找到五個：預期雜湊值的檢查（第 1 步前後）
  原本固定數 5 個、清單讀不到也會通過，現在清單每一行都要有一行對應的結果；輸入密碼的檢查在密碼檔或畫面文字不見、或
  grep 出錯時會失敗；暫存資料夾的檢查在 `find` 出錯時會失敗；手改那份的檢查兩個地方都要有一份（原本有一份就過）；Apporo
  的 `verify` 管線改用 pipefail。其他管線都是由最後一個指令判定、而且輸入是空的時候會失敗，或是指令自己明確結束。新增：
  第 1 步會檢查測試工具固定的版本和擁有者那段的 `PIN_` 三行相同。

執行 [52164090132](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52164090132)（commit `b69a7c4`）**通過**：215 項檢查，204 項通過、0 項失敗、11 項只記錄不判定。
執行當下的 EMQX main 還是 `25a2352d24`。

| # | 結果（執行 52164090132） | 實測中斷時間 | 重新啟動的項目（= 預測） |
| --- | --- | --- | --- |
| 1 | 通過（49 項檢查，含固定版本的那一項）；密碼提示 1 次、只輸入 1 次；這段 6.8 秒跑完，結束碼 0；終端機和紀錄檔的 9 行 RESULT 相同：`cockpit installed 2026.12.28.1; verify=verified; drift=[]`、來源 `6c24bd78...` / `902bcf94...` / `2026.12.28.1`、`parallel from 2026.12.28.1 (6c24bd78...), verify=verified: apporo:reinstalled`、設定引擎 2.0.8 已綁定、計時器 `enabled/active`、9 個套件已鎖版 | 所有探測都沒有中斷（這次 Apporo 入口連 1 次被拒都沒有） | 備份計時器（停止、enable --now）、`cockpit-apporo-pi-public`、`cockpit-apporo-pi-local`、`apporo-cockpit-pwa`（容器換新）。主 Cockpit 沒有重新啟動 |
| 2 | 通過（35 項檢查）；`upgrade complete` 之前最後一次完整 smoke 總結是 `16 passed, 0 failed, 1 warnings`；Cockpit 2026.12.28.1 讀得到 EMQX 設定（設定引擎 2.0.8）；綁定的重新套用：新版 helper 接受這個引擎版本（捏造的作業 id 以 `stale-run` 被拒絕），2026.12.12.2 的 helper 以 `replay-unsupported` 拒絕同一個請求 | MQTT 連線探測 4.25 秒、常駐 MQTT 用戶端 3.83 秒、EMQX 管理頁 4.5 秒。其他：沒有中斷 | `emqx.service`、`emqx-entrance.service` |
| 2b | 通過（10 項檢查） | MQTT 連線探測 4.25 秒、常駐 MQTT 用戶端 4.44 秒、EMQX 管理頁 4.75 秒。其他：沒有中斷 | `emqx.service`、`emqx-entrance.service` |
| 3 | 通過（31 項檢查）；app 映像檔已在本機，什麼都沒有建置；smoke 通過；Office 編輯測試在更新前後都通過 | Nextcloud status.php 20.0 秒（Office 和閘道重新啟動後，Nextcloud 本體有 20 秒沒有回應；之前幾次是 0.25 到 6.0 秒）、Collabora discovery 4.5 秒。其他：沒有中斷 | `nextcloud-office`、`nextcloud-gateway` |

第 1 步之後：透過主 Cockpit（用第二帳號登入）和透過 Apporo 入口拿到的 `omnigent-settings.js` 都是 23617 位元組、sha256
`551e05b9...`（發行版裡那個檔案）；5 個安裝檔案和 `expected-cockpit-after.sha256` 相符；安裝器的紀錄是 2026.12.28.1、
品牌 woowtech；Apporo 入口的紀錄寫的是 `6c24bd78`，紀錄裡的後端和已安裝的 helper 相同（`277c5d6e...`），用同一個
commit 的來源跑 `verify` 結果是 `verified`。

用這一版的第一次執行 [52161599630](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52161599630)（commit `1e93348`）第 1、2、2b 步都一樣通過（這段 6.6 秒；Apporo
入口 1 次連線被拒，不到 0.5 秒；第 2 步 MQTT 連線 3.5 秒、常駐用戶端 3.3 秒、管理頁 4.0 秒，2b 是 3.5、3.1、4.0 秒），
但**在第 3 步失敗**：Nextcloud 的 `install.sh` 在印出 `status.php: version 35.0.1, maintenance false` 之後，沒有任何訊息
就以結束碼 1 結束。`nextcloud-office` 和 `nextcloud-gateway` 重新啟動之後，Nextcloud 本體有 38 秒沒有回應（經過閘道的
status.php 從這一步開始後第 4 秒到第 42 秒都逾時；容器自己的健康檢查請求在 41 秒後拿到 HTTP 500），`install.sh` 的下一個
指令（一個 `occ` 呼叫，輸出被丟到 `/dev/null`）就在這段時間失敗。第 3 步其他檢查都通過（閘道回應、Office 編輯測試、
重新啟動的項目、資料完好）；smoke 測試沒有跑到。從收集到的紀錄看不出原因。測試工具現在遇到這種情況會把 Nextcloud
自己的紀錄檔最後幾行存成結果檔（只是為了找原因，有遮蔽、不印到 job 紀錄）。下一次執行通過了，但也有同樣的停頓，只是
比較短（20 秒）。對參考機器的第 3 步來說：重新啟動後 status.php 可能有大約 40 秒沒有回應；如果 `install.sh` 沒有訊息就
結束，第 3 步就不算完成。套件說它的設定步驟可以重複執行、第一次失敗可以接著再跑，但 CI 裡沒有跑第二次 `install.sh`；
要不要再跑由 lead 決定。[第二次修正回合](#第二次修正回合2026-12-28)量測了這個停頓多常發生、原因是什麼。

兩次執行的重現 job 都再次確認了 EMQX 的發現：第一次重新啟動，密碼就出現在 68 行（52161599630）和 37 行（52164090132）
journal 裡；已安裝套件的 smoke 測試在 A8 失敗；main 的 `upgrade.sh` 兩次都在 A8 失敗並回退；broker 一直是健康的。兩次
執行主要 job 的第 2 步都沒有回退。

執行 52164090132 的遮蔽：EMQX 安裝後遮蔽步驟印了 6 行、Nextcloud 安裝後 9 行，全部都是遮蔽指令（重現 job：5 行）。兩次
執行的公開 job 紀錄（各兩個 job）都搜尋過「EMQX 初始密鑰使用者那一行、而且密碼看得見」（`<使用者>,<密碼>,false`，就是
修正回合之前外洩過的那一行）：每個都是 0 行（只計數、不印出）。這個計數只涵蓋這個樣式；其他產生出來的值靠的是使用前
就登記的遮蔽。

## 第二次修正回合（2026-12-28）

非作者驗收 2026.12.28.1 那幾次執行時，在第 3 步找到一個產品風險（中），在更新固定版本的工具和書面檢查裡找到四個小問題
（低）。commit `dbd8af8` 改了測試工具和那個工具；update-path 執行
[52172716787](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52172716787) 三個 job 都通過。
commit `42bba68` 只改了量測 job；執行
[52175936288](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52175936288) 只跑那個 job（它最新
commit 的說明裡有 `[measure-only]`，見 workflow），也通過。擁有者那段沒有改（sha256 `845cd089...`）。

| # | 結果（執行 52172716787） | 實測中斷時間 | 重新啟動的項目（= 預測） |
| --- | --- | --- | --- |
| 1 | 通過（49 項檢查）；密碼提示 1 次、只輸入 1 次；這段 6.8 秒跑完，結束碼 0；終端機和紀錄檔的 9 行 RESULT 相同；執行當下的 `--check`：`OK: the pinned release 2026.12.28.1 is the newest release` | Apporo 入口 1 次連線被拒（0.25 秒）。其他：沒有中斷 | 備份計時器、`cockpit-apporo-pi-public`、`cockpit-apporo-pi-local`、`apporo-cockpit-pwa`（容器換新）。主 Cockpit 沒有重新啟動 |
| 2 | 通過（35 項檢查）；`upgrade complete` 之前最後一次完整 smoke 總結是 `16 passed, 0 failed, 1 warnings` | MQTT 連線探測 3.5 秒、常駐 MQTT 用戶端 2.9 秒、EMQX 管理頁 4.3 秒。其他：沒有中斷 | `emqx.service`、`emqx-entrance.service` |
| 2b | 通過（10 項檢查） | MQTT 連線探測 3.8 秒、常駐 MQTT 用戶端 3.6 秒、EMQX 管理頁 4.0 秒。其他：沒有中斷 | `emqx.service`、`emqx-entrance.service` |
| 3 | 通過（31 項檢查）；`install.sh` 第一次就以結束碼 0 結束（不需要再跑），smoke 通過；app 映像檔已在本機 | Nextcloud status.php 0.5 秒、Collabora discovery 2.0 秒；整步 16 秒。其他：沒有中斷 | `nextcloud-office`、`nextcloud-gateway` |

重現 job 再次確認了 EMQX 的發現（第一次重新啟動，密碼就出現在 69 行 journal 裡；已安裝套件的 smoke 測試在 A8 失敗；
main 的 `upgrade.sh` 兩次都在 A8 失敗並回退；broker 一直是健康的）。遮蔽：EMQX 安裝後遮蔽步驟印了 6 行、Nextcloud
安裝後 9 行，全部都是遮蔽指令；兩次執行的公開 job 紀錄（共四個 job）裡，符合「EMQX 初始密鑰使用者那一行、而且密碼
看得見」的都是 0 行（只計數、不印出）。

**Nextcloud 第 3 步：重新啟動之後的停頓，量測結果。** 執行 52161599630 裡 Nextcloud 的 `install.sh` 沒有任何訊息就以
結束碼 1 結束；執行 52164090132 裡 Nextcloud 本體停頓了 20 秒，但沒有造成問題（兩次都寫在
[Cockpit 發行版 2026.12.28.1](#cockpit-發行版-2026122812026-12-28)）。

- 測試工具新增的部分：主要 job 的第 3 步會在 app 容器裡面探測（`ncprobe.php`，用
  `podman exec -u www-data nextcloud-app php` 執行：每秒用容器名稱和用位址各連一次 PostgreSQL 和 Redis，另外只做名稱
  查詢），一定會留下這一步期間 Nextcloud 自己的紀錄（不再只有失敗時才留），而且第一次 `install.sh` 停下來時會再跑
  一次同一個 `install.sh`（只記錄；「install.sh exited 0」這項檢查還是看第一次的結束碼）。新的 job
  `measure-nextcloud-stall` 建出一樣的 Nextcloud 起點，然後一次又一次地跑 `install.sh`，輪流用 284266aa（第 3 步）和
  退回 19a76095：兩個 commit 的程式完全相同，每次都會重新啟動 `nextcloud-office` 和 `nextcloud-gateway`，所以每一次
  都是第 3 步那段時間的一個樣本。`ncstall.py` 負責分析這些時段。
- 執行 52172716787 的主要 job，第 3 步這次沒有停頓：app 容器裡面用名稱連線 72 次、用位址連線 72 次、名稱查詢 72 次，
  沒有一次變慢或失敗。

| `install.sh` 重新啟動 `nextcloud-office` 和 `nextcloud-gateway` | 次數 | status.php 中斷超過 10 秒 | `install.sh` 停下來 |
| --- | --- | --- | --- |
| 用 Cockpit 2026.12.27.1 和 2026.12.27.2 的完整執行的第 3 步（52122615373、52130839828、52137807532、52145126489） | 4 | 0（0.25 到 6.0 秒） | 0 |
| 用 Cockpit 2026.12.28.1 的完整執行的第 3 步（52161599630、52164090132、52172716787） | 3 | 2（38 秒、20 秒） | 1（52161599630） |
| 執行 52172716787 的量測 job | 12 | 2（22 秒、22 秒） | 0 |
| 執行 52175936288 的量測 job | 16 | 1（14 秒；另有一次 6.5 秒） | 0 |
| 合計 | 35 | 5 | 1 |

- 原因是 Podman 網路裡的名稱查詢，不是 PostgreSQL、Redis、PHP 或 Apache。量到中斷的四次重新啟動，每一次在重新啟動
  之後，app 容器裡查詢容器名稱都失敗或卡住：`gethostbyname('nextcloud-db')` 等了 20 秒放棄（查不到；用名稱連線失敗，
  訊息是 `php_network_getaddresses: getaddrinfo for nextcloud-db failed: Temporary failure in name resolution`；其中
  兩次下一個查詢又花了 5 秒），或是花了 10 秒。同一段時間裡，用位址連 PostgreSQL 和 Redis 每一次都在幾毫秒內就有
  回應（量測過的 29 個時段裡沒有一次變慢或失敗）。沒有中斷的那幾次重新啟動，名稱查詢一次都沒有變慢。rootless Podman
  替這個網路提供名稱查詢的 `aardvark-dns`，它的程序編號一直沒變。app 容器只有一個名稱伺服器、搜尋清單是
  `dns.podman`、沒有設定任何選項，所以查詢收不到回答時要 20 秒才放棄（預設逾時 5 秒、試 2 次，加上 `dns.podman` 和
  不加各查一次）。16 次執行前後，Nextcloud 自己的紀錄檔都只有 1 行：這些停頓 Nextcloud 什麼都沒有記。
- 為什麼 `install.sh` 只是偶爾會停：重新啟動之後，它馬上經過閘道檢查 status.php；如果剛好在名稱查詢開始失敗之前檢查
  通過，下一個指令 `occ background:cron`（輸出丟到 `/dev/null`）就會碰上失敗的名稱查詢。刻意製造的停止說明了查詢要
  失敗多久才會這樣：在執行 52175936288 裡，測試工具在 `install.sh` 印出 status.php 那一行的同時（它開始後 2.5 秒），
  把 `aardvark-dns` 停住（SIGSTOP）30 秒。`install.sh` 沒有停下來：它的 `occ` 呼叫一直等，名稱伺服器恢復後就完成了
  （經過閘道的 status.php 有 26 秒沒有回應）。執行 52161599630 的停頓大約 40 秒（app 自己的健康檢查請求 41 秒後拿到
  HTTP 500），所以 `occ` 很可能連續碰上兩次失敗的查詢。其他量到的停頓都在 22 秒以內，`install.sh` 都等過去了（最多
  花 36 秒，平常大約 16 秒）。
- 再跑一次 `install.sh`：在刻意製造停止的那次，名稱伺服器恢復 30 秒後又跑了一次同一個 `install.sh`：9 個檔案 0 個有
  變、什麼都沒有重新啟動、設定步驟重新套用、smoke 通過、結束碼 0。量測的執行沒有一次停下來，所以「真的停下來之後馬上
  再跑一次」沒有看到。這種停止發生時，檔案和服務單元都已經更新好了，就是刻意停止那次第二個 `install.sh` 開始時的狀態；
  那時還沒做的是停下來之後的步驟（cron 模式、vector 擴充、補索引、Office 設定）和 smoke 測試，而第二次執行會把它們
  再做一遍。
- 對參考機器第 3 步的意思：重新啟動後 status.php 可能大約 40 秒沒有回應。如果 `install.sh` 在印出
  `status.php: version 35.0.1, maintenance false` 之後沒有任何訊息就以非 0 的結束碼結束，更新本身已經完成，但第 3 步
  還沒做完。可以選的做法，由 lead 或擁有者在交出那段指令之前決定：(a) 改程序：等一分鐘，再跑一次同一個 `install.sh`
  （證據見上）；(b) 改 Nextcloud 套件：重新啟動之後的 `occ` 呼叫要印出輸出並重試，不要不出聲就停；或在重新啟動之後
  等到 app 容器又查得到 `nextcloud-db` 和 `nextcloud-redis`；(c) 兩個都做。為什麼在網路上換掉兩個容器，會讓 Ubuntu
  24.04 的 aardvark-dns 1.4.0-5 和 netavark 1.4.0-4 名稱查詢失敗最長大約 40 秒，目前還不知道。

**更新固定版本的工具和書面檢查（低）。**

- `refresh-cockpit-pin.py --check` 現在有三種回答：結束碼 0 `OK`；結束碼 3 表示已經有更新的發行版合併了，或有別的
  狀況要先看（`NEWER`、`NO RELEASE FOUND`、`NOT FOUND`、`DIFFERENT`）；結束碼 4 `WAIT` 表示有更新的
  `release/<版本>` 分支，但還沒合併進 main（以前這只是一行附註，回答還是 `OK`）。完全找不到已合併的發行版時，它會
  明白說出來（結束碼 3），不再因為 KeyError 出錯。README 和這份紀錄把發行版定義成「已經合併進 main 的發行分支，或
  已經合併的發行 PR（一般合併或 squash）」。單元測試：這個工具 30 項（新增 3 項），`ncstall.py` 8 項；`dbd8af8`
  上分支的 261 項單元測試都通過。
- lead 的書面檢查（不在這個 repository 裡）第 0 項現在列出：新的一次執行通過之後，要從這個分支更新哪些複本（擁有者
  那段和它的 sha256、預期的檔案雜湊值，以及第 3、8 項和 RESULT 範例裡預期的版本、commit 和 tree），而且把
  `--check` 的結束碼 4 讀成「等一下」。README 也寫明這個工具只改寫這個 repository 裡的複本。
- 這份紀錄和 PR 的結論都寫出兩個產品問題。
- 量測 job 的 workflow 步驟名稱還寫著「install.sh 12 times」；從 `42bba68` 起實際跑 16 次（改名會再觸發一次執行）。

## 套件候選版（2026-12-28）

兩個產品問題都已經在套件裡修好，修正是兩個在這次執行開始時還在等擁有者的 pull request：Woow_podman_emqx PR #24
（main 加上 MQTT listener 的啟動閘門；它把 PR #23 帶進 main）和 Woow_podman_nextcloud PR #17（maint/image-v1 加上固定
bridge 的 MAC 位址、重新啟動後等 app 回應、occ 指令失敗會重試並印出錯誤；草稿）。Commit `15d0e71` 把第 2、3 步改成
用它們：`candidates` 這個 job 每次執行只解析一次兩個 pull request 的合併參照（commit、tree、父 commit、產品路徑），
每個 job 都測同一組 commit。更新路徑執行
[52207324200](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52207324200) 把整條路徑跑了 6 次，
每次都在全新的機器上（最多同時 2 台），再加上 EMQX 重現 job 和一個把所有樣本整理成一張表的 job：**6 個樣本和重現
job 全部通過**（每個樣本 244 項檢查：227 項通過、0 項失敗、17 項只記錄）。整理表的 job 自己的判定是 PASS，只有最後
一步失敗：PR #24 在執行途中（02:50 UTC）被合併，GitHub 因此拿掉它的合併參照，比對那一步把找不到參照當成錯誤。
Commit `df03744`（沒有跑 workflow，`[skip ci]`）讓它在 pull request 已合併時改用 base 分支的最新 commit；之後用它即時
比對，兩個候選版都確認無誤（下面）。第 1 步（Cockpit 2026.12.28.1、擁有者那段，sha256 `845cd089...`）沒有改，每個
樣本都再通過一次。

| 候選版 | 測的 commit | Tree | 父 commit | 現在（02:57 UTC） |
| --- | --- | --- | --- | --- |
| EMQX：Woow_podman_emqx `refs/pull/24/merge` | `76e3df8322894b4a8f8a1bd967e93272d0109ad9` | `ba1f9c4d0ddba55d4d879cebf3f4e581994ee2f3` | main `acb6b232` + PR head `c00b7523` | **已合併**：main `cdc9036307f7344c97ad962ecc50d662c9e856e5`，tree 相同 |
| Nextcloud：Woow_podman_nextcloud `refs/pull/17/merge` | `3fac49c1d91f2da095d0ebfdf687eb41d5c36401` | `51ca9a674f7a44c56520774d16d4c7252d95d4dc` | maint/image-v1 `5fc9e732` + PR head `ec25659c` | 還沒合併（草稿）；合併參照還是同一個 commit |

測過的 commit 的產品路徑（安裝時會執行或裝上的檔案），現在也一樣：EMQX `scripts` `1dd3ee37c154`、`quadlet`
`250dcb77021d`、`config` `892c5ef2ea50`（沒有 `systemd`、沒有 `Containerfile`）；Nextcloud `scripts` `1925904e9a34`、
`quadlet` `b4cd2e0ea814`、`systemd` `0c94956082d3`、`config` `79788d5453a7`、`Containerfile` `e0bb3de996e5`。Nextcloud 的
合併參照在這次執行之前變過一次（另一條線把 maint/image-v1 併進 PR #17，並改了它的 CI 和 README）：產品路徑和之前的
合併參照 `32a6b5dd` 完全一樣。

| 樣本（kernel） | 第 2 步 MQTT 連線 / 常駐用戶端 / 儀表板（秒） | 存設定（秒） | 啟動閘門開啟（啟動後秒數） | 找到的密碼 | 錯誤登入被接受 / 嘗試 | 第 3 步 `install.sh` | status.php / Collabora（秒） | Bridge MAC | 沒有修正時 bridge 會不會移動 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1（aws） | 4.75 / 4.02 / 5.50 | 4.75 / 4.87 / 5.50 | 3.2、3.1 | 0 | 0 / 1347 | 結束碼 0，沒有重試 | 0.50 / 2.0 | 不變，事後已固定 | 會 |
| 2（azure） | 5.75 / 5.44 / 6.75 | 6.50 / 5.91 / 7.50 | 3.9、4.7 | 0 | 0 / 989 | 結束碼 0，沒有重試 | 1.25 / 4.5 | 不變，事後已固定 | 不會 |
| 3（azure） | 4.75 / 4.54 / 5.50 | 4.75 / 4.55 / 5.75 | 3.2、3.1 | 0 | 0 / 946 | 結束碼 0，沒有重試 | 0.50 / 4.0 | 不變，事後已固定 | 不會 |
| 4（azure） | 4.75 / 4.20 / 5.75 | 5.00 / 4.25 / 6.00 | 3.2、3.2 | 0 | 0 / 973 | 結束碼 0，沒有重試 | 0.50 / 4.0 | 不變，事後已固定 | 會 |
| 5（aws） | 4.75 / 4.64 / 5.50 | 4.75 / 4.81 / 5.50 | 3.2、3.2 | 0 | 0 / 932 | 結束碼 0，沒有重試 | 0.50 / 2.0 | 不變，事後已固定 | 不會 |
| 6（azure） | 5.00 / 4.22 / 5.75 | 6.50 / 6.19 / 7.50 | 3.2、4.7 | 0 | 0 / 983 | 結束碼 0，沒有重試 | 0.50 / 4.5 | 不變，事後已固定 | 會 |

- **第 2 步 EMQX（6 次都通過）：** dry run 印出的正好是預測的那幾行（演練時的那幾行，再加上
  `[dry-run] would write ~/.config/emqx/listener-gate.sh` 和 `changed: emqx.container config/listener-gate.sh`）；
  `upgrade.sh` 完成（完整 smoke 16 項通過、0 項失敗）；它的 A8 從 `upgrade.sh` 開始時算起檢查 journal。每一次 broker
  啟動（升級本身和透過 Cockpit 存設定）：閘門在 journal 裡的紀錄是啟動一次、開啟一次（「authentication and
  authorization are ready: opened the MQTT listeners」，啟動後 3.1 到 4.7 秒），沒有 ERROR；之後 broker 的 hook：
  `emqx_authn_chains` 的 authenticate hook 和 `emqx_authz` 的 authorize hook 都在、拒絕用的 deny hook 都已經拿掉、
  有設定 authenticator、`boot_modules` 回到預設、`tcp:default` 在跑；`NRestarts` 是 0。MQTT 和儀表板的密碼在每一步
  開始後的所有 journal、最後整份 journal 和 broker 的容器紀錄裡都數過（只數、不顯示）：全部是 0。錯誤登入探測（帳號對
  但密碼錯、沒有帳密、不存在的帳號，從探測開始到最後每 0.25 秒一次）：6170 次，被接受 0 次，被拒絕 5920 次（其餘是
  重新啟動時 listener 關著連不上）。重新啟動的只有 `emqx.service` 和 `emqx-entrance.service`，和以前一樣。
- **每次重新啟動時用戶端斷線的時間比以前長大約 1 到 2 秒**（12 次重新啟動：MQTT 連線 4.75 到 6.50 秒、常駐用戶端
  4.02 到 6.19 秒、儀表板 5.50 到 7.50 秒；用 main 25a2352 的最後兩次執行 52164090132 和 52172716787 是 3.5 到 4.25 秒、
  2.9 到 4.44 秒、4.0 到 4.75 秒）：broker 停止前先關 listener，啟動後要等 authentication 和 authorization 都好了才開。
- **第 3 步 Nextcloud（6 次都通過）：** dry run 印出的正好是預測的那幾行（`changed: nextcloud-gateway.container
  nextcloud-office.container`、兩行 `would write`、`would install ~/.config/nextcloud/gateway.conf`）；每個樣本的
  `install.sh` 第一次就以結束碼 0 結束（完全沒有停下來，所以沒有無聲的停止，也不用跑第二次），沒有任何 occ 指令需要
  重試，它等 app 回應等了 5 到 6 秒（`occ status runs (two checks in a row)`）。`nextcloud-network` 的 bridge（在 rootless
  網路命名空間裡每 0.1 秒看一次）在 6 個樣本裡 MAC 位址都沒有變（`addr_assign_type` 之前是 1、之後是 3）；`install.sh`
  和閘道啟動時都記錄了固定這個位址。6 個樣本裡有 3 個，要是沒有這個修正，bridge 會被移到別的位址（結束時最低的連接埠
  位址和 bridge 的不同）。status.php 連不上的時間是 0.50 到 1.25 秒（閘道重新啟動；以前那種 14 到 38 秒的停頓沒有
  發生），Collabora discovery 是 2.0 到 4.5 秒；nextcloud-app 沒有重新啟動；Office 編輯測試和閘道回應碼（200 200 404
  404 404 404）都通過。
- **重現 job：** 對照組（裝著的 937ab4b1）又重現了問題（第 1 次重新啟動就有 149 行 journal 含密碼；它的 smoke 測試 A8
  失敗），也看到了開機時的空窗：它重新啟動時 50 次錯誤登入裡有 11 次被接受。接著在同一台機器、同樣 8 個用戶端全速
  連線的負載下跑 EMQX 候選版：`upgrade.sh` 通過（完整 smoke 16 項通過、0 項失敗；A8 把對照組留下的密碼當成先前 broker
  執行留下的、不計入），再重新啟動 5 次：6 次啟動閘門都開啟（啟動後 5.0 到 5.2 秒），0 個錯誤，hook 同上，密碼 0，錯誤
  登入 1174 次被接受 0 次，`NRestarts` 0，最後的 smoke 16 項通過、0 項失敗。這個負載下每次啟動的用戶端斷線時間：MQTT
  連線 7.0 到 9.8 秒、常駐用戶端 6.95 到 7.33 秒。
- 這次執行公開的 job 紀錄（全部 9 個 job）裡，長得像 EMQX bootstrap 使用者那一行的行數是 0（只數、不印出）。
- 單元測試：`15d0e71` 上 285 項通過（distribution workflow，push 和 pull request 各一次）。`df03744` 加了 4 項（
  `distribution/tests/test_update_path_candidates.py` 共 28 項，本機跑過一次）；下一次文件 commit 時 distribution
  workflow 會跑它們（`9fcf274` 上和其他測試一起通過：301 項）。

## 驗收後的測試工具修正（2026-12-28）

候選版那次執行的非作者驗收點出了測試工具的五個弱點。Commit `9fcf274` 把它們修好，更新路徑執行
[52219339620](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52219339620) 用同樣的候選版、以較小的規模驗證：整條路徑 2 個樣本（最多同時 2 台）、重現 job，以及整理表的
job，而整理表現在一定要兩個樣本和重現 job 都在（`aggregate.py --min-samples 2`）。**5 個 job 全部通過**：兩個樣本
各 244 項檢查（227 項通過、0 項失敗、17 項只記錄），重現 job 49 項（43 項通過、0 項失敗、6 項只記錄），整理表 PASS，
最後一步和當時（04:04 UTC）的候選版比對也通過：EMQX main 還是 `cdc9036307f7344c97ad962ecc50d662c9e856e5`（PR #24
已合併；tree `ba1f9c4d`，就是之前測過的 tree），Nextcloud `refs/pull/17/merge` 還是
`3fac49c1d91f2da095d0ebfdf687eb41d5c36401`（tree `51ca9a67`；PR #17 仍是草稿）；產品路徑完全相同。每一步的標籤現在寫的是
實際解析到的參照（`candidates.py` 會輸出 `<name>_ref`；EMQX 是 `refs/heads/main`）。

| 弱點 | 修正（`9fcf274`） | 在執行 52219339620 裡的證據 |
| --- | --- | --- |
| Bridge 監看程式只有在有變化時才寫一行，所以監看程式寫完第一行就掛掉，也一樣會通過「MAC 位址沒有變」 | `bridgewatch.py watch` 每秒寫一行心跳，收到停止時寫最後一行；`analyze` 在紀錄比觀察區間（第 3 步加上等待時間）先結束，或中間空了超過 5 秒時就判定失敗 | 兩個樣本：51 行和 52 行（心跳 45 和 46 行），最長空檔 1.04 秒和 1.06 秒，停止那一行在區間結束後 1.10 秒和 1.18 秒；單元測試涵蓋寫完第一行就掛掉、在區間中途掛掉，以及中間有空檔 |
| check3 只確認 `install.sh` 的紀錄裡某處有「keeps the MAC address」那一行 | `bridgewatch.py pin-order`：那一行一定要出現在 `install.sh` 第一個重新啟動的行（`restarting (changed):` 或 `starting:`）之前 | 兩個樣本：固定位址在第 16 行，第一次重新啟動在第 17 行 |
| 每個樣本都靠它判定的密碼計數（`emqxcheck.py pwcount`）從來沒有正向對照 | `pwcount --until` 和 `--expect-found NAME`；重現 job 只在對照組 broker 重新啟動的那段時間跑它，而且要求數到的次數大於 0 | 對照組（937ab4b1）第一次重新啟動就漏出密碼；在那段時間裡計數在 32 行 journal 找到 MQTT 密碼（讀了 234 行） |
| 重現 job 的附件不見時（None），`aggregate.py` 還是判定通過 | 重現 job 不見或失敗，整理表就失敗；正向對照數到 0 也一樣 | 整理表：重現 job 在而且通過，正向對照 32；單元測試涵蓋附件不見、job 失敗和對照數到 0 |
| 錯誤登入探測每一次都抽一個新的隨機錯誤密碼；對照組 broker 在停止時會把失敗登入的密碼寫進紀錄，執行 52207324200 的公開附件裡因此有一個這樣的值沒有遮住（`repro-emqx-password-log` 的 `journal-user.log`，一行；那是隨機值，從來不是任何帳號的密碼；附件保留 7 天後就會過期） | 錯誤密碼改成每個 job 只產生一次，在探測開始前用 `::add-mask::` 遮住，上傳前也和其他產生出來的值一樣從結果裡換掉（`run.sh` 用同一份檔案清單做遮蔽和替換） | 重現 job 遮住和替換的值比執行 52207324200 多一個（遮蔽 5、6、7 個，之前是 5、5、6 個；替換 8 個值，之前是 7 個）；所有附件和 job 紀錄裡沒有遮住的密碼值是 0 |

| 樣本（kernel） | 第 2 步 MQTT 連線 / 常駐用戶端 / 儀表板（秒） | 存設定（秒） | 啟動閘門開啟（啟動後秒數） | 找到的密碼 | 錯誤登入被接受 / 嘗試 | 第 3 步 `install.sh` | status.php / Collabora（秒） | Bridge MAC | 沒有修正時 bridge 會不會移動 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1（azure） | 6.50 / 5.95 / 7.50 | 6.75 / 6.24 / 7.50 | 4.8、4.8 | 0 | 0 / 1006 | 結束碼 0，沒有重試 | 0.50 / 4.5 | 不變，事後已固定 | 不會 |
| 2（azure） | 7.00 / 7.15 / 8.26 | 6.75 / 6.20 / 8.00 | 5.0、5.0 | 0 | 0 / 1043 | 結束碼 0，沒有重試 | 0.75 / 4.5 | 不變，事後已固定 | 會 |

- 這兩個樣本的機器比執行 52207324200 的慢（兩台都是 `7.0.0-1020-azure`）：啟動閘門在啟動後 4.8 到 5.0 秒開啟（那次是
  3.1 到 4.7 秒），第 2 步重新啟動時的用戶端斷線時間是 6.50 到 7.00 秒（MQTT 連線）、5.95 到 7.15 秒（常駐用戶端）和
  7.50 到 8.26 秒（儀表板），那次是 4.75 到 5.75 秒、4.02 到 5.44 秒和 5.50 到 6.75 秒。重現 job 的機器比較快：在 8 個
  用戶端全速連線的負載下，6 次啟動的 MQTT 連線斷線 4.75 到 6.43 秒、常駐用戶端 4.32 到 4.95 秒（執行 52207324200 是
  7.0 到 9.8 秒和 6.95 到 7.33 秒）。
- 第 1 步（Cockpit 2026.12.28.1、擁有者那段，sha256 `845cd089...`，沒有改）兩個樣本都通過；第 3 步：`install.sh` 第一次
  就以結束碼 0 結束，沒有 occ 重試，等 app 回應等了 5 秒和 6 秒；nextcloud-app 沒有重新啟動；閘道回應碼和 Office 編輯
  測試都通過。
- 重現 job：對照組（937ab4b1）第 1 次重新啟動就漏出密碼（32 行 journal；它的 smoke 測試 A8 失敗），重新啟動時 43 次
  錯誤登入裡有 4 次被接受；EMQX 候選版的 `upgrade.sh` 通過，再重新啟動 5 次：6 次啟動閘門都開啟（啟動後 3.1 到 3.4
  秒），0 個錯誤，密碼 0，錯誤登入 980 次被接受 0 次（被拒絕 677 次），`NRestarts` 0。
- Job 紀錄（全部 5 個 job）：長得像 EMQX bootstrap 使用者那一行的行數是 0，記錄到密碼的行數也是 0（只數、不印出）。
  附件：對照組那 32 個記錄到的密碼值全部換成 `***`。
- 單元測試：`9fcf274` 上 301 項通過（distribution workflow，push 和 pull request 各一次）。

## 測試機器和參考機器的差異

- 全新的 GitHub 虛擬機器，不是參考機器的硬體；起點版本是全新安裝的，不是用了很久的機器；只有這個程序用到的
  4 個部分（參考機器上的其他服務和主品牌的 PWA 入口都沒有；那個入口在參考機器上只是轉送 Cockpit，不用重裝）。
- 用一個虛擬網路介面上的文件專用位址（`192.0.2.10`）代替區網位址。
- 終端機是一個虛擬終端機程式（`ptypaste.py`），用 xterm.js 的方式貼上（bracketed paste），並在 sudo 提示時輸入
  密碼；不是瀏覽器裡的 Cockpit 終端機頁面。
- 拿掉了測試機器 `/etc/environment` 裡的 `XDG_CONFIG_HOME`（見上面）。
- 兩個 Pi 閘道用官方壓縮檔的 Node.js 20.20.2（有核對 checksum）；Apporo 入口的對外網址是替代值，後面沒有通道也沒有
  Pi 上游；安裝入口前先建立了 Quadlet 資料夾。Node.js 20 這類廠商套件不屬於這條更新路徑：裝置上是由
  `woow-release.py apply` 安裝的（見 draft PR #15 來源紀錄裡的 `vendor_packages.update_path`）。
- Nextcloud 本體映像檔 `localhost/woow-nextcloud:35.0.1-office2` 是在測試機器上用固定的基底建置的（鎖定紀錄把參考
  機器的那份當作私有材料保存）；其他映像檔都照鎖定紀錄的 digest 下載。
- MQTT 用戶端只有測試用的探測（一個每秒 4 次的連線迴圈和一個常駐用戶端）。
- 測試機器上 docker.io 的映像檔會先試公開的鏡像站 `mirror.gcr.io`
  （`/etc/containers/registries.conf.d/50-ci-docker-mirror.conf`，避開 Docker Hub 的次數限制）；每次下載都指定
  digest。參考機器沒有設定鏡像站，會直接連 docker.io。這一點跟第 1 步有關：Apporo 重裝一定會用 digest 執行
  `podman pull` 下載它的 nginx 映像檔，就算映像檔已經在了也一樣。如果這次下載失敗，平行入口那部分會在改動任何東西
  之前停下來，但那時共用層（主 Cockpit 附加元件）已經更新了。RESULT 會顯示 `parallel NOT REINSTALLED: parallel
  install for apporo failed (its transaction put the entrance back)`：入口繼續用原本的檔案、照常回應，給的還是舊的
  應用程式頁面；用新來源跑 `verify` 會回報共用 helper 有差異。執行 52120973508 就停在這個狀態（那次是因為別的原因
  下載失敗；Apporo 探測沒有任何一次失敗）。
- 測試機器把 NetworkManager（隨 cockpit-networkmanager 一起安裝）設成不管理任何網路裝置
  （`/etc/NetworkManager/conf.d/99-ci-unmanaged.conf` 裡的 `unmanaged-devices=*`），免得它接管測試機器的網路。
  這只是測試機器的設定。
- 第二個 sudo 帳號只有在準備階段可以不用密碼使用 sudo（`/etc/sudoers.d/90-ci-admin`）；第 1 步之前會刪掉這個檔案
  （`step1-pre` 的檢查），所以第 1 步裡它的 sudo 會問密碼，和參考機器一樣。
- 測試用的帳密都是在 job 裡產生、用完即丟的值；沒有用到任何真實裝置的檔案、密鑰或映像檔。它們在 job 紀錄裡都會被
  遮蔽（到 `faa83cc` 為止的執行有一個例外，見修正回合）；Nextcloud 短效的 WOPI 存取權杖也從收集的紀錄裡遮掉了。

## 全部執行

| 執行 | Commit | 結果 |
| --- | --- | --- |
| [52113785126](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113785126) | `cc7b34e` | workflow 被拒：job 的 `env` 用了 `runner.temp` |
| [52113895548](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113895548) | `7f56ece` | 起點：第二帳號登入 Cockpit 回應 500 |
| [52115831247](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52115831247) | `11fd272` | 診斷：測試機器的 `XDG_CONFIG_HOME` 讓 Cockpit bridge 去讀擁有者的家目錄 |
| [52116881960](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116881960) | `c85d528` | 起點：Apporo 安裝器需要已經存在的 Quadlet 資料夾 |
| [52118051694](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118051694) | `9f993d9` | 起點全部完成；套件自己的 Office 瀏覽器測試失敗（改成只記錄） |
| [52119597802](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52119597802) | `5346e22` | 測試資料：MQTT 測試用戶端的錯誤 |
| [52120973508](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52120973508) | `145f186` | 第 1 步：Cockpit 那部分通過；Apporo 重裝失敗（上面的程序問題 1） |
| [52122615373](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122615373) | `35be033` | **全部通過** |
| [52127384081](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52127384081) | `72179e3` | 第 1 步（有密碼提示）通過；第 2 步回退：EMQX 的發現 |
| [52130839828](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52130839828) | `faa83cc` | **全部通過**，包含密碼提示和 Office 編輯測試；重現 job 確認了 EMQX 的發現 |
| [52137807532](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52137807532) | `2de0203` | **全部通過**（修正回合：密鑰逐行遮蔽、第 2 步的 smoke 檢查改成只看完整測試的總結）；重現 job 再次確認了 EMQX 的發現 |
| [52145126489](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52145126489) | `f30452a` | **全部通過**，用 Cockpit 2026.12.27.2（`f26173a7`）；重現 job 再次確認了 EMQX 的發現 |
| [52161599630](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52161599630) | `1e93348` | 用 Cockpit 2026.12.28.1（`6c24bd78`）第 1、2、2b 步通過；第 3 步：Nextcloud 本體 38 秒沒有回應時，`install.sh` 沒有訊息就以結束碼 1 結束（見 [Cockpit 發行版 2026.12.28.1](#cockpit-發行版-2026122812026-12-28)）；重現 job 再次確認了 EMQX 的發現 |
| [52164090132](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52164090132) | `b69a7c4` | **全部通過**，用 Cockpit 2026.12.28.1（`6c24bd78`）；重現 job 再次確認了 EMQX 的發現 |
| [52172716787](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52172716787) | `dbd8af8` | **全部通過**，用 Cockpit 2026.12.28.1（[第二次修正回合](#第二次修正回合2026-12-28)：Nextcloud app 裡面的探測、`--check` 結束碼 4）；重現 job 再次確認了 EMQX 的發現；量測 job：`install.sh` 跑 12 次，停頓 2 次（各 22 秒），沒有一次停下來 |
| [52175936288](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52175936288) | `42bba68` | 只跑量測 job（`[measure-only]`）：**通過**；`install.sh` 跑 16 次，超過 10 秒的停頓 1 次，沒有一次停下來；刻意把名稱伺服器停住 30 秒也沒有讓 `install.sh` 停下來，第二次 `install.sh` 結果健康 |
| [52207324200](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52207324200) | `15d0e71` | [套件候選版](#套件候選版2026-12-28)（EMQX `refs/pull/24/merge`、Nextcloud `refs/pull/17/merge`）：**6 個樣本和重現 job 全部通過**；整理表的 job 判定 PASS，最後一步（和合併參照比對）因為 PR #24 在執行途中被合併而失敗。`df03744`（`[skip ci]`，沒有跑）修好那一步；之後即時比對通過 |
| [52219339620](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52219339620) | `9fcf274` | [測試工具修正](#驗收後的測試工具修正2026-12-28)（2 個樣本，同樣的候選版：EMQX main `cdc9036`、Nextcloud `refs/pull/17/merge` `3fac49c1`）：**5 個 job 全部通過**；整理表 PASS（一定要有重現 job，它的正向對照 32），最後的比對也通過 |

每一次執行的附件（只有紀錄和 JSON，保留 7 天）裡有每一項檢查和它的輸出、探測紀錄、擁有者終端機的完整畫面文字和
擁有者那段的紀錄檔；重現 job 的附件叫 `repro-emqx-password-log`，量測 job 的叫 `measure-nextcloud-stall`；從候選版
的執行開始還有 `candidates`、每個樣本一個 `update-path-results-<n>`，以及 `update-path-aggregate`（那張整理表）。

## 這幾次執行沒有涵蓋的

- 真的瀏覽器裡的 Cockpit 終端機頁面（貼上和密碼提示是照上面說的方式，用虛擬終端機做的）。
- 參考機器上的其他服務、真正的對外網址、通道、Pi 上游和真實的 MQTT 裝置。
- `upgrade.sh` 自己的自動回退以外（EMQX 的發現裡看到了），任何一步的回退。
- 2026.12.28.1 的 helper 對超過長度的 Omnigent 設定值給的新回答：測試機器上沒有 Omnigent 套件；這部分由 Woow_cockpit
  自己的測試涵蓋。
- 第 3 步像執行 52161599630 那樣真的停下來之後，馬上再跑一次 `install.sh`：量測的 28 次執行沒有一次停下來，刻意把
  名稱伺服器停住 30 秒也沒有讓 `install.sh` 停下來。在已經更新好的系統上再跑一次 `install.sh` 有跑過（結果健康），見
  [第二次修正回合](#第二次修正回合2026-12-28)。
- 為什麼在 Podman 網路上換掉兩個容器，會讓容器名稱查詢失敗最長大約 40 秒（這幾次執行之後，Nextcloud 套件自己的 CI
  找到了原因：bridge 的 MAC 位址會跟著移動；見[套件候選版](#套件候選版2026-12-28)）。
- 如果擁有者同意時已經有比 2026.12.28.1 更新的發行版：用 `distribution/ci/update-path/` 裡的 `refresh-cockpit-pin.py`
  換固定版本（或由它說明哪些改動要先有人讀過），推上去讓這個 workflow 重新跑過，才把新的那段交出去。
- 合併 Nextcloud PR #17 之後產生的那個 commit：候選版的執行測的是它的合併參照；書面程序在第 3 步之前會先比對合併後
  maint/image-v1 的產品路徑和測過的一不一樣。EMQX 合併 PR #24 之後的 main（`cdc9036307f7`）tree 和測過的完全相同。
- 修正後的 `install.sh` 停下來的情況：6 個第 3 步樣本沒有一個停下來，也沒有任何 occ 指令需要重試，所以重試、錯誤輸出
  （Nextcloud 套件自己的 CI，PR #17，有測過）和程序裡「再跑一次」的保險都沒有在這裡跑到。
- Nextcloud 套件自己寫明的固定位址限制（它的 README）：整個服務一起啟動（開機）時，閘道啟動前 office 可能在 app
  之後用較低的位址加入；在還沒有被固定過的 bridge 上手動重新啟動閘道或 office。這兩種都不是第 3 步。
- EMQX 斷線時間變長（大約 1 到 2 秒）對真實裝置和它們重新連線時機的影響。
- 錯誤登入探測的錯誤密碼出現在被記錄的那一行裡：執行 52219339620 裡沒有任何一次探測登入剛好在對照組 broker 停止的
  那一刻帶著密碼連進來（32 行記錄全部來自連線用戶端和它們的正確密碼），所以「真的記錄到的錯誤密碼被換掉」這件事在
  那次沒有從頭到尾跑到；遮蔽和替換的數量（比之前多一個）和單元測試說明這個值會被遮住和換掉。
- 驗證測試工具修正的那次執行只有 2 個樣本（之前的候選版執行有 6 個）。
