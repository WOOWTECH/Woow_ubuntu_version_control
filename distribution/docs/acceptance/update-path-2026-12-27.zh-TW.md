# 更新路徑驗收：Cockpit 附加元件、Apporo 入口、EMQX、Nextcloud（2026-12-27）

English: [update-path-2026-12-27.md](update-path-2026-12-27.md)。

參考機器的下一次維護步驟，已在用完即丟的 GitHub 託管機器上從頭到尾真的跑過。每一次執行的起點都是參考機器現在的
版本（發行版本鎖定 `distribution/releases/2026.12.27-rc1` 和它的來源紀錄），每一步都用書面程序裡的同一組指令，
一次做一步。

**結論：程序可行，但 EMQX 那一步有一個產品問題。** 兩次完整執行所有檢查都通過。另一次執行發現：舊的 broker 正在
停止時如果剛好有 MQTT 用戶端連進來，EMQX 更新會自己回退；另外一個專門的 job 第一次就重現了這個問題（見
[EMQX 的發現](#emqx-的發現連線用戶端的密碼寫進日誌更新因此回退)）。

| | |
| --- | --- |
| 最新一次完整執行 | **通過**：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52130839828>，commit `faa83ccadc3c0aa0f7c3fefd7ef9f0c02fb05ad2`：209 項檢查，199 項通過、0 項失敗、10 項只記錄不判定 |
| 前一次完整執行 | **通過**：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122615373>，commit `35be033`：204 項檢查，194 項通過、0 項失敗、10 項只記錄 |
| EMQX 的發現 | 執行 <https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52127384081>（commit `72179e3`）在第 2 步失敗；由執行 52130839828 的 `repro-emqx-password-log` job 重現 |
| Workflow | `.github/workflows/update-path-e2e.yml`，測試工具在 `distribution/ci/update-path/`（分支 `feat/update-path-e2e-20261227`） |
| 執行機器 | GitHub 託管 `ubuntu-24.04`：Ubuntu 24.04.5、kernel 7.0.0-1020-azure、4 顆 CPU、16 GB、systemd 255、podman 4.9.3 |
| 執行當下的 EMQX main | `25a2352d24a7973b200a1abdfa431c87ecfe1fe5`（每一次都是） |
| 擁有者那段指令 | `distribution/ci/update-path/owner-sudo-step.sh`，sha256 `ec94d9391608ab51d95664ba3d1e51bdd960d39805a69328706f08ec92dc7dc8`（和給擁有者的說明裡那段一模一樣） |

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

數字來自執行 52130839828；方括號裡是執行 52122615373 不同的數字。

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
  在 A8 失敗；main 的 `upgrade.sh` 試了 2 次，都在 A8 失敗並回退；broker 一直是健康的。密碼只在程式裡比對，紀錄裡只
  有次數和遮蔽過的那一行。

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

## 測試機器和參考機器的差異

- 全新的 GitHub 虛擬機器，不是參考機器的硬體；起點版本是全新安裝的，不是用了很久的機器；只有這個程序用到的
  4 個部分（參考機器上的其他服務和主品牌的 PWA 入口都沒有；那個入口在參考機器上只是轉送 Cockpit，不用重裝）。
- 用一個虛擬網路介面上的文件專用位址（`192.0.2.10`）代替區網位址。
- 終端機是一個虛擬終端機程式（`ptypaste.py`），用 xterm.js 的方式貼上（bracketed paste），並在 sudo 提示時輸入
  密碼；不是瀏覽器裡的 Cockpit 終端機頁面。
- 拿掉了測試機器 `/etc/environment` 裡的 `XDG_CONFIG_HOME`（見上面）。
- 兩個 Pi 閘道用官方壓縮檔的 Node.js 20.20.2（有核對 checksum）；Apporo 入口的對外網址是替代值，後面沒有通道也沒有
  Pi 上游；安裝入口前先建立了 Quadlet 資料夾。
- Nextcloud 本體映像檔 `localhost/woow-nextcloud:35.0.1-office2` 是在測試機器上用固定的基底建置的（鎖定紀錄把參考
  機器的那份當作私有材料保存）；其他映像檔都照鎖定紀錄的 digest 下載。
- MQTT 用戶端只有測試用的探測（一個每秒 4 次的連線迴圈和一個常駐用戶端）。
- 測試用的帳密都在 job 裡產生並遮蔽；沒有用到任何真實裝置的檔案、密鑰或映像檔。Nextcloud 短效的 WOPI
  存取權杖也從收集的紀錄裡遮掉了。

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

每一次執行的附件（只有紀錄和 JSON，保留 7 天）裡有每一項檢查和它的輸出、探測紀錄、擁有者終端機的完整畫面文字和
擁有者那段的紀錄檔；重現 job 的附件叫 `repro-emqx-password-log`。

## 這幾次執行沒有涵蓋的

- 真的瀏覽器裡的 Cockpit 終端機頁面（貼上和密碼提示是照上面說的方式，用虛擬終端機做的）。
- 參考機器上的其他服務、真正的對外網址、通道、Pi 上游和真實的 MQTT 裝置。
- `upgrade.sh` 自己的自動回退以外（EMQX 的發現裡看到了），任何一步的回退。
