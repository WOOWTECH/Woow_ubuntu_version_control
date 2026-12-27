# 全新安裝驗收，2026-12-27（版本 2026.12.27-rc1）

[English](fresh-install-2026-12-27.md)

版本鎖 [2026.12.27-rc1](../../releases/2026.12.27-rc1/lock.json) 裡的每個 Podman 套件，加上
2026-12-27 當天合併的提交，都各自在一台**全新的 GitHub 託管 runner**（Ubuntu 24.04.5 LTS，x86_64）
上，照套件文件寫的安裝方式、在版本鎖記錄的提交（或下表寫明的合併提交）安裝，再做檢查。
工作流程：[`.github/workflows/fresh-install-e2e.yml`](../../../.github/workflows/fresh-install-e2e.yml)；
測試工具和每個套件的設定：[`distribution/ci/fresh-install/`](../../ci/fresh-install/)。

## 每個 job 做什麼

1. **準備**（`prepare-runner.sh`）：rootless Podman `4.9.3+ds1-1ubuntu0.2`（版本鎖記錄的版本）、
   netavark、aardvark-dns、`systemd --user` 底下的 Quadlet，開啟 linger。使用者的 systemd 沒在跑、
   沒有 Quadlet、網路後端不是 netavark，或 runner 上已經有容器或 Quadlet 單元，job 就停下來。從 head
   `deebc1f891ea` 起，Podman 套件版本不完全等於版本鎖、容器儲存不在預設路徑，或 cgroup 不是 v2 加 systemd
   管理，也會停下來；之前的 head 只把這三項記成事實，第 1 到 5 輪全部 29 個 job 記錄的三項都符合。
2. **映像**（`seed-images.py`，必要步驟 `seed-images`）：版本鎖記錄的公開映像一律**用鎖定的
   digest** 拉取，映像 ID 必須和版本鎖相同。版本鎖記錄為「從公開 repo 在本機建置」的映像，由套件
   自己的安裝流程在 job 裡從鎖定的提交建置。私有映像一個都不拉。
3. **安裝**（必要步驟 `install`；套件 README 說第一次執行只寫出 env 檔的，另有
   `install-first-run`）：套件的 `scripts/install.sh`，最後會跑套件自己的 `tests/smoke.sh`
   （MCP 管理器則是 `products/deploy/manage.sh <product> install`，最後跑
   `manage.sh <product> smoke`）。
4. **最基本的實際檢查**（`checks.py`，步驟「Minimal real checks」）：每個 Quadlet 單元都是
   active；每個容器都在跑，有健康檢查的必須是 healthy；用 digest 拉的容器跑的必須正好是版本鎖的
   映像 ID；每個對外的 TCP 埠都能連線；健康檢查網址回應列出的狀態碼；已啟用的 timer 和 path 都是
   active；沒有失敗的使用者單元。
5. 帳密由套件自己在 job 裡產生，用 `::add-mask::` 遮蔽，日誌在印出或保留之前先清掉這些值。

只有所有必要步驟都結束碼 0、而且檢查沒發現問題，job 才算通過（見
[測試工具說明](../../ci/fresh-install/README.md)的「How a job passes」）。

## 結果

- 第 1 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803>（head `29afd835c142`）：18 個 job，16 個通過。
- 第 2 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663>（head `05625055b3f3`）：只跑第 1 輪失敗的兩個套件，omnigent 分別在 3 台全新
  runner 上跑；其他 16 個不重跑。
- 第 3 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116532646>（head `cb20ce950b00`）：omnigent 發現背後的 DNS 加入實驗，以及再跑一次
  hc-watchdog，當作該 head 測試工具修改的端到端檢查。job 通過；這一輪的 summary job 失敗是測試
  工具的錯（只有一個 job 時，download-artifact 解開的位置比多個 job 時高一層，summary 把通過的
  job 列成缺少結果），已在 `63fd1973441c` 修好。
- 第 4 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315>（head `63fd1973441c`）：omnigent 再跑 4 台全新 runner，並在它的容器裡放
  名稱解析探測（診斷資料；結果仍由 install 步驟決定）。
- 第 5 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52120121946>（head `817a4cf684ee`）：omnigent 發現背後的 bridge MAC 實驗；沒有重跑任何套件。
- 第 6 輪：<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122509044>（head `deebc1f891ea`）：在另一台全新 runner 上再跑一次 bridge MAC 實驗，同時端到端檢查
  更嚴格的 runner 準備步驟（通過：Podman = 版本鎖、預設儲存路徑、cgroup v2 加 systemd）。

| 套件（job） | Repo | 提交 | 結果 | Job | 證明它的步驟 |
| --- | --- | --- | --- | --- | --- |
| n8n | Woow_podman_n8n | `0c8ac412d0aa`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529096) | install-first-run、install（smoke：「all checks passed」；queue 模式加 webhook 處理器，7 個容器）、檢查 |
| emqx-lock | Woow_podman_emqx | `937ab4b15fb7`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529087) | install（`--without-ngrok`，smoke）、檢查（5 個 broker 埠，儀表板 200） |
| emqx-main | Woow_podman_emqx | `25a2352d24a7`（2026-12-27T12:15Z 的 main 最新提交；14:17Z 再查仍是最新） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529162) | install（smoke）、settings-engine（`scripts/settings.py get`：引擎版本等於套件內附的引擎版本）、檢查 |
| homeassistant | Woow_podman_homeassistant | `b0de21826827`（版本鎖 = PR #7 合併） | **通過**（用替代映像） | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529147) | install-first-run、install（`--with-matter --without-mcp`，smoke）、檢查（`/manifest.json` 200） |
| litellm | Woow_podman_litellm | `a8e6d748b2ae`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529077) | install（映像從鎖定提交建置，smoke）、檢查（`/health/liveliness` 200） |
| hermes | Woow_podman_hermes | `4fb676c93285`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529120) | install（`--no-llm`，映像在 job 裡建置，smoke）、檢查（`/health` 200） |
| nextcloud-lock | Woow_podman_nextcloud | `19a76095e00f`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529166) | install-first-run、install（smoke）、檢查（`/status.php` 200）；僅供記錄：Office 管理路徑在閘道沒有被擋（回 302、401、403、400，一個 404） |
| nextcloud-284266 | Woow_podman_nextcloud | `284266aa33c1`（maint/image-v1，PR #13 合併） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529097) | install-first-run、install（smoke）、office-admin-console（必要：7 個管理路徑都回 404，2 個編輯路徑回 200）、檢查 |
| odoo | Woow_podman_odoo | `c578b8ab9d7d`（版本鎖） | **通過**（套件預設映像） | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529129) | install（開啟閘道，smoke）、檢查（`/web/health` 200，閘道 `/nginx-health` 200） |
| omnigent | Woow_podman_omnigent_package | `fa10bbb585e2`（版本鎖） | **失敗：套件缺陷 1**（8 台全新 runner 中有 3 台第一次安裝失敗；照文件再跑一次每次都通過） | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529187)（失敗）；第 2 輪：[omnigent-1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582494)（通過）、[omnigent-2](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582474)（失敗）、[omnigent-3](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582557)（失敗）；第 4 輪（加了名稱解析探測）：[omnigent-1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396287)、[omnigent-2](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396253)、[omnigent-3](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396280)、[omnigent-4](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396188)（全部通過） | install（以第一次執行為準）、diagnose 和 install-rerun（僅供記錄：再跑一次後 smoke 17 項通過、0 項失敗） |
| opendesign | Woow_podman_opendesign | `ba19a59e73a8`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529178) | install（`WOOW_OD_PASEO=off`，映像在 job 裡建置，smoke）、檢查（`/api/health` 200） |
| headscale | Woow_podman_vpn_headscale_package | `f580cf123a0f`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529126) | install（headscale 和 headplane 在 job 裡建置，smoke）、檢查（`/health` 200） |
| code-server | Woow_podman_code_server_package | `e7dbbea1a184`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529144) | install（`--no-build`，用 digest 拉的鎖定映像）、smoke-full（不加 `--quick` 的 `tests/smoke.sh`）、檢查（`/healthz` 200） |
| cf-tunnel | Woow_cloudflare_tunnel_webgui | `e6226c53db2c`（版本鎖） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529158) | install-first-run、install（映像在 job 裡建置，smoke）、檢查（網頁介面 200） |
| mcp-admins | Woow_podman__mcp_server | `a63ba8574a8d`（版本鎖記錄的 8 個管理器的建置提交） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529168) | build-images（從鎖定提交建置 8 個管理器映像）、install-headscale、-emqx、-hermes、-n8n、-litellm、-nextcloud、-opendesign（各自 `manage.sh install` 加 smoke）、install-k8s（直接通過）、檢查（8 個管理器都 healthy） |
| mcp-odoo-admin | Woow_podman__mcp_server | `b17fa3d7e4b4`（版本鎖記錄的 Odoo 管理器建置提交） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529252) | build-images、install-odoo（`manage.sh install` 加 smoke）、檢查 |
| mcp-edge | Woow_podman_mcp_edge | `988662a51e66`（版本鎖 = PR #1 合併） | **通過** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529222) | install（smoke：邊緣閘道的路由規則）、檢查（`/healthz` 200） |
| hc-watchdog | Woow_podman_hc_watchdog | `f232c9fe6d15`（版本鎖 = PR #1 合併） | **主機上已有容器時通過；完全沒有容器時失敗（套件缺陷 2）** | [第 1 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529289)（失敗：空的 runner）、[第 2 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582466)（通過）、[第 3 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116532646/job/161151371694)（通過） | empty-host-dry-run（僅供記錄，結束碼 1：重現缺陷 2）、workload-container（一個有健康檢查的容器）、install（smoke：「socket ok; 1 running containers with a healthcheck, 1 healthcheck timers」）、heal-test（看門狗修好被換掉的私有 socket：daemon-reexec、socket 恢復回應、健康檢查 timer 保留，新容器也建立 timer）、檢查 |

通過的 job 裡的映像：每個跑公開鎖定映像的容器，跑的都**正好是版本鎖的映像 ID**（逐一檢查）。
在本機建置的映像（litellm、hermes-agent、nextcloud-app、open-design*、headscale、headplane、
woow-cf-tunnel、9 個 MCP 管理器）都在 job 裡從鎖定的公開提交建置；這些建置不是逐位元組可重現的，
所以映像 ID 和參考機不同。

Runner 狀況（每個 job 都一樣）：Ubuntu 24.04.5 LTS、runner 映像 20261111.635、kernel 7.0（`7.0.0-1020-azure`，
或 GitHub 另一群 runner 上的 `7.0.0-1018-aws`）、Podman
`4.9.3+ds1-1ubuntu0.2`（= 版本鎖）、systemd 255、cgroup v2（systemd cgroup 管理）、netavark、
有 Quadlet、開啟 linger，安裝套件前沒有任何容器或 Quadlet 單元。

## 發現的套件缺陷

### 1. Woow_podman_omnigent_package `fa10bbb585e2`：第一次安裝可能在套用管理員設定時失敗

**發生什麼事。** 在全新主機上，`scripts/install.sh --yes` 建立並啟動所有單元，看到 `/health` 回 200
後，立刻執行一次 `scripts/admin-sync.sh`：在 `omnigent-server` 裡開一個新程序、對
`omnigent-postgres` 開一條新的資料庫連線。8 台全新 runner 中有 3 台在大約 22 秒後出現
`ERROR: the admin settings were not applied: could not apply the admin settings (OperationalError)`，
install.sh 在跑 smoke 檢查之前就以結束碼 1 停止。

**證據。**

- [第 1 輪 omnigent](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529187)：install 結束碼 1，訊息同上。
- 第 2 輪，3 台全新 runner：[omnigent-1](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582494) 通過（admin-sync 在 runner 容器
  啟動後 2.4 秒執行：「'admin' already matches the settings」）；
  [omnigent-2](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582474) 和 [omnigent-3](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582557) 以同樣方式失敗。
- [第 4 輪](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315)，另外 4 台全新 runner，在容器裡放了名稱解析探測：4 台全部通過（見下方「平台發現」）。
- 時間線，omnigent-2（UTC，取自步驟日誌、單元 journal 和監看程式）：13:17:21.3 install.sh 重啟
  所有單元；13:17:34.27 到 .33 建立並啟動 `omnigent-runner` 容器（在這之前 `UserNS=keep-id` 的
  映像複製要花約 10 秒）；13:17:34.36 `/health` 回 200，也就是 runner 加入網路後 30 毫秒；
  13:17:56.8 出現 OperationalError。omnigent-3：runner 在 13:18:25.515 啟動，13:18:25.538
  `/health` 回 200，13:18:48.1 出現 OperationalError。
- 監看程式（`omnigent-db-watch.py`：每秒一次，在 `omnigent-server` 裡解析 `omnigent-postgres`
  並開一條新的資料庫連線，連線逾時 5 秒）：兩個失敗的 job 裡，runner 啟動後的第一次探測都在 30 秒
  內沒有結束。omnigent-2：從 13:18:10 起每次探測都成功。omnigent-3：13:19:17（runner 啟動後
  52 秒）的探測在解析名稱時仍然得到 `gaierror: [Errno -3] Temporary failure in name resolution`。
  omnigent-1：從 runner 啟動後 0.9 秒起每次探測都成功。
- 失敗的 job 裡 PostgreSQL 沒有記錄任何連線或認證錯誤：連線嘗試根本沒到它那裡。第 1 輪沒有
  監看程式，所以原因不是監看程式。
- 照文件再跑一次就會收斂：兩個失敗的 job 裡，`install-rerun`（僅供記錄）都通過（admin-sync
  「ok」，smoke 17 項通過、0 項失敗）。
- 平台：Podman `4.9.3+ds1-1ubuntu0.2`、netavark `1.4.0-4`、aardvark-dns `1.4.0-5`（Ubuntu 24.04
  套件，和參考機的版本相同）；網路 `omnigent` 開啟 DNS；只有一個 aardvark-dns 程序。

**原因。** 分兩部分。

- 觸發條件在平台（見下方「平台發現」；失敗的那幾輪沒有記錄 MAC，所以這個判斷依據的是時間點、失敗的
  特徵、第 4 輪在 runner 加入時看到的 MAC 改變，以及第 5、6 輪每次都能重現的實驗）：`omnigent-runner`
  最後加入 `omnigent` 網路。在 netavark 1.4.0 上，它的網卡可能變成網路 bridge 的 MAC 位址；
  `omnigent-server` 對閘道（aardvark-dns 回應名稱查詢的地方）的 ARP 項目仍記著舊的 MAC，於是它的名稱
  查詢都得不到回應，直到 ARP 項目更新為止：第 5、6 輪刻意改變 MAC 時是 15 到 32 秒（8 次改變 8 次都發生，
  錯誤同樣是 `Temporary failure in name resolution`）。
  伺服器既有的資料庫連線是容器直接連容器，不經過閘道，所以 `/health` 照樣回 200。
- 套件本身：`scripts/install.sh`（第 222 到 239 行）等到 `/health` 回 200 就執行一次 admin-sync；
  `scripts/admin-sync.py` 把任何例外都回報成「could not apply the admin settings (型別)」並以結束碼 1
  結束，沒有重試。runner 啟動大約 30 毫秒後 `/health` 才第一次回 200，所以只要 runner 加入時改變了
  bridge 的 MAC，這唯一的一次嘗試就會落在那段時間裡。套件的 CI 涵蓋從舊版安裝升級和 VM 冷開機，沒有涵蓋
  在全新主機上第一次安裝；它的舊版安裝測試夾具（`tests/rootless-legacy-fixtures.py`）在建立資料庫時，
  已經會對 SQLSTATE 為空、08001、08003 或 08006 的 OperationalError 重試。

**最小重現步驟。**

1. 一台全新的 GitHub 託管 `ubuntu-24.04` runner，裝好 rootless Podman 4.9.3、netavark、
   aardvark-dns 並開啟 linger（`distribution/ci/fresh-install/prepare-runner.sh`）。
2. `git clone https://github.com/WOOWTECH/Woow_podman_omnigent_package`，切到
   `fa10bbb585e2150f9758fd20a884e579e27df017`。
3. 執行 `scripts/install.sh --yes`：8 台中有 3 台以上面的訊息、結束碼 1 停止。再跑一次就以
   結束碼 0 結束（smoke 17 項全過）。

不含套件程式碼、每次都會發生的平台部分：在同一種 runner 上跑
`distribution/ci/fresh-install/bridge-mac-experiment.sh`（第 5、6 輪）：bridge 的 MAC 每改變一次，
執行中的容器就有 15 到 32 秒得不到名稱查詢的回應。

**建議修法（給套件負責人；這個 repo 沒有做任何修改）。** 在 admin-sync 裡，對暫時性的連線錯誤
（SQLSTATE 為空、08001、08003 或 08006 的 OperationalError，也就是套件測試夾具已經在重試的那組）
重試最多約 120 秒（遠超過 15 到 32 秒的那段時間）；或在 admin-sync 之前，先等到 `omnigent-server`
裡能解析 `omnigent-postgres` 並且連得上。

**對新裝置的影響。** 只要 runner 加入時改變了 bridge 的 MAC（這裡 8 次全新安裝中有 3 次），第一次
安裝就會在 smoke 檢查之前報錯停止，操作人員必須再跑一次 install.sh。這裡沒有測試既有機器的升級。

### 2. Woow_podman_hc_watchdog `f232c9fe6d15`：主機上沒有任何容器時安裝失敗

**發生什麼事。** `scripts/install.sh` 最後用 `podman-hc-watchdog --dry-run` 當 smoke 檢查。在
`podman ps -a` 列不出任何容器的主機上，`known_ids()`（`bin/podman-hc-watchdog` 第 243 行，每次執行
都由 `reconcile()` 呼叫）丟出「podman ps -a listed no container; not deciding what is an orphan」，
`main()` 回傳 1，install.sh 以 `install.sh: ERROR: podman-hc-watchdog --dry-run failed` 停止
（結束碼 1）。

**證據。** [第 1 輪 hc-watchdog](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52105140803/job/161117529289)：在空的 runner 上 install 結束碼 1，出現
這兩行。[第 2 輪 hc-watchdog](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52113194663/job/161142582466)：先單獨跑同一個指令（`empty-host-dry-run`，
僅供記錄）結束碼 1、訊息相同；啟動一個有健康檢查的容器（`workload-container`）之後，`install` 和
`heal-test` 都通過。

**最小重現步驟。** 在裝好 rootless Podman、沒有任何容器的全新主機上：clone
`https://github.com/WOOWTECH/Woow_podman_hc_watchdog`，切到
`f232c9fe6d15df524cf4c3e938f4fe393cb36f33`，執行 `python3 bin/podman-hc-watchdog --dry-run`：印出
上述錯誤、結束碼 1（`scripts/install.sh` 也一樣失敗）。

**建議修法（給套件負責人）。** 沒有任何健康檢查單元時，就不可能有孤兒：略過 `podman ps -a` 的查詢，
回報「沒有要檢查的」並以結束碼 0 結束；只有在有健康檢查單元、`podman ps -a` 卻什麼都列不出時才拒絕
判斷。

**影響。** 在任何應用程式容器出現之前安裝看門狗會失敗。從原始碼看（這裡沒有另外執行驗證）：在這種
主機上，timer（每 2 分鐘）和 path 單元每次執行也都會以結束碼 1 結束，直到出現容器為止。

## 平台發現：容器加入網路時，可能讓其他容器約半分鐘查不到名稱

這不是套件缺陷：來源是 Ubuntu 24.04 內附、參考機也在跑的 netavark `1.4.0-4`。它就是缺陷 1 的觸發
條件。下面分三步列出證據（第 3 到 6 輪），最後說明它對 omnigent 以外的影響。

### 實驗：容器加入時的名稱解析（第 3 輪）

第 3 輪的 job [experiment-dns-join](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52116532646/job/161151371681)（`dns-join-experiment.sh`；用鎖定
digest 的公開映像，不含套件程式碼）：在新建、開啟 DNS 的 Podman 網路上，一個探測容器（omnigent-server
映像）每 0.5 秒解析一次另一個容器的名稱，每次解析各用一個執行緒；同時讓其他容器加入：先是 40 秒什麼都
不加入的對照階段，然後重複三次：加入一個用 `--userns keep-id:uid=1000,gid=1000` 啟動的容器（和
`omnigent-runner` 的啟動方式相同），再加入一個不用 keep-id 的容器，間隔 45 秒。

| 階段 | 解析次數 | 失敗 | 超過 2 秒 | 最久 |
| --- | --- | --- | --- | --- |
| 對照（沒有容器加入） | 80 | 0 | 0 | 0 毫秒 |
| 3 次 keep-id 容器加入 | 278 | 0 | 0 | 1 毫秒 |
| 3 次一般容器加入 | 271 | 0 | 0 | 0 毫秒 |

**結果：這一輪沒有卡住。** 光是有容器加入，不一定會讓查詢中斷：第 4、5 輪顯示，只有在加入容器網卡的
隨機 MAC 變成 bridge 的 MAC、而探測容器記著的 MAC 屬於另一個連接埠時才會中斷（這一輪沒有記錄 bridge 的
MAC）。第 1、2 輪另外還看到兩件事：

- 兩種 GitHub runner 都發生過這個失敗：第 1 輪是 kernel `7.0.0-1020-azure`，第 2 輪兩次失敗都是
  `7.0.0-1018-aws`；第 2 輪通過的 job 在 `azure` 上。實驗是在 `azure` 上跑的。
- 在失敗的那段時間裡，剛加入的 `omnigent-runner` 用名稱連得到 `omnigent-server`（每 10 秒登入一次，
  都得到 HTTP 401 回應，直到 operator 帳號建立為止），而 `omnigent-server` 裡新開的程序卻解析不到
  `omnigent-postgres`。

### 在套件自己的容器裡探測（第 4 輪）

第 4 輪，<https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315>：omnigent 再跑 4 台全新 runner（都在 `azure` 那一群），加上
`omnigent-dns-probe.py`：在 `omnigent-server` 和 `omnigent-runner` 裡，從各自容器啟動起的 180 秒內，
每 0.5 秒解析一次 `omnigent-postgres`（只查 IPv4，以及不限位址類型），每次解析後記下容器對預設閘道的
ARP 項目。4 次第一次安裝全部通過；每個容器每個 job 720 次解析，沒有一次失敗，最久 20 毫秒。在
[omnigent-4](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52118360315/job/161157396188) 裡，`omnigent-server` 看到的閘道 MAC 就在 `omnigent-runner` 啟動的那一刻
改變了（UTC 13:54:31.5；runner 從一開始看到的就是新的 MAC），而伺服器的 ARP 項目在 0.3 秒內就跟上，
所以那一次沒有掉封包。另外三個 job 的閘道 MAC 沒有改變。

這個改變是 netavark 已知的行為，上游在 netavark 1.9.0 修掉了（commit `730e1bffb6e0`，「bridge: force
static mac on bridge interface」）：Linux 核心讓 bridge 使用它所有連接埠中最小的 MAC 位址，所以新加入的
容器可能改變 bridge 的 MAC；既有的 ARP 項目仍然記著舊的 MAC，送往舊 MAC 的封包都會遺失，直到 ARP 項目
更新為止（上游回報的情況大約 100 秒）。Ubuntu 24.04 內附的是 netavark `1.4.0-4`，也就是參考機在跑的
版本。加入的容器會不會改變 MAC，取決於它網卡的隨機 MAC，這和「有些全新安裝會失敗、有些不會」相符。

### 刻意改變 bridge 的 MAC（第 5、6 輪）

第 5 輪的 job [experiment-bridge-mac](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52120121946/job/161163070316)（`bridge-mac-experiment.sh`；用鎖定
digest 的公開映像，不含套件程式碼；`azure` runner）：同樣的探測容器，同時在 rootless 網路命名空間裡改變
bridge 的 MAC（`ip link set dev <bridge> address`）：兩次改成沒有任何連接埠使用的 MAC（`a1`、`a2`，每次都
等到探測容器的 ARP 項目顯示它），兩次再從它改掉（`b1`、`b2`）。bridge 的 `arp_notify` 是 0（MAC 改變時不
送 gratuitous ARP）；探測容器用的是核心預設的鄰居設定（基本可達時間 30 秒、5 秒後第一次探測、3 次單播
探測）。

| 改變 | 查詢開始卡住 | 改變後第一次得到回應 | 卡住的查詢（失敗） |
| --- | --- | --- | --- |
| 沒有改變（對照，30 秒） | 沒有卡住 | | 0（0） |
| 原本的 MAC 改成 `a1` | +0.3 秒 | +31.9 秒 | 63（33） |
| `a1` 改成 `b1` | +0.2 秒 | +23.7 秒 | 47（17） |
| `b1` 改成 `a2` | +0.2 秒 | +28.7 秒 | 57（27） |
| `a2` 改成 `b2` | +0.5 秒 | +23.0 秒 | 45（15） |

第 6 輪的 job [experiment-bridge-mac](https://github.com/WOOWTECH/Woow_ubuntu_version_control/actions/runs/52122509044/job/161171174170)（同一個腳本，換一台全新 runner，`aws` 那一群；
`arp_notify` 和鄰居設定相同）：每次改變都再次讓查詢中斷；第一次得到回應分別在 +16.0 秒（`a1`）、+15.2 秒
（`b1`）、+16.7 秒（`a2`）和 +14.8 秒（`b2`）；有 4 次查詢以同樣的錯誤失敗，每次改變約 30 次查詢要等 5 到
15 秒才有回應。

**結果：bridge 的 MAC 每改變一次（兩台 runner 共 8 次中 8 次），執行中的容器就有 15 到 32 秒得不到名稱
查詢的回應。** 這段時間裡的查詢不是在 20 秒後以 `gaierror: [Errno -3] Temporary failure in name
resolution` 失敗（和 omnigent 失敗時的錯誤相同），就是要等 5 到 15 秒才有回應。探測容器對閘道的 ARP
項目，是在回應恢復時才換成新的 MAC。

### 對 omnigent 以外的影響（給負責人參考；這裡沒有做任何決定或修改）

- 這個 netavark 版本上每個開啟 DNS 的 Podman 網路都會受影響：只要有容器在網路上啟動（第一次安裝、更新，
  或 `Restart=always` 造成的重啟），它網卡的隨機 MAC 就可能變成 bridge 的 MAC，網路上其他容器會有約半分鐘
  得不到名稱查詢的回應。照同樣的機制，其他送往閘道的流量（對外連線）應該也會遺失；這裡沒有測試。
- 像 omnigent 的 admin-sync 這種在容器啟動後立刻只試一次的步驟，落在這段時間裡就會失敗；重試時間比這段
  時間長的步驟則不會。通過的 16 個套件沒有檢查是否碰上過這段時間。
- 可能的方向（這裡都沒有測試）：換成含上游修正的 netavark（1.9.0 或更新；Ubuntu 24.04 的套件庫是
  1.4.0）、替每個 bridge 固定 MAC（上游修正的做法），或在套件裡對容器啟動後立刻執行的步驟加上重試。

## 沒有涵蓋的部分和原因

- **Woow_podman_woowtechbot**：只限內部（映像含 Google Antigravity 執行環境）；公開 CI 一律不建置、
  不拉取。
- **Woow_native_os_pi_agent**：原生安裝程式，不是 Podman 套件；它的鎖定版本包含 Antigravity CLI。
- **Woow_cockpit**（和它的容器 `woow-cockpit-pwa`、`apporo-cockpit-pwa`）：系統套件（apt 的
  Cockpit 和要 sudo 的附加元件），由映像建置那一線負責。EMQX 的 job 只用 `scripts/settings.py get`
  檢查設定引擎 2.0.8；要重播 Cockpit 設定頁需要 Cockpit 2026.12.27.1。
- **私有映像**：Home Assistant 的鎖定映像是從私有原始碼建置的；job 改跑它 FROM 的公開上游基底映像
  （Home Assistant Core 2026.9.1）當替代，所以 WOOWTECH 預裝層和 `homeassistant-mcp` 沒有涵蓋。
  Odoo 的鎖定映像來自私有的 PaaS 基底和私有 registry；job 跑套件自己預設的公開映像（官方
  Odoo 18.0-20260817、pgvector PostgreSQL 16）。
- **需要外部授權的部分**（帳號、權杖、硬體）：真正的 Cloudflare 通道（`apporo-cockpit-tunnel`、
  cf-tunnel 的權杖）、ngrok（`headscale-ngrok`、EMQX 的通道）、VPN 節點、Tailscale、模型供應商
  登入和 LLM 金鑰、SMTP 和公開網址、k8s 叢集憑證、Zigbee 和藍牙裝置。
- **升級和既有資料**：每個 job 都是在全新 runner 上第一次安裝；沒有測試從舊版套件升級，也沒有用參考機
  上的實際資料。
- **其他硬體**：runner 是 x86_64 虛擬機；ARM 裝置和實體周邊設備都沒有涵蓋。
- 本機建置映像的**逐位元組相同**（見上），以及參考機上的本機修改（一律不重新套用：它們不是被捨棄，
  就是上游已經修好）。
- 每個套件的細節列在 [packages.json](../../ci/fresh-install/packages.json) 的 `not_covered`。
